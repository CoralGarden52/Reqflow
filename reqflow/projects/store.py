"""SQLite source of truth. Business state changes only in review()."""
import hashlib
import json
import re
import shutil
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from .approvals import SCHEMA as APPROVAL_SCHEMA
from .approvals import ApprovalStore
from .channels import ChannelStore
from .chat import ChatStore
from .collaboration import SCHEMA as COLLABORATION_SCHEMA
from .collaboration import CollaborationStore
from .communication import SCHEMA as COMMUNICATION_SCHEMA
from .communication import CommunicationStore
from .document_collaboration_store import SCHEMA as DOCUMENT_COLLABORATION_SCHEMA
from .document_collaboration_store import DocumentCollaborationStore
from .document_pages import SCHEMA as DOCUMENT_PAGES_SCHEMA
from .document_pages import DocumentPageStore
from .execution_checkpoints import ExecutionCheckpoints
from .groups import GroupStore
from .jobs import CURRENT_LEASE
from .jobs import SCHEMA as WORKER_SCHEMA
from .journal import SCHEMA as JOURNAL_SCHEMA
from .journal import JournalStore
from .library import SCHEMA as LIBRARY_SCHEMA
from .library import LibraryStore
from .models import ProjectError, Proposal
from .updates import ProjectUpdates
from .wiki import WikiStore
from .wiki_knowledge import SCHEMA as WIKI_KNOWLEDGE_SCHEMA
from .wiki_knowledge import WikiKnowledgeStore
from .work_plans import SCHEMA as WORK_PLAN_SCHEMA
from .work_plans import WorkPlanStore
from .workspace import WorkspaceStore


def uid(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


SCHEMA = """
CREATE TABLE IF NOT EXISTS project_runtime_meta (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), namespace TEXT NOT NULL, revision INTEGER NOT NULL);
INSERT OR IGNORE INTO project_runtime_meta VALUES(1,lower(hex(randomblob(16))),0);
CREATE TABLE IF NOT EXISTS projects (
 project_id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
 state_version INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS members (
 member_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 display_name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('owner','manager','member')),
 account_id TEXT, active INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX IF NOT EXISTS member_account ON members(project_id,account_id) WHERE active=1;
CREATE TABLE IF NOT EXISTS identities (
 project_id TEXT NOT NULL REFERENCES projects, member_id TEXT NOT NULL REFERENCES members,
 tenant_key TEXT NOT NULL, external_user_id TEXT NOT NULL,
 PRIMARY KEY(project_id,tenant_key,external_user_id));
CREATE TABLE IF NOT EXISTS bindings (
 binding_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 tenant_key TEXT NOT NULL, channel_id TEXT NOT NULL, active INTEGER NOT NULL, bound_at REAL NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS bound_project ON bindings(project_id) WHERE active=1;
CREATE UNIQUE INDEX IF NOT EXISTS bound_chat ON bindings(tenant_key,channel_id) WHERE active=1;
CREATE TABLE IF NOT EXISTS inbox (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL UNIQUE,
 project_id TEXT NOT NULL REFERENCES projects, binding_id TEXT NOT NULL REFERENCES bindings,
 tenant_key TEXT NOT NULL, channel_id TEXT NOT NULL, external_message_id TEXT NOT NULL,
 sender_id TEXT NOT NULL, sender_name TEXT NOT NULL, member_id TEXT REFERENCES members,
 content TEXT NOT NULL, timestamp REAL NOT NULL, received_at REAL NOT NULL,
 trigger_kind TEXT NOT NULL, metadata TEXT NOT NULL,
 UNIQUE(tenant_key,channel_id,external_message_id));
CREATE INDEX IF NOT EXISTS inbox_project ON inbox(project_id,seq);
CREATE TABLE IF NOT EXISTS runs (
 run_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 trigger_key TEXT NOT NULL, member_id TEXT NOT NULL REFERENCES members, request TEXT NOT NULL,
 cutoff INTEGER NOT NULL, status TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
 context TEXT, result TEXT, error TEXT, delivery_status TEXT, delivery_error TEXT,
 created_at REAL NOT NULL, finished_at REAL, UNIQUE(project_id,trigger_key));
CREATE TABLE IF NOT EXISTS agent_calls (
 call_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, role TEXT NOT NULL,
 status TEXT NOT NULL, input TEXT NOT NULL, output TEXT, error TEXT,
 started_at REAL NOT NULL, elapsed REAL);
CREATE TABLE IF NOT EXISTS discussion_memory (
 project_id TEXT PRIMARY KEY REFERENCES projects, cursor INTEGER NOT NULL, summary TEXT NOT NULL,
 source_refs TEXT NOT NULL, version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS change_sets (
 change_set_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 run_id TEXT NOT NULL UNIQUE REFERENCES runs, status TEXT NOT NULL, base_version INTEGER NOT NULL,
 snapshot TEXT NOT NULL, snapshot_hash TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS state_objects (
 object_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 kind TEXT NOT NULL, content TEXT NOT NULL, source_refs TEXT NOT NULL,
 version INTEGER NOT NULL, change_set_id TEXT NOT NULL REFERENCES change_sets);
CREATE TABLE IF NOT EXISTS reviews (
 change_set_id TEXT PRIMARY KEY REFERENCES change_sets, member_id TEXT NOT NULL REFERENCES members,
 decision TEXT NOT NULL, comment TEXT NOT NULL, snapshot_hash TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS history (
 history_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 change_set_id TEXT NOT NULL REFERENCES change_sets, object_id TEXT NOT NULL,
 kind TEXT NOT NULL, operation TEXT NOT NULL, before_content TEXT, after_content TEXT,
 source_refs TEXT NOT NULL, approved_by TEXT NOT NULL REFERENCES members, created_at REAL NOT NULL);
"""


class ProjectStore(GroupStore, ApprovalStore, ChannelStore, ChatStore, JournalStore, CommunicationStore, WorkspaceStore,
                    CollaborationStore, LibraryStore, WikiStore, WikiKnowledgeStore, WorkPlanStore, ExecutionCheckpoints,
                    DocumentPageStore, DocumentCollaborationStore):
    def __init__(self, path: str | Path):
        from .agent_runtime import ProjectAgentRuntime

        self.path = Path(path)
        self.agent_runtime = ProjectAgentRuntime(self.path)
        self.library_lock = threading.Lock()
        self.updates = ProjectUpdates()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.execute("PRAGMA journal_mode=WAL")
        with self.connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 8:
                raise RuntimeError("Project database was created by a newer ReqFlow version")
            db.executescript(SCHEMA)
            db.executescript(JOURNAL_SCHEMA)
            db.executescript(WORKER_SCHEMA)
            db.executescript(COMMUNICATION_SCHEMA)
            db.executescript(COLLABORATION_SCHEMA)
            db.executescript(WORK_PLAN_SCHEMA)
            db.executescript(LIBRARY_SCHEMA)
            db.executescript(DOCUMENT_PAGES_SCHEMA)
            db.executescript(DOCUMENT_COLLABORATION_SCHEMA)
            self._migrate_document_collaboration(db)
            db.executescript(WIKI_KNOWLEDGE_SCHEMA)
            db.executescript(APPROVAL_SCHEMA)
            self._migrate_wiki(db)
            self._migrate_workspaces(db)
            columns = {r[1] for r in db.execute("PRAGMA table_info(agent_calls)")}
            for column in ("native_agent_id", "native_run_id"):
                if column not in columns:
                    db.execute(f"ALTER TABLE agent_calls ADD COLUMN {column} TEXT")
            self._migrate_chat(db)
            db.execute("BEGIN IMMEDIATE")
            if "job_title" not in {r[1] for r in db.execute("PRAGMA table_info(members)")}:
                db.execute("ALTER TABLE members ADD COLUMN job_title TEXT NOT NULL DEFAULT ''")
            self._migrate_groups(db)
            self._migrate_channels(db)
            db.execute("PRAGMA user_version=8")
            if version < 7:
                for project in db.execute("SELECT project_id FROM projects WHERE channel='reqflow'").fetchall():
                    if self._library_sources(db, project["project_id"]):
                        self._queue_wiki(db, project["project_id"], "knowledge_upgrade")

    @staticmethod
    def _migrate_document_collaboration(db):
        page_columns = {row[1] for row in db.execute("PRAGMA table_info(project_document_pages)")}
        for name, declaration in (("collaboration_initialized", "INTEGER NOT NULL DEFAULT 0"),
                                  ("parent_page_id", "TEXT"), ("sort_order", "REAL NOT NULL DEFAULT 0")):
            if name not in page_columns:
                db.execute(f"ALTER TABLE project_document_pages ADD COLUMN {name} {declaration}")
        comment_columns = {row[1] for row in db.execute("PRAGMA table_info(project_document_comments)")}
        for name in ("anchor_from", "anchor_to"):
            if name not in comment_columns:
                db.execute(f"ALTER TABLE project_document_comments ADD COLUMN {name} TEXT")

    @contextmanager
    def connection(self, *, readonly=False):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if readonly:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
            lease = CURRENT_LEASE.get()
            if lease is not None and not readonly:
                if lease[0].startswith("resource:"):
                    active = db.execute("SELECT 1 FROM project_worker_locks WHERE resource=? AND owner=? AND lease_until>?",
                                        (lease[0].removeprefix("resource:"), lease[1], time.time())).fetchone()
                else:
                    active = db.execute("""SELECT 1 FROM project_worker_jobs WHERE job_id=? AND owner=?
                        AND status='running' AND lease_until>?""", (*lease, time.time())).fetchone()
                if active is None:
                    raise ProjectError("Worker lease expired; stale write refused", 409)
            yield db
            changed = bool(db.total_changes)
            if changed:
                db.execute("UPDATE project_runtime_meta SET revision=revision+1 WHERE singleton=1")
            db.commit()
            if changed:
                self.updates.publish()
        except sqlite3.IntegrityError as e:
            db.rollback()
            raise ProjectError("成员身份、账户或渠道会话已存在，请检查后重试。", 409) from e
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def read_connection(self):
        return self.connection(readonly=True)

    def cache_stamp(self):
        with self.read_connection() as db:
            row = db.execute("SELECT namespace,revision FROM project_runtime_meta WHERE singleton=1").fetchone()
            return row["namespace"], row["revision"]

    @staticmethod
    def require_member(db, project_id, account_id, manage=False):
        row = db.execute("SELECT * FROM members WHERE project_id=? AND account_id=? AND active=1",
                         (project_id, account_id)).fetchone()
        if not row or (manage and row["role"] not in ("owner", "manager")):
            raise ProjectError("没有此项目的访问或管理权限。", 403)
        if manage:
            ChannelStore.require_open(db, project_id)
        return dict(row)

    def create_project(self, account_id, name, description=""):
        with self.connection() as db:
            project_id = self._new_context(db, account_id, name, description, "reqflow")
        return self.detail(project_id, account_id)

    def rename_project(self, project_id, account_id, name):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id, manage=True)
            previous = db.execute("SELECT name FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
            db.execute("UPDATE projects SET name=? WHERE project_id=?", (name, project_id))
            self._event(db, project_id, "project_renamed", uid("rename"),
                        {"previous_name": previous, "name": name, "member_id": member["member_id"]})
        return self.detail(project_id, account_id)

    @staticmethod
    def _assert_deletable(db, project_id, account_id):
        member = ProjectStore.require_member(db, project_id, account_id, manage=True)
        ChannelStore.require_channel(db, project_id, "reqflow")
        now = time.time()
        busy = db.execute(
            "SELECT 1 FROM project_worker_jobs WHERE project_id=? AND status='running' AND lease_until>? LIMIT 1",
            (project_id, now),
        ).fetchone()
        if busy is None:
            busy = db.execute(
                "SELECT 1 FROM project_worker_locks WHERE resource=? AND lease_until>? LIMIT 1",
                (f"project:{project_id}", now),
            ).fetchone()
        if busy is not None:
            raise ProjectError("当前站内群仍有后台任务正在运行，请稍后再试。", 409)
        return member

    def authorize_delete(self, project_id, account_id):
        with self.read_connection() as db:
            self._assert_deletable(db, project_id, account_id)
            run_ids = [row[0] for row in db.execute(
                "SELECT run_id FROM runs WHERE project_id=? AND status IN ('queued','running')", (project_id,))]
            execution_ids = [row[0] for row in db.execute(
                "SELECT execution_id FROM project_executions WHERE project_id=? AND status IN ('queued','running')",
                (project_id,))]
            document_ids = [row[0] for row in db.execute(
                "SELECT document_id FROM project_documents WHERE project_id=? AND status IN ('pending','processing')",
                (project_id,))]
            query_ids = [row[0] for row in db.execute(
                "SELECT query_id FROM project_wiki_queries WHERE project_id=? AND status IN ('pending','running')",
                (project_id,))]
            return {"run_ids": run_ids, "execution_ids": execution_ids,
                    "document_ids": document_ids, "query_ids": query_ids}

    def delete_project(self, project_id, account_id):
        with self.connection() as db:
            self._assert_deletable(db, project_id, account_id)
            connections = db.execute(
                "SELECT connection_id,project_a,project_b,status FROM project_connections WHERE project_a=? OR project_b=?",
                (project_id, project_id),
            ).fetchall()
            for conn in connections:
                other = conn["project_b"] if conn["project_a"] == project_id else conn["project_a"]
                if conn["status"] in ("pending", "active"):
                    self._event(db, other, "connection_revoked", f"connection:{conn['connection_id']}:deleted",
                                {"connection_id": conn["connection_id"], "deleted_project_id": project_id})
            page_filter = "page_id IN (SELECT page_id FROM project_document_pages WHERE project_id=?)"
            exec_filter = "execution_id IN (SELECT execution_id FROM project_executions WHERE project_id=?)"
            db.execute(f"DELETE FROM project_execution_checkpoints WHERE {exec_filter}", (project_id,))
            db.execute(f"DELETE FROM project_execution_tools WHERE {exec_filter}", (project_id,))
            db.execute("DELETE FROM project_executions WHERE project_id=?", (project_id,))
            db.execute(f"DELETE FROM project_document_named_versions WHERE {page_filter}", (project_id,))
            db.execute(f"UPDATE project_document_comments SET parent_id=NULL WHERE {page_filter}", (project_id,))
            db.execute(f"DELETE FROM project_document_comments WHERE {page_filter}", (project_id,))
            db.execute(f"DELETE FROM project_document_acl WHERE {page_filter}", (project_id,))
            db.execute(f"DELETE FROM project_document_public_links WHERE {page_filter}", (project_id,))
            db.execute(f"DELETE FROM project_document_attachments WHERE {page_filter}", (project_id,))
            db.execute("DELETE FROM project_document_notifications WHERE project_id=?", (project_id,))
            db.execute(f"DELETE FROM project_document_suggestions WHERE {page_filter}", (project_id,))
            db.execute(f"DELETE FROM project_document_revisions WHERE {page_filter}", (project_id,))
            db.execute("DELETE FROM project_document_pages WHERE project_id=?", (project_id,))
            db.execute(
                "DELETE FROM project_wiki_tools WHERE job_id IN (SELECT job_id FROM project_wiki_jobs WHERE project_id=?)",
                (project_id,),
            )
            db.execute("DELETE FROM project_wiki_jobs WHERE project_id=?", (project_id,))
            db.execute(
                "DELETE FROM project_wiki_revisions WHERE page_id IN (SELECT page_id FROM project_wiki_pages WHERE project_id=?)",
                (project_id,),
            )
            db.execute("DELETE FROM project_wiki_pages WHERE project_id=?", (project_id,))
            for table in ("project_wiki_settings", "project_wiki_relations", "project_wiki_source_cache",
                          "project_wiki_reviews", "project_wiki_queries", "project_documents", "project_work_plans",
                          "project_work_items", "project_notes", "project_templates", "project_template_applications"):
                db.execute(f"DELETE FROM {table} WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM project_progress_queries WHERE source_project_id=? OR target_project_id=?",
                       (project_id, project_id))
            db.execute("DELETE FROM project_progress_receipts WHERE project_id=? OR source_project_id=?",
                       (project_id, project_id))
            db.execute("DELETE FROM project_connections WHERE project_a=? OR project_b=?", (project_id, project_id))
            db.execute("DELETE FROM project_progress WHERE project_id=?", (project_id,))
            cs_filter = "change_set_id IN (SELECT change_set_id FROM change_sets WHERE project_id=?)"
            db.execute(f"DELETE FROM project_item_reviews WHERE {cs_filter}", (project_id,))
            db.execute(f"DELETE FROM project_item_comments WHERE {cs_filter}", (project_id,))
            db.execute(f"DELETE FROM reviews WHERE {cs_filter}", (project_id,))
            db.execute("DELETE FROM history WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM state_objects WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM change_sets WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM agent_calls WHERE run_id IN (SELECT run_id FROM runs WHERE project_id=?)",
                       (project_id,))
            db.execute("DELETE FROM project_outbox WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM project_events WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM project_chat_messages WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM runs WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM inbox WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM bindings WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM identities WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM project_worker_jobs WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM project_worker_locks WHERE resource=?", (f"project:{project_id}",))
            db.execute("DELETE FROM project_workspaces WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM discussion_memory WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM members WHERE project_id=?", (project_id,))
            db.execute("DELETE FROM projects WHERE project_id=?", (project_id,))
        if re.fullmatch(r"prj_[a-f0-9]{32}", project_id):
            shutil.rmtree(self.library_root(project_id), ignore_errors=True)
            shutil.rmtree(self.agent_runtime.root / project_id, ignore_errors=True)
        return {"deleted": True, "project_id": project_id}

    def list_projects(self, account_id, channel=None):
        with self.read_connection() as db:
            return [dict(r) for r in db.execute("""SELECT p.*,m.role,
                (SELECT count(*) FROM inbox i WHERE i.project_id=p.project_id) AS message_count,
                (SELECT count(*) FROM change_sets c WHERE c.project_id=p.project_id AND c.status='pending_review') AS pending_count
                FROM projects p JOIN members m ON m.project_id=p.project_id
                WHERE m.account_id=? AND m.active=1 AND (? IS NULL OR p.channel=?) ORDER BY p.created_at DESC""", (account_id, channel, channel))]

    def detail(self, project_id, account_id):
        with self.read_connection() as db:
            member = self.require_member(db, project_id, account_id)
            project = dict(db.execute("SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone())
            project["role"] = member["role"]
            project["members"] = [dict(r) for r in db.execute("SELECT * FROM members WHERE project_id=?", (project_id,))]
            project["identities"] = [dict(r) for r in db.execute("SELECT * FROM identities WHERE project_id=?", (project_id,))]
            binding = db.execute("SELECT * FROM bindings WHERE project_id=? AND active=1 AND channel='feishu'", (project_id,)).fetchone()
            project["external_chat"] = {k: binding[k] for k in ("tenant_key", "channel_id")} if binding else None
            memory = db.execute("SELECT cursor,summary,version FROM discussion_memory WHERE project_id=?", (project_id,)).fetchone()
            project["memory"] = dict(memory) if memory else None
            workspace = db.execute("SELECT path,network_access FROM project_workspaces WHERE project_id=?", (project_id,)).fetchone()
            project["workspace_path"] = workspace["path"] if workspace else None
            project["workspace_network_access"] = bool(workspace and workspace["network_access"])
            return project

    def add_member(self, project_id, account_id, values):
        job_title = str(values.get("job_title") or "").strip()[:60]
        member = {"member_id": uid("mem"), "project_id": project_id, "job_title": job_title, **values}
        member["job_title"] = job_title
        with self.connection() as db:
            self.require_member(db, project_id, account_id, manage=True)
            channel = db.execute("SELECT channel FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
            if channel == "reqflow" and not values.get("account_id"):
                raise ProjectError("站内群成员需要使用已注册的 ReqFlow 账户。")
            db.execute("INSERT INTO members(member_id,project_id,display_name,role,account_id,job_title) VALUES(?,?,?,?,?,?)",
                       tuple(member[k] for k in ("member_id", "project_id", "display_name", "role", "account_id", "job_title")))
            self._event(db, project_id, "member_added", "member:" + member["member_id"],
                        {"member_id": member["member_id"]})
        return member

    def update_member(self, project_id, account_id, member_id, values):
        with self.connection() as db:
            self.require_member(db, project_id, account_id, manage=True)
            row = db.execute("SELECT * FROM members WHERE project_id=? AND member_id=? AND active=1",
                             (project_id, member_id)).fetchone()
            if row is None:
                raise ProjectError("成员不存在。", 404)
            job_title = str(values.get("job_title", row["job_title"]) or "").strip()[:60]
            display_name = str(values.get("display_name") or row["display_name"]).strip()[:120] or row["display_name"]
            db.execute("UPDATE members SET display_name=?,job_title=? WHERE project_id=? AND member_id=?",
                       (display_name, job_title, project_id, member_id))
            self._event(db, project_id, "member_updated", "member-update:" + uid("m"),
                        {"member_id": member_id, "job_title": job_title})
            return dict(db.execute("SELECT * FROM members WHERE member_id=?", (member_id,)).fetchone())

    def bind_identity(self, project_id, account_id, member_id, tenant_key, external_user_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id, manage=True)
            self.require_channel(db, project_id, "feishu")
            if not db.execute("SELECT 1 FROM members WHERE project_id=? AND member_id=? AND active=1",
                              (project_id, member_id)).fetchone():
                raise ProjectError("成员不存在。", 404)
            existing = db.execute("SELECT member_id FROM identities WHERE project_id=? AND tenant_key=? AND external_user_id=?",
                                  (project_id, tenant_key, external_user_id)).fetchone()
            if existing and existing["member_id"] != member_id:
                raise ProjectError("此飞书身份已经关联其他成员。", 409)
            if not existing:
                db.execute("INSERT INTO identities VALUES(?,?,?,?)", (project_id, member_id, tenant_key, external_user_id))
            db.execute("UPDATE inbox SET member_id=? WHERE project_id=? AND tenant_key=? AND sender_id=?",
                       (member_id, project_id, tenant_key, external_user_id))

    def find_feishu_project(self, tenant_key, channel_id):
        with self.read_connection() as db:
            row = db.execute("SELECT * FROM bindings WHERE tenant_key=? AND channel_id=? AND active=1 AND channel='feishu'",
                             (tenant_key, channel_id)).fetchone()
            return dict(row) if row else None

    def ingest(self, message, trigger_kind, owner_account="default"):
        """Atomically persist a platform event and its optional unique queued run."""
        tenant = message.metadata["tenant_key"]
        with self.connection() as db:
            binding = self._ensure_feishu(db, owner_account, tenant, message.channel_id)
            project_id = binding["project_id"]
            existing = db.execute("SELECT * FROM inbox WHERE tenant_key=? AND channel_id=? AND external_message_id=?",
                                  (tenant, message.channel_id, message.message_id)).fetchone()
            if existing:
                return {"project_id": project_id, "duplicate": True, "run": None}
            member = self._feishu_member(db, project_id, tenant, message.sender_id, message.sender_name)
            message_id = uid("msg")
            cursor = db.execute("""INSERT INTO inbox(message_id,project_id,binding_id,tenant_key,channel_id,
                external_message_id,sender_id,sender_name,member_id,content,timestamp,received_at,trigger_kind,metadata)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    message_id, project_id, binding["binding_id"], tenant, message.channel_id, message.message_id,
                    message.sender_id, message.sender_name, member["member_id"] if member else None,
                    message.content, message.timestamp, time.time(), trigger_kind, encode(message.metadata)))
            self._event(db, project_id, "message_received", f"message:{message_id}",
                        {"message_id": message_id, "inbox_seq": cursor.lastrowid})
            run = None
            if trigger_kind and member and message.metadata.get("trigger_allowed", True):
                run = self._insert_run(db, project_id, f"im:{message_id}", member["member_id"],
                                       message.content, cursor.lastrowid)
            return {"project_id": project_id, "message_id": message_id, "duplicate": False,
                    "unmapped_trigger": bool(trigger_kind and not member), "run": run}

    def _insert_run(self, db, project_id, key, member_id, request, cutoff):
        self.require_open(db, project_id)
        run_id = uid("run")
        db.execute("""INSERT INTO runs(run_id,project_id,trigger_key,member_id,request,cutoff,status,created_at)
            VALUES(?,?,?,?,?,?,'queued',?)""", (run_id, project_id, key, member_id, request, cutoff, time.time()))
        self._event(db, project_id, "governance_requested", f"request:{run_id}:0",
                    {"cutoff": cutoff, "member_id": member_id, "request": request}, run_id, "pending")
        return dict(db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone())

    def enqueue(self, project_id, account_id, request, key):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id)
            self.require_open(db, project_id)
            previous = db.execute("SELECT * FROM runs WHERE project_id=? AND trigger_key=?",
                                  (project_id, f"web:{key}")).fetchone()
            if previous:
                return dict(previous)
            cutoff = db.execute("SELECT coalesce(max(seq),0) FROM inbox WHERE project_id=?", (project_id,)).fetchone()[0]
            if not cutoff:
                raise ProjectError("此会话尚无消息，请先在对应渠道的群中发送讨论。")
            return self._insert_run(db, project_id, f"web:{key}", member["member_id"], request, cutoff)

    def inbox(self, project_id, account_id, after=0, limit=100, search="", unmapped=False):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            clauses = ["i.project_id=?", "i.seq>?", "(i.content LIKE ? OR i.message_id=? OR i.sender_id=?)"]
            params = [project_id, after, f"%{search}%", search, search]
            if unmapped:
                clauses.append("i.member_id IS NULL")
            where = " AND ".join(clauses)
            rows = [dict(r) for r in db.execute(f"""SELECT i.*,m.display_name FROM inbox i
                LEFT JOIN members m ON m.member_id=i.member_id WHERE {where} ORDER BY i.seq LIMIT ?""", (*params, limit + 1))]
            has_more = len(rows) > limit
            rows = rows[:limit]
            return {"messages": rows, "has_more": has_more, "next_cursor": rows[-1]["seq"] if rows else after}

    def state(self, project_id, account_id):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            return self._state(db, project_id)

    @staticmethod
    def _state(db, project_id):
        version = db.execute("SELECT state_version FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
        objects = []
        for row in db.execute("SELECT * FROM state_objects WHERE project_id=? ORDER BY rowid", (project_id,)):
            obj = dict(row)
            obj["content"] = json.loads(obj["content"])
            obj["source_refs"] = json.loads(obj["source_refs"])
            objects.append(obj)
        return {"version": version, "objects": objects}

    def collection(self, project_id, account_id, table):
        if table not in ("runs", "change_sets", "history"):
            raise ValueError("Unknown collection")
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            fields = ("run_id,project_id,status,error,result,created_at,finished_at,attempt,request,delivery_status,delivery_error"
                      if table == "runs" else "*")
            rows = [dict(r) for r in db.execute(f"SELECT {fields} FROM {table} WHERE project_id=? ORDER BY rowid DESC LIMIT 100", (project_id,))]
            if table == "change_sets":
                for row in rows:
                    row.update(self._item_activity(db, row["change_set_id"]))
            return rows

    def get_run(self, project_id, account_id, run_id):
        with self.read_connection() as db:
            self.require_member(db, project_id, account_id)
            row = db.execute("SELECT * FROM runs WHERE project_id=? AND run_id=?", (project_id, run_id)).fetchone()
            if not row:
                raise ProjectError("运行不存在。", 404)
            result = dict(row)
            result["calls"] = [dict(r) for r in db.execute("SELECT * FROM agent_calls WHERE run_id=? ORDER BY rowid", (run_id,))]
            return result

    def recover(self):
        with self.connection() as db:
            interrupted = list(db.execute("SELECT * FROM runs WHERE status='running'"))
            calls = db.execute("""SELECT c.*,r.project_id FROM agent_calls c JOIN runs r USING(run_id)
                WHERE c.status='running'""").fetchall()
            db.execute("UPDATE runs SET status='queued',error=NULL WHERE status='running'")
            db.execute("UPDATE agent_calls SET status='failed',error='网关在分析期间停止。' WHERE status='running'")
            for call in calls:
                self._event(db, call["project_id"], "subtask_failed", f"call:{call['call_id']}:result",
                            {"call_id": call["call_id"], "role": call["role"], "output": None,
                             "error": "网关在分析期间停止。", "native_run_id": call["native_run_id"]}, call["run_id"])
            for run in interrupted:
                self._event(db, run["project_id"], "run_recovered", f"recover:{run['run_id']}:{run['attempt']}",
                            {"attempt": run["attempt"]}, run["run_id"])
            db.execute("UPDATE project_events SET status='pending' WHERE status='processing'")
            # v1 queued runs predate the journal. Do not invent historical results,
            # but ensure every outstanding request has a durable recovery anchor.
            for run in db.execute("""SELECT * FROM runs WHERE status='queued' AND NOT EXISTS
                (SELECT 1 FROM project_events e WHERE e.run_id=runs.run_id
                 AND e.kind='governance_requested' AND e.status='pending')""").fetchall():
                self._event(db, run["project_id"], "governance_requested", f"request:{run['run_id']}:{run['attempt']}",
                            {"cutoff": run["cutoff"], "member_id": run["member_id"], "request": run["request"],
                             "recovered": True}, run["run_id"], "pending")
            # Upgrade outstanding v1 replies without needing to run the model again.
            for run in db.execute("""SELECT * FROM runs WHERE status IN ('succeeded','partial') AND delivery_status='pending'
                AND NOT EXISTS(SELECT 1 FROM project_outbox o WHERE o.run_id=runs.run_id)""").fetchall():
                result = json.loads(run["result"])
                from .presentation import render_saved_result
                self._queue_run_reply(db, run, render_saved_result(result),
                                      f"partial:{run['attempt']}" if run["status"] == "partial" else "result")
            return [dict(r) for r in db.execute("SELECT * FROM runs WHERE status='queued' ORDER BY rowid")]

    def retry(self, project_id, account_id, run_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id)
            self.require_open(db, project_id)
            row = db.execute("SELECT * FROM runs WHERE project_id=? AND run_id=?", (project_id, run_id)).fetchone()
            if not row:
                raise ProjectError("运行不存在。", 404)
            if row["status"] in ("failed", "partial"):
                db.execute("UPDATE runs SET status='queued',error=NULL,finished_at=NULL WHERE run_id=?", (run_id,))
                db.execute("""UPDATE project_outbox SET status='cancelled',lease_token=NULL,lease_until=NULL
                    WHERE idempotency_key=? AND status IN ('pending','queued','sending')""",
                           (f"run:{run_id}:{row['status']}:{row['attempt']}",))
                self._event(db, project_id, "governance_requested", f"request:{run_id}:{row['attempt']}",
                            {"retry": True, "member_id": self.require_member(db, project_id, account_id)["member_id"]},
                            run_id, "pending")
            return dict(db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone())

    def review(self, project_id, account_id, change_set_id, decision, snapshot_hash, comment):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id, manage=True)
            row = db.execute("SELECT * FROM change_sets WHERE project_id=? AND change_set_id=?",
                             (project_id, change_set_id)).fetchone()
            if not row:
                raise ProjectError("提案不存在。", 404)
            if row["snapshot_hash"] != snapshot_hash or hashlib.sha256(row["snapshot"].encode()).hexdigest() != snapshot_hash:
                raise ProjectError("提案快照已改变，请重新加载。", 409)
            old = db.execute("SELECT * FROM reviews WHERE change_set_id=?", (change_set_id,)).fetchone()
            if old:
                if old["decision"] == decision:
                    return {"status": row["status"], "change_set_id": change_set_id}
                raise ProjectError("提案已经审批。", 409)
            if row["status"] != "pending_review":
                raise ProjectError("提案已过期，请重新整理讨论。", 409)
            if db.execute("SELECT 1 FROM project_item_reviews WHERE change_set_id=?", (change_set_id,)).fetchone():
                raise ProjectError("此提案已开始逐条审批，请继续逐条处理剩余内容。", 409)
            version = db.execute("SELECT state_version FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
            if version != row["base_version"]:
                raise ProjectError("项目状态已改变，请重新整理讨论。", 409)
            snapshot = json.loads(row["snapshot"])
            now = time.time()
            db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?)", (change_set_id, member["member_id"], decision, comment, snapshot_hash, now))
            if decision == "reject":
                db.execute("UPDATE change_sets SET status='rejected' WHERE change_set_id=?", (change_set_id,))
                self._review_completed(db, row, member, decision, version)
                return {"status": "rejected", "change_set_id": change_set_id}
            for item in snapshot["items"]:
                self._apply_item(db, project_id, change_set_id, item, version + 1, member["member_id"], now)
            db.execute("UPDATE projects SET state_version=state_version+1 WHERE project_id=?", (project_id,))
            db.execute("UPDATE change_sets SET status='applied' WHERE change_set_id=?", (change_set_id,))
            db.execute("UPDATE change_sets SET status='stale' WHERE project_id=? AND status='pending_review' AND change_set_id<>?",
                       (project_id, change_set_id))
            self._review_completed(db, row, member, decision, version + 1)
            self._queue_wiki(db, project_id, "state_approved")
            return {"status": "applied", "change_set_id": change_set_id, "state_version": version + 1}

    def _review_completed(self, db, change, member, decision, version):
        self._event(db, change["project_id"], "review_completed", f"review:{change['change_set_id']}",
                    {"change_set_id": change["change_set_id"], "decision": decision,
                     "member_id": member["member_id"], "snapshot_hash": change["snapshot_hash"], "state_version": version},
                    change["run_id"])
        self._queue_group_notice(db, change["project_id"], f"review:{change['change_set_id']}",
            f"ReqFlow 提案已由 {member['display_name']} "
            + ("批准，正式状态已更新。" if decision == "approve" else "驳回，正式状态未改变。"))
        self._publish_progress(db, change["project_id"], "review_" + decision, change["run_id"])

    @staticmethod
    def _apply_item(db, project_id, change_set_id, item, version, member_id, now):
        object_id = item["target_ref"] or uid(item["kind"])
        after = encode(item["after"]) if item["after"] is not None else None
        if item["operation"] == "delete":
            db.execute("DELETE FROM state_objects WHERE project_id=? AND object_id=?", (project_id, object_id))
        elif item["operation"] == "update":
            db.execute("UPDATE state_objects SET content=?,source_refs=?,version=?,change_set_id=? WHERE project_id=? AND object_id=?",
                       (after, encode(item["source_refs"]), version, change_set_id, project_id, object_id))
        else:
            db.execute("INSERT INTO state_objects VALUES(?,?,?,?,?,?,?)",
                       (object_id, project_id, item["kind"], after, encode(item["source_refs"]), version, change_set_id))
        db.execute("INSERT INTO history VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
            uid("hist"), project_id, change_set_id, object_id, item["kind"], item["operation"],
            encode(item["before"]) if item["before"] else None, after, encode(item["source_refs"]), member_id, now))

    def begin_run(self, run_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if not row or row["status"] != "queued":
                return None
            self.require_open(db, row["project_id"])
            run = dict(row)
            db.execute("UPDATE runs SET status='running',attempt=attempt+1,error=NULL WHERE run_id=?", (run_id,))
            db.execute("UPDATE project_events SET status='processing' WHERE run_id=? AND kind='governance_requested' AND status='pending'", (run_id,))
            self._event(db, run["project_id"], "run_started", f"started:{run_id}:{run['attempt'] + 1}",
                        {"attempt": run["attempt"] + 1}, run_id)
            project_id = run["project_id"]
            memory = db.execute("SELECT * FROM discussion_memory WHERE project_id=?", (project_id,)).fetchone()
            if memory and memory["cursor"] > run["cutoff"]:
                memory = None
            cursor = memory["cursor"] if memory else 0
            rows = [dict(r) for r in db.execute("""SELECT i.message_id,i.seq,i.sender_id,i.sender_name,i.member_id,
                i.content,i.timestamp,i.source_channel,m.display_name FROM inbox i LEFT JOIN members m ON m.member_id=i.member_id
                WHERE i.project_id=? AND i.seq>? AND i.seq<=? ORDER BY i.seq""", (project_id, cursor, run["cutoff"]))]
            # An explicit repeat can revisit the recent discussion even after the memory cursor advanced.
            if not rows:
                rows = [dict(r) for r in db.execute("""SELECT message_id,seq,sender_id,sender_name,member_id,content,timestamp,source_channel
                    FROM (SELECT * FROM inbox WHERE project_id=? AND seq<=? ORDER BY seq DESC LIMIT 50) ORDER BY seq""",
                                                  (project_id, run["cutoff"]))]
            history = [dict(r) for r in db.execute("""SELECT * FROM (
                SELECT message_id,seq,sender_id,sender_name,member_id,content,timestamp,source_channel FROM inbox
                WHERE project_id=? AND seq<=? ORDER BY seq DESC LIMIT 50) ORDER BY seq""", (project_id, cursor))]
            historical_count = db.execute("SELECT count(*) FROM inbox WHERE project_id=? AND seq<=?", (project_id, cursor)).fetchone()[0]
            pending = [{"change_set_id": r["change_set_id"], "snapshot": json.loads(r["snapshot"])}
                       for r in db.execute("SELECT change_set_id,snapshot FROM change_sets WHERE project_id=? AND status='pending_review' ORDER BY rowid DESC LIMIT 20", (project_id,))]
            context = {"project_id": project_id, "request": run["request"], "state": self._state(db, project_id),
                       "memory": dict(memory) if memory else None, "messages": rows, "cutoff": run["cutoff"],
                       "history_messages": history, "pending_proposals": pending,
                       "members": [dict(r) for r in db.execute("SELECT member_id,display_name,role FROM members WHERE project_id=? AND active=1", (project_id,))],
                       "previous_cursor": cursor, "coverage": {"message_count": len(rows), "truncated": False,
                           "history_count": len(history), "history_truncated": historical_count > len(history)}}
            context["approval_state"] = self._approval_state(db, project_id, context["state"])
            context["linked_progress"] = self._context_progress(db, project_id)
            context["review_feedback"] = self._review_feedback(db, project_id)
            channel = db.execute("SELECT channel FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
            if channel in ("reqflow", "feishu"):
                workspace = db.execute("SELECT path,updated_at FROM project_workspaces WHERE project_id=?", (project_id,)).fetchone()
                if workspace is not None:
                    context["workspace"] = dict(workspace)
            if channel in ("reqflow", "feishu") and (context.get("workspace") or db.execute("SELECT 1 FROM project_documents WHERE project_id=? AND status='ready'", (project_id,)).fetchone()
                                         or db.execute("SELECT 1 FROM project_wiki_pages WHERE project_id=?", (project_id,)).fetchone()):
                context["knowledge_manifest"] = [{key: value for key, value in source.items() if key != "content"}
                                                 for source in self._knowledge_sources(db, project_id)]
            db.execute("UPDATE runs SET context=? WHERE run_id=?", (encode(context), run_id))
            return context

    def start_call(self, run_id, role, context):
        call_id = uid("call")
        with self.connection() as db:
            db.execute("INSERT INTO agent_calls(call_id,run_id,role,status,input,started_at) VALUES(?,?,?,'running',?,?)",
                       (call_id, run_id, role, encode(context), time.time()))
            project_id = db.execute("SELECT project_id FROM runs WHERE run_id=?", (run_id,)).fetchone()[0]
            self._event(db, project_id, "subtask_started", f"call:{call_id}:started", {"call_id": call_id, "role": role}, run_id)
        return call_id

    def finish_call(self, call_id, output=None, error=None, elapsed=0):
        status = "partial" if error and output is not None else "failed" if error else "succeeded"
        event = {"partial": "subtask_partial", "failed": "subtask_failed", "succeeded": "subtask_result"}[status]
        with self.connection() as db:
            db.execute("UPDATE agent_calls SET status=?,output=?,error=?,elapsed=? WHERE call_id=?",
                       (status, encode(output) if output is not None else None, error, elapsed, call_id))
            call = db.execute("SELECT c.*,r.project_id FROM agent_calls c JOIN runs r USING(run_id) WHERE call_id=?", (call_id,)).fetchone()
            self._event(db, call["project_id"], event, f"call:{call_id}:result",
                        {"call_id": call_id, "role": call["role"], "output": output, "error": error,
                         "native_run_id": call["native_run_id"]}, call["run_id"])

    def link_native_call(self, call_id, agent_id=None, native_run_id=None):
        with self.connection() as db:
            db.execute("""UPDATE agent_calls SET native_agent_id=coalesce(?,native_agent_id),
                native_run_id=coalesce(?,native_run_id) WHERE call_id=?""", (agent_id, native_run_id, call_id))

    def fail_run(self, run_id, error):
        with self.connection() as db:
            run = db.execute("SELECT * FROM runs WHERE run_id=? AND status='running'", (run_id,)).fetchone()
            if run is None:
                return
            db.execute("UPDATE runs SET status='failed',error=?,finished_at=? WHERE run_id=?", (error[:4000], time.time(), run_id))
            db.execute("UPDATE project_events SET status='failed' WHERE run_id=? AND kind='governance_requested' AND status='processing'", (run_id,))
            self._event(db, run["project_id"], "run_failed", f"failed:{run_id}:{run['attempt']}", {"error": error[:4000]}, run_id)
            self._queue_run_reply(db, run, "本次整理失败，原始群消息已保存，正式状态未改变。可在 Web 中查看并重试。",
                                  f"failed:{run['attempt']}")

    def interrupt_run(self, run_id):
        with self.connection() as db:
            db.execute("UPDATE runs SET status='queued',error=NULL WHERE run_id=? AND status='running'", (run_id,))
            db.execute("UPDATE project_events SET status='pending' WHERE run_id=? AND kind='governance_requested' AND status='processing'", (run_id,))

    def save_result(self, run_id, context, proposal: Proposal):
        if context.get("workspace"):
            self.workspace_for_run(run_id, context["workspace"])
        allowed_sources = {m["message_id"] for m in [*context["messages"], *context.get("history_messages", [])]}
        if context["memory"]:
            allowed_sources.update(json.loads(context["memory"]["source_refs"]))
        allowed_sources.update(p["source_ref"] for p in context.get("linked_progress", []))
        allowed_sources.update(source["ref"] for source in context.get("knowledge_manifest", []))
        allowed_sources.update(source["ref"] for source in context.get("knowledge_evidence", {}).get("workspace_sources", []))
        known = {o["object_id"]: o for o in context["state"]["objects"]}
        touched = set()
        items = []
        for change in proposal.items:
            item = change.model_dump()
            if not set(item["source_refs"]) <= allowed_sources:
                raise ProjectError("Agent 引用了不在本次上下文中的消息。")
            target = known.get(item["target_ref"])
            if item["operation"] != "create" and (not target or target["kind"] != item["kind"]):
                raise ProjectError("Agent 引用了不存在或不属于本项目的对象。")
            if item["target_ref"] and item["target_ref"] in touched:
                raise ProjectError("同一提案对同一对象包含重复操作。")
            touched.add(item["target_ref"])
            item["before"] = target["content"] if target else None
            if item["after"]:
                for endpoint in ("from_ref", "to_ref"):
                    ref = item["after"].get(endpoint)
                    if ref and ref not in known:
                        raise ProjectError("依赖端点没有对应的正式对象；未知端点必须标记为待确认。")
            items.append(item)
        if context.get("analysis_warnings"):
            return self._save_partial_result(run_id, context, proposal, items)
        snapshot = {"project_id": context["project_id"], "base_version": context["state"]["version"],
                    **proposal.model_dump(), "items": items}
        serialized = encode(snapshot)
        with self.connection() as db:
            row = db.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if not row or row["status"] != "running":
                raise ProjectError("运行状态已改变。", 409)
            current = db.execute("SELECT state_version FROM projects WHERE project_id=?", (context["project_id"],)).fetchone()[0]
            change_set_id = None
            if items:
                change_set_id = uid("cs")
                status = "pending_review" if current == context["state"]["version"] else "stale"
                db.execute("INSERT INTO change_sets VALUES(?,?,?,?,?,?,?,?)", (
                    change_set_id, context["project_id"], run_id, status, context["state"]["version"], serialized,
                    hashlib.sha256(serialized.encode()).hexdigest(), time.time()))
            refs = sorted({ref for item in items for ref in item["source_refs"]} | {m["message_id"] for m in context["messages"]})
            # Keep provenance for the prior memory as long as its summary is retained.
            if context["memory"]:
                refs = sorted(set(refs) | set(json.loads(context["memory"]["source_refs"])))
            db.execute("""INSERT INTO discussion_memory VALUES(?,?,?,?,1) ON CONFLICT(project_id) DO UPDATE SET
                cursor=excluded.cursor,summary=excluded.summary,source_refs=excluded.source_refs,version=version+1
                WHERE excluded.cursor>=discussion_memory.cursor""",
                       (context["project_id"], context["cutoff"], proposal.summary, encode(refs)))
            result = {"summary": proposal.summary, "uncertainties": proposal.uncertainties, "change_set_id": change_set_id,
                      "change_set_status": status if items else None}
            db.execute("""UPDATE runs SET status='succeeded',result=?,finished_at=?,
                delivery_status=CASE WHEN trigger_key LIKE 'im:%' THEN 'pending' ELSE NULL END WHERE run_id=?""",
                       (encode(result), time.time(), run_id))
            db.execute("UPDATE project_events SET status='processed' WHERE run_id=? AND kind='governance_requested' AND status='processing'", (run_id,))
            self._event(db, context["project_id"], "run_succeeded", f"succeeded:{run_id}", result, run_id)
            run = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            from .presentation import render_result
            self._queue_run_reply(db, run, render_result(context, proposal, result))
            if change_set_id and status == "pending_review" and not run["trigger_key"].startswith("im:"):
                self._queue_group_notice(db, context["project_id"], f"approval-reminder:{change_set_id}",
                    f"ReqFlow 有新提案待审批\n{proposal.summary}\n请项目负责人或管理员在「待审批」中审核。")
            self._publish_progress(db, context["project_id"], "analysis_completed", run_id)
            self._queue_wiki(db, context["project_id"], "discussion_memory_updated")
            return result

    def _save_partial_result(self, run_id, context, proposal, items):
        result = {**proposal.model_dump(), "items": items,
                  "warnings": list(dict.fromkeys(context["analysis_warnings"])),
                  "change_set_id": None, "change_set_status": None}
        with self.connection() as db:
            run = db.execute("SELECT * FROM runs WHERE run_id=? AND status='running'", (run_id,)).fetchone()
            if run is None:
                raise ProjectError("运行状态已改变。", 409)
            db.execute("""UPDATE runs SET status='partial',result=?,context=?,finished_at=?,
                delivery_status=CASE WHEN trigger_key LIKE 'im:%' THEN 'pending' ELSE NULL END WHERE run_id=?""",
                       (encode(result), encode(context), time.time(), run_id))
            db.execute("UPDATE project_events SET status='processed' WHERE run_id=? AND kind='governance_requested' AND status='processing'", (run_id,))
            self._event(db, context["project_id"], "run_partial", f"partial:{run_id}:{run['attempt']}", result, run_id)
            from .presentation import render_result
            self._queue_run_reply(db, run, render_result(context, proposal, result), f"partial:{run['attempt']}")
        # Partial analysis must not advance memory, publish shared progress or
        # create an approvable change set before the missing analysis is retried.
        return result

    def delivery(self, run_id, success, error=None):
        with self.connection() as db:
            db.execute("UPDATE runs SET delivery_status=?,delivery_error=? WHERE run_id=?",
                       ("sent" if success else "failed", error, run_id))
