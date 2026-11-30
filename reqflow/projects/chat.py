"""Project group chat: authenticated users share the existing Inbox and governance."""
import json
import re
import time
from uuid import uuid4

from .models import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_chat_messages (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL UNIQUE,
 project_id TEXT NOT NULL REFERENCES projects, dedup_key TEXT NOT NULL,
 inbox_message_id TEXT REFERENCES inbox(message_id), sender_id TEXT NOT NULL,
 sender_name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('user','assistant','system')),
 content TEXT NOT NULL, source_channel TEXT NOT NULL, run_id TEXT REFERENCES runs,
 created_at REAL NOT NULL, UNIQUE(project_id,dedup_key));
CREATE INDEX IF NOT EXISTS project_chat_cursor ON project_chat_messages(project_id,seq);
"""
MENTION = re.compile(r"(?:^|\s)@reqflow(?:\s|$)", re.IGNORECASE)
COMMAND = re.compile(r"^/reqflow(?:\s|$)", re.IGNORECASE)


class ChatStore:
    def update_cursor(self, project_id, account_id):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            self.require_channel(db, project_id, "reqflow")
            row = db.execute("""SELECT
                (SELECT coalesce(max(seq),0) FROM project_events WHERE project_id=?) AS event_seq,
                (SELECT coalesce(max(seq),0) FROM project_chat_messages WHERE project_id=?) AS chat_seq""",
                             (project_id, project_id)).fetchone()
            return dict(row)

    @staticmethod
    def _migrate_chat(db):
        columns = {r[1] for r in db.execute("PRAGMA table_info(bindings)")}
        if "channel" not in columns:
            db.execute("ALTER TABLE bindings ADD COLUMN channel TEXT NOT NULL DEFAULT 'feishu'")
        index_columns = [r[2] for r in db.execute("PRAGMA index_info(bound_project)")]
        if index_columns != ["project_id", "channel"]:
            db.execute("DROP INDEX IF EXISTS bound_project")
            db.execute("CREATE UNIQUE INDEX bound_project ON bindings(project_id,channel) WHERE active=1")
        columns = {r[1] for r in db.execute("PRAGMA table_info(inbox)")}
        if "source_channel" not in columns:
            db.execute("ALTER TABLE inbox ADD COLUMN source_channel TEXT NOT NULL DEFAULT 'feishu'")
        db.executescript(SCHEMA)

    def _append_chat(self, db, project_id, key, content, *, sender_id="reqflow", sender_name="ReqFlow",
                     kind="assistant", source="reqflow", inbox_id=None, run_id=None):
        self.require_channel(db, project_id, "reqflow")
        db.execute("""INSERT OR IGNORE INTO project_chat_messages
            (message_id,project_id,dedup_key,inbox_message_id,sender_id,sender_name,kind,
             content,source_channel,run_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                   ("chat_" + uuid4().hex, project_id, key, inbox_id, sender_id, sender_name,
                    kind, content, source, run_id, time.time()))
        return dict(db.execute("SELECT * FROM project_chat_messages WHERE project_id=? AND dedup_key=?",
                               (project_id, key)).fetchone())

    def _record_inbox_chat(self, db, message_id):
        row = db.execute("SELECT * FROM inbox WHERE message_id=?", (message_id,)).fetchone()
        message = self._append_chat(db, row["project_id"], "inbox:" + message_id, row["content"],
                                    sender_id=row["sender_id"], sender_name=row["sender_name"], kind="user",
                                    source=row["source_channel"], inbox_id=message_id)
        return {**message, "client_key": row["external_message_id"]}

    def post_chat(self, project_id, account_id, content, idempotency_key, mention_agent=False, mode="discuss"):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id)
            self.require_channel(db, project_id, "reqflow")
            if mode not in ("discuss", "execute"):
                raise ProjectError("不支持的群聊操作。")
            if mode == "execute":
                self._execution_workspace(db, project_id, account_id)
            external_id = account_id + ":" + idempotency_key
            trigger = "mention" if mention_agent or MENTION.search(content) else (
                "command" if COMMAND.match(content) else "")
            if mode == "execute":
                trigger = "execute"
            previous = db.execute("""SELECT * FROM inbox WHERE project_id=? AND source_channel='reqflow'
                AND external_message_id=?""", (project_id, external_id)).fetchone()
            if previous:
                if previous["content"] != content or previous["trigger_kind"] != trigger:
                    raise ProjectError("此发送标识已用于另一条消息，请重新发送。", 409)
                run = db.execute("SELECT * FROM runs WHERE project_id=? AND trigger_key=?",
                                 (project_id, "im:" + previous["message_id"])).fetchone()
                return {"message": self._record_inbox_chat(db, previous["message_id"]),
                        "duplicate": True, "run": dict(run) if run else None,
                        "execution": dict(execution) if (execution := db.execute(
                            "SELECT * FROM project_executions WHERE message_id=?", (previous["message_id"],)).fetchone()) else None}
            route = db.execute("SELECT * FROM bindings WHERE project_id=? AND channel='reqflow' AND active=1",
                               (project_id,)).fetchone()
            if route is None:
                route = self._route(db, project_id, "reqflow", project_id, "reqflow")
            binding_id = route["binding_id"]
            message_id, now = "msg_" + uuid4().hex, time.time()
            db.execute("""INSERT INTO inbox
                (message_id,project_id,binding_id,tenant_key,channel_id,external_message_id,
                 sender_id,sender_name,member_id,content,timestamp,received_at,trigger_kind,metadata,source_channel)
                VALUES(?,?,?,'reqflow',?,?,?,?,?,?,?,?,?,?,'reqflow')""",
                       (message_id, project_id, binding_id, project_id, external_id, account_id,
                        member["display_name"], member["member_id"], content, now, now, trigger,
                        json.dumps({"source_channel": "reqflow", "account_id": account_id,
                                    "bot_mentioned": trigger == "mention"})))
            seq = db.execute("SELECT seq FROM inbox WHERE message_id=?", (message_id,)).fetchone()[0]
            message = self._record_inbox_chat(db, message_id)
            self._queue_wiki(db, project_id, "chat_message")
            self._event(db, project_id, "message_received", "message:" + message_id,
                        {"message_id": message_id, "inbox_seq": seq, "source_channel": "reqflow"})
            run = self._insert_run(db, project_id, "im:" + message_id, member["member_id"], content, seq) if trigger and mode != "execute" else None
            execution = self._insert_execution(db, project_id, account_id, message_id, content) if mode == "execute" else None
            return {"message": message, "duplicate": False, "run": run, "execution": execution}

    def chat_feed(self, project_id, account_id, after=0, before=0, limit=80):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            self.require_channel(db, project_id, "reqflow")
            if after and before:
                raise ProjectError("不能同时指定向前和向后游标。")
            condition, params = "", [project_id]
            if after or before:
                condition = " AND c.seq" + (">?" if after else "<?")
                params.append(after or before)
            order = "ASC" if after else "DESC"
            rows = [dict(r) for r in db.execute(f"""SELECT c.*,coalesce(m.display_name,c.sender_name) AS display_name,
                i.trigger_kind,i.external_message_id AS client_key FROM project_chat_messages c LEFT JOIN inbox i ON i.message_id=c.inbox_message_id
                LEFT JOIN members m ON m.member_id=i.member_id WHERE c.project_id=? {condition}
                ORDER BY c.seq {order} LIMIT ?""", (*params, limit + 1))]
            more, rows = len(rows) > limit, rows[:limit]
            rows.sort(key=lambda row: row["seq"])
            return {"messages": rows, "has_more": more, "viewer_account_id": account_id,
                    "next_cursor": rows[-1]["seq"] if rows else after,
                    "oldest_cursor": rows[0]["seq"] if rows else before}

    def deliver_chat(self, delivery):
        with self.connection() as db:
            row = db.execute("""SELECT * FROM project_outbox WHERE outbox_id=? AND lease_token=?
                AND status='sending' AND channel='reqflow'""",
                             (delivery["outbox_id"], delivery["lease_token"])).fetchone()
            if row is None:
                raise ProjectError("群聊投递租约已失效。", 409)
            self.require_channel(db, row["project_id"], "reqflow")
            return self._append_chat(db, row["project_id"], "outbox:" + row["outbox_id"], row["body"],
                                     run_id=row["run_id"])

    def remove_chat_member(self, project_id, account_id, member_id):
        with self.connection() as db:
            actor = self.require_member(db, project_id, account_id, manage=True)
            target = db.execute("SELECT * FROM members WHERE project_id=? AND member_id=? AND active=1",
                                (project_id, member_id)).fetchone()
            if target is None:
                raise ProjectError("成员不存在。", 404)
            if target["role"] == "owner":
                raise ProjectError("不能移除项目 Owner。", 409)
            if actor["role"] != "owner" and target["role"] == "manager":
                raise ProjectError("只有 Owner 可以移除 Manager。", 403)
            db.execute("UPDATE members SET active=0 WHERE member_id=?", (member_id,))
            self._event(db, project_id, "member_removed", "removed:" + uuid4().hex,
                        {"member_id": member_id, "actor_member_id": actor["member_id"]})
            return {"status": "removed"}
