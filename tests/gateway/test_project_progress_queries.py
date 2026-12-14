"""A project asks a connected project for fresh progress through real peer mailboxes."""
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import deps
from reqflow.gateway.routes.projects import router
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def summaries(monkeypatch):
    async def summarize(context):
        return {"summary": "接口开发已完成，接口联调受阻，成员报告称正在等待测试环境。",
                "source_refs": list(context["sources"])}

    model = AsyncMock(side_effect=summarize)
    monkeypatch.setattr("reqflow.projects.progress_responder.ProjectProgressResponder.summarize", model)
    return model


@pytest.fixture
def pair(tmp_path, monkeypatch, summaries):
    from reqflow import peers

    monkeypatch.setattr(peers, "peers_root", lambda: tmp_path / "peers")
    store = ProjectStore(tmp_path / "projects.db")
    a = store.create_project("alice", "客户端项目")
    b = store.create_project("bob", "接口项目")
    return store, a, b


def connect(store, a, b):
    link = store.request_connection(a["project_id"], "alice", b["project_id"])
    store.review_connection(b["project_id"], "bob", link["connection_id"], "accept")
    return link["connection_id"]


def task(title, status="in_progress"):
    return {"title": title, "description": "", "status": status, "priority": "medium",
            "assignee": None, "start_date": "2026-12-01", "due_date": "2026-12-03", "version": None}


def test_connection_accepts_public_project_number(pair):
    store, a, b = pair
    link = store.request_connection(a["project_id"], "alice", b["group_code"])
    assert {link["project_a"], link["project_b"]} == {a["project_id"], b["project_id"]}
    assert link["status"] == "pending"
    assert store.review_connection(b["project_id"], "bob", link["connection_id"], "accept")["status"] == "active"


@pytest.mark.asyncio
async def test_question_gets_fresh_reply_from_target_project(pair, summaries):
    store, a, b = pair
    aid, bid = a["project_id"], b["project_id"]
    connect(store, a, b)
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        await service.flush_outbox()
        store.save_work_item(bid, "bob", task("接口联调", "blocked"))
        store.save_work_item(aid, "alice", task("仅属于客户端的任务"))
        store.publish_progress(bid, "bob", "接口开发已完成，目前等待测试环境", "latest-report")
        query = store.ask_project_progress(aid, "alice", b["group_code"], "接口项目做到哪了，有什么阻塞？", "question-1")
        assert query["status"] == "queued"
        assert query["target_project_id"] == bid
        assert store.progress_queries(aid, "alice")[0]["response"] is None
        await service.flush_outbox()
        await service.flush_outbox()
        answer = next(item for item in store.progress_queries(aid, "alice") if item["query_id"] == query["query_id"])
        assert answer["status"] == "answered"
        assert answer["response"]["project_id"] == bid
        assert answer["response"]["name"] == "接口项目"
        assert answer["response"]["work_items"][0]["title"] == "接口联调"
        assert answer["response"]["work_items"][0]["status"] == "blocked"
        assert answer["response"]["work_item_counts"] == {"blocked": 1}
        assert answer["response"]["member_report"]["summary"] == "接口开发已完成，目前等待测试环境"
        assert answer["response"]["answer"]["summary"] == "接口开发已完成，接口联调受阻，成员报告称正在等待测试环境。"
        summaries.assert_awaited_once()
        context = summaries.await_args.args[0]
        assert context["project_id"] == bid
        assert context["request"] == "接口项目做到哪了，有什么阻塞？"
        assert context["sources"]["member_report"]["authority"] == "unapproved_member_report"
        assert "仅属于客户端的任务" not in json.dumps(context, ensure_ascii=False)
        assert "仅属于客户端的任务" not in json.dumps(answer["response"], ensure_ascii=False)
        incoming = store.progress_queries(bid, "bob")[0]
        assert incoming["question"] == "接口项目做到哪了，有什么阻塞？"
        received = store.progress(aid, "alice")["received"]
        assert any(item["source_ref"] == answer["progress_id"] for item in received)
        assert store.state(aid, "alice")["version"] == store.state(bid, "bob")["version"] == 0
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_request_reply_survives_restart_and_does_not_broadcast_question(pair):
    store, a, b = pair
    aid, bid = a["project_id"], b["project_id"]
    connect(store, a, b)
    c = store.create_project("carol", "无关项目")
    link = store.request_connection(bid, "bob", c["project_id"])
    store.review_connection(c["project_id"], "carol", link["connection_id"], "accept")
    query = store.ask_project_progress(aid, "alice", bid, "只发给接口项目的进度问题", "restart-1")
    reopened = ProjectStore(store.path)
    service = ProjectService(reopened, MagicMock(send=AsyncMock(return_value=True)))
    try:
        await service.flush_outbox()
        await service.flush_outbox()
        assert reopened.progress_queries(aid, "alice")[0]["status"] == "answered"
        assert reopened.progress_queries(c["project_id"], "carol") == []
        assert query["query_id"] not in json.dumps(reopened.progress(c["project_id"], "carol"), ensure_ascii=False)
        rows = reopened.progress_queries(aid, "alice")
        assert len([item for item in rows if item["query_id"] == query["query_id"]]) == 1
    finally:
        await service.close()


@pytest.fixture
def api(pair, monkeypatch):
    store, _, _ = pair
    monkeypatch.setattr(deps, "project_service", ProjectService(store, MagicMock()))
    app = FastAPI()

    @app.middleware("http")
    async def principal(request, call_next):
        request.state.principal = SimpleNamespace(user_id=request.headers.get("x-test-account", "alice"))
        return await call_next(request)

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(router)
    with TestClient(app) as client:
        yield client


def test_query_api_and_membership_boundary(pair, api):
    store, a, b = pair
    connect(store, a, b)
    path = f"/api/projects/{a['project_id']}/progress/queries"
    body = {"target_project_id": b["group_code"], "question": "本周工作进展？", "idempotency_key": "api-1"}
    response = api.post(path, json=body)
    assert response.status_code == 202
    assert response.json()["target_project_id"] == b["project_id"]
    assert api.get(path).json()["queries"][0]["question"] == "本周工作进展？"
    assert api.get(path, headers={"x-test-account": "mallory"}).status_code == 403
    assert api.post(path, json=body, headers={"x-test-account": "mallory"}).status_code == 403


@pytest.mark.parametrize("pending", [False, True])
def test_question_requires_bilateral_active_connection(pair, pending):
    store, a, b = pair
    if pending:
        store.request_connection(a["project_id"], "alice", b["project_id"])
    with pytest.raises(ProjectError) as error:
        store.ask_project_progress(a["project_id"], "alice", b["group_code"], "当前进度？", "blocked")
    assert error.value.status == 403
    assert store.progress_queries(a["project_id"], "alice") == []


def test_query_validation_and_channel_isolation(pair):
    store, a, b = pair
    feishu = store.feishu_project("bob", "tenant", "chat", "飞书项目")
    for reference, question, expected in [
        (a["group_code"], "进度？", 400),
        ("missing-project", "进度？", 404),
        (feishu["project_id"], "进度？", 409),
        (b["project_id"], "   ", 400),
    ]:
        with pytest.raises(ProjectError) as error:
            store.ask_project_progress(a["project_id"], "alice", reference, question, "invalid")
        assert error.value.status == expected
    with pytest.raises(ProjectError) as error:
        store.request_connection(a["project_id"], "alice", a["group_code"])
    assert error.value.status == 400


def test_connected_project_member_can_ask_without_target_membership(pair):
    store, a, b = pair
    connect(store, a, b)
    store.add_member(a["project_id"], "alice", {"display_name": "成员", "role": "member", "account_id": "member"})
    query = store.ask_project_progress(a["project_id"], "member", b["group_code"], "进度？", "member-1")
    assert query["status"] == "queued"
    with pytest.raises(ProjectError) as error:
        store.state(b["project_id"], "member")
    assert error.value.status == 403


@pytest.mark.asyncio
async def test_query_idempotency_and_duplicate_peer_delivery(pair, summaries):
    store, a, b = pair
    aid, bid = a["project_id"], b["project_id"]
    connect(store, a, b)
    query = store.ask_project_progress(aid, "alice", bid, "当前进度？", "same-request")
    assert store.ask_project_progress(aid, "alice", b["group_code"], "当前进度？", "same-request")["query_id"] == query["query_id"]
    with pytest.raises(ProjectError) as error:
        store.ask_project_progress(aid, "alice", bid, "换一个问题", "same-request")
    assert error.value.status == 409
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        with store.read_connection() as db:
            outbox_id = db.execute("SELECT outbox_id FROM project_outbox WHERE idempotency_key=?",
                                  ("progress-query:" + query["query_id"],)).fetchone()[0]
        delivery = store.claim_delivery(outbox_id=outbox_id)
        service.transport.sync()
        assert not store.accept_peer_progress(bid, outbox_id, "spoofed", service.transport.peer_id(aid), aid)
        for attempt in range(delivery["attempts"], delivery["attempts"] + 2):
            service.transport.send({**delivery, "attempts": attempt})
            service.transport.receive()
        with store.read_connection() as db:
            assert db.execute("SELECT count(*) FROM project_outbox WHERE idempotency_key=?",
                              ("progress-query-reply:" + query["query_id"],)).fetchone()[0] == 1
        summaries.assert_not_awaited()
        # Source cannot read the answer until its peer durably receives it.
        pending = store.progress_queries(aid, "alice")[0]
        assert pending["status"] == "summarizing" and pending["response"] is None
        await service.flush_outbox()
        assert store.progress_queries(aid, "alice")[0]["status"] == "answered"
        summaries.assert_awaited_once()
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_generated_reply_survives_restart_before_return_delivery(pair, summaries, monkeypatch):
    store, a, b = pair
    aid, bid = a["project_id"], b["project_id"]
    connect(store, a, b)
    first = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        query = store.ask_project_progress(aid, "alice", bid, "当前进度？", "midflight")
        await first.flush_outbox()
        assert store.progress_queries(aid, "alice")[0]["status"] == "summarizing"
        with store.read_connection() as db:
            reply_id = db.execute("SELECT outbox_id FROM project_outbox WHERE idempotency_key=?",
                                  ("progress-query-reply:" + query["query_id"],)).fetchone()[0]
        monkeypatch.setattr(first.transport, "send", MagicMock(side_effect=RuntimeError("peer offline")))
        await first.send_delivery(store.claim_delivery(outbox_id=reply_id))
        assert store.progress_queries(aid, "alice")[0]["status"] == "responding"
        assert store.progress_queries(aid, "alice")[0]["response"] is None
    finally:
        await first.close()
    reopened = ProjectStore(store.path)
    with reopened.connection() as db:
        db.execute("UPDATE project_outbox SET next_attempt_at=? WHERE outbox_id=?", (time.time() - 1, reply_id))
    second = ProjectService(reopened, MagicMock(send=AsyncMock(return_value=True)))
    try:
        await second.flush_outbox()
        assert reopened.progress_queries(aid, "alice")[0]["status"] == "answered"
        summaries.assert_awaited_once()
    finally:
        await second.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("after_receive", [False, True])
async def test_revoked_connection_stops_pending_questions_and_replies(pair, after_receive):
    store, a, b = pair
    aid, bid = a["project_id"], b["project_id"]
    cid = connect(store, a, b)
    query = store.ask_project_progress(aid, "alice", bid, "当前进度？", "revoked")
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        if after_receive:
            await service.flush_outbox()
        store.revoke_connection(bid, "bob", cid)
        await service.flush_outbox()
        assert store.progress_queries(aid, "alice") == []
        assert store.progress(aid, "alice")["received"] == []
        with store.read_connection() as db:
            assert db.execute("SELECT status FROM project_progress_queries WHERE query_id=?",
                              (query["query_id"],)).fetchone()[0] == "cancelled"
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_model_failure_retries_frozen_evidence_without_snapshot_fallback(pair, summaries):
    store, a, b = pair
    aid, bid = a["project_id"], b["project_id"]
    connect(store, a, b)
    item = store.save_work_item(bid, "bob", task("接口联调", "blocked"))
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        store.ask_project_progress(aid, "alice", bid, "什么任务受阻？", "model-retry")
        await service.flush_outbox()
        summaries.side_effect = RuntimeError("model unavailable")
        await service.flush_outbox()
        pending = store.progress_queries(aid, "alice")[0]
        assert pending["status"] == "summarizing" and pending["response"] is None
        assert pending["delivery_status"] == "pending" and "model unavailable" in pending["delivery_error"]
        # Retrying must summarize the received evidence, not silently sample new state.
        store.save_work_item(bid, "bob", task("后来新增的任务"))
        summaries.side_effect = None
        summaries.return_value = {"summary": "接口联调受阻。", "source_refs": ["work:" + item["item_id"]]}
        with store.connection() as db:
            db.execute("UPDATE project_outbox SET next_attempt_at=? WHERE status='pending'", (time.time() - 1,))
        await service.flush_outbox()
        answer = store.progress_queries(aid, "alice")[0]
        assert answer["status"] == "answered"
        assert answer["response"]["answer"]["summary"] == "接口联调受阻。"
        assert "后来新增的任务" not in json.dumps(summaries.await_args.args[0], ensure_ascii=False)
        assert summaries.await_count == 2
    finally:
        await service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["unknown_source", "empty_summary"])
async def test_invalid_model_answer_is_not_published(pair, summaries, invalid):
    store, a, b = pair
    connect(store, a, b)
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        store.ask_project_progress(a["project_id"], "alice", b["project_id"], "进度？", "invalid-answer")
        await service.flush_outbox()
        summaries.side_effect = None
        summaries.return_value = {"summary": "总结" if invalid == "unknown_source" else " ",
                                  "source_refs": ["other-project"] if invalid == "unknown_source" else ["project"]}
        await service.flush_outbox()
        pending = store.progress_queries(a["project_id"], "alice")[0]
        assert pending["response"] is None and pending["progress_id"] is None
        assert pending["delivery_error"]
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_revocation_during_model_call_rejects_late_answer(pair, summaries):
    store, a, b = pair
    aid, bid = a["project_id"], b["project_id"]
    cid = connect(store, a, b)
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    try:
        query = store.ask_project_progress(aid, "alice", bid, "进度？", "revoked-during-model")
        await service.flush_outbox()

        async def revoke(context):
            store.revoke_connection(bid, "bob", cid)
            return {"summary": "不能发送的旧权限回复", "source_refs": ["project"]}

        summaries.side_effect = revoke
        await service.flush_outbox()
        assert store.progress_queries(aid, "alice") == []
        with store.read_connection() as db:
            row = db.execute("SELECT * FROM project_progress_queries WHERE query_id=?", (query["query_id"],)).fetchone()
            assert row["status"] == "cancelled" and row["progress_id"] is None
    finally:
        await service.close()
