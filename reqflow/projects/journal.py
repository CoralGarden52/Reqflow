"""Project event journal and leased, durable delivery queue.

The raw platform Inbox stays authoritative for message provenance. Events refer
to those messages instead of pretending approvals or agent results are chat.
"""
import json
import time
from uuid import uuid4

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
        outbox_id, now = "out_" + uuid4().hex, time.time()
        db.execute("""INSERT OR IGNORE INTO project_outbox
            (outbox_id,project_id,run_id,connection_id,idempotency_key,channel,target,body,next_attempt_at,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (outbox_id, project_id, run_id, connection_id, key, channel, encode(target), body, now, now))
        return db.execute("SELECT outbox_id FROM project_outbox WHERE idempotency_key=?", (key,)).fetchone()[0]

    def events(self, project_id, account_id, after=0, limit=100):
        with self.connection() as db:
            self.require_member(db, project_id, account_id)
            rows = [dict(r) for r in db.execute("""SELECT * FROM project_events WHERE project_id=? AND seq>?
                ORDER BY seq LIMIT ?""", (project_id, after, limit + 1))]
            more, rows = len(rows) > limit, rows[:limit]
            for row in rows:
                row["payload"] = json.loads(row["payload"])
            return {"events": rows, "has_more": more, "next_cursor": rows[-1]["seq"] if rows else after}

    def outbox(self, project_id, account_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id)
            return [dict(r) for r in db.execute("""SELECT outbox_id,run_id,channel,status,attempts,
                next_attempt_at,last_error,created_at,sent_at FROM project_outbox
                WHERE project_id=? ORDER BY created_at DESC LIMIT 100""", (project_id,))]

    def claim_delivery(self, now=None):
        now = time.time() if now is None else now
        with self.connection() as db:
            # A process may die on its final attempt. Expired leases cannot stay stuck forever.
            db.execute("""UPDATE project_outbox SET status='dead',lease_token=NULL,lease_until=NULL,
                last_error=coalesce(last_error,'Delivery acknowledgement was not received')
                WHERE attempts>=? AND ((status='sending' AND lease_until<=?)
                OR (status='queued' AND next_attempt_at<=?))""", (MAX_ATTEMPTS, now, now))
            row = db.execute("""SELECT * FROM project_outbox WHERE attempts<? AND
                ((status IN ('pending','queued') AND next_attempt_at<=?)
                 OR (status='sending' AND lease_until<=?)) ORDER BY created_at LIMIT 1""",
                             (MAX_ATTEMPTS, now, now)).fetchone()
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
            if row["run_id"] and row["channel"] == "feishu":
                db.execute("UPDATE runs SET delivery_status=?,delivery_error=? WHERE run_id=?",
                           ("sent" if status == "sent" else "failed" if status == "dead" else "pending",
                            str(error)[:2000] if error else None, row["run_id"]))
            self._event(db, row["project_id"], "delivery_" + status,
                        f"delivery:{row['outbox_id']}:{row['attempts']}:{status}",
                        {"outbox_id": row["outbox_id"], "channel": row["channel"], "error": str(error)[:2000] if error else None},
                        row["run_id"])

    def _queue_group_notice(self, db, project_id, key, body, run_id=None, reply_to=None):
        binding = db.execute("SELECT * FROM bindings WHERE project_id=? AND active=1", (project_id,)).fetchone()
        if binding:
            return self._queue_delivery(db, project_id, key, "feishu",
                {"channel_id": binding["channel_id"], "tenant_key": binding["tenant_key"], "reply_to": reply_to}, body, run_id)

    def _queue_run_reply(self, db, run, body, suffix="result"):
        if not run["trigger_key"].startswith("im:"):
            return
        original = db.execute("SELECT * FROM inbox WHERE message_id=?", (run["trigger_key"][3:],)).fetchone()
        if original:
            self._queue_delivery(db, run["project_id"], f"run:{run['run_id']}:{suffix}", "feishu",
                {"channel_id": original["channel_id"], "tenant_key": original["tenant_key"],
                 "reply_to": original["external_message_id"]}, body, run["run_id"])

