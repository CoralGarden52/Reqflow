"""Durable progress questions answered by the receiving project's peer."""
import json
import time
from uuid import uuid4

from .models import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_progress_queries (
 query_id TEXT PRIMARY KEY, source_project_id TEXT NOT NULL REFERENCES projects,
 target_project_id TEXT NOT NULL REFERENCES projects,
 connection_id TEXT NOT NULL REFERENCES project_connections,
 requested_by_member TEXT NOT NULL REFERENCES members, question TEXT NOT NULL,
 idempotency_key TEXT NOT NULL, status TEXT NOT NULL,
 progress_id TEXT REFERENCES project_progress, created_at REAL NOT NULL, answered_at REAL,
 UNIQUE(source_project_id,requested_by_member,idempotency_key));
CREATE INDEX IF NOT EXISTS project_progress_queries_target ON project_progress_queries(target_project_id,created_at);
"""


class ProgressQueryStore:
    @staticmethod
    def _resolve_progress_project(db, reference):
        row = db.execute("SELECT project_id FROM projects WHERE project_id=? OR group_code=?",
                         (reference.strip(), reference.strip())).fetchone()
        if row is None:
            raise ProjectError("目标项目不存在，请核对项目号或项目 ID。", 404)
        return row["project_id"]

    def ask_project_progress(self, project_id, account_id, target_project_id, question, key):
        question = question.strip()
        if not question or len(question) > 2000 or not key.strip() or len(key) > 128:
            raise ProjectError("请输入有效的问题和请求标识。")
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id)
            self.require_open(db, project_id)
            target_project_id = self._resolve_progress_project(db, target_project_id)
            if target_project_id == project_id:
                raise ProjectError("请选择另一个项目。")
            self._same_channel(db, project_id, target_project_id)
            self.require_open(db, target_project_id)
            a, b = sorted((project_id, target_project_id))
            link = db.execute("""SELECT * FROM project_connections
                WHERE project_a=? AND project_b=? AND status='active'""", (a, b)).fetchone()
            if link is None:
                raise ProjectError("请先申请项目连接，并由对方 Owner/Manager 接受共享进度。", 403)
            existing = db.execute("""SELECT * FROM project_progress_queries
                WHERE source_project_id=? AND requested_by_member=? AND idempotency_key=?""",
                (project_id, member["member_id"], key)).fetchone()
            if existing:
                if existing["target_project_id"] != target_project_id or existing["question"] != question:
                    raise ProjectError("同一请求标识不能用于不同的问题。", 409)
                return dict(existing)
            query_id, now = "query_" + uuid4().hex, time.time()
            db.execute("""INSERT INTO project_progress_queries
                (query_id,source_project_id,target_project_id,connection_id,requested_by_member,
                 question,idempotency_key,status,created_at) VALUES(?,?,?,?,?,?,?,'queued',?)""",
                (query_id, project_id, target_project_id, link["connection_id"], member["member_id"], question, key, now))
            self._queue_delivery(db, project_id, "progress-query:" + query_id, "project_peer",
                {"kind": "progress_query", "query_id": query_id,
                 "source_project_id": project_id, "target_project_id": target_project_id},
                "Project progress question", connection_id=link["connection_id"])
            self._event(db, project_id, "progress_query_requested", "query:" + query_id,
                        {"query_id": query_id, "target_project_id": target_project_id, "question": question})
            return dict(db.execute("SELECT * FROM project_progress_queries WHERE query_id=?", (query_id,)).fetchone())

    def progress_queries(self, project_id, account_id):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            rows = db.execute("""SELECT q.*,a.name AS source_name,b.name AS target_name,p.snapshot,
                coalesce(reply.status,request.status) AS delivery_status,
                coalesce(reply.last_error,request.last_error) AS delivery_error
                FROM project_progress_queries q JOIN project_connections c USING(connection_id)
                JOIN projects a ON a.project_id=q.source_project_id
                JOIN projects b ON b.project_id=q.target_project_id
                LEFT JOIN project_progress p USING(progress_id)
                LEFT JOIN project_outbox request ON request.idempotency_key='progress-query:'||q.query_id
                LEFT JOIN project_outbox reply ON reply.idempotency_key='progress-query-reply:'||q.query_id
                    OR reply.idempotency_key='progress:'||q.progress_id||':'||q.connection_id
                WHERE (q.source_project_id=? OR q.target_project_id=?) AND c.status='active'
                AND a.channel=b.channel AND a.channel!='archived'
                ORDER BY q.created_at DESC,q.query_id LIMIT 100""", (project_id, project_id)).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                snapshot = item.pop("snapshot")
                visible = item["status"] == "answered" or item["target_project_id"] == project_id
                item["response"] = json.loads(snapshot) if snapshot and visible else None
                result.append(item)
            return result

    def _answer_progress_query(self, db, delivery, target, target_project_id):
        query = db.execute("""SELECT q.* FROM project_progress_queries q
            JOIN members m ON m.member_id=q.requested_by_member
            WHERE query_id=? AND source_project_id=? AND target_project_id=?
            AND connection_id=? AND m.project_id=q.source_project_id AND m.active=1""",
            (target.get("query_id"), delivery["project_id"], target_project_id, delivery["connection_id"])).fetchone()
        if query is None or query["status"] == "cancelled":
            return False
        if query["status"] == "queued":
            snapshot = self._progress_snapshot(db, target_project_id, "progress_query")
            snapshot["query"] = {"query_id": query["query_id"], "question": query["question"],
                                 "requested_by_project": query["source_project_id"]}
            self._queue_delivery(db, target_project_id, "progress-query-reply:" + query["query_id"], "project_peer",
                {"kind": "progress_query_reply", "query_id": query["query_id"],
                 "source_project_id": target_project_id, "target_project_id": query["source_project_id"],
                 "snapshot": snapshot}, "Project progress answer", connection_id=delivery["connection_id"])
            db.execute("UPDATE project_progress_queries SET status='summarizing' WHERE query_id=?", (query["query_id"],))
            self._event(db, target_project_id, "progress_query_received", "query-received:" + query["query_id"],
                        {"query_id": query["query_id"], "source_project_id": query["source_project_id"],
                         "question": query["question"]})
        return True

    def _progress_reply_lease(self, db, delivery):
        row = db.execute("""SELECT o.* FROM project_outbox o
            JOIN project_connections c USING(connection_id)
            WHERE o.outbox_id=? AND o.lease_token=? AND o.status='sending' AND o.lease_until>?
            AND o.channel='project_peer' AND c.status='active'""",
            (delivery["outbox_id"], delivery["lease_token"], time.time())).fetchone()
        if row is None:
            raise ProjectError("进度回复租约已失效或项目连接已撤销。", 409)
        target = json.loads(row["target"])
        query = db.execute("""SELECT q.* FROM project_progress_queries q
            JOIN members m ON m.member_id=q.requested_by_member
            WHERE q.query_id=? AND q.connection_id=? AND q.target_project_id=? AND q.source_project_id=?
            AND q.status IN ('summarizing','responding') AND m.active=1 AND m.project_id=q.source_project_id""",
            (target["query_id"], row["connection_id"], row["project_id"], target["target_project_id"])).fetchone()
        if query is None:
            raise ProjectError("进度询问已失效或请求成员权限已撤销。", 409)
        self._same_channel(db, query["source_project_id"], query["target_project_id"])
        return query, target

    def prepare_progress_reply(self, delivery):
        from .progress_responder import progress_answer_context

        with self.read_connection() as db:
            query, target = self._progress_reply_lease(db, delivery)
            return target, progress_answer_context(target["snapshot"]) if query["progress_id"] is None else None

    def save_progress_answer(self, delivery, answer):
        from .journal import encode
        from .progress_responder import progress_answer_context, validate_progress_answer

        with self.connection() as db:
            query, target = self._progress_reply_lease(db, delivery)
            if query["progress_id"] is not None:
                return target
            snapshot = target.pop("snapshot")
            snapshot["answer"] = validate_progress_answer(progress_answer_context(snapshot), answer)
            progress_id, now = "progress_" + uuid4().hex, time.time()
            db.execute("INSERT INTO project_progress VALUES(?,?,?,?,?)", (progress_id, query["target_project_id"],
                "query-reply:" + query["query_id"], encode(snapshot), now))
            target["progress_id"] = progress_id
            db.execute("UPDATE project_outbox SET target=? WHERE outbox_id=?", (encode(target), delivery["outbox_id"]))
            db.execute("UPDATE project_progress_queries SET progress_id=?,status='responding' WHERE query_id=?",
                       (progress_id, query["query_id"]))
            self._event(db, query["target_project_id"], "progress_query_summarized", "query-summary:" + query["query_id"],
                        {"query_id": query["query_id"], "progress_id": progress_id,
                         "source_refs": snapshot["answer"]["source_refs"]})
            return target

    def _receive_progress_reply(self, db, delivery, target_project_id, progress_id):
        db.execute("""UPDATE project_progress_queries SET status='answered',answered_at=?
            WHERE progress_id=? AND source_project_id=? AND target_project_id=? AND connection_id=?
            AND status='responding'""", (time.time(), progress_id, target_project_id,
                                         delivery["project_id"], delivery["connection_id"]))
