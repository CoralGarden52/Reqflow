"""Native collaboration data, shared by every project view."""
import json
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .models import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_work_items (
 item_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 title TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL, priority TEXT NOT NULL,
 assignee TEXT REFERENCES members, start_date TEXT, due_date TEXT, source_object_id TEXT,
 created_by TEXT NOT NULL REFERENCES members, updated_by TEXT NOT NULL REFERENCES members,
 version INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, updated_at REAL NOT NULL,
 UNIQUE(project_id,source_object_id));
CREATE INDEX IF NOT EXISTS project_work_items_project ON project_work_items(project_id,updated_at);
CREATE TABLE IF NOT EXISTS project_notes (
 note_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects, title TEXT NOT NULL,
 body TEXT NOT NULL, color TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0,
 created_by TEXT NOT NULL REFERENCES members, updated_by TEXT NOT NULL REFERENCES members,
 version INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS project_templates (
 template_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 name TEXT NOT NULL, content TEXT NOT NULL, created_by TEXT NOT NULL REFERENCES members, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS project_template_applications (
 project_id TEXT NOT NULL REFERENCES projects, idempotency_key TEXT NOT NULL,
 template_id TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(project_id,idempotency_key));
"""

BUILTIN_TEMPLATES = {
    "product": {"name": "产品研发", "tasks": ["明确需求与验收条件", "方案设计与评审", "开发与联调", "测试与交付"],
                "note": "记录本次迭代的目标、约束和待确认问题。"},
    "research": {"name": "专题调研", "tasks": ["明确研究问题", "收集资料与来源", "交叉验证结论", "整理调研报告"],
                 "note": "记录研究范围、证据和仍需验证的假设。"},
    "delivery": {"name": "项目交付", "tasks": ["确认交付范围", "拆分里程碑", "跟踪阻塞与风险", "验收与复盘"],
                 "note": "记录交付物、责任分工和验收方式。"},
}


class CollaborationStore:
    def _collaborator(self, db, project_id, account_id, manage=False):
        member = self.require_member(db, project_id, account_id, manage=manage)
        self.require_channel(db, project_id, "reqflow")
        return member

    @staticmethod
    def _owned_row(db, table, key, project_id, row_id):
        row = db.execute(f"SELECT * FROM {table} WHERE project_id=? AND {key}=?", (project_id, row_id)).fetchone()
        if row is None:
            raise ProjectError("记录不存在。", 404)
        return dict(row)

    def work_items(self, project_id, account_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            return [dict(row) for row in db.execute(
                "SELECT * FROM project_work_items WHERE project_id=? ORDER BY created_at,item_id", (project_id,))]

    def save_work_item(self, project_id, account_id, payload, item_id=None):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            return self._save_work_item(db, project_id, member, payload, item_id)

    def _save_work_item(self, db, project_id, member, payload, item_id=None):
        assignee = payload["assignee"]
        if assignee and not db.execute("SELECT 1 FROM members WHERE project_id=? AND member_id=? AND active=1",
                                       (project_id, assignee)).fetchone():
            raise ProjectError("负责人必须是本群的有效成员。")
        now = time.time()
        values = [payload[key] for key in ("title", "description", "status", "priority", "assignee", "start_date", "due_date")]
        if item_id:
            old = self._owned_row(db, "project_work_items", "item_id", project_id, item_id)
            if payload["version"] != old["version"]:
                raise ProjectError("任务已被其他成员修改，请刷新后重试。", 409)
            db.execute("""UPDATE project_work_items SET title=?,description=?,status=?,priority=?,assignee=?,
                start_date=?,due_date=?,updated_by=?,updated_at=?,version=version+1 WHERE item_id=?""",
                       (*values, member["member_id"], now, item_id))
        else:
            item_id = "task_" + uuid4().hex
            db.execute("""INSERT INTO project_work_items
                (item_id,project_id,title,description,status,priority,assignee,start_date,due_date,created_by,updated_by,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (item_id, project_id, *values, member["member_id"], member["member_id"], now, now))
        self._event(db, project_id, "work_item_saved", "work:" + uuid4().hex,
                    {"item_id": item_id, "member_id": member["member_id"]})
        return self._owned_row(db, "project_work_items", "item_id", project_id, item_id)

    def delete_work_item(self, project_id, account_id, item_id, version):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            return self._delete_work_item(db, project_id, member, item_id, version)

    def _delete_work_item(self, db, project_id, member, item_id, version):
        row = self._owned_row(db, "project_work_items", "item_id", project_id, item_id)
        if row["version"] != version:
            raise ProjectError("任务已变化，请刷新后重试。", 409)
        db.execute("DELETE FROM project_work_items WHERE item_id=?", (item_id,))
        self._event(db, project_id, "work_item_deleted", "work:" + uuid4().hex,
                    {"item_id": item_id, "member_id": member["member_id"]})
        return {"deleted": True}

    def notes(self, project_id, account_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            return [dict(row) for row in db.execute(
                "SELECT * FROM project_notes WHERE project_id=? ORDER BY pinned DESC,updated_at DESC", (project_id,))]

    def save_note(self, project_id, account_id, payload, note_id=None):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            now = time.time()
            values = [payload[key] for key in ("title", "body", "color", "pinned")]
            if note_id:
                old = self._owned_row(db, "project_notes", "note_id", project_id, note_id)
                if payload["version"] != old["version"]:
                    raise ProjectError("记事已被修改，请刷新后重试。", 409)
                db.execute("""UPDATE project_notes SET title=?,body=?,color=?,pinned=?,updated_by=?,
                    updated_at=?,version=version+1 WHERE note_id=?""", (*values, member["member_id"], now, note_id))
            else:
                note_id = "note_" + uuid4().hex
                db.execute("""INSERT INTO project_notes
                    (note_id,project_id,title,body,color,pinned,created_by,updated_by,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""", (note_id, project_id, *values, member["member_id"], member["member_id"], now, now))
            self._event(db, project_id, "note_saved", "note:" + uuid4().hex,
                        {"note_id": note_id, "member_id": member["member_id"]})
            self._queue_wiki(db, project_id, "note_updated")
            return self._owned_row(db, "project_notes", "note_id", project_id, note_id)

    def delete_note(self, project_id, account_id, note_id, version):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            row = self._owned_row(db, "project_notes", "note_id", project_id, note_id)
            if row["version"] != version:
                raise ProjectError("记事已变化，请刷新后重试。", 409)
            db.execute("DELETE FROM project_notes WHERE note_id=?", (note_id,))
            self._event(db, project_id, "note_deleted", "note:" + uuid4().hex,
                        {"note_id": note_id, "member_id": member["member_id"]})
            self._queue_wiki(db, project_id, "note_deleted")
            return {"deleted": True}

    def collaboration_dashboard(self, project_id, account_id):
        today = datetime.now(timezone.utc).date()
        since = datetime.combine(today - timedelta(days=29), datetime.min.time(), timezone.utc).timestamp()
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            counts = {row["status"]: row["n"] for row in db.execute(
                "SELECT status,count(*) n FROM project_work_items WHERE project_id=? GROUP BY status", (project_id,))}
            messages = list(db.execute("""SELECT member_id,received_at FROM inbox
                WHERE project_id=? AND member_id IS NOT NULL AND received_at>=?""", (project_id, since)))
            events = list(db.execute("""SELECT payload,created_at FROM project_events WHERE project_id=? AND created_at>=?
                AND kind IN ('work_item_saved','work_item_deleted','note_saved','note_deleted',
                             'document_uploaded','document_page_created','document_page_saved','document_page_restored',
                             'document_comment_added','wiki_page_saved','template_applied')""", (project_id, since)))
            activity = {}
            daily = {}
            for stamp, member_id, kind in [*( (r["received_at"], r["member_id"], "messages") for r in messages),
                                           *( (r["created_at"], json.loads(r["payload"]).get("member_id"), "contributions") for r in events)]:
                if not member_id:
                    continue
                member = activity.setdefault(member_id, {"messages": 0, "contributions": 0, "last_active": 0})
                member[kind] += 1
                member["last_active"] = max(member["last_active"], stamp)
                day = datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()
                daily[day] = daily.get(day, 0) + 1
            members = [dict(row) for row in db.execute(
                "SELECT member_id,display_name,role,active FROM members WHERE project_id=?", (project_id,))]
            for member in members:
                member.update(activity.get(member["member_id"], {"messages": 0, "contributions": 0, "last_active": None}))
            return {"tasks": counts, "total_tasks": sum(counts.values()),
                    "overdue": db.execute("""SELECT count(*) FROM project_work_items WHERE project_id=?
                        AND status!='done' AND due_date<?""", (project_id, today.isoformat())).fetchone()[0],
                    "documents": db.execute("""SELECT
                        (SELECT count(*) FROM project_documents WHERE project_id=?) +
                        (SELECT count(*) FROM project_document_pages WHERE project_id=? AND archived=0)""",
                        (project_id, project_id)).fetchone()[0],
                    "wiki_pages": db.execute("SELECT count(*) FROM project_wiki_pages WHERE project_id=? AND archived=0", (project_id,)).fetchone()[0],
                    "active_members": len(activity), "messages": len(messages),
                    "members": sorted(members, key=lambda m: m["messages"] + m["contributions"], reverse=True),
                    "daily": [{"date": (today - timedelta(days=i)).isoformat(),
                               "count": daily.get((today - timedelta(days=i)).isoformat(), 0)} for i in range(29, -1, -1)],
                    "period_days": 30, "timezone": "UTC"}

    def import_approved_work(self, project_id, account_id):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            count = 0
            for row in db.execute("SELECT * FROM state_objects WHERE project_id=? AND kind='task'", (project_id,)):
                if db.execute("SELECT 1 FROM project_work_items WHERE project_id=? AND source_object_id=?",
                              (project_id, row["object_id"])).fetchone():
                    continue
                content = json.loads(row["content"])
                now = time.time()
                db.execute("""INSERT INTO project_work_items (item_id,project_id,title,description,status,priority,
                    source_object_id,created_by,updated_by,created_at,updated_at) VALUES(?,?,?,?,'todo','medium',?,?,?,?,?)""",
                           ("task_" + uuid4().hex, project_id, content["title"], content["description"], row["object_id"],
                            member["member_id"], member["member_id"], now, now))
                count += 1
            self._event(db, project_id, "work_item_saved", "import:" + uuid4().hex,
                        {"member_id": member["member_id"], "imported": count})
            return {"imported": count}

    def templates(self, project_id, account_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            builtins = [{"template_id": "builtin:" + key, "name": value["name"], "task_count": len(value["tasks"]), "builtin": True}
                        for key, value in BUILTIN_TEMPLATES.items()]
            saved = [{"template_id": row["template_id"], "name": row["name"],
                      "task_count": len(json.loads(row["content"])["tasks"]), "builtin": False}
                     for row in db.execute("SELECT * FROM project_templates WHERE project_id=? ORDER BY created_at DESC", (project_id,))]
            return builtins + saved

    def save_template(self, project_id, account_id, name):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id, manage=True)
            tasks = [{key: row[key] for key in ("title", "description", "priority")}
                     for row in db.execute("SELECT * FROM project_work_items WHERE project_id=? ORDER BY created_at", (project_id,))]
            notes = [{key: row[key] for key in ("title", "body", "color", "pinned")}
                     for row in db.execute("SELECT * FROM project_notes WHERE project_id=? ORDER BY created_at", (project_id,))]
            if not tasks and not notes:
                raise ProjectError("请先创建任务或记事，再保存为模板。")
            tid = "tpl_" + uuid4().hex
            db.execute("INSERT INTO project_templates VALUES(?,?,?,?,?,?)",
                       (tid, project_id, name, json.dumps({"tasks": tasks, "notes": notes}, ensure_ascii=False), member["member_id"], time.time()))
            self._event(db, project_id, "template_saved", tid, {"member_id": member["member_id"], "template_id": tid})
            return {"template_id": tid, "name": name}

    def apply_template(self, project_id, account_id, template_id, idempotency_key):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id, manage=True)
            previous = db.execute("SELECT * FROM project_template_applications WHERE project_id=? AND idempotency_key=?",
                                  (project_id, idempotency_key)).fetchone()
            if previous:
                if previous["template_id"] != template_id:
                    raise ProjectError("相同请求编号不能用于不同模板。", 409)
                return json.loads(previous["result"])
            if template_id.startswith("builtin:"):
                spec = BUILTIN_TEMPLATES.get(template_id.removeprefix("builtin:"))
                if spec is None:
                    raise ProjectError("项目模板不存在。", 404)
                content = {"tasks": [{"title": title, "description": "", "priority": "medium"} for title in spec["tasks"]],
                           "notes": [{"title": "项目目标", "body": spec["note"], "color": "white", "pinned": True}]}
            else:
                row = self._owned_row(db, "project_templates", "template_id", project_id, template_id)
                content = json.loads(row["content"])
            now = time.time()
            for task in content["tasks"]:
                db.execute("""INSERT INTO project_work_items
                    (item_id,project_id,title,description,status,priority,created_by,updated_by,created_at,updated_at)
                    VALUES(?,?,?,?,'todo',?,?,?,?,?)""", ("task_" + uuid4().hex, project_id, task["title"], task["description"],
                            task["priority"], member["member_id"], member["member_id"], now, now))
            for note in content["notes"]:
                db.execute("""INSERT INTO project_notes
                    (note_id,project_id,title,body,color,pinned,created_by,updated_by,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""", ("note_" + uuid4().hex, project_id, note["title"], note["body"],
                            note["color"], note["pinned"], member["member_id"], member["member_id"], now, now))
            result = {"tasks": len(content["tasks"]), "notes": len(content["notes"])}
            db.execute("INSERT INTO project_template_applications VALUES(?,?,?,?)",
                       (project_id, idempotency_key, template_id, json.dumps(result)))
            self._event(db, project_id, "template_applied", "template:" + uuid4().hex,
                        {"member_id": member["member_id"], "template_id": template_id})
            if content["notes"]:
                self._queue_wiki(db, project_id, "template_applied")
            return result
