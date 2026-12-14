"""Real project permissions, durable logical steps and pause/resume behavior."""
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore
from reqflow.selfrepair.hooks import RepairPending, SelfRepairHooks
from reqflow.selfrepair.store import RepairStore


@pytest.fixture
def execution(policy, tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "修复测试")["project_id"]
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store.bind_workspace(pid, "owner", str(workspace))
    policy.project_database = store.path.resolve()
    policy.suites["read_file"] = policy.suites.pop("tool")
    record = store.post_chat(pid, "owner", "读取并检查项目", "one", mode="execute")["execution"]
    return store, store.begin_execution(record["execution_id"]), policy


def agent():
    return SimpleNamespace(agent_id="agent-one", run_id="run-one", cancel=MagicMock(),
        model=SimpleNamespace(functions={"read_file": SimpleNamespace(to_dict=lambda: {"name": "read_file", "parameters": {}})}))


async def repeated_failure(store, context, policy, *, unsafe=False):
    hooks = SelfRepairHooks(policy, store, context)
    current = agent()
    if unsafe:
        await hooks.on_tool_start(current, "write_file", "write", {"file_path": "x"})
        await hooks.on_tool_end(current, "write_file", "write", {}, "write interrupted", True)
    for call in ("one", "two"):
        await hooks.on_tool_start(current, "read_file", call, {"file_path": "a", "api_key": "private"})
        await hooks.on_tool_end(current, "read_file", call, {"file_path": "a", "api_key": "private"}, "invalid parameter", True)
    return hooks, current


@pytest.mark.asyncio
async def test_hooks_capture_schema_and_pause_only_repeated_failures(execution):
    store, context, policy = execution
    hooks, current = await repeated_failure(store, context, policy)
    assert hooks.pending
    current.cancel.assert_called_once()
    job = RepairStore(policy.state_dir).get(hooks.pending)
    assert job["occurrences"] == 2 and job["status"] == "queued"
    assert job["evidence"]["schema"]["name"] == "read_file"
    assert job["evidence"]["checkpoint"]["resume_safe"]
    assert job["evidence"]["args"]["api_key"] == "[REDACTED]"
    store.suspend_execution(context["execution_id"], hooks.pending)
    assert store.executions(context["project_id"], "owner")[0]["status"] == "awaiting_repair"


@pytest.mark.asyncio
async def test_repaired_resume_preserves_steps_and_is_idempotent(execution):
    store, context, policy = execution
    hooks, _ = await repeated_failure(store, context, policy)
    eid = context["execution_id"]
    store.suspend_execution(eid, hooks.pending)
    reopened = ProjectStore(store.path)
    assert reopened.resume_repaired_executions(hooks.pending, "verified-sha") == [eid]
    assert reopened.resume_repaired_executions(hooks.pending, "verified-sha") == []
    resumed = reopened.begin_execution(eid)
    assert resumed["resume_release_sha"] == "verified-sha"
    assert len(resumed["checkpoint"]["completed"]) == 2
    assert resumed["request"] == context["request"]
    assert not reopened.begin_execution(eid)


@pytest.mark.asyncio
async def test_potential_writes_prevent_automatic_resume(execution):
    store, context, policy = execution
    hooks, _ = await repeated_failure(store, context, policy, unsafe=True)
    assert not hooks.checkpoint()["resume_safe"]
    store.suspend_execution(context["execution_id"], hooks.pending)
    assert store.resume_repaired_executions(hooks.pending, "new-sha") == []


@pytest.mark.asyncio
async def test_permission_revocation_prevents_resume(execution):
    store, context, policy = execution
    hooks, _ = await repeated_failure(store, context, policy)
    store.suspend_execution(context["execution_id"], hooks.pending)
    with store.connection() as db:
        db.execute("UPDATE members SET active=0 WHERE account_id='owner'")
    assert store.resume_repaired_executions(hooks.pending, "new-sha") == []


@pytest.mark.asyncio
async def test_recovery_requeues_only_readonly_inflight_steps(execution):
    store, context, policy = execution
    hooks = SelfRepairHooks(policy, store, context)
    await hooks.on_tool_start(agent(), "read_file", "unfinished", {"file_path": "a"})
    reopened = ProjectStore(store.path)
    queued = reopened.recover_executions()
    assert [r["execution_id"] for r in queued] == [context["execution_id"]]
    resumed = reopened.begin_execution(context["execution_id"])
    assert resumed["checkpoint"]["in_flight"]
    assert reopened.recover_executions() == []  # one bounded crash continuation
    assert reopened.executions(context["project_id"], "owner")[0]["status"] == "failed"


@pytest.mark.asyncio
async def test_crash_with_write_inflight_is_never_replayed(execution):
    store, context, policy = execution
    hooks = SelfRepairHooks(policy, store, context)
    await hooks.on_tool_start(agent(), "execute", "unsafe", {"command": "echo unsafe"})
    assert ProjectStore(store.path).recover_executions() == []
    assert store.executions(context["project_id"], "owner")[0]["status"] == "failed"


@pytest.mark.asyncio
async def test_crash_after_capture_before_pause_preserves_repair_wait(execution):
    store, context, policy = execution
    hooks, _ = await repeated_failure(store, context, policy)
    assert ProjectStore(store.path).recover_executions() == []
    assert store.executions(context["project_id"], "owner")[0]["status"] == "awaiting_repair"
    assert store.resume_repaired_executions(hooks.pending, "new-sha") == [context["execution_id"]]


@pytest.mark.asyncio
async def test_failed_repair_notifies_task_without_replay(execution):
    store, context, policy = execution
    hooks, _ = await repeated_failure(store, context, policy)
    eid = context["execution_id"]
    store.suspend_execution(eid, hooks.pending)
    assert store.fail_repair_executions(hooks.pending, "修复回归测试失败") == [eid]
    record = store.executions(context["project_id"], "owner")[0]
    assert record["status"] == "failed" and "回归测试失败" in record["error"]
    assert store.fail_repair_executions(hooks.pending, "duplicate") == []
    assert len(store.outbox(context["project_id"], "owner")) == 1


@pytest.mark.asyncio
async def test_old_attempt_cannot_overwrite_checkpoint_or_execute_tools(execution):
    from reqflow.guardrails.tool import ToolContext, ToolInputGuardrailData
    from reqflow.projects.models import ProjectError

    store, context, policy = execution
    hooks = SelfRepairHooks(policy, store, context)
    await hooks.on_tool_start(agent(), "read_file", "unfinished", {})
    store.recover_executions()
    resumed = store.begin_execution(context["execution_id"])
    assert resumed["attempt_token"] != context["attempt_token"]
    with pytest.raises(ProjectError, match="expired"):
        hooks.persist()
    guardrail = hooks.input_guardrail()
    with pytest.raises(ProjectError, match="expired"):
        await guardrail.run(ToolInputGuardrailData(context=ToolContext(tool_name="write_file"), agent=agent()))
    with pytest.raises(ProjectError, match="stale"):
        store.finish_execution(context["execution_id"], result="old result", attempt_token=context["attempt_token"])
    assert store.executions(context["project_id"], "owner")[0]["status"] == "running"


@pytest.mark.asyncio
async def test_service_handles_repair_pause_without_success_or_failure(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "项目")["project_id"]
    code = tmp_path / "code"
    code.mkdir()
    store.bind_workspace(pid, "owner", str(code))

    async def pause(context):
        store.save_execution_checkpoint(context["execution_id"], {
            "repair_id": "repair-one", "resume_safe": True, "completed": []})
        raise RepairPending("repair-one")

    service = ProjectService(store, MagicMock(), executor=SimpleNamespace(execute=pause))
    service.post_chat(pid, "owner", "检查项目", "request", mode="execute")
    await asyncio.gather(*list(service._tasks.values()))
    result = store.executions(pid, "owner")[0]
    assert result["status"] == "awaiting_repair"
    assert not store.outbox(pid, "owner")
    await service.close()
