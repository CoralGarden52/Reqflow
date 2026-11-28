"""Channel boundaries and safe upgrades from the previous shared-context design."""
import sqlite3

import pytest

from reqflow.gateway.channels.base import ChannelType, Message
from reqflow.projects.channels import ChannelStore
from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.store import ProjectStore


def platform_message(chat="oc_legacy", text="飞书独立讨论", mid="om_legacy"):
    return Message(ChannelType.FEISHU, chat, "ou_user", "飞书成员", text, mid,
                   metadata={"tenant_key": "cli_legacy"})


def legacy_mixed_database(tmp_path):
    store = ProjectStore(tmp_path / "legacy.sqlite3")
    pid = store.create_project("owner", "旧混合项目")["project_id"]
    store.post_chat(pid, "owner", "站内原始讨论", "native")
    remote = store.feishu_project("owner", "cli_legacy", "oc_legacy")["project_id"]
    store.ingest(platform_message(), "")
    # Recreate the actual v3 topology: one project, two routes and both raw sources.
    with store.connection() as db:
        for table in ("inbox", "bindings", "identities", "project_events"):
            db.execute(f"UPDATE {table} SET project_id=? WHERE project_id=?", (pid, remote))
        db.execute("UPDATE members SET project_id=? WHERE project_id=? AND account_id IS NULL", (pid, remote))
        db.execute("DELETE FROM members WHERE project_id=?", (remote,))
        db.execute("DELETE FROM projects WHERE project_id=?", (remote,))
    run = store.enqueue(pid, "owner", "旧混合整理", "legacy")
    context = store.begin_run(run["run_id"])
    saved = store.save_result(run["run_id"], context, Proposal.model_validate({
        "summary": "旧的混合分析", "items": [{"kind": "requirement", "after": {"title": "旧混合需求"},
        "reason": "旧分析", "source_refs": [m["message_id"] for m in context["messages"]]}]}))
    change = store.collection(pid, "owner", "change_sets")[0]
    store.review(pid, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "旧审批")
    pending = store.enqueue(pid, "owner", "不应继续的混合运行", "pending")
    with store.connection() as db:
        store._append_chat(db, pid, "old-mirror", "旧的飞书镜像", source="feishu")
        store._append_chat(db, pid, "old-summary", "旧的混合分析", run_id=run["run_id"])
        db.execute("ALTER TABLE projects DROP COLUMN channel")
        db.execute("PRAGMA user_version=3")
    return store.path, pid, context, saved, pending


def test_mixed_v3_is_archived_and_only_original_messages_move_to_independent_contexts(tmp_path):
    path, old, context, saved, pending = legacy_mixed_database(tmp_path)
    upgraded = ProjectStore(path)
    assert upgraded.detail(old, "owner")["channel"] == "archived"
    assert upgraded.detail(old, "owner")["memory"]["summary"] == "旧的混合分析"
    assert upgraded.collection(old, "owner", "change_sets")[0]["change_set_id"] == saved["change_set_id"]
    assert len(upgraded.state(old, "owner")["objects"]) == 1
    assert len(upgraded.collection(old, "owner", "history")) == 1
    assert upgraded.get_run(old, "owner", pending["run_id"])["status"] == "cancelled"
    assert {row["status"] for row in upgraded.outbox(old, "owner")} == {"cancelled"}
    assert upgraded.recover() == []
    native = upgraded.list_projects("owner", "reqflow")[0]["project_id"]
    feishu = upgraded.list_projects("owner", "feishu")[0]["project_id"]
    original_ids = {m["message_id"] for m in context["messages"]}
    new_ids = set()
    for pid, expected, source in ((native, "站内原始讨论", "reqflow"), (feishu, "飞书独立讨论", "feishu")):
        inbox = upgraded.inbox(pid, "owner")["messages"]
        assert [m["content"] for m in inbox] == [expected]
        assert {m["source_channel"] for m in inbox} == {source}
        new_ids.update(m["message_id"] for m in inbox)
        assert upgraded.detail(pid, "owner")["memory"] is None
        assert upgraded.state(pid, "owner") == {"version": 0, "objects": []}
        assert upgraded.collection(pid, "owner", "change_sets") == []
    assert new_ids == original_ids
    assert [m["content"] for m in upgraded.chat_feed(native, "owner")["messages"]] == ["站内原始讨论"]
    upgraded.post_chat(native, "owner", "站内继续", "after-upgrade")
    incoming = upgraded.ingest(platform_message(text="飞书继续", mid="new"), "mention")
    assert incoming["project_id"] == feishu
    assert {m["source_channel"] for m in upgraded.begin_run(incoming["run"]["run_id"])["messages"]} == {"feishu"}
    reopened = ProjectStore(path)
    assert len(reopened.list_projects("owner")) == 3
    assert len(reopened.chat_feed(native, "owner")["messages"]) == 2
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 7


def test_mixed_context_cannot_be_reopened_or_notified_after_archiving(tmp_path):
    path, old, _, _, pending = legacy_mixed_database(tmp_path)
    store = ProjectStore(path)
    for action in (lambda: store.enqueue(old, "owner", "继续旧整理", "pending"),
                   lambda: store.retry(old, "owner", pending["run_id"]),
                   lambda: store.post_chat(old, "owner", "旧会话写入", "bad"),
                   lambda: store.publish_progress(old, "owner", "旧混合进度", "bad")):
        with pytest.raises(ProjectError) as error:
            action()
        assert error.value.status == 409


def test_failed_channel_migration_rolls_back_the_entire_split(tmp_path, monkeypatch):
    path, old, _, _, _ = legacy_mixed_database(tmp_path)
    split = ChannelStore._split_legacy_context

    def interrupted(self, db, project):
        split(self, db, project)
        raise RuntimeError("interrupted upgrade")

    monkeypatch.setattr(ChannelStore, "_split_legacy_context", interrupted)
    with pytest.raises(RuntimeError, match="interrupted upgrade"):
        ProjectStore(path)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert db.execute("SELECT count(*) FROM projects").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM inbox WHERE project_id=?", (old,)).fetchone()[0] == 2
        assert "channel" not in {r[1] for r in db.execute("PRAGMA table_info(projects)")}


def test_split_preserves_disabled_feishu_participants(tmp_path):
    path, old, _, _, _ = legacy_mixed_database(tmp_path)
    with sqlite3.connect(path) as db:
        db.execute("""UPDATE members SET active=0 WHERE member_id IN
            (SELECT member_id FROM identities WHERE project_id=? AND external_user_id='ou_user')""", (old,))
    store = ProjectStore(path)
    result = store.ingest(platform_message(text="已停用成员请求", mid="disabled"), "mention")
    assert result["run"] is None
    participant = next(m for m in store.detail(result["project_id"], "owner")["members"] if m["account_id"] is None)
    assert participant["active"] == 0


def test_legacy_cross_channel_connections_and_pending_notifications_are_cancelled(tmp_path):
    store = ProjectStore(tmp_path / "connections.sqlite3")
    a = store.create_project("alice", "站内甲")["project_id"]
    b = store.create_project("bob", "历史乙")["project_id"]
    connection = store.request_connection(a, "alice", b)
    store.review_connection(b, "bob", connection["connection_id"], "accept")
    with store.connection() as db:
        # This active connection was permitted by v3 before B became platform-only.
        db.execute("UPDATE projects SET channel='feishu' WHERE project_id=?", (b,))
    old_delivery = next(d for d in store.outbox(a, "alice") if d["channel"] == "project_peer")
    with store.connection() as db:
        db.execute("UPDATE project_outbox SET status='queued' WHERE outbox_id=?", (old_delivery["outbox_id"],))
    reopened = ProjectStore(store.path)
    assert reopened.connections(a, "alice")[0]["status"] == "revoked"
    assert all(d["status"] == "cancelled" for d in reopened.outbox(a, "alice"))
    assert not reopened.accept_peer_progress(b, old_delivery["outbox_id"], "peer", "peer", a)
    assert reopened.progress(b, "bob")["received"] == []
    assert reopened.peer_project_ids() == []


def test_legacy_unused_feishu_route_becomes_a_separate_platform_context(tmp_path):
    store = ProjectStore(tmp_path / "unused.sqlite3")
    pid = store.create_project("owner", "站内项目")["project_id"]
    store.post_chat(pid, "owner", "只有站内消息", "native")
    with store.connection() as db:
        store._route(db, pid, "cli_legacy", "oc_legacy", "feishu")
        db.execute("ALTER TABLE projects DROP COLUMN channel")
        db.execute("PRAGMA user_version=3")
    reopened = ProjectStore(store.path)
    assert reopened.detail(pid, "owner")["channel"] == "reqflow"
    assert reopened.detail(pid, "owner")["external_chat"] is None
    result = reopened.ingest(platform_message(), "mention")
    assert result["project_id"] != pid
    assert [m["content"] for m in reopened.chat_feed(pid, "owner")["messages"]] == ["只有站内消息"]
    assert {m["source_channel"] for m in reopened.begin_run(result["run"]["run_id"])["messages"]} == {"feishu"}


def test_notification_queue_rejects_cross_channel_delivery(tmp_path):
    store = ProjectStore(tmp_path / "outbox.sqlite3")
    pid = store.create_project("owner", "站内群")["project_id"]
    with pytest.raises(ProjectError, match="渠道"):
        with store.connection() as db:
            store._queue_delivery(db, pid, "wrong-target", "feishu", {"channel_id": "oc_other"}, "禁止串群")
    assert store.outbox(pid, "owner") == []


def test_legacy_dead_cross_channel_reply_cannot_be_retried_or_resent(tmp_path):
    store = ProjectStore(tmp_path / "dead.sqlite3")
    pid = store.create_project("owner", "站内群")["project_id"]
    run = store.post_chat(pid, "owner", "@reqflow 整理", "trigger")["run"]
    context = store.begin_run(run["run_id"])
    store.save_result(run["run_id"], context, Proposal(summary="本站内群的整理结果"))
    outbox = store.outbox(pid, "owner")[0]
    # Old versions could leave a mirrored platform reply after exhausting retries.
    with store.connection() as db:
        db.execute("UPDATE project_outbox SET channel='feishu',status='dead' WHERE outbox_id=?", (outbox["outbox_id"],))
    for action in (lambda: store.retry_delivery(pid, "owner", outbox["outbox_id"]),
                   lambda: store.requeue_run_reply(pid, "owner", run["run_id"])):
        with pytest.raises(ProjectError) as error:
            action()
        assert error.value.status == 409
    reopened = ProjectStore(store.path)
    assert reopened.outbox(pid, "owner")[0]["status"] == "cancelled"
    assert reopened.claim_delivery() is None
