"""Bilateral project progress sharing over the existing native peer transport."""
import json
import time
from uuid import uuid4

from .journal import encode
from .models import ProjectError
from .progress_queries import SCHEMA as QUERY_SCHEMA, ProgressQueryStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_connections (
 connection_id TEXT PRIMARY KEY, project_a TEXT NOT NULL REFERENCES projects,
 project_b TEXT NOT NULL REFERENCES projects, requested_by_project TEXT NOT NULL REFERENCES projects,
 requested_by_member TEXT NOT NULL REFERENCES members, accepted_by_member TEXT REFERENCES members,
 status TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
 CHECK(project_a<project_b));
CREATE UNIQUE INDEX IF NOT EXISTS project_connection_pair ON project_connections(project_a,project_b)
 WHERE status IN ('pending','active');
CREATE TABLE IF NOT EXISTS project_progress (
 progress_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 event_key TEXT NOT NULL, snapshot TEXT NOT NULL, created_at REAL NOT NULL,
 UNIQUE(project_id,event_key));
CREATE TABLE IF NOT EXISTS project_progress_receipts (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL REFERENCES projects,
 source_project_id TEXT NOT NULL REFERENCES projects, connection_id TEXT NOT NULL REFERENCES project_connections,
 progress_id TEXT NOT NULL REFERENCES project_progress, received_at REAL NOT NULL,
 UNIQUE(project_id,connection_id,progress_id));
""" + QUERY_SCHEMA


class CommunicationStore(ProgressQueryStore):
    @staticmethod
    def _same_channel(db, project_a, project_b):
        channels = [r[0] for r in db.execute("SELECT channel FROM projects WHERE project_id IN (?,?)", (project_a, project_b))]
        if len(channels) != 2 or len(set(channels)) != 1 or channels[0] == "archived":
            raise ProjectError("飞书与站内渠道相互独立，不支持跨渠道共享项目进度或上下文。", 409)

    def request_connection(self, project_id, account_id, target_project_id):
        if project_id == target_project_id:
            raise ProjectError("不能与项目自身建立连接。")
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id, manage=True)
            target_project_id = self._resolve_progress_project(db, target_project_id)
            if project_id == target_project_id:
                raise ProjectError("不能与项目自身建立连接。")
            self._same_channel(db, project_id, target_project_id)
            a, b = sorted((project_id, target_project_id))
            existing = db.execute("""SELECT * FROM project_connections WHERE project_a=? AND project_b=?
                AND status IN ('pending','active')""", (a, b)).fetchone()
            if existing:
                return dict(existing)
            cid, now = "link_" + uuid4().hex, time.time()
            db.execute("INSERT INTO project_connections VALUES(?,?,?,?,?,NULL,'pending',?,?)",
                       (cid, a, b, project_id, member["member_id"], now, now))
            for pid in (a, b):
                self._event(db, pid, "connection_requested", f"connection:{cid}:requested",
                            {"connection_id": cid, "source_project_id": project_id, "target_project_id": target_project_id})
            self._queue_group_notice(db, target_project_id, f"connection:{cid}:request",
                f"ReqFlow 收到跨项目进度共享申请：{project_id}\n请 Owner/Manager 在 Web 确认后，双方才会共享进度。")
            return dict(db.execute("SELECT * FROM project_connections WHERE connection_id=?", (cid,)).fetchone())

    @staticmethod
    def _connection(db, project_id, connection_id):
        row = db.execute("""SELECT * FROM project_connections WHERE connection_id=?
            AND (project_a=? OR project_b=?)""", (connection_id, project_id, project_id)).fetchone()
        if row is None:
            raise ProjectError("项目连接不存在。", 404)
        return row

    def review_connection(self, project_id, account_id, connection_id, decision):
        if decision not in ("accept", "reject"):
            raise ProjectError("无效的连接审批决定。")
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id, manage=True)
            row = self._connection(db, project_id, connection_id)
            self._same_channel(db, row["project_a"], row["project_b"])
            if row["requested_by_project"] == project_id:
                raise ProjectError("需要由对方项目的 Owner/Manager 确认。", 403)
            status = "active" if decision == "accept" else "rejected"
            if row["status"] == status:
                return dict(row)
            if row["status"] != "pending":
                raise ProjectError("项目连接已处理或撤销。", 409)
            db.execute("UPDATE project_connections SET status=?,accepted_by_member=?,updated_at=? WHERE connection_id=?",
                       (status, member["member_id"], time.time(), connection_id))
            for pid in (row["project_a"], row["project_b"]):
                self._event(db, pid, "connection_" + status, f"connection:{connection_id}:{status}",
                            {"connection_id": connection_id, "member_id": member["member_id"]})
                if status == "active":
                    self._publish_progress(db, pid, "connection_accepted", key=f"connection:{connection_id}:initial")
            return dict(db.execute("SELECT * FROM project_connections WHERE connection_id=?", (connection_id,)).fetchone())

    def revoke_connection(self, project_id, account_id, connection_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id, manage=True)
            row = self._connection(db, project_id, connection_id)
            db.execute("UPDATE project_connections SET status='revoked',updated_at=? WHERE connection_id=?",
                       (time.time(), connection_id))
            db.execute("""UPDATE project_outbox SET status='cancelled',lease_token=NULL,lease_until=NULL
                WHERE connection_id=? AND status NOT IN ('sent','dead','cancelled')""", (connection_id,))
            db.execute("""UPDATE project_progress_queries SET status='cancelled'
                WHERE connection_id=? AND status IN ('queued','summarizing','responding')""", (connection_id,))
            for pid in (row["project_a"], row["project_b"]):
                self._event(db, pid, "connection_revoked", f"connection:{connection_id}:revoked", {"connection_id": connection_id})
            return {"status": "revoked", "connection_id": connection_id}

    def connections(self, project_id, account_id):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            return [dict(r) for r in db.execute("""SELECT c.*,
                CASE WHEN c.project_a=? THEN b.name ELSE a.name END AS other_name,
                CASE WHEN c.project_a=? THEN c.project_b ELSE c.project_a END AS other_project_id
                FROM project_connections c JOIN projects a ON a.project_id=c.project_a
                JOIN projects b ON b.project_id=c.project_b WHERE c.project_a=? OR c.project_b=?
                ORDER BY c.created_at DESC LIMIT 100""", (project_id, project_id, project_id, project_id))]

    @staticmethod
    def _progress_snapshot(db, project_id, reason, run_id=None):
        project = db.execute("SELECT name,state_version FROM projects WHERE project_id=?", (project_id,)).fetchone()
        objects = []
        counts = {}
        for row in db.execute("SELECT object_id,kind,content FROM state_objects WHERE project_id=? ORDER BY rowid", (project_id,)):
            content = json.loads(row["content"])
            counts[row["kind"]] = counts.get(row["kind"], 0) + 1
            if len(objects) < 200:
                objects.append({"object_id": row["object_id"], "kind": row["kind"], "title": content["title"],
                                "status": content["status"], "level": content.get("level")})
        run = db.execute("SELECT run_id,status,result,finished_at FROM runs WHERE project_id=? AND status='succeeded' ORDER BY finished_at DESC LIMIT 1",
                         (project_id,)).fetchone()
        analysis = None
        if run:
            result = json.loads(run["result"])
            analysis = {"run_id": run["run_id"], "summary": result["summary"], "finished_at": run["finished_at"],
                        "authority": "analysis_only", "change_set_id": result.get("change_set_id")}
        tasks = [dict(row) for row in db.execute("""SELECT item_id,title,status,priority,start_date,due_date
            FROM project_work_items WHERE project_id=? ORDER BY updated_at DESC,item_id LIMIT 100""", (project_id,))]
        task_counts = {row["status"]: row["total"] for row in db.execute("""SELECT status,count(*) AS total
            FROM project_work_items WHERE project_id=? GROUP BY status""", (project_id,))}
        report = db.execute("""SELECT snapshot FROM project_progress WHERE project_id=?
            AND json_type(snapshot,'$.member_report')='object' ORDER BY rowid DESC LIMIT 1""", (project_id,)).fetchone()
        snapshot = {"project_id": project_id, "name": project["name"], "state_version": project["state_version"],
                "reason": reason, "run_id": run_id, "generated_at": time.time(), "counts": counts,
                "approved_objects": objects, "objects_truncated": sum(counts.values()) > len(objects), "analysis": analysis,
                "work_items": tasks, "work_item_counts": task_counts,
                "work_items_truncated": sum(task_counts.values()) > len(tasks)}
        if report:
            snapshot["member_report"] = json.loads(report["snapshot"])["member_report"]
        return snapshot

    def _publish_progress(self, db, project_id, reason, run_id=None, key=None, report=None):
        key = key or f"{reason}:{run_id or uuid4().hex}"
        previous = db.execute("SELECT progress_id FROM project_progress WHERE project_id=? AND event_key=?", (project_id, key)).fetchone()
        if previous:
            return previous[0]
        progress_id = "progress_" + uuid4().hex
        snapshot = self._progress_snapshot(db, project_id, reason, run_id)
        if report is not None:
            snapshot["member_report"] = report
        db.execute("INSERT INTO project_progress VALUES(?,?,?,?,?)", (progress_id, project_id, key, encode(snapshot), time.time()))
        self._event(db, project_id, "progress_published", f"progress:{progress_id}", {"progress_id": progress_id}, run_id)
        for link in db.execute("SELECT * FROM project_connections WHERE status='active' AND (project_a=? OR project_b=?)", (project_id, project_id)):
            other = link["project_b"] if link["project_a"] == project_id else link["project_a"]
            self._same_channel(db, project_id, other)
            self._queue_delivery(db, project_id, f"progress:{progress_id}:{link['connection_id']}", "project_peer",
                {"source_project_id": project_id, "target_project_id": other, "progress_id": progress_id},
                "Project progress available", connection_id=link["connection_id"])
        return progress_id

    def publish_progress(self, project_id, account_id, summary, key):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id)
            self.require_open(db, project_id)
            progress_id = self._publish_progress(db, project_id, "member_report", key=f"report:{member['member_id']}:{key}",
                report={"summary": summary, "member_id": member["member_id"], "authority": "unapproved_member_report"})
            return {"progress_id": progress_id, "status": "queued"}

    @staticmethod
    def _received_progress(db, project_id, after=0, limit=50):
        rows = db.execute("""SELECT r.seq,r.progress_id,r.source_project_id,r.received_at,p.snapshot
            FROM project_progress_receipts r JOIN project_progress p USING(progress_id)
            JOIN project_connections c USING(connection_id)
            JOIN projects source ON source.project_id=r.source_project_id
            JOIN projects target ON target.project_id=r.project_id
            WHERE r.project_id=? AND r.seq>? AND c.status='active'
            AND source.channel=target.channel AND target.channel!='archived'
            ORDER BY r.seq DESC LIMIT ?""", (project_id, after, limit)).fetchall()
        return [{"seq": r["seq"], "source_ref": r["progress_id"], "source_project_id": r["source_project_id"],
                 "received_at": r["received_at"], "snapshot": json.loads(r["snapshot"])} for r in rows]

    def progress(self, project_id, account_id, after=0):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            rows = self._received_progress(db, project_id, after)
            return {"own": self._progress_snapshot(db, project_id, "current"), "received": rows,
                    "next_cursor": max((r["seq"] for r in rows), default=after)}

    @staticmethod
    def _context_progress(db, project_id):
        # Use source publication order, not arrival order: an older retry may arrive last.
        rows = db.execute("""SELECT * FROM (
            SELECT r.*,p.snapshot,row_number() OVER
            (PARTITION BY r.source_project_id ORDER BY p.rowid DESC,r.seq DESC) AS position
            FROM project_progress_receipts r JOIN project_progress p USING(progress_id)
            JOIN project_connections c USING(connection_id)
            JOIN projects source ON source.project_id=r.source_project_id
            JOIN projects target ON target.project_id=r.project_id
            WHERE r.project_id=? AND c.status='active'
            AND source.channel=target.channel AND target.channel!='archived'
            ) WHERE position=1 ORDER BY source_project_id""", (project_id,)).fetchall()
        return [{"source_ref": r["progress_id"], "source_project_id": r["source_project_id"],
                 "received_at": r["received_at"], "snapshot": json.loads(r["snapshot"])} for r in rows]

    def peer_project_ids(self):
        with self.read_connection() as db:
            return [r[0] for r in db.execute("""SELECT project_a FROM project_connections WHERE status='active'
                UNION SELECT project_b FROM project_connections WHERE status='active'""")]

    def accept_peer_progress(self, target_project_id, outbox_id, source_peer_id, expected_peer_id, source_project_id):
        if source_peer_id != expected_peer_id:
            return False
        with self.connection() as db:
            row = db.execute("""SELECT o.* FROM project_outbox o JOIN project_connections c USING(connection_id)
                WHERE o.outbox_id=? AND o.channel='project_peer' AND c.status='active'
                AND o.status NOT IN ('cancelled','dead')""", (outbox_id,)).fetchone()
            if row is None:
                return False
            if row["project_id"] != source_project_id:
                return False
            target = json.loads(row["target"])
            if target["target_project_id"] != target_project_id:
                return False
            try:
                self._same_channel(db, source_project_id, target_project_id)
            except ProjectError:
                return False
            link = self._connection(db, source_project_id, row["connection_id"])
            if target_project_id not in (link["project_a"], link["project_b"]) or target_project_id == source_project_id:
                return False
            if target.get("kind") == "progress_query":
                if not self._answer_progress_query(db, row, target, target_project_id):
                    return False
            else:
                progress = db.execute("SELECT * FROM project_progress WHERE progress_id=? AND project_id=?",
                                      (target.get("progress_id"), row["project_id"])).fetchone()
                if progress is None:
                    return False
                db.execute("""INSERT OR IGNORE INTO project_progress_receipts
                    (project_id,source_project_id,connection_id,progress_id,received_at) VALUES(?,?,?,?,?)""",
                    (target_project_id, row["project_id"], row["connection_id"], progress["progress_id"], time.time()))
                self._receive_progress_reply(db, row, target_project_id, progress["progress_id"])
                self._event(db, target_project_id, "project_progress_received", f"peer:{outbox_id}",
                            {"source_project_id": row["project_id"], "progress_id": progress["progress_id"], "outbox_id": outbox_id})
            self._event(db, row["project_id"], "delivery_sent", f"peer:{outbox_id}:ack",
                        {"outbox_id": outbox_id, "channel": "project_peer", "target_project_id": target_project_id})
            db.execute("""UPDATE project_outbox SET status='sent',sent_at=?,lease_token=NULL,lease_until=NULL,last_error=NULL
                WHERE outbox_id=?""", (time.time(), outbox_id))
            return True
