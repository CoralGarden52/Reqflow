"""Independent, version-checked item approvals and persistent reviewer comments."""
import hashlib
import json
import time
from uuid import uuid4

from .models import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_item_reviews (
 change_set_id TEXT NOT NULL REFERENCES change_sets, item_index INTEGER NOT NULL,
 member_id TEXT NOT NULL REFERENCES members, decision TEXT NOT NULL, comment TEXT NOT NULL,
 snapshot_hash TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY(change_set_id,item_index));
CREATE TABLE IF NOT EXISTS project_item_comments (
 comment_id TEXT PRIMARY KEY, change_set_id TEXT NOT NULL REFERENCES change_sets,
 item_index INTEGER NOT NULL, member_id TEXT NOT NULL REFERENCES members,
 comment TEXT NOT NULL, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS project_item_comments_change ON project_item_comments(change_set_id,item_index,created_at);
"""


class ApprovalStore:
    @staticmethod
    def _approval_state(db, project_id, state):
        pending = db.execute("""SELECT c.snapshot,
            (SELECT count(*) FROM project_item_reviews r WHERE r.change_set_id=c.change_set_id) AS reviewed_count
            FROM change_sets c WHERE c.project_id=? AND c.status='pending_review'""", (project_id,)).fetchall()
        counts = {}
        for obj in state["objects"]:
            kind = obj["kind"]
            counts[kind] = counts.get(kind, 0) + 1
        return {"state_version": state["version"], "approved_object_count": len(state["objects"]),
                "approved_counts": counts, "pending_proposal_count": len(pending),
                "pending_item_count": sum(len(json.loads(row["snapshot"])["items"]) - row["reviewed_count"] for row in pending),
                "object_status_meaning": "business_workflow"}

    @staticmethod
    def _review_item_snapshot(db, project_id, change_set_id, index, snapshot_hash):
        row = db.execute("SELECT * FROM change_sets WHERE project_id=? AND change_set_id=?", (project_id, change_set_id)).fetchone()
        if row is None:
            raise ProjectError("提案不存在。", 404)
        if row["snapshot_hash"] != snapshot_hash or hashlib.sha256(row["snapshot"].encode()).hexdigest() != snapshot_hash:
            raise ProjectError("提案快照已改变，请重新加载。", 409)
        items = json.loads(row["snapshot"])["items"]
        if not 0 <= index < len(items):
            raise ProjectError("审批条目不存在。", 404)
        return row, items[index], len(items)

    @staticmethod
    def _item_activity(db, change_set_id):
        reviews = [dict(row) for row in db.execute("""SELECT r.item_index,r.decision,r.comment,r.created_at,m.display_name AS reviewer_name
            FROM project_item_reviews r JOIN members m USING(member_id) WHERE r.change_set_id=? ORDER BY r.item_index""", (change_set_id,))]
        comments = [dict(row) for row in db.execute("""SELECT c.comment_id,c.item_index,c.comment,c.created_at,m.display_name AS author_name
            FROM project_item_comments c JOIN members m USING(member_id) WHERE c.change_set_id=? ORDER BY c.created_at""", (change_set_id,))]
        return {"item_reviews": reviews, "item_comments": comments}

    def comment_item(self, project_id, account_id, change_set_id, index, comment, snapshot_hash):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id)
            self.require_open(db, project_id)
            self._review_item_snapshot(db, project_id, change_set_id, index, snapshot_hash)
            comment_id = "comment_" + uuid4().hex
            db.execute("INSERT INTO project_item_comments VALUES(?,?,?,?,?,?)",
                       (comment_id, change_set_id, index, member["member_id"], comment, time.time()))
            self._event(db, project_id, "proposal_commented", comment_id,
                        {"change_set_id": change_set_id, "item_index": index, "member_id": member["member_id"]})
            return {"status": "saved"}

    @staticmethod
    def _check_item_state(db, project_id, item):
        if item["operation"] != "create":
            current = db.execute("SELECT kind,content FROM state_objects WHERE project_id=? AND object_id=?",
                                 (project_id, item["target_ref"])).fetchone()
            if current is None or current["kind"] != item["kind"] or json.loads(current["content"]) != item["before"]:
                raise ProjectError("此条目对应的正式内容已变化，请重新整理。", 409)
        for field in ("from_ref", "to_ref"):
            ref = (item["after"] or {}).get(field)
            if ref and not db.execute("SELECT 1 FROM state_objects WHERE project_id=? AND object_id=?", (project_id, ref)).fetchone():
                raise ProjectError("依赖关联的正式内容已变化，请重新整理。", 409)

    def review_item(self, project_id, account_id, change_set_id, index, decision, snapshot_hash, comment):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id, manage=True)
            row, item, total = self._review_item_snapshot(db, project_id, change_set_id, index, snapshot_hash)
            old = db.execute("SELECT decision FROM project_item_reviews WHERE change_set_id=? AND item_index=?", (change_set_id, index)).fetchone()
            if old:
                if old["decision"] != decision:
                    raise ProjectError("此条目已审批，不能重复改变结论。", 409)
                return {"status": row["status"], "decision": decision}
            approved = db.execute("SELECT count(*) FROM project_item_reviews WHERE change_set_id=? AND decision='approve'", (change_set_id,)).fetchone()[0]
            version = db.execute("SELECT state_version FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
            if row["status"] != "pending_review" or version != row["base_version"] + approved:
                raise ProjectError("项目状态已改变，请重新整理讨论。", 409)
            now = time.time()
            if decision == "approve":
                self._check_item_state(db, project_id, item)
                self._apply_item(db, project_id, change_set_id, item, version + 1, member["member_id"], now)
                db.execute("UPDATE projects SET state_version=state_version+1 WHERE project_id=?", (project_id,))
                db.execute("UPDATE change_sets SET status='stale' WHERE project_id=? AND status='pending_review' AND change_set_id<>?", (project_id, change_set_id))
                self._queue_wiki(db, project_id, "state_approved")
            db.execute("INSERT INTO project_item_reviews VALUES(?,?,?,?,?,?,?)",
                       (change_set_id, index, member["member_id"], decision, comment, snapshot_hash, now))
            decisions = [r[0] for r in db.execute("SELECT decision FROM project_item_reviews WHERE change_set_id=?", (change_set_id,))]
            status = "pending_review" if len(decisions) < total else "applied" if all(d == "approve" for d in decisions) else "rejected" if all(d == "reject" for d in decisions) else "partially_applied"
            db.execute("UPDATE change_sets SET status=? WHERE change_set_id=?", (status, change_set_id))
            self._event(db, project_id, "proposal_item_reviewed", f"review:{change_set_id}:{index}",
                        {"change_set_id": change_set_id, "item_index": index, "decision": decision,
                         "member_id": member["member_id"], "comment": comment, "snapshot_hash": snapshot_hash}, row["run_id"])
            title = (item["after"] or item["before"])["title"]
            self._queue_group_notice(db, project_id, f"review:{change_set_id}:{index}",
                                     f"{member['display_name']}已{'通过' if decision == 'approve' else '驳回'}“{title}”。" + (f"意见：{comment}" if comment else ""))
            self._publish_progress(db, project_id, "review_item_" + decision, row["run_id"])
            return {"status": status, "decision": decision}

    @staticmethod
    def _review_feedback(db, project_id):
        rows = db.execute("""SELECT r.item_index,r.decision,r.comment,c.snapshot FROM (
            SELECT change_set_id,item_index,decision,comment,created_at FROM project_item_reviews
            UNION ALL SELECT change_set_id,item_index,'comment',comment,created_at FROM project_item_comments
            UNION ALL SELECT change_set_id,NULL,decision,comment,created_at FROM reviews
            ) r JOIN change_sets c USING(change_set_id) WHERE c.project_id=? ORDER BY r.created_at DESC LIMIT 20""", (project_id,)).fetchall()
        feedback = []
        for row in rows:
            items = json.loads(row["snapshot"])["items"]
            reviewed = items if row["item_index"] is None else [items[row["item_index"]]]
            for item in reviewed:
                feedback.append({"title": (item["after"] or item["before"])["title"],
                                 "decision": row["decision"], "comment": row["comment"]})
        return feedback
