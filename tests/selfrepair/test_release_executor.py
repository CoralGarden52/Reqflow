"""Use a full candidate package and deterministic provider in a real worker."""
import json
import shutil
from pathlib import Path

import pytest

from reqflow.projects.store import ProjectStore
from reqflow.selfrepair.executor import ReleaseExecutor
from reqflow.selfrepair.hooks import RepairPending
from reqflow.selfrepair.repository import git
from reqflow.selfrepair.store import RepairStore
from reqflow.selfrepair.supervisor import Supervisor


@pytest.mark.asyncio
@pytest.mark.parametrize("broken_call", [False, True])
async def test_selected_release_executes_or_pauses_in_fresh_process(policy, process_transport, tmp_path, broken_call):
    # The subprocess uses actual project execution, hooks, tools and persistence.
    # Only its provider is deterministic; no paid/external model is contacted.
    source = Path(__file__).resolve().parents[2] / "reqflow"
    shutil.copytree(source, policy.repository / "reqflow", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (policy.repository / "reqflow/tool.py").unlink()
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "候选进程测试")["project_id"]
    workspace = tmp_path / "project"
    workspace.mkdir()
    target = workspace / "readme.txt"
    target.write_text("candidate source selected", encoding="utf-8")
    store.bind_workspace(pid, "owner", str(workspace))
    policy.project_database = store.path.resolve()
    policy.suites["read_file"] = policy.suites.pop("tool")
    arguments = {"file_path": str(target)} if not broken_call else {"file_path": str(workspace / "missing.txt")}
    provider = policy.repository / "reqflow/projects/governance.py"
    provider.write_text(provider.read_text(encoding="utf-8") + "\n" + '''
def configured_model():
    from types import SimpleNamespace
    from openai.types.chat import ChatCompletion
    from reqflow.model.openai import OpenAIChat

    async def create(**kwargs):
        seen = sum(item.get('role') == 'tool' for item in kwargs['messages'])
        calls = None
        content = 'candidate task complete'
        if kwargs.get('tools') and (BROKEN or not seen):
            content = None
            calls = [{'id': 'read-' + str(seen), 'type': 'function', 'function': {
                'name': 'read_file', 'arguments': ARGS}}]
        return ChatCompletion.model_validate({
            'id': 'candidate-test', 'object': 'chat.completion', 'created': 0, 'model': 'deterministic',
            'choices': [{'index': 0, 'finish_reason': 'tool_calls' if calls else 'stop',
                         'message': {'role': 'assistant', 'content': content, 'tool_calls': calls}}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}})

    class LocalChat(OpenAIChat):
        def get_client(self):
            return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    return LocalChat(id='deterministic', api_key='fixture-only', context_window=32768, max_tokens=2048)
'''.replace("BROKEN", repr(broken_call)).replace("ARGS", repr(json.dumps(arguments))), encoding="utf-8")
    git(policy.repository, "add", ".")
    git(policy.repository, "commit", "-m", "deterministic provider fixture")
    release = await Supervisor(policy).initialize()
    execution = store.post_chat(pid, "owner", "读取项目说明", "task", mode="execute")["execution"]
    context = store.begin_execution(execution["execution_id"])
    executor = ReleaseExecutor(policy, store, timeout=40)
    if broken_call:
        with pytest.raises(RepairPending) as pending:
            await executor.execute(context)
        job = RepairStore(policy.state_dir).get(pending.value.repair_id)
        assert job["status"] == "queued" and job["occurrences"] == 2
        assert job["evidence"]["base_sha"] == release["base_sha"]
        store.suspend_execution(context["execution_id"], job["id"])
    else:
        assert await executor.execute(context) == "candidate task complete"
    with store.read_connection() as db:
        payload = json.loads(db.execute("SELECT payload FROM project_execution_checkpoints WHERE execution_id=?",
                                        (context["execution_id"],)).fetchone()[0])
    assert payload["resume_safe"] and payload["completed"]
    assert payload["runtime"]["base_sha"] == release["base_sha"]
    assert payload["completed"][0]["ok"] is not broken_call
