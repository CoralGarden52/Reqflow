"""Project event journal and leased, durable delivery queue.

The raw platform Inbox stays authoritative for message provenance. Events refer
to those messages instead of pretending approvals or agent results are chat.
"""
import json
import time
from uuid import uuid4

from .models import ProjectError
from .presentation import public_text

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_events (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,
 project_id TEXT NOT NULL REFERENCES projects, kind TEXT NOT NULL,
 event_key TEXT NOT NULL, run_id TEXT REFERENCES runs,
 payload TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL,
 UNIQUE(project_id,event_key));
CREATE INDEX IF NOT EXISTS project_events_cursor ON project_events(project_id,seq);
CREATE TABLE IF NOT EXISTS project_outbox (
 outbox_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 run_id TEXT REFERENCES runs, connection_id TEXT,
 idempotency_key TEXT NOT NULL UNIQUE, channel TEXT NOT NULL,
 target TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL,
 lease_token TEXT, lease_until REAL, last_error TEXT,
 created_at REAL NOT NULL, sent_at REAL);
CREATE INDEX IF NOT EXISTS project_outbox_due ON project_outbox(status,next_attempt_at);
"""

BACKOFF = (10, 60, 600, 3600)
MAX_ATTEMPTS = 5


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class JournalStore:
    def retry_delivery(self, project_id, account_id, outbox_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id, manage=True)
            row = db.execute("SELECT * FROM project_outbox WHERE project_id=? AND outbox_id=?", (project_id, outbox_id)).fetchone()
            if row is None:
                raise ProjectError("投递记录不存在。", 404)
            if row["channel"] in ("feishu", "reqflow"):
                self.require_channel(db, project_id, row["channel"])
            if row["status"] != "dead":
                raise ProjectError("只有重试耗尽的投递支持手动重试。", 409)
            if row["run_id"] and any(row["idempotency_key"].startswith(f"run:{row['run_id']}:{status}:")
                                     for status in ("failed", "partial")):
                run = db.execute("SELECT status,attempt FROM runs WHERE run_id=?", (row["run_id"],)).fetchone()
                if run["status"] not in ("failed", "partial") or row["idempotency_key"] != f"run:{row['run_id']}:{run['status']}:{run['attempt']}":
                    raise ProjectError("此失败通知对应的分析已经重试，请查看最新运行结果。", 409)
            if row["connection_id"] and not db.execute("SELECT 1 FROM project_connections WHERE connection_id=? AND status='active'", (row["connection_id"],)).fetchone():
                raise ProjectError("连接已撤销，不能继续共享。", 409)
            db.execute("""UPDATE project_outbox SET status='pending',attempts=0,next_attempt_at=?,
                lease_token=NULL,lease_until=NULL,last_error=NULL WHERE outbox_id=?""", (time.time(), outbox_id))
            if row["run_id"] and row["channel"] in ("feishu", "reqflow"):
                db.execute("UPDATE runs SET delivery_status='pending',delivery_error=NULL WHERE run_id=?", (row["run_id"],))
            self._event(db, project_id, "delivery_retry_requested", "retry:" + uuid4().hex, {"outbox_id": outbox_id}, row["run_id"])
            return {"outbox_id": outbox_id, "status": "pending"}

    def requeue_run_reply(self, project_id, account_id, run_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id)
            self.require_open(db, project_id)
            run = db.execute("SELECT * FROM runs WHERE project_id=? AND run_id=? AND status IN ('succeeded','partial')",
                             (project_id, run_id)).fetchone()
            if not run:
                raise ProjectError("仅有分析结果的运行支持重发。", 409)
            suffix = f"partial:{run['attempt']}" if run["status"] == "partial" else "result"
            row = db.execute("SELECT * FROM project_outbox WHERE idempotency_key=?", (f"run:{run_id}:{suffix}",)).fetchone()
            if row is not None and row["channel"] in ("feishu", "reqflow"):
                self.require_channel(db, project_id, row["channel"])
            if row is None:
                result = json.loads(run["result"])
                from .presentation import render_saved_result
                self._queue_run_reply(db, run, render_saved_result(result), suffix)
            elif row["status"] == "sending" and row["lease_until"] > time.time():
                raise ProjectError("回复正在发送，请稍后重试。", 409)
            else:
                db.execute("""UPDATE project_outbox SET status='pending',attempts=0,next_attempt_at=?,
                    last_error=NULL,sent_at=NULL,lease_token=NULL,lease_until=NULL WHERE outbox_id=?""",
                           (time.time(), row["outbox_id"]))
            db.execute("UPDATE runs SET delivery_status='pending',delivery_error=NULL WHERE run_id=?", (run_id,))
            self._event(db, project_id, "delivery_retry_requested", "resend:" + uuid4().hex, {"run_id": run_id}, run_id)

    def queue_notice(self, project_id, message, text):
        with self.connection() as db:
            self.require_channel(db, project_id, "feishu")
            return self._queue_delivery(db, project_id, f"notice:{message.message_id}:{project_id}", "feishu",
                {"channel_id": message.channel_id, "tenant_key": message.metadata["tenant_key"],
                 "reply_to": message.message_id}, text)

    @staticmethod
    def _event(db, project_id, kind, key, payload, run_id=None, status="processed"):
        event_id = "evt_" + uuid4().hex
        db.execute("""INSERT OR IGNORE INTO project_events
            (event_id,project_id,kind,event_key,run_id,payload,status,created_at) VALUES(?,?,?,?,?,?,?,?)""",
                   (event_id, project_id, kind, key, run_id, encode(payload), status, time.time()))
        return db.execute("SELECT event_id FROM project_events WHERE project_id=? AND event_key=?",
                          (project_id, key)).fetchone()[0]

    @staticmethod
    def _queue_delivery(db, project_id, key, channel, target, body, run_id=None, connection_id=None):
        if channel in ("reqflow", "feishu"):
            actual = db.execute("SELECT channel FROM projects WHERE project_id=?", (project_id,)).fetchone()
            if actual is None or actual[0] != channel:
                raise ProjectError("通知只能投递到当前会话所属渠道。", 409)
            body = public_text(body)
        outbox_id, now = "out_" + uuid4().hex, time.time()
        db.execute("""INSERT OR IGNORE INTO project_outbox
            (outbox_id,project_id,run_id,connection_id,idempotency_key,channel,target,body,next_attempt_at,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (outbox_id, project_id, run_id, connection_id, key, channel, encode(target), body, now, now))
        return db.execute("SELECT outbox_id FROM project_outbox WHERE idempotency_key=?", (key,)).fetchone()[0]

    def events(self, project_id, account_id, after=0, limit=100, latest=False):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            order = "DESC" if latest else "ASC"
            rows = [dict(r) for r in db.execute(f"""SELECT * FROM project_events WHERE project_id=? AND seq>?
                ORDER BY seq {order} LIMIT ?""", (project_id, after, limit + 1))]
            more, rows = len(rows) > limit, rows[:limit]
            rows.sort(key=lambda row: row["seq"])
            for row in rows:
                row["payload"] = json.loads(row["payload"])
            return {"events": rows, "has_more": more, "next_cursor": rows[-1]["seq"] if rows else after}

    def outbox(self, project_id, account_id):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            return [dict(r) for r in db.execute("""SELECT outbox_id,run_id,channel,status,attempts,
                next_attempt_at,last_error,created_at,sent_at FROM project_outbox
                WHERE project_id=? ORDER BY created_at DESC LIMIT 100""", (project_id,))]

    def _expire_deliveries(self, db, now):
        expired = db.execute("""UPDATE project_outbox SET status='dead',lease_token=NULL,lease_until=NULL,
            last_error=coalesce(last_error,'Delivery acknowledgement was not received')
            WHERE attempts>=? AND ((status='sending' AND lease_until<=?)
            OR (status='queued' AND next_attempt_at<=?)) RETURNING *""", (MAX_ATTEMPTS, now, now)).fetchall()
        for row in expired:
            if row["run_id"] and row["channel"] in ("feishu", "reqflow"):
                db.execute("UPDATE runs SET delivery_status='failed',delivery_error=? WHERE run_id=?",
                           (row["last_error"], row["run_id"]))
            self._event(db, row["project_id"], "delivery_dead", f"delivery:{row['outbox_id']}:{row['attempts']}:dead",
                        {"outbox_id": row["outbox_id"], "error": row["last_error"]}, row["run_id"])

    def claim_delivery(self, now=None, *, exclude_projects=(), outbox_id=None):
        now = time.time() if now is None else now
        with self.connection() as db:
            self._expire_deliveries(db, now)
            filters, params = "", [MAX_ATTEMPTS, now, now]
            if exclude_projects:
                filters += " AND project_id NOT IN (" + ",".join("?" for _ in exclude_projects) + ")"
                params.extend(exclude_projects)
            if outbox_id is not None:
                filters += " AND outbox_id=?"
                params.append(outbox_id)
            row = db.execute("""SELECT * FROM project_outbox WHERE attempts<? AND
                ((status IN ('pending','queued') AND next_attempt_at<=?)
                 OR (status='sending' AND lease_until<=?))""" + filters + " ORDER BY created_at LIMIT 1",
                             params).fetchone()
            if row is None:
                return None
            token = uuid4().hex
            db.execute("""UPDATE project_outbox SET status='sending',attempts=attempts+1,
                lease_token=?,lease_until=? WHERE outbox_id=?""", (token, now + 90, row["outbox_id"]))
            claimed = dict(db.execute("SELECT * FROM project_outbox WHERE outbox_id=?", (row["outbox_id"],)).fetchone())
            claimed["target"] = json.loads(claimed["target"])
            return claimed

    def finish_delivery(self, delivery, error=None, queued=False, now=None):
        now = time.time() if now is None else now
        with self.connection() as db:
            row = db.execute("SELECT * FROM project_outbox WHERE outbox_id=? AND lease_token=? AND status='sending'",
                             (delivery["outbox_id"], delivery["lease_token"])).fetchone()
            if row is None:
                return  # A peer may already have acknowledged this delivery.
            status = "queued" if queued else "sent"
            next_at = now + 30 if queued else now
            if error:
                status = "dead" if row["attempts"] >= MAX_ATTEMPTS else "pending"
                next_at = now + BACKOFF[min(row["attempts"] - 1, len(BACKOFF) - 1)]
            db.execute("""UPDATE project_outbox SET status=?,next_attempt_at=?,last_error=?,sent_at=?,
                lease_token=NULL,lease_until=NULL WHERE outbox_id=?""",
                       (status, next_at, str(error)[:2000] if error else None,
                        now if status == "sent" else None, row["outbox_id"]))
            if row["run_id"] and row["channel"] in ("feishu", "reqflow"):
                db.execute("UPDATE runs SET delivery_status=?,delivery_error=? WHERE run_id=?",
                           ("sent" if status == "sent" else "failed" if status == "dead" else "pending",
                            str(error)[:2000] if error else None, row["run_id"]))
            self._event(db, row["project_id"], "delivery_" + status,
                        f"delivery:{row['outbox_id']}:{row['attempts']}:{status}",
                        {"outbox_id": row["outbox_id"], "channel": row["channel"], "error": str(error)[:2000] if error else None},
                        row["run_id"])

    def _queue_group_notice(self, db, project_id, key, body, run_id=None, reply_to=None):
        channel = db.execute("SELECT channel FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
        if channel == "reqflow":
            self._append_chat(db, project_id, "notice:" + key, body, kind="system", run_id=run_id)
            return
        if channel != "feishu":
            return
        binding = db.execute("SELECT * FROM bindings WHERE project_id=? AND active=1 AND channel='feishu'", (project_id,)).fetchone()
        if binding:
            return self._queue_delivery(db, project_id, key, "feishu",
                {"channel_id": binding["channel_id"], "tenant_key": binding["tenant_key"], "reply_to": reply_to}, body, run_id)

    def _queue_run_reply(self, db, run, body, suffix="result"):
        channel = db.execute("SELECT channel FROM projects WHERE project_id=?", (run["project_id"],)).fetchone()[0]
        if channel == "archived":
            return
        original = (db.execute("SELECT * FROM inbox WHERE message_id=?", (run["trigger_key"][3:],)).fetchone()
                    if run["trigger_key"].startswith("im:") else None)
        if channel == "feishu":
            route = db.execute("SELECT * FROM bindings WHERE project_id=? AND channel='feishu' AND active=1",
                               (run["project_id"],)).fetchone()
            if route is None:
                raise ProjectError("飞书会话路由不存在。", 409)
            self._queue_delivery(db, run["project_id"], f"run:{run['run_id']}:{suffix}", "feishu",
                {"channel_id": route["channel_id"], "tenant_key": route["tenant_key"],
                 "reply_to": original["external_message_id"] if original else None}, body, run["run_id"])
        else:
            self._queue_delivery(db, run["project_id"], f"run:{run['run_id']}:{suffix}", "reqflow",
                                 {"project_id": run["project_id"]}, body, run["run_id"])

