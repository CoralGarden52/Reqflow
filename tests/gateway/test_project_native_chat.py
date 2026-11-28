"""Native group chat shares durable governance while preserving project boundaries."""
import asyncio
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import accounts, auth, deps
from reqflow.gateway.channels.base import ChannelType, Message
from reqflow.gateway.routes.projects import router
from reqflow.model.base import Model
from reqflow.model.response import ModelResponse
from reqflow.projects.governance import GovernanceRunner
from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def group(tmp_path):
    store = ProjectStore(tmp_path / "groups.sqlite3")
    pid = store.create_project("owner", "研发群")["project_id"]
    member = store.add_member(pid, "owner", {"display_name": "开发", "role": "member", "account_id": "developer"})
    return store, pid, member


def test_native_messages_are_durable_idempotent_and_not_automatically_analyzed(group):
    store, pid, _ = group
    posted = store.post_chat(pid, "developer", "需要支持导出", "client-1")
    assert posted["run"] is None
    assert posted["message"]["client_key"] == "developer:client-1"
    assert store.post_chat(pid, "developer", "需要支持导出", "client-1")["duplicate"]
    with pytest.raises(ProjectError):
        store.post_chat(pid, "developer", "另一条内容", "client-1")
    restored = ProjectStore(store.path)
    feed = restored.chat_feed(pid, "owner")
    assert len(feed["messages"]) == 1
    assert feed["messages"][0]["display_name"] == "开发"
    assert feed["messages"][0]["client_key"] == posted["message"]["client_key"]
    assert restored.inbox(pid, "owner")["messages"][0]["member_id"]
    assert not restored.collection(pid, "owner", "runs")


@pytest.mark.parametrize("text,mention", [("@ReqFlow 整理需求", False), ("/reqflow 整理", False), ("整理讨论", True)])
def test_mentions_use_authenticated_members_and_existing_run_queue(group, text, mention):
    store, pid, member = group
    result = store.post_chat(pid, "developer", text, "request", mention)
    assert result["run"]["member_id"] == member["member_id"]
    assert result["run"]["status"] == "queued"
    context = store.begin_run(result["run"]["run_id"])
    assert context["messages"][0]["content"] == text
    assert store.post_chat(pid, "developer", text, "request", mention)["duplicate"]
    assert len(store.collection(pid, "owner", "runs")) == 1


def test_feishu_and_native_contexts_messages_and_replies_are_independent(group):
    store, pid, _ = group
    feishu = store.feishu_project("owner", "cli_test", "oc_test")["project_id"]
    incoming = store.ingest(Message(ChannelType.FEISHU, "oc_test", "ou_user", "飞书成员", "飞书提出性能要求",
                                    "om_1", metadata={"tenant_key": "cli_test"}), "mention")
    result = store.post_chat(pid, "developer", "@reqflow 整理站内意见", "request")
    native_context = store.begin_run(result["run"]["run_id"])
    feishu_context = store.begin_run(incoming["run"]["run_id"])
    assert [m["content"] for m in native_context["messages"]] == ["@reqflow 整理站内意见"]
    assert [m["content"] for m in feishu_context["messages"]] == ["飞书提出性能要求"]
    assert native_context["linked_progress"] == feishu_context["linked_progress"] == []
    store.save_result(result["run"]["run_id"], native_context, Proposal(summary="站内整理结果"))
    store.save_result(incoming["run"]["run_id"], feishu_context, Proposal(summary="飞书整理结果"))
    assert {d["channel"] for d in store.outbox(pid, "owner")} == {"reqflow"}
    assert {d["channel"] for d in store.outbox(feishu, "owner")} == {"feishu"}
    assert store.detail(pid, "owner")["memory"]["summary"] == "站内整理结果"
    assert store.detail(feishu, "owner")["memory"]["summary"] == "飞书整理结果"
    assert store.detail(pid, "owner")["external_chat"] is None
    assert store.detail(feishu, "owner")["external_chat"]["channel_id"] == "oc_test"
    assert {m["source_channel"] for m in store.chat_feed(pid, "owner")["messages"]} == {"reqflow"}
    for action in (lambda: store.chat_feed(feishu, "owner"),
                   lambda: store.post_chat(feishu, "owner", "禁止通过站内群发言", "bad"),
                   lambda: store.update_cursor(feishu, "owner"),
                   lambda: store.request_connection(pid, "owner", feishu)):
        with pytest.raises(ProjectError) as exc:
            action()
        assert exc.value.status == 409


def test_nonmembers_and_removed_members_cannot_read_post_or_remove_others(group):
    store, pid, member = group
    for action in (lambda: store.chat_feed(pid, "stranger"),
                   lambda: store.post_chat(pid, "stranger", "窃取上下文", "x"),
                   lambda: store.remove_chat_member(pid, "developer", member["member_id"])):
        with pytest.raises(ProjectError) as error:
            action()
        assert error.value.status == 403
    store.remove_chat_member(pid, "owner", member["member_id"])
    with pytest.raises(ProjectError):
        store.post_chat(pid, "developer", "旧成员不能发言", "x")
    with pytest.raises(ProjectError):
        store.chat_feed(pid, "developer")
    owner = store.detail(pid, "owner")["members"][0]
    with pytest.raises(ProjectError):
        store.remove_chat_member(pid, "owner", owner["member_id"])


def test_group_history_paginates_without_losing_or_repeating_messages(group):
    store, pid, _ = group
    for n in range(9):
        store.post_chat(pid, "developer", str(n), str(n))
    latest = store.chat_feed(pid, "owner", limit=3)
    assert [m["content"] for m in latest["messages"]] == ["6", "7", "8"]
    older = store.chat_feed(pid, "owner", before=latest["oldest_cursor"], limit=3)
    assert [m["content"] for m in older["messages"]] == ["3", "4", "5"]
    store.post_chat(pid, "owner", "9", "new")
    new = store.chat_feed(pid, "owner", after=latest["next_cursor"])
    assert [m["content"] for m in new["messages"]] == ["9"]


class NativeTestModel(Model):
    @property
    def request_kwargs(self):
        return {}

    async def invoke(self, messages):
        raise NotImplementedError

    async def invoke_stream(self, messages):
        raise NotImplementedError

    async def response(self, messages):
        if "你是 ReqFlow 项目治理团队" not in messages[0].content:
            return SimpleNamespace(content='{"new":[],"update":[]}')
        content = next(m.content for m in reversed(messages) if m.role == "user")
        data = None
        for offset, character in enumerate(content):
            if character != "{":
                continue
            try:
                candidate, _ = json.JSONDecoder().raw_decode(content[offset:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict) and "project_id" in candidate:
                data = candidate
        assert data is not None
        refs = [m["message_id"] for m in data.get("messages", [])]
        kind = "risk" if "只提出 risk" in messages[0].content else (
            "dependency" if "只提出 dependency" in messages[0].content else "requirement")
        items = ([item for analysis in data["analyses"] for role in ("requirement", "dependency", "risk")
                  for item in analysis[role]["items"]] if "analyses" in data else [
                     {"kind": kind, "after": {"title": "支持导出"}, "reason": "成员提出", "source_refs": refs}])
        return SimpleNamespace(content=json.dumps({"summary": "已整理成员需求，等待负责人确认。", "items": items}))

    async def response_stream(self, messages):
        result = await self.response(messages)
        yield ModelResponse(content=result.content, finish_reason="stop")


@pytest.mark.asyncio
async def test_full_native_flow_uses_native_agents_outbox_and_approval(group):
    store, pid, _ = group
    manager = MagicMock(send=AsyncMock())
    service = ProjectService(store, manager, GovernanceRunner(store, model_factory=lambda: NativeTestModel(id="test")))
    service.post_chat(pid, "developer", "需要支持导出", "discussion")
    response = service.post_chat(pid, "owner", "@reqflow 整理大家的需求", "organize")
    await asyncio.gather(*list(service._tasks.values()))
    run = store.get_run(pid, "owner", response["run"]["run_id"])
    assert run["status"] == "succeeded"
    assert run["delivery_status"] == "sent"
    assert {c["role"] for c in run["calls"]} == {"requirement", "dependency", "risk", "main"}
    assert all(c["native_run_id"] for c in run["calls"])
    bot = [m for m in store.chat_feed(pid, "developer")["messages"] if m["kind"] == "assistant"]
    assert len(bot) == 1
    await service.flush_outbox()
    assert len([m for m in store.chat_feed(pid, "owner")["messages"] if m["kind"] == "assistant"]) == 1
    manager.send.assert_not_awaited()
    assert store.state(pid, "owner")["version"] == 0
    change = store.collection(pid, "owner", "change_sets")[0]
    store.review(pid, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "确认")
    assert store.state(pid, "developer")["version"] == 1
    assert any(m["kind"] == "system" for m in store.chat_feed(pid, "developer")["messages"])
    await service.close()


@pytest.mark.parametrize("partially_migrated", [False, True])
def test_existing_v2_data_upgrades_without_losing_history(group, partially_migrated):
    store, native_pid, _ = group
    pid = store.feishu_project("owner", "cli_test", "oc_test")["project_id"]
    store.ingest(Message(ChannelType.FEISHU, "oc_test", "ou_user", "成员", "旧数据", "old",
                         metadata={"tenant_key": "cli_test"}), "")
    # Remove the additive v3 structures to recreate the previous database shape.
    with sqlite3.connect(store.path) as db:
        db.execute("DROP TABLE project_chat_messages")
        db.execute("DROP INDEX bound_project")
        db.execute("ALTER TABLE bindings DROP COLUMN channel")
        db.execute("ALTER TABLE inbox DROP COLUMN source_channel")
        db.execute("ALTER TABLE projects DROP COLUMN channel")
        db.execute("CREATE UNIQUE INDEX bound_project ON bindings(project_id) WHERE active=1")
        db.execute("PRAGMA user_version=2")
        if partially_migrated:
            db.execute("ALTER TABLE bindings ADD COLUMN channel TEXT NOT NULL DEFAULT 'feishu'")
    upgraded = ProjectStore(store.path)
    assert upgraded.inbox(pid, "owner")["messages"][0]["content"] == "旧数据"
    assert upgraded.detail(pid, "owner")["channel"] == "feishu"
    with pytest.raises(ProjectError):
        upgraded.chat_feed(pid, "owner")
    upgraded.post_chat(native_pid, "developer", "升级后讨论", "new")
    assert upgraded.detail(pid, "owner")["external_chat"]["channel_id"] == "oc_test"


def test_native_outbox_recovers_after_chat_commit_before_delivery_ack(group):
    store, pid, _ = group
    with store.connection() as db:
        store._queue_delivery(db, pid, "reply-test", "reqflow", {"project_id": pid}, "整理已完成")
    first = store.claim_delivery()
    store.deliver_chat(first)
    with store.connection() as db:
        db.execute("UPDATE project_outbox SET lease_until=0")
    restored = ProjectStore(store.path)
    second = restored.claim_delivery()
    restored.deliver_chat(second)
    restored.finish_delivery(second)
    assert len(restored.chat_feed(pid, "owner")["messages"]) == 1
    assert restored.outbox(pid, "owner")[0]["status"] == "sent"


def test_native_delivery_exhaustion_and_manual_retry_update_run_status(group):
    store, pid, _ = group
    run = store.post_chat(pid, "owner", "@ReqFlow 整理", "trigger")["run"]
    with store.connection() as db:
        store._queue_run_reply(db, run, "整理回复")
        db.execute("UPDATE project_outbox SET status='sending',attempts=5,lease_until=0")
    assert store.claim_delivery() is None
    assert store.get_run(pid, "owner", run["run_id"])["delivery_status"] == "failed"
    outbox = store.outbox(pid, "owner")[0]
    store.retry_delivery(pid, "owner", outbox["outbox_id"])
    assert store.get_run(pid, "owner", run["run_id"])["delivery_status"] == "pending"
    delivery = store.claim_delivery()
    store.deliver_chat(delivery)
    store.finish_delivery(delivery)
    assert store.get_run(pid, "owner", run["run_id"])["delivery_status"] == "sent"
    assert len([m for m in store.chat_feed(pid, "owner")["messages"] if m["kind"] == "assistant"]) == 1


def test_native_chat_api_auth_membership_invites_and_sender_spoofing(group, monkeypatch):
    store, pid, _ = group
    import reqflow.gateway.routes.projects as routes
    monkeypatch.setattr(deps, "project_service", ProjectService(store, MagicMock()))
    monkeypatch.setattr(routes, "account", lambda request: request.headers.get("x-test-account", "owner"))
    accounts.store().create_account("colleague", "test-password")
    app = FastAPI()
    app.middleware("http")(auth.token_middleware)
    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)
    app.include_router(router)
    with TestClient(app) as client:
        feishu = store.feishu_project("owner", "cli_test", "oc_api")["project_id"]
        assert {p["project_id"] for p in client.get("/api/projects").json()["projects"]} == {pid}
        assert {p["project_id"] for p in client.get("/api/projects?channel=feishu").json()["projects"]} == {feishu}
        for method in (client.get, client.put):
            assert method(f"/api/projects/{pid}/channel-binding").status_code in (404, 405)
        assert client.post("/api/projects", json={"name": "不能指定外部渠道", "channel": "feishu"}).status_code == 422
        for path in ("chat/messages", "invitees", "events/stream"):
            assert client.get(f"/api/projects/{feishu}/{path}").status_code == 409
        assert client.post(f"/api/projects/{feishu}/chat/messages", json={"content": "不能串群", "idempotency_key": "bad"}).status_code == 409
        assert client.get(f"/api/projects/{pid}/invitees").json()["users"] == []
        assert client.get(f"/api/projects/{pid}/invitees?search=colleague").json()["users"] == [{"account_id": "colleague"}]
        assert client.get(f"/api/projects/{pid}/invitees", params={"search": " COLLEAGUE "}).json()["users"] == [{"account_id": "colleague"}]
        for query in ("coll", "owner", "developer", "unknown"):
            assert client.get(f"/api/projects/{pid}/invitees", params={"search": query}).json()["users"] == []
        assert client.get(f"/api/projects/{pid}/invitees", headers={"x-test-account": "developer"}).status_code == 403
        assert client.get(f"/api/projects/{pid}/chat/messages", headers={"x-test-account": "stranger"}).status_code == 403
        body = {"content": "你好", "idempotency_key": "request"}
        posted = client.post(f"/api/projects/{pid}/chat/messages", json=body)
        assert posted.status_code == 201
        assert posted.json()["message"]["sender_id"] == "owner"
        assert client.post(f"/api/projects/{pid}/chat/messages", json={**body, "sender_id": "other"}).status_code == 422
        assert client.post(f"/api/projects/{pid}/chat/messages", json={**body, "content": " "}).status_code == 422
        assert client.post(f"/api/projects/{pid}/members", json={"display_name": "同事", "account_id": "colleague"}).status_code == 201
        assert client.get(f"/api/projects/{pid}/invitees?search=colleague").json()["users"] == []
        assert client.get(f"/api/projects/{pid}/chat/messages", headers={"x-test-account": "colleague"}).status_code == 200
        monkeypatch.setenv("GATEWAY_AUTH", "true")
        assert client.get(f"/api/projects/{pid}/chat/messages").status_code == 401
