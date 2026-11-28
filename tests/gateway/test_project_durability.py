"""Business contracts for crash recovery, delivery and bilateral project peers."""
import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def projects(tmp_path, monkeypatch):
    from reqflow import peers

    monkeypatch.setattr(peers, "peers_root", lambda: tmp_path / "peers")
    store = ProjectStore(tmp_path / "projects.db")
    a = store.feishu_project("alice", "cli_test", "chat_alice", "接口项目")["project_id"]
    b = store.feishu_project("bob", "cli_test", "chat_bob", "客户端项目")["project_id"]
    for pid, owner in ((a, "alice"), (b, "bob")):
        member = store.detail(pid, owner)["members"][0]
        store.bind_identity(pid, owner, member["member_id"], "cli_test", owner)
    return store, a, b


def message(store, project_id, text="整理", mid="external_1"):
    with store.connection() as db:
        chat = db.execute("SELECT channel_id FROM bindings WHERE project_id=? AND active=1", (project_id,)).fetchone()[0]
    return SimpleNamespace(metadata={"tenant_key": "cli_test"}, channel_id=chat,
        message_id=mid, sender_id="alice", sender_name="Alice", content=text, timestamp=1700000000)


def begin(store, project_id):
    store.ingest(message(store, project_id, "不应跨项目共享的群聊原文"), "command")
    run = store.collection(project_id, "alice", "runs")[0]
    return run, store.begin_run(run["run_id"])


def proposal(context):
    return Proposal.model_validate({"summary": "接口验收条件待审批", "items": [{"kind": "requirement",
        "after": {"title": "导出 CSV"}, "reason": "成员明确提出",
        "source_refs": [context["messages"][0]["message_id"]]}]})


def accept(store, a, b):
    link = store.request_connection(a, "alice", b)
    store.review_connection(b, "bob", link["connection_id"], "accept")
    return link["connection_id"]


def test_events_follow_inbox_and_native_results_without_duplicate_requests(projects):
    store, a, _ = projects
    msg = message(store, a)
    store.ingest(msg, "command")
    store.ingest(msg, "command")
    run = store.collection(a, "alice", "runs")[0]
    context = store.begin_run(run["run_id"])
    call = store.start_call(run["run_id"], "requirement", context)
    store.link_native_call(call, "agent-1", "native-run-1")
    store.finish_call(call, {"summary": "已调查", "items": []})
    store.save_result(run["run_id"], context, proposal(context))
    changes = store.collection(a, "alice", "change_sets")
    store.review(a, "alice", changes[0]["change_set_id"], "approve", changes[0]["snapshot_hash"], "")
    events = store.events(a, "alice")["events"]
    assert sum(e["kind"] == "message_received" for e in events) == 1
    assert sum(e["kind"] == "governance_requested" for e in events) == 1
    assert {"subtask_result", "run_succeeded", "review_completed"} <= {e["kind"] for e in events}
    assert next(e for e in events if e["kind"] == "subtask_result")["payload"]["native_run_id"] == "native-run-1"
    assert next(e for e in events if e["kind"] == "governance_requested")["status"] == "processed"
    assert len(store.outbox(a, "alice")) == 2  # Result with approval reminder, then review notification.


def test_result_and_reply_roll_back_together(projects, monkeypatch):
    store, a, _ = projects
    run, context = begin(store, a)

    def cannot_queue(*args, **kwargs):
        raise RuntimeError("disk failure")

    monkeypatch.setattr(store, "_queue_run_reply", cannot_queue)
    with pytest.raises(RuntimeError, match="disk failure"):
        store.save_result(run["run_id"], context, proposal(context))
    reopened = ProjectStore(store.path)
    assert reopened.get_run(a, "alice", run["run_id"])["status"] == "running"
    assert reopened.collection(a, "alice", "change_sets") == []
    assert reopened.detail(a, "alice")["memory"] is None
    assert reopened.outbox(a, "alice") == []


def test_reply_retries_after_restart_with_backoff_and_exclusive_lease(projects):
    store, a, _ = projects
    run, context = begin(store, a)
    store.save_result(run["run_id"], context, Proposal(summary="整理完成"))
    now = time.time()
    first = store.claim_delivery(now)
    reopened = ProjectStore(store.path)
    assert reopened.claim_delivery(now) is None
    store.finish_delivery(first, error="offline", now=now)
    assert reopened.claim_delivery(now + 9) is None
    second = reopened.claim_delivery(now + 11)
    assert second["attempts"] == 2
    store.finish_delivery(first, now=now + 11)  # Stale worker cannot acknowledge a newer lease.
    assert reopened.outbox(a, "alice")[0]["status"] == "sending"
    reopened.finish_delivery(second, now=now + 12)
    assert reopened.get_run(a, "alice", run["run_id"])["delivery_status"] == "sent"


@pytest.mark.asyncio
async def test_bilateral_consent_and_native_peers_deliver_both_projects(projects):
    from reqflow.peers import PeerSession

    store, a, b = projects
    run, context = begin(store, a)
    store.save_result(run["run_id"], context, proposal(context))
    link = store.request_connection(a, "alice", b)
    with pytest.raises(ProjectError):
        store.review_connection(a, "alice", link["connection_id"], "accept")
    with pytest.raises(ProjectError):
        store.progress(b, "alice")
    assert not store.progress(b, "bob")["received"]
    store.review_connection(b, "bob", link["connection_id"], "accept")
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        await service.flush_outbox()
        assert all(isinstance(s, PeerSession) for s in service.transport.sessions.values())
        feed_a, feed_b = store.progress(a, "alice"), store.progress(b, "bob")
        assert feed_a["received"][0]["snapshot"]["name"] == "客户端项目"
        assert feed_b["received"][0]["snapshot"]["name"] == "接口项目"
        assert feed_b["received"][0]["snapshot"]["state_version"] == 0
        assert feed_b["received"][0]["snapshot"]["analysis"]["authority"] == "analysis_only"
        assert "不应跨项目共享的群聊原文" not in json.dumps(feed_b, ensure_ascii=False)
        assert all(r["status"] == "sent" for r in store.outbox(b, "bob"))
        assert store.state(b, "bob")["objects"] == []
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_lost_peer_mail_is_retried_and_receipt_is_idempotent(projects):
    store, a, b = projects
    accept(store, a, b)
    first = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    await first.flush_outbox()
    store.publish_progress(a, "alice", "接口进度更新", "fresh-a")
    store.publish_progress(b, "bob", "客户端进度更新", "fresh-b")
    first.transport.sync()
    delivery = store.claim_delivery()
    assert delivery["channel"] == "project_peer"
    first.transport.send(delivery)
    store.finish_delivery(delivery, queued=True, now=time.time() - 100)
    await first.close()  # Native mailbox can disappear; the database queue is authoritative.
    reopened = ProjectStore(store.path)
    second = ProjectService(reopened, MagicMock(send=AsyncMock(return_value=True)))
    try:
        await second.flush_outbox()
        assert len(reopened.progress(a, "alice")["received"]) == 2
        assert len(reopened.progress(b, "bob")["received"]) == 2
        source, target = delivery["target"]["source_project_id"], delivery["target"]["target_project_id"]
        assert reopened.accept_peer_progress(target, delivery["outbox_id"], second.transport.peer_id(source), second.transport.peer_id(source), source)
        assert len(reopened.progress(target, "alice" if target == a else "bob")["received"]) == 2
    finally:
        await second.close()


@pytest.mark.asyncio
async def test_revocation_cancels_pending_delivery_and_hides_received_feed(projects):
    store, a, b = projects
    cid = accept(store, a, b)
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        await service.flush_outbox()
        assert store.progress(b, "bob")["received"]
        store.publish_progress(a, "alice", "接口已联调，待验收", "update-1")
        store.revoke_connection(b, "bob", cid)
        await service.flush_outbox()
        assert store.progress(b, "bob")["received"] == []
        assert any(r["status"] == "cancelled" for r in store.outbox(a, "alice"))
        assert not service.transport.sessions
    finally:
        await service.close()


def test_spoofed_peer_and_wrong_project_cannot_acknowledge_progress(projects):
    store, a, b = projects
    accept(store, a, b)
    delivery = store.claim_delivery()
    assert not store.accept_peer_progress(b, delivery["outbox_id"], "intruder", "expected", a)
    assert not store.accept_peer_progress(b, delivery["outbox_id"], "same", "same", b)
    assert store.progress(b, "bob")["received"] == []


def test_progress_report_is_idempotent_and_not_formal_state(projects):
    store, a, _ = projects
    first = store.publish_progress(a, "alice", "接口完成一半", "same-report")
    second = store.publish_progress(a, "alice", "不会用重试覆盖既有报告", "same-report")
    assert first == second
    assert store.state(a, "alice")["version"] == 0
    assert store.state(a, "alice")["objects"] == []


@pytest.mark.asyncio
async def test_old_delivery_arriving_last_cannot_replace_newer_project_context(projects):
    store, a, b = projects
    accept(store, a, b)
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        await service.flush_outbox()
        old = store.publish_progress(b, "bob", "旧报告", "old")["progress_id"]
        new = store.publish_progress(b, "bob", "最新报告", "new")["progress_id"]
        with store.connection() as db:
            deliveries = {json.loads(row["target"])["progress_id"]: row["outbox_id"] for row in db.execute(
                "SELECT * FROM project_outbox WHERE project_id=? AND channel='project_peer'", (b,))}
        peer = service.transport.peer_id(b)
        for progress_id in (new, old):
            assert store.accept_peer_progress(a, deliveries[progress_id], peer, peer, b)
        run, context = begin(store, a)
        assert context["linked_progress"][0]["source_ref"] == new
        assert context["linked_progress"][0]["snapshot"]["member_report"]["summary"] == "最新报告"
        assert store.get_run(a, "alice", run["run_id"])["status"] == "running"
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_remote_progress_is_evidence_but_remote_objects_are_not_local_endpoints(projects):
    store, a, b = projects
    msg = message(store, b, mid="bob-discussion")
    msg.sender_id = "bob"
    store.ingest(msg, "command")
    remote_run = store.collection(b, "bob", "runs")[0]
    remote_context = store.begin_run(remote_run["run_id"])
    result = store.save_result(remote_run["run_id"], remote_context, proposal(remote_context))
    change = store.collection(b, "bob", "change_sets")[0]
    store.review(b, "bob", result["change_set_id"], "approve", change["snapshot_hash"], "")
    remote_object = store.state(b, "bob")["objects"][0]["object_id"]
    accept(store, a, b)
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        await service.flush_outbox()
        run, context = begin(store, a)
        ref = context["linked_progress"][0]["source_ref"]
        item = {"kind": "dependency", "after": {"title": "等待客户端验收", "from_ref": remote_object},
                "reason": "已授权的项目进度", "source_refs": [ref]}
        with pytest.raises(ProjectError, match="依赖端点"):
            store.save_result(run["run_id"], context, Proposal.model_validate({"summary": "候选", "items": [item]}))
        item["after"]["from_ref"] = None
        store.save_result(run["run_id"], context, Proposal.model_validate({"summary": "候选", "items": [item]}))
        snapshot = json.loads(store.collection(a, "alice", "change_sets")[0]["snapshot"])
        assert snapshot["items"][0]["source_refs"] == [ref]
        assert store.state(a, "alice")["version"] == 0
        assert store.state(b, "bob")["version"] == 1
    finally:
        await service.close()


@pytest.mark.parametrize("ack_missing", [False, True])
def test_final_attempt_exhaustion_and_manager_retry_survive_restart(projects, ack_missing):
    store, a, _ = projects
    run, context = begin(store, a)
    store.save_result(run["run_id"], context, Proposal(summary="整理完成"))
    store.add_member(a, "alice", {"display_name": "普通成员", "role": "member", "account_id": "reader"})
    now = time.time()
    for attempt in range(1, 6):
        delivery = store.claim_delivery(now)
        assert delivery["attempts"] == attempt
        if attempt != 5 or not ack_missing:
            store.finish_delivery(delivery, error="offline", now=now)
        now += 4000
    reopened = ProjectStore(store.path)
    assert reopened.claim_delivery(now) is None
    assert reopened.outbox(a, "alice")[0]["status"] == "dead"
    assert reopened.get_run(a, "alice", run["run_id"])["delivery_status"] == "failed"
    assert any(e["kind"] == "delivery_dead" for e in reopened.events(a, "alice")["events"])
    with pytest.raises(ProjectError):
        reopened.retry_delivery(a, "reader", delivery["outbox_id"])
    reopened.retry_delivery(a, "alice", delivery["outbox_id"])
    retry = reopened.claim_delivery(now)
    assert retry["attempts"] == 1
    reopened.finish_delivery(retry, now=now)
    assert reopened.outbox(a, "alice")[0]["status"] == "sent"


def test_recovery_records_interrupted_native_call_and_request_once(projects):
    store, a, _ = projects
    run, context = begin(store, a)
    call = store.start_call(run["run_id"], "requirement", context)
    store.link_native_call(call, "native-agent", "native-run")
    reopened = ProjectStore(store.path)
    reopened.recover()
    reopened.recover()
    events = reopened.events(a, "alice")["events"]
    failed = [event for event in events if event["kind"] == "subtask_failed"]
    assert len(failed) == 1
    assert failed[0]["payload"]["native_run_id"] == "native-run"
    assert sum(e["kind"] == "governance_requested" for e in events) == 1
    assert reopened.get_run(a, "alice", run["run_id"])["calls"][0]["status"] == "failed"


def test_v1_upgrade_preserves_formal_state_and_recovers_unconfirmed_reply(projects):
    store, a, _ = projects
    completed, context = begin(store, a)
    store.save_result(completed["run_id"], context, proposal(context))
    change = store.collection(a, "alice", "change_sets")[0]
    store.review(a, "alice", change["change_set_id"], "approve", change["snapshot_hash"], "已确认")
    outstanding = store.enqueue(a, "alice", "升级前的整理", "v1-outstanding")
    store.start_call(outstanding["run_id"], "requirement", store.begin_run(outstanding["run_id"]))
    expected = store.state(a, "alice")
    with store.connection() as db:
        # Restore the actual v1 table shape, leaving its business records intact.
        for table in ("project_progress_receipts", "project_progress", "project_connections", "project_outbox", "project_events"):
            db.execute(f"DROP TABLE {table}")
        for column in ("native_agent_id", "native_run_id"):
            db.execute(f"ALTER TABLE agent_calls DROP COLUMN {column}")
        db.execute("PRAGMA user_version=1")
    upgraded = ProjectStore(store.path)
    assert upgraded.state(a, "alice") == expected
    assert len(upgraded.inbox(a, "alice")["messages"]) == 1
    assert upgraded.recover()[0]["run_id"] == outstanding["run_id"]
    upgraded.recover()
    assert len(upgraded.outbox(a, "alice")) == 1
    reply = upgraded.claim_delivery()
    assert reply["target"]["reply_to"] == "external_1"
    assert reply["run_id"] == completed["run_id"]
    request = next(e for e in upgraded.events(a, "alice")["events"] if e["kind"] == "governance_requested")
    assert request["status"] == "pending"
    assert upgraded.detail(a, "alice")["memory"]["cursor"] == context["cutoff"]


@pytest.mark.asyncio
async def test_shutdown_preserves_inflight_governance_for_restart(projects):
    store, a, _ = projects
    entered = asyncio.Event()

    class PausingRunner:
        async def analyze(self, run_id, context):
            entered.set()
            await asyncio.Event().wait()

    service = ProjectService(store, MagicMock(), PausingRunner())
    store.ingest(message(store, a), "command")
    run = store.collection(a, "alice", "runs")[0]
    service.schedule(run)
    await entered.wait()
    await service.close()
    reopened = ProjectStore(store.path)
    assert reopened.recover()[0]["run_id"] == run["run_id"]
    assert reopened.detail(a, "alice")["memory"] is None


@pytest.mark.asyncio
async def test_retry_while_failure_notice_is_sending_does_not_strand_queued_run(projects):
    store, a, _ = projects
    notice_started, release_notice, retried = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class Runner:
        attempts = 0

        async def analyze(self, run_id, context):
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("provider temporarily unavailable")
            retried.set()
            return Proposal(summary="重试完成")

    async def send(*args, **kwargs):
        if not notice_started.is_set():
            notice_started.set()
            await release_notice.wait()
        return True

    service = ProjectService(store, MagicMock(send=AsyncMock(side_effect=send)), Runner())
    store.ingest(message(store, a), "command")
    run = store.collection(a, "alice", "runs")[0]
    try:
        service.schedule(run)
        await asyncio.wait_for(notice_started.wait(), 3)
        service.retry(a, "alice", run["run_id"])
        assert store.outbox(a, "alice")[0]["status"] == "cancelled"
        release_notice.set()
        await asyncio.wait_for(retried.wait(), 3)
        await asyncio.gather(*list(service._tasks.values()))
        final = store.get_run(a, "alice", run["run_id"])
        assert final["status"] == "succeeded"
        assert final["delivery_status"] == "sent"
    finally:
        release_notice.set()
        await service.close()


def test_obsolete_dead_failure_notice_cannot_be_resent_after_success(projects):
    store, a, _ = projects
    run, _ = begin(store, a)
    store.fail_run(run["run_id"], "offline")
    now = time.time()
    for _ in range(5):
        delivery = store.claim_delivery(now)
        store.finish_delivery(delivery, error="offline", now=now)
        now += 4000
    store.retry(a, "alice", run["run_id"])
    context = store.begin_run(run["run_id"])
    store.save_result(run["run_id"], context, Proposal(summary="已完成"))
    with pytest.raises(ProjectError, match="最新运行结果"):
        store.retry_delivery(a, "alice", delivery["outbox_id"])


@pytest.mark.asyncio
async def test_parallel_roles_have_isolated_context_and_main_waits_for_both(projects, monkeypatch):
    from reqflow.projects.governance import GovernanceAgent, GovernanceRunner

    store, a, _ = projects
    run, context = begin(store, a)
    dependency_ready = asyncio.Event()
    completed = set()

    async def analyze(agent, isolated):
        if agent.role == "dependency":
            isolated["requirement_analysis"]["summary"] = "仅修改自己的输入"
            isolated["state"]["version"] = -10
            dependency_ready.set()
            await asyncio.sleep(0)
        elif agent.role == "risk":
            await dependency_ready.wait()
            assert isolated["requirement_analysis"]["summary"] == "requirement"
            assert isolated["state"]["version"] == 0
        elif agent.role == "main":
            assert {"requirement", "dependency", "risk"} <= completed
            assert set(isolated["analyses"][0]) == {"requirement", "dependency", "risk"}
        completed.add(agent.role)
        return Proposal(summary=agent.role)

    monkeypatch.setattr(GovernanceAgent, "analyze", analyze)
    result = await GovernanceRunner(store).analyze(run["run_id"], context)
    assert result.summary == "main"
    assert context["state"]["version"] == 0
