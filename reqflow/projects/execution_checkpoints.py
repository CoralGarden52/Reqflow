"""Logical checkpoints never blindly repeat potentially completed side effects."""
import json
import time

from .models import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_execution_checkpoints (
 execution_id TEXT PRIMARY KEY REFERENCES project_executions,
 payload TEXT NOT NULL, repair_id TEXT, resume_safe INTEGER NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0, release_sha TEXT, updated REAL NOT NULL);
"""


class ExecutionCheckpoints:
    @staticmethod
    def _assert_execution_attempt(db, execution_id, attempt_token):
        if not db.execute("SELECT 1 FROM project_executions WHERE execution_id=? AND status='running' AND attempt_token=?",
                          (execution_id, attempt_token)).fetchone():
            raise ProjectError("execution attempt expired; no further tools may run", 409)

    def assert_execution_attempt(self, execution_id, attempt_token):
        with self.read_connection() as db:
            self._assert_execution_attempt(db, execution_id, attempt_token)

    def save_execution_checkpoint(self, execution_id, payload, attempt_token=None):
        from reqflow.selfrepair.store import redact

        payload = redact(payload)
        with self.connection() as db:
            if attempt_token is not None:
                self._assert_execution_attempt(db, execution_id, attempt_token)
            if not db.execute("SELECT 1 FROM project_executions WHERE execution_id=? AND status='running'", (execution_id,)).fetchone():
                raise ProjectError("execution is no longer running", 409)
            db.execute("""INSERT INTO project_execution_checkpoints(execution_id,payload,repair_id,resume_safe,updated)
                VALUES(?,?,?,?,?) ON CONFLICT(execution_id) DO UPDATE SET payload=excluded.payload,
                repair_id=excluded.repair_id,resume_safe=excluded.resume_safe,updated=excluded.updated""",
                (execution_id, json.dumps(payload, ensure_ascii=False), payload.get("repair_id"),
                 int(payload["resume_safe"]), time.time()))

    def suspend_execution(self, execution_id, repair_id):
        with self.connection() as db:
            cp = db.execute("SELECT repair_id FROM project_execution_checkpoints WHERE execution_id=?", (execution_id,)).fetchone()
            if cp is None or cp[0] != repair_id:
                raise ProjectError("repair does not match execution checkpoint", 409)
            row = db.execute("SELECT project_id FROM project_executions WHERE execution_id=? AND status='running'", (execution_id,)).fetchone()
            if row is None:
                raise ProjectError("execution is no longer running", 409)
            db.execute("UPDATE project_executions SET status='awaiting_repair',error=? WHERE execution_id=?",
                       ("等待源码修复验证：" + repair_id, execution_id))
            self._event(db, row[0], "execution_paused", execution_id + ":paused:" + repair_id,
                        {"execution_id": execution_id, "repair_id": repair_id})

    def resume_repaired_executions(self, repair_id, release_sha, max_attempts=1):
        resumed = []
        with self.connection() as db:
            rows = db.execute("""SELECT e.* FROM project_executions e JOIN project_execution_checkpoints c USING(execution_id)
                WHERE e.status='awaiting_repair' AND c.repair_id=? AND c.resume_safe=1 AND c.attempts<?""",
                (repair_id, max_attempts)).fetchall()
            for row in rows:
                account = db.execute("SELECT account_id FROM members WHERE member_id=?", (row["member_id"],)).fetchone()
                if account is None:
                    continue
                try:
                    _, path, network = self._execution_workspace(db, row["project_id"], account[0])
                except ProjectError:
                    continue
                if path != row["workspace_path"] or network != bool(row["network_access"]):
                    continue
                eid = row["execution_id"]
                db.execute("UPDATE project_execution_checkpoints SET attempts=attempts+1,release_sha=? WHERE execution_id=?", (release_sha, eid))
                db.execute("UPDATE project_executions SET status='queued',error=NULL,finished_at=NULL WHERE execution_id=?", (eid,))
                self._event(db, row["project_id"], "execution_resumed", eid + ":resume:" + release_sha,
                            {"execution_id": eid, "release_sha": release_sha})
                resumed.append(eid)
        return resumed

    def queued_executions(self):
        with self.read_connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM project_executions WHERE status='queued' ORDER BY created_at")]

    def fail_repair_executions(self, repair_id, error):
        with self.read_connection() as db:
            ids = [row[0] for row in db.execute("""SELECT e.execution_id FROM project_executions e
                JOIN project_execution_checkpoints c USING(execution_id)
                WHERE e.status='awaiting_repair' AND c.repair_id=?""", (repair_id,))]
        for eid in ids:
            self.finish_execution(eid, error=error)
        return ids
