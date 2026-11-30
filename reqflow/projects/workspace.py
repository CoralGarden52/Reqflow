"""Directory bindings and durable, explicitly requested project execution."""
import json
import time
from pathlib import Path
from uuid import uuid4

from .models import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_workspaces (
 project_id TEXT PRIMARY KEY REFERENCES projects, path TEXT NOT NULL,
 bound_by TEXT NOT NULL REFERENCES members, updated_at REAL NOT NULL, network_access INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS project_executions (
 execution_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 message_id TEXT NOT NULL UNIQUE REFERENCES inbox(message_id), member_id TEXT NOT NULL REFERENCES members,
 workspace_path TEXT NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL, network_access INTEGER NOT NULL DEFAULT 0,
 result TEXT, error TEXT, agent_id TEXT, native_run_id TEXT,
 created_at REAL NOT NULL, finished_at REAL);
CREATE TABLE IF NOT EXISTS project_execution_tools (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, execution_id TEXT NOT NULL REFERENCES project_executions,
 payload TEXT NOT NULL, created_at REAL NOT NULL);
"""


def directory(path):
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        raise ProjectError("项目目录必须是绝对路径。")
    try:
        candidate = candidate.resolve(strict=True)
    except OSError as exc:
        raise ProjectError("项目目录不存在或无法访问。") from exc
    if not candidate.is_dir() or candidate.parent == candidate:
        raise ProjectError("请选择具体的项目文件夹。")
    return str(candidate)


class WorkspaceStore:
    def workspace_for_run(self, run_id, expected):
        with self.connection() as db:
            run = db.execute("SELECT project_id,member_id FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                raise ProjectError("项目运行不存在。", 404)
            self.require_open(db, run["project_id"])
            if not db.execute("SELECT 1 FROM members WHERE member_id=? AND project_id=? AND active=1",
                              (run["member_id"], run["project_id"])).fetchone():
                raise ProjectError("项目读取权限已撤销。", 403)
            row = db.execute("SELECT path,updated_at FROM project_workspaces WHERE project_id=?", (run["project_id"],)).fetchone()
            if row is None or dict(row) != expected:
                raise ProjectError("绑定项目目录已变化，请重新提问。", 409)
            if directory(row["path"]) != row["path"]:
                raise ProjectError("项目目录实际位置已变化，请重新绑定。", 409)
            return row["path"]

    @staticmethod
    def _migrate_workspaces(db):
        db.executescript(SCHEMA)
        for table in ("project_workspaces", "project_executions"):
            if "network_access" not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
                db.execute(f"ALTER TABLE {table} ADD COLUMN network_access INTEGER NOT NULL DEFAULT 0")

    def bind_workspace(self, project_id, account_id, path, network_access=False):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id, manage=True)
            resolved = directory(path) if path is not None else None
            if db.execute("SELECT 1 FROM project_executions WHERE project_id=? AND status IN ('queued','running')",
                          (project_id,)).fetchone():
                raise ProjectError("项目执行期间不能更换或解除目录。", 409)
            if resolved is None:
                db.execute("DELETE FROM project_workspaces WHERE project_id=?", (project_id,))
            else:
                db.execute("""INSERT OR REPLACE INTO project_workspaces
                    (project_id,path,bound_by,updated_at,network_access) VALUES(?,?,?,?,?)""",
                           (project_id, resolved, member["member_id"], time.time(), int(network_access)))
            self._event(db, project_id, "workspace_changed", "workspace:" + uuid4().hex,
                        {"path": resolved, "network_access": network_access, "member_id": member["member_id"]})
        return self.detail(project_id, account_id)

    def _execution_workspace(self, db, project_id, account_id):
        member = self.require_member(db, project_id, account_id, manage=True)
        self.require_channel(db, project_id, "reqflow")
        workspace = db.execute("SELECT path,network_access FROM project_workspaces WHERE project_id=?", (project_id,)).fetchone()
        if workspace is None:
            raise ProjectError("请先绑定项目目录，再发起修改。", 409)
        resolved = directory(workspace["path"])
        if resolved != workspace["path"]:
            raise ProjectError("项目目录实际位置已变化，请重新绑定。", 409)
        return member, resolved, bool(workspace["network_access"])

    def _insert_execution(self, db, project_id, account_id, message_id, request):
        member, path, network = self._execution_workspace(db, project_id, account_id)
        eid = "exec_" + uuid4().hex
        db.execute("""INSERT INTO project_executions
            (execution_id,project_id,message_id,member_id,workspace_path,request,status,created_at,network_access)
            VALUES(?,?,?,?,?,?,'queued',?,?)""", (eid, project_id, message_id, member["member_id"], path, request, time.time(), int(network)))
        self._event(db, project_id, "execution_requested", eid, {"execution_id": eid, "message_id": message_id, "path": path})
        return dict(db.execute("SELECT * FROM project_executions WHERE execution_id=?", (eid,)).fetchone())

    def executions(self, project_id, account_id):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            rows = [dict(r) for r in db.execute("SELECT * FROM project_executions WHERE project_id=? ORDER BY created_at DESC LIMIT 50",
                                               (project_id,))]
            for row in rows:
                row["tools"] = [json.loads(r[0]) for r in db.execute(
                    "SELECT payload FROM project_execution_tools WHERE execution_id=? ORDER BY seq", (row["execution_id"],))]
            return rows

    def begin_execution(self, execution_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM project_executions WHERE execution_id=? AND status='queued'", (execution_id,)).fetchone()
            if row is None:
                return None
            account = db.execute("SELECT account_id FROM members WHERE member_id=?", (row["member_id"],)).fetchone()[0]
            _, path, network = self._execution_workspace(db, row["project_id"], account)
            if path != row["workspace_path"] or network != bool(row["network_access"]):
                raise ProjectError("执行请求的项目目录已变化，请重新发起。", 409)
            db.execute("UPDATE project_executions SET status='running' WHERE execution_id=?", (execution_id,))
            context = dict(row)
            context["messages"] = [dict(r) for r in db.execute("""SELECT sender_name,content FROM
                (SELECT seq,sender_name,content FROM inbox WHERE project_id=? AND seq<=(SELECT seq FROM inbox WHERE message_id=?)
                 ORDER BY seq DESC LIMIT 50) ORDER BY seq""", (row["project_id"], row["message_id"]))]
            context["state"] = self._state(db, row["project_id"])
            self._event(db, row["project_id"], "execution_started", execution_id + ":started", {"execution_id": execution_id})
            return context

    def execution_tool(self, execution_id, payload):
        with self.connection() as db:
            row = db.execute("SELECT project_id FROM project_executions WHERE execution_id=? AND status='running'", (execution_id,)).fetchone()
            if row is None:
                return
            db.execute("INSERT INTO project_execution_tools(execution_id,payload,created_at) VALUES(?,?,?)",
                       (execution_id, json.dumps(payload, ensure_ascii=False), time.time()))
            self._event(db, row["project_id"], "execution_tool", "tool:" + uuid4().hex,
                        {"execution_id": execution_id, **payload})

    def link_execution(self, execution_id, agent_id, native_run_id):
        with self.connection() as db:
            db.execute("UPDATE project_executions SET agent_id=?,native_run_id=? WHERE execution_id=?",
                       (agent_id, native_run_id, execution_id))

    def finish_execution(self, execution_id, result=None, error=None):
        with self.connection() as db:
            row = db.execute("SELECT * FROM project_executions WHERE execution_id=? AND status IN ('queued','running')", (execution_id,)).fetchone()
            if row is None:
                return
            status = "failed" if error else "succeeded"
            db.execute("UPDATE project_executions SET status=?,result=?,error=?,finished_at=? WHERE execution_id=?",
                       (status, result, error, time.time(), execution_id))
            body = "项目执行失败：" + error if error else result
            self._queue_delivery(db, row["project_id"], "execution:" + execution_id, "reqflow",
                                 {"project_id": row["project_id"]}, body)
            self._event(db, row["project_id"], "execution_finished", execution_id + ":finished",
                        {"execution_id": execution_id, "status": status})

    def recover_executions(self):
        with self.connection() as db:
            running = [r[0] for r in db.execute("SELECT execution_id FROM project_executions WHERE status='running'")]
            queued = [dict(r) for r in db.execute("SELECT * FROM project_executions WHERE status='queued' ORDER BY created_at")]
        for eid in running:
            self.finish_execution(eid, error="服务在项目执行期间中断，文件可能已部分修改，请检查执行记录后重新发起。")
        return queued
