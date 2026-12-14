"""Source-repair contracts against real temporary Git repositories/processes."""
import asyncio
import os
import time
from pathlib import Path

import pytest

from reqflow.selfrepair.models import Proposal, RepairError, RepairPolicy
from reqflow.selfrepair.pipeline import RepairPipeline
from reqflow.selfrepair.process import ProbeProcess
from reqflow.selfrepair.repository import apply_proposal, candidate_for, git, requires_review, source_identity
from reqflow.selfrepair.store import RepairStore, redact
from reqflow.selfrepair.supervisor import Supervisor
from reqflow.selfrepair.verifier import Verifier


def evidence(policy):
    return {"tool": "tool", "args": {"api_key": "hidden", "timeout": 1}, "error": "invalid timeout default",
            "schema": {"type": "object"}, "category": "arguments", "checkpoint": {}, "has_suite": True,
            **source_identity(policy.repository)}


def queue(policy):
    store = RepairStore(policy.state_dir)
    store.capture(evidence(policy), "first", 2)
    return store.capture(evidence(policy), "second", 2)


async def author(root, job):
    return Proposal(hypothesis="The default timeout is too short", edits=[
        {"path": "reqflow/tool.py", "before": "timeout=1", "after": "timeout=3"}])


def test_deduplication_redaction_and_minimum_observations(policy):
    store = RepairStore(policy.state_dir)
    first = store.capture(evidence(policy), "same")
    assert first["status"] == "observed" and first["occurrences"] == 1
    assert first["evidence"]["args"]["api_key"] == "[REDACTED]"
    assert store.capture(evidence(policy), "same")["occurrences"] == 1
    assert store.capture(evidence(policy), "another")["status"] == "queued"


def test_redaction_preserves_schema_types_but_removes_credentials():
    data = redact({"args": {"token": "private", "headers": {"X-Api-Key": "private"}},
                   "schema": {"properties": {"token": {"type": "string", "default": "private"},
                                              "timeout": {"type": "integer", "default": 120}}}})
    assert data["args"]["token"] == data["args"]["headers"]["X-Api-Key"] == "[REDACTED]"
    assert data["schema"]["properties"]["token"] == {"type": "string", "default": "[REDACTED]"}
    assert data["schema"]["properties"]["timeout"]["default"] == 120


@pytest.mark.asyncio
async def test_probe_cannot_reload_dotenv_credentials(policy, process_transport):
    secret = policy.repository / ".env"
    secret.write_text("SELFREPAIR_FIXTURE_SECRET=not-for-candidate\n", encoding="utf-8")
    script = policy.suites["tool"].reproducer
    script.write_text("""def check(evidence):
    import os
    from dotenv import load_dotenv
    from pathlib import Path
    import reqflow
    load_dotenv(Path(reqflow.__file__).parent.parent / '.env')
    assert 'SELFREPAIR_FIXTURE_SECRET' not in os.environ
    return True
""", encoding="utf-8")
    assert (await ProbeProcess(policy).check(policy.repository, script, {}, 10))["status"] == "passed"


def test_dirty_running_source_and_unregistered_tools_never_queue(policy):
    store = RepairStore(policy.state_dir)
    data = evidence(policy) | {"reproducible_version": False}
    for event in ("one", "two", "three"):
        assert store.capture(data, event)["status"] == "observed"
    data = evidence(policy) | {"has_suite": False, "tool": "unknown"}
    for event in ("four", "five"):
        assert store.capture(data, event)["status"] == "observed"


def test_stale_leases_cannot_commit_and_are_reclaimed(policy):
    queue(policy)
    store = RepairStore(policy.state_dir)
    old = store.claim(20, 2)
    assert store.claim(20, 2) is None
    with store.connection() as db:
        db.execute("UPDATE repairs SET lease_until=?", (time.time() - 1,))
    new = store.claim(20, 2)
    assert new["owner"] != old["owner"] and new["attempts"] == 2
    with pytest.raises(RepairError, match="stale"):
        store.finish(old["id"], old["owner"], "verified")
    store.finish(new["id"], new["owner"], "failed", error="verified failure")


def test_worktree_pins_running_version_and_never_links_env(policy):
    (policy.repository / ".env").write_text("DO_NOT_LINK=secret", encoding="utf-8")
    job = queue(policy) | {"attempts": 1}
    root = candidate_for(policy, job)
    assert root != policy.repository
    assert git(root, "rev-parse", "HEAD") == job["evidence"]["base_sha"]
    assert not (root / ".env").exists()
    assert "selfrepair-" in git(root, "branch", "--show-current")


@pytest.mark.parametrize("name", ["../outside.py", "tests/test_tool.py", "reqflow/selfrepair/verifier.py", ".env"])
def test_patch_applier_rejects_paths_outside_policy(policy, name):
    root = candidate_for(policy, queue(policy) | {"attempts": 1})
    patch = Proposal(hypothesis="unsafe candidate", edits=[{"path": name, "before": "x", "after": "y"}])
    with pytest.raises(RepairError, match="policy"):
        apply_proposal(root, patch, policy)


def test_automatic_admission_requires_numeric_default_only(policy):
    job = queue(policy) | {"attempts": 1}
    root = candidate_for(policy, job)
    apply_proposal(root, asyncio.run(author(root, job)), policy)
    assert not requires_review(["reqflow/tool.py"], policy, root, job["evidence"]["base_sha"])
    (root / "reqflow/tool.py").write_text("def tool(timeout=3):\n    return 3\n", encoding="utf-8")
    assert requires_review(["reqflow/tool.py"], policy, root, job["evidence"]["base_sha"])


@pytest.mark.asyncio
async def test_old_failure_new_pass_and_release_rollback(policy, process_transport):
    before = (policy.repository / "reqflow/tool.py").read_bytes()
    queue(policy)
    pipeline = RepairPipeline(policy, author=author)
    result = await pipeline.once()
    assert result["status"] == "verified", result["error"]
    assert result["proof"]["baseline"]["status"] == "assertion_failed"
    assert len(result["proof"]["checks"]) == 5
    assert all(report["status"] == "passed" for report in result["proof"]["checks"])
    supervisor = Supervisor(policy)
    baseline = await supervisor.initialize()
    release = await supervisor.publish(result["id"])
    assert release["base_sha"] != baseline["base_sha"]
    assert supervisor.active()["id"] == result["id"]
    assert (policy.repository / "reqflow/tool.py").read_bytes() == before
    assert git(policy.repository, "rev-parse", "HEAD") == baseline["base_sha"]
    assert not (Path(release["path"]) / ".env").exists()
    assert (await supervisor.rollback())["id"] == baseline["id"]
    assert supervisor.store.get(result["id"])["status"] == "rolled_back"


@pytest.mark.asyncio
async def test_baseline_passing_does_not_invoke_repair_author(policy, process_transport):
    policy.suites["tool"].reproducer = policy.suites["tool"].regressions[0]
    queue(policy)
    called = []

    async def forbidden(*args):
        called.append(True)
        raise AssertionError("must not run")

    result = await RepairPipeline(policy, author=forbidden).once()
    assert result["status"] == "failed" and not called
    assert "baseline must reproduce" in result["error"]


@pytest.mark.asyncio
async def test_import_errors_are_not_reproduced_defects(policy, process_transport):
    policy.suites["tool"].reproducer.write_text("def check(evidence):\n    import missing_repair_dependency\n    return True\n", encoding="utf-8")
    queue(policy)
    result = await RepairPipeline(policy, author=author).once()
    assert result["status"] == "failed" and result["candidate"] is None


@pytest.mark.asyncio
async def test_patch_and_test_changes_invalidate_verification(policy, process_transport):
    queue(policy)
    result = await RepairPipeline(policy, author=author).once()
    verifier = Verifier(policy)
    root = verifier.assert_fresh(result)
    original = (root / "reqflow/tool.py").read_text(encoding="utf-8")
    (root / "reqflow/tool.py").write_text(original.replace("timeout=3", "timeout=4"), encoding="utf-8")
    with pytest.raises(RepairError, match="patch changed"):
        verifier.assert_fresh(result)
    (root / "reqflow/tool.py").write_text(original, encoding="utf-8")
    policy.suites["tool"].reproducer.write_text("def check(evidence): return True\n", encoding="utf-8")
    with pytest.raises(RepairError, match="test suite changed"):
        verifier.assert_fresh(result)


@pytest.mark.asyncio
async def test_independent_regression_blocks_bad_patch(policy, process_transport):
    queue(policy)

    async def bad(root, job):
        return Proposal(hypothesis="fake fix", edits=[{"path": "reqflow/tool.py", "before": "return timeout", "after": "return 3"}])

    result = await RepairPipeline(policy, author=bad).once()
    assert result["status"] == "failed" and "regression" in result["error"]


@pytest.mark.asyncio
async def test_failed_baseline_cannot_mix_main_checkout_modules(policy, process_transport):
    script = policy.suites["tool"].reproducer
    script.write_text("""def check(evidence):
    import sys
    from types import SimpleNamespace
    sys.modules['reqflow.foreign'] = SimpleNamespace(__file__=__file__)
    raise AssertionError('must not count as a valid baseline')
""", encoding="utf-8")
    queue(policy)
    result = await RepairPipeline(policy, author=author).once()
    assert result["status"] == "failed" and result["candidate"] is None


@pytest.mark.asyncio
async def test_publication_restart_keeps_original_proof_valid(policy, process_transport):
    queue(policy)
    result = await RepairPipeline(policy, author=author).once()
    verifier = Verifier(policy)
    supervisor = Supervisor(policy, verifier=verifier)
    previous = await supervisor.initialize()
    check = verifier.process.check

    async def fail_new_release(root, *args):
        if root.name.startswith("selfrepair-release-"):
            return {"status": "error", "error": "injected health failure"}
        return await check(root, *args)

    verifier.process.check = fail_new_release
    with pytest.raises(RepairError, match="health check failed"):
        await supervisor.publish(result["id"])
    assert supervisor.active() == previous
    assert verifier.assert_fresh(result)
    verifier.process.check = check
    assert (await supervisor.publish(result["id"]))["id"] == result["id"]


@pytest.mark.asyncio
async def test_new_active_base_rejects_old_patch_without_switching_release(policy, process_transport):
    import json

    queue(policy)
    result = await RepairPipeline(policy, author=author).once()
    supervisor = Supervisor(policy)
    await supervisor.initialize()
    (policy.repository / "release-note.txt").write_text("new revision", encoding="utf-8")
    git(policy.repository, "add", ".")
    git(policy.repository, "commit", "-m", "new runtime base")
    release = {"id": "new-base", "path": str(policy.repository), **source_identity(policy.repository)}
    with supervisor.store.connection() as db:
        db.execute("UPDATE control SET value=? WHERE name='release'", (json.dumps(release),))
    with pytest.raises(RepairError, match="active base changed"):
        await supervisor.publish(result["id"])
    assert supervisor.active()["id"] == "new-base"
    assert supervisor.store.get(result["id"])["status"] == "rejected"


@pytest.mark.asyncio
async def test_unhealthy_release_automatically_rolls_back(policy, process_transport):
    queue(policy)
    result = await RepairPipeline(policy, author=author).once()
    supervisor = Supervisor(policy)
    previous = await supervisor.initialize()
    release = await supervisor.publish(result["id"])
    check = supervisor.verifier.process.check

    async def unhealthy(root, *args):
        if root.resolve() == Path(release["path"]).resolve():
            return {"status": "error", "error": "injected failure"}
        return await check(root, *args)

    supervisor.verifier.process.check = unhealthy
    await supervisor.tick()
    assert supervisor.active()["id"] == previous["id"]
    assert supervisor.store.get(result["id"])["status"] == "rolled_back"


@pytest.mark.asyncio
async def test_nonautomatic_patch_requires_explicit_operator_approval(policy, process_transport):
    policy.automatic_paths = []
    queue(policy)
    result = await RepairPipeline(policy, author=author).once()
    supervisor = Supervisor(policy)
    initial = await supervisor.initialize()
    assert await supervisor.publish(result["id"]) is None
    assert supervisor.active() == initial
    assert supervisor.store.get(result["id"])["status"] == "pending_review"
    assert (await supervisor.publish(result["id"], approved=True))["id"] == result["id"]


@pytest.mark.asyncio
async def test_probe_timeout_terminates_worker(policy, process_transport):
    script = policy.suites["tool"].reproducer
    script.write_text("def check(evidence):\n    import time\n    time.sleep(60)\n    return True\n", encoding="utf-8")
    with pytest.raises(asyncio.TimeoutError):
        await ProbeProcess(policy).check(policy.repository, script, {}, .2)


@pytest.mark.asyncio
async def test_native_sandbox_probe_imports_the_selected_checkout(policy):
    try:
        result = await ProbeProcess(policy).check(policy.repository, "health", {}, 45)
    except RepairError as exc:
        # This host may lack the privileged WFP broker. The contract is to
        # reject the invocation, never retry candidate code without isolation.
        assert os.name == "nt"
        assert "WFP filter permissions" in str(exc) and "no command ran" in str(exc)
        return
    assert result["status"] == "passed", result
    assert Path(result["origin"]).resolve() == (policy.repository / "reqflow/__init__.py").resolve()


@pytest.mark.asyncio
async def test_native_filesystem_sandbox_prevents_candidate_source_writes(policy, monkeypatch):
    from dataclasses import replace

    from reqflow.tools.os_sandbox import wrap_command

    # Network-on tests filesystem enforcement without requiring the WFP broker.
    # Production probes continue to use a hardcoded network-off policy.
    monkeypatch.setattr("reqflow.selfrepair.process.wrap_command",
                        lambda command, sandbox: wrap_command(command, replace(sandbox, network_access=True)))
    script = policy.suites["tool"].reproducer
    script.write_text("""def check(evidence):
    import reqflow
    from pathlib import Path
    path = Path(reqflow.__file__).parent / 'tool.py'
    try:
        path.write_text('overwrite', encoding='utf-8')
    except PermissionError:
        return True
    raise AssertionError('candidate source was writable')
""", encoding="utf-8")
    result = await ProbeProcess(policy).check(policy.repository, script, {}, 45)
    assert result["status"] == "passed", result


def test_trusted_tests_must_be_outside_candidate_repository(policy):
    data = policy.model_dump()
    data["suites"]["tool"]["reproducer"] = policy.repository / "reqflow/tool.py"
    with pytest.raises(ValueError, match="external absolute"):
        RepairPolicy.model_validate(data)
