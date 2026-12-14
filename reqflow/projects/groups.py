"""Stable public group numbers and authenticated self-service membership."""
import secrets
import time
from uuid import uuid4

from .models import ProjectError


def group_number(db):
    for _ in range(10):
        number = str(10_000_000 + secrets.randbelow(90_000_000))
        if not db.execute("SELECT 1 FROM projects WHERE group_code=?", (number,)).fetchone():
            return number
    raise ProjectError("暂时无法分配群号，请重试。", 503)


class GroupStore:
    @staticmethod
    def _migrate_groups(db):
        if "group_code" not in {row[1] for row in db.execute("PRAGMA table_info(projects)")}:
            db.execute("ALTER TABLE projects ADD COLUMN group_code TEXT")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS project_group_code ON projects(group_code)")
        for row in db.execute("SELECT project_id FROM projects WHERE group_code IS NULL").fetchall():
            db.execute("UPDATE projects SET group_code=? WHERE project_id=?", (group_number(db), row[0]))

    def join_group(self, account_id, code, job_title=""):
        with self.connection() as db:
            project = db.execute("SELECT * FROM projects WHERE group_code=? AND channel!='archived'", (code,)).fetchone()
            if project is None:
                raise ProjectError("群号不存在，请检查后重试。", 404)
            member = db.execute("SELECT * FROM members WHERE project_id=? AND account_id=? ORDER BY active DESC",
                                (project["project_id"], account_id)).fetchone()
            if member and not member["active"]:
                raise ProjectError("你已被移出此群，请联系管理员重新邀请。", 403)
            if member is None:
                member_id = "mem_" + uuid4().hex
                db.execute("INSERT INTO members(member_id,project_id,display_name,role,account_id,job_title) VALUES(?,?,?,'member',?,?)",
                           (member_id, project["project_id"], account_id, account_id, str(job_title or "").strip()[:60]))
                self._event(db, project["project_id"], "member_joined", "join:" + uuid4().hex,
                            {"member_id": member_id, "joined_at": time.time()})
            pid = project["project_id"]
        return self.detail(pid, account_id)
