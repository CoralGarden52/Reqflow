"""Database-backed dispatch outbox, renewable worker leases and fenced writes."""
import asyncio
import hashlib
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from uuid import uuid4

from .models import ProjectError

CURRENT_LEASE = ContextVar("project_worker_lease", default=None)
SOURCES = {
    "governance": ("runs", "run_id", "queued", "running"),
    "document": ("project_documents", "document_id", "pending", "processing"),
    "wiki": ("project_wiki_jobs", "job_id", "pending", "running"),
    "query": ("project_wiki_queries", "query_id", "pending", "running"),
    "notification": ("project_outbox", "outbox_id", "pending", "sending"),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS project_worker_jobs (
 job_id TEXT PRIMARY KEY, kind TEXT NOT NULL, source_id TEXT NOT NULL,
 project_id TEXT NOT NULL REFERENCES projects, generation TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending', available_at REAL NOT NULL,
 published_at REAL, owner TEXT, lease_until REAL, attempts INTEGER NOT NULL DEFAULT 0,
 error TEXT, created_at REAL NOT NULL, started_at REAL, finished_at REAL,
 UNIQUE(kind,source_id,generation));
CREATE INDEX IF NOT EXISTS project_jobs_dispatch ON project_worker_jobs(status,available_at,published_at);
CREATE TABLE IF NOT EXISTS project_worker_locks (
 resource TEXT PRIMARY KEY, owner TEXT NOT NULL, lease_until REAL NOT NULL);
"""


class WorkerJobs:
    def __init__(self, store, lease_seconds=90):
        self.store = store
        self.lease_seconds = lease_seconds

    @staticmethod
    def generation(kind, row):
        if kind == "governance":
            return str(row["attempt"])
        if kind == "document":
            return repr(row["updated_at"])
        if kind == "notification":
            return f"{row['attempts']}:{row['next_attempt_at']}"
        return "0"

    def discover(self):
        now = time.time()
        with self.store.connection() as db:
            self.store._expire_deliveries(db, now)
            for kind, (table, column, pending, _) in SOURCES.items():
                alias = "j" if kind == "wiki" else table
                unclaimed = f"""NOT EXISTS(SELECT 1 FROM project_worker_jobs dispatch
                    WHERE dispatch.kind=? AND dispatch.source_id={alias}.{column}
                    AND dispatch.status IN ('pending','published','running'))"""
                if kind == "notification":
                    rows = db.execute(f"""SELECT * FROM project_outbox WHERE attempts<5 AND
                        ((status IN ('pending','queued') AND next_attempt_at<=?)
                         OR (status='sending' AND lease_until<=?)) AND {unclaimed}
                        ORDER BY created_at LIMIT 100""", (now, now, kind))
                elif kind == "wiki":
                    rows = db.execute(f"""SELECT * FROM project_wiki_jobs j WHERE status='pending'
                        AND NOT EXISTS(SELECT 1 FROM project_documents d WHERE d.project_id=j.project_id
                            AND d.status IN ('pending','processing'))
                        AND (reason!='chat_message' OR NOT EXISTS(SELECT 1 FROM inbox i
                            WHERE i.project_id=j.project_id AND i.received_at>?)) AND {unclaimed}
                        ORDER BY created_at LIMIT 100""", (now - 5, kind))
                else:
                    rows = db.execute(f"SELECT * FROM {table} WHERE status=? AND {unclaimed} ORDER BY created_at LIMIT 100", (pending, kind))
                for row in list(rows):
                    source_id, generation = row[column], self.generation(kind, row)
                    job_id = hashlib.sha256(f"{kind}:{source_id}:{generation}".encode()).hexdigest()
                    db.execute("""INSERT INTO project_worker_jobs
                        (job_id,kind,source_id,project_id,generation,available_at,created_at)
                        SELECT ?,?,?,?,?,?,? WHERE NOT EXISTS(SELECT 1 FROM project_worker_jobs
                            WHERE kind=? AND source_id=? AND status IN ('pending','published','running'))
                        ON CONFLICT(kind,source_id,generation) DO UPDATE SET status='pending',attempts=0,
                            available_at=excluded.available_at,published_at=NULL,error=NULL,finished_at=NULL
                        WHERE project_worker_jobs.status='dead'""",
                        (job_id, kind, source_id, row["project_id"], generation, now, now, kind, source_id))

    def publishable(self):
        now = time.time()
        with self.store.read_connection() as db:
            return [dict(row) for row in db.execute("""SELECT * FROM project_worker_jobs
                WHERE status IN ('pending','published') AND available_at<=?
                AND (published_at IS NULL OR published_at<?) ORDER BY created_at LIMIT 100""", (now, now - 30))]

    def published(self, job_id):
        with self.store.connection() as db:
            db.execute("""UPDATE project_worker_jobs SET status='published',published_at=?
                WHERE job_id=? AND status IN ('pending','published') AND available_at<=?""", (time.time(), job_id, time.time()))

    @staticmethod
    def resource(job):
        prefix = "notification" if job["kind"] == "notification" else "project"
        return None if job["kind"] == "document" else f"{prefix}:{job['project_id']}"

    def claim(self, job_id, kinds):
        now, owner = time.time(), uuid4().hex
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM project_worker_jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None or row["kind"] not in kinds:
                raise ProjectError("Unknown worker task or wrong queue", 400)
            job = dict(row)
            if job["status"] not in ("pending", "published") or job["available_at"] > now:
                return None
            table, column, pending, _ = SOURCES[job["kind"]]
            source = db.execute(f"SELECT * FROM {table} WHERE {column}=?", (job["source_id"],)).fetchone()
            allowed = ("pending", "queued", "sending") if job["kind"] == "notification" else (pending,)
            if source is None or source["status"] not in allowed or (
                    not job["attempts"] and self.generation(job["kind"], source) != job["generation"]):
                db.execute("UPDATE project_worker_jobs SET status='done',finished_at=? WHERE job_id=?", (now, job_id))
                return None
            resource = self.resource(job)
            ordered = job["kind"] in ("governance", "notification")
            older = ordered and db.execute(f"""SELECT 1 FROM {table} WHERE project_id=?
                AND status IN (?,?) AND (created_at, rowid)<(?,(SELECT rowid FROM {table} WHERE {column}=?)) LIMIT 1""",
                (job["project_id"], pending, SOURCES[job["kind"]][3], source["created_at"], job["source_id"])).fetchone()
            acquired = True
            if resource and not older:
                acquired = db.execute("""INSERT INTO project_worker_locks VALUES(?,?,?)
                    ON CONFLICT(resource) DO UPDATE SET owner=excluded.owner,lease_until=excluded.lease_until
                    WHERE project_worker_locks.lease_until<=?""", (resource, owner, now + self.lease_seconds, now)).rowcount == 1
            if older or not acquired:
                db.execute("""UPDATE project_worker_jobs SET status='pending',published_at=NULL,available_at=?
                    WHERE job_id=?""", (now + .5, job_id))
                return None
            db.execute("""UPDATE project_worker_jobs SET status='running',owner=?,lease_until=?,
                attempts=attempts+1,started_at=? WHERE job_id=?""", (owner, now + self.lease_seconds, now, job_id))
            return {**job, "owner": owner, "resource": resource, "source": dict(source)}

    def renew(self, job):
        now = time.time()
        with self.store.connection() as db:
            updated = db.execute("""UPDATE project_worker_jobs SET lease_until=?
                WHERE job_id=? AND owner=? AND status='running' AND lease_until>?""",
                (now + self.lease_seconds, job["job_id"], job["owner"], now)).rowcount
            if updated and job["resource"]:
                db.execute("UPDATE project_worker_locks SET lease_until=? WHERE resource=? AND owner=?",
                           (now + self.lease_seconds, job["resource"], job["owner"]))
            return bool(updated)

    def finish(self, job, error=None):
        now = time.time()
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM project_worker_jobs WHERE job_id=? AND owner=? AND status='running'",
                             (job["job_id"], job["owner"])).fetchone()
            if row is None:
                return
            table, column, pending, _ = SOURCES[job["kind"]]
            source = db.execute(f"SELECT * FROM {table} WHERE {column}=?", (job["source_id"],)).fetchone()
            waiting = not error and source is not None and source["status"] == pending
            if error:
                self.reset_source(db, job)
            status = "dead" if error and row["attempts"] >= 5 else "pending" if error or waiting else "done"
            next_at = now + min(60, 2 ** row["attempts"]) if error else now + .5 if waiting else now
            if waiting and job["kind"] == "notification":
                next_at = max(next_at, source["next_attempt_at"])
            if status == "dead":
                error_column = "last_error" if job["kind"] == "notification" else "error"
                failed = "dead" if job["kind"] == "notification" else "failed"
                finished = "updated_at" if job["kind"] == "document" else "sent_at" if job["kind"] == "notification" else "finished_at"
                db.execute(f"UPDATE {table} SET status=?,{error_column}=?,{finished}=? WHERE {column}=?",
                           (failed, error, None if job["kind"] == "notification" else now, job["source_id"]))
                if job["kind"] == "notification":
                    db.execute("UPDATE runs SET delivery_status='failed',delivery_error=? WHERE run_id=?", (error, source["run_id"]))
                self.store._event(db, job["project_id"], "worker_task_dead", "worker-dead:" + job["job_id"],
                                  {"kind": job["kind"], "error": error})
            db.execute("""UPDATE project_worker_jobs SET status=?,error=?,owner=NULL,lease_until=NULL,
                available_at=?,published_at=NULL,finished_at=? WHERE job_id=?""",
                (status, error, next_at, now, job["job_id"]))
            if job["resource"]:
                db.execute("DELETE FROM project_worker_locks WHERE resource=? AND owner=?", (job["resource"], job["owner"]))
            return status

    @staticmethod
    def reset_source(db, job):
        table, column, pending, running = SOURCES[job["kind"]]
        if job["kind"] == "wiki" and db.execute("SELECT 1 FROM project_wiki_jobs WHERE project_id=? AND status='pending' AND job_id<>?",
                                                  (job["project_id"], job["source_id"])).fetchone():
            pending = "interrupted"
        db.execute(f"UPDATE {table} SET status=? WHERE {column}=? AND status=?", (pending, job["source_id"], running))
        if job["kind"] == "notification":
            db.execute("""UPDATE project_outbox SET status=CASE WHEN attempts>=5 THEN 'dead' ELSE status END,
                last_error=CASE WHEN attempts>=5 THEN coalesce(last_error,'Delivery lease expired') ELSE last_error END,
                lease_token=NULL,lease_until=NULL WHERE outbox_id=?""", (job["source_id"],))
            db.execute("""UPDATE runs SET delivery_status='failed',delivery_error='Delivery lease expired'
                WHERE run_id IN (SELECT run_id FROM project_outbox WHERE outbox_id=? AND status='dead')""", (job["source_id"],))
        if job["kind"] == "governance":
            db.execute("UPDATE agent_calls SET status='failed',error='Worker interrupted' WHERE run_id=? AND status='running'", (job["source_id"],))

    def recover_expired(self):
        now = time.time()
        with self.store.connection() as db:
            expired = list(db.execute("SELECT * FROM project_worker_jobs WHERE status='running' AND lease_until<=?", (now,)))
            for job in expired:
                self.reset_source(db, job)
                db.execute("""UPDATE project_worker_jobs SET status='pending',owner=NULL,lease_until=NULL,
                    published_at=NULL,available_at=?,error='Worker lease expired' WHERE job_id=?""", (now, job["job_id"]))
                db.execute("DELETE FROM project_worker_locks WHERE owner=?", (job["owner"],))
            db.execute("DELETE FROM project_worker_locks WHERE lease_until<=?", (now,))
        return len(expired)

    def snapshot(self):
        with self.store.read_connection() as db:
            return [dict(row) for row in db.execute("""SELECT kind,status,count(*) AS count,
                avg((started_at-created_at)*1000) AS average_queue_ms FROM project_worker_jobs GROUP BY kind,status""")]

    def acquire_resource(self, resource, owner):
        now = time.time()
        with self.store.connection() as db:
            return db.execute("""INSERT INTO project_worker_locks VALUES(?,?,?)
                ON CONFLICT(resource) DO UPDATE SET owner=excluded.owner,lease_until=excluded.lease_until
                WHERE project_worker_locks.lease_until<=?""", (resource, owner, now + self.lease_seconds, now)).rowcount == 1

    def renew_resource(self, resource, owner):
        now = time.time()
        with self.store.connection() as db:
            return db.execute("UPDATE project_worker_locks SET lease_until=? WHERE resource=? AND owner=? AND lease_until>?",
                              (now + self.lease_seconds, resource, owner, now)).rowcount == 1

    def release_resource(self, resource, owner):
        with self.store.connection() as db:
            db.execute("DELETE FROM project_worker_locks WHERE resource=? AND owner=?", (resource, owner))

    @asynccontextmanager
    async def project_resource(self, project_id):
        resource, owner = f"project:{project_id}", uuid4().hex
        while not await asyncio.to_thread(self.acquire_resource, resource, owner):
            await asyncio.sleep(.1)
        parent = asyncio.current_task()

        async def heartbeat():
            while True:
                await asyncio.sleep(self.lease_seconds / 3)
                if not await asyncio.to_thread(self.renew_resource, resource, owner):
                    parent.cancel()
                    return

        renewal = asyncio.create_task(heartbeat())
        token = CURRENT_LEASE.set(("resource:" + resource, owner))
        try:
            yield
        finally:
            CURRENT_LEASE.reset(token)
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
            await asyncio.to_thread(self.release_resource, resource, owner)
