"""SQLite source of truth. Business state changes only in review()."""
import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .models import ProjectError, Proposal
from .journal import JournalStore, SCHEMA as JOURNAL_SCHEMA


def uid(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


SCHEMA = """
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


class ProjectStore(JournalStore):
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 2:
                raise RuntimeError("Project database was created by a newer ReqFlow version")
            db.executescript(SCHEMA)
            db.executescript(JOURNAL_SCHEMA)
            db.execute("PRAGMA user_version=2")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except sqlite3.IntegrityError as e:
            db.rollback()
            raise ProjectError("成员身份、账户或飞书群已被绑定，请检查后重试。", 409) from e
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def require_member(db, project_id, account_id, manage=False):
        row = db.execute("SELECT * FROM members WHERE project_id=? AND account_id=? AND active=1",
                         (project_id, account_id)).fetchone()
        if not row or (manage and row["role"] not in ("owner", "manager")):
            raise ProjectError("没有此项目的访问或管理权限。", 403)
        return dict(row)

    def create_project(self, account_id, name, description=""):
        project_id = uid("prj")
        with self.connection() as db:
            db.execute("INSERT INTO projects(project_id,name,description,created_at) VALUES(?,?,?,?)",
                       (project_id, name, description, time.time()))
            db.execute("INSERT INTO members(member_id,project_id,display_name,role,account_id) VALUES(?,?,?,?,?)",
                       (uid("mem"), project_id, account_id, "owner", account_id))
        return self.detail(project_id, account_id)

    def list_projects(self, account_id):
        with self.connection() as db:
            return [dict(r) for r in db.execute("""SELECT p.*,m.role,
                (SELECT count(*) FROM inbox i WHERE i.project_id=p.project_id) AS message_count,
                (SELECT count(*) FROM change_sets c WHERE c.project_id=p.project_id AND c.status='pending_review') AS pending_count
                FROM projects p JOIN members m ON m.project_id=p.project_id
                WHERE m.account_id=? AND m.active=1 ORDER BY p.created_at DESC""", (account_id,))]

    def detail(self, project_id, account_id):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id)
            project = dict(db.execute("SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone())
            project["role"] = member["role"]
            project["members"] = [dict(r) for r in db.execute("SELECT * FROM members WHERE project_id=?", (project_id,))]
            project["identities"] = [dict(r) for r in db.execute("SELECT * FROM identities WHERE project_id=?", (project_id,))]
            binding = db.execute("SELECT * FROM bindings WHERE project_id=? AND active=1", (project_id,)).fetchone()
            project["binding"] = dict(binding) if binding else None
            memory = db.execute("SELECT cursor,summary,version FROM discussion_memory WHERE project_id=?", (project_id,)).fetchone()
            project["memory"] = dict(memory) if memory else None
            return project

    def add_member(self, project_id, account_id, values):
        member = {"member_id": uid("mem"), "project_id": project_id, **values}
        with self.connection() as db:
            self.require_member(db, project_id, account_id, manage=True)
            db.execute("INSERT INTO members(member_id,project_id,display_name,role,account_id) VALUES(?,?,?,?,?)",
                       tuple(member[k] for k in ("member_id", "project_id", "display_name", "role", "account_id")))
        return member

    def bind_identity(self, project_id, account_id, member_id, tenant_key, external_user_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id, manage=True)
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

    def bind_channel(self, project_id, account_id, tenant_key, channel_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id, manage=True)
            current = db.execute("SELECT * FROM bindings WHERE project_id=? AND active=1", (project_id,)).fetchone()
            if current and current["tenant_key"] == tenant_key and current["channel_id"] == channel_id:
                return dict(current)
            db.execute("UPDATE bindings SET active=0 WHERE project_id=?", (project_id,))
            binding = dict(binding_id=uid("bind"), project_id=project_id, tenant_key=tenant_key,
                           channel_id=channel_id, active=1, bound_at=time.time())
            db.execute("INSERT INTO bindings VALUES(?,?,?,?,?,?)", tuple(binding.values()))
            return binding

    def find_binding(self, tenant_key, channel_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM bindings WHERE tenant_key=? AND channel_id=? AND active=1",
                             (tenant_key, channel_id)).fetchone()
            return dict(row) if row else None

    def ingest(self, message, trigger_kind):
        """Atomically persist a platform event and its optional unique queued run."""
        tenant = message.metadata["tenant_key"]
        with self.connection() as db:
            binding = db.execute("SELECT * FROM bindings WHERE tenant_key=? AND channel_id=? AND active=1",
                                 (tenant, message.channel_id)).fetchone()
            if not binding:
                return None
            project_id = binding["project_id"]
            existing = db.execute("SELECT * FROM inbox WHERE tenant_key=? AND channel_id=? AND external_message_id=?",
                                  (tenant, message.channel_id, message.message_id)).fetchone()
            if existing:
                return {"project_id": project_id, "duplicate": True, "run": None}
            member = db.execute("""SELECT m.* FROM identities i JOIN members m ON i.member_id=m.member_id
                WHERE i.project_id=? AND i.tenant_key=? AND i.external_user_id=? AND m.active=1""",
                                (project_id, tenant, message.sender_id)).fetchone()
            message_id = uid("msg")
            cursor = db.execute("""INSERT INTO inbox(message_id,project_id,binding_id,tenant_key,channel_id,
                external_message_id,sender_id,sender_name,member_id,content,timestamp,received_at,trigger_kind,metadata)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    message_id, project_id, binding["binding_id"], tenant, message.channel_id, message.message_id,
                    message.sender_id, message.sender_name, member["member_id"] if member else None,
                    message.content, message.timestamp, time.time(), trigger_kind, encode(message.metadata)))
            run = None
            if trigger_kind and member and message.metadata.get("trigger_allowed", True):
                run = self._insert_run(db, project_id, f"im:{message_id}", member["member_id"],
                                       message.content, cursor.lastrowid)
            return {"project_id": project_id, "message_id": message_id, "duplicate": False,
                    "unmapped_trigger": bool(trigger_kind and not member), "run": run}

    @staticmethod
    def _insert_run(db, project_id, key, member_id, request, cutoff):
        run_id = uid("run")
        db.execute("""INSERT INTO runs(run_id,project_id,trigger_key,member_id,request,cutoff,status,created_at)
            VALUES(?,?,?,?,?,?,'queued',?)""", (run_id, project_id, key, member_id, request, cutoff, time.time()))
        return dict(db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone())

    def enqueue(self, project_id, account_id, request, key):
        with self.connection() as db:
            member = self.require_member(db, project_id, account_id)
            previous = db.execute("SELECT * FROM runs WHERE project_id=? AND trigger_key=?",
                                  (project_id, f"web:{key}")).fetchone()
            if previous:
                return dict(previous)
            cutoff = db.execute("SELECT coalesce(max(seq),0) FROM inbox WHERE project_id=?", (project_id,)).fetchone()[0]
            if not cutoff:
                raise ProjectError("项目尚无群消息，请先在已绑定的飞书群中发送讨论。")
            return self._insert_run(db, project_id, f"web:{key}", member["member_id"], request, cutoff)

    def inbox(self, project_id, account_id, after=0, limit=100, search="", unmapped=False):
        with self.connection() as db:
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
        with self.connection() as db:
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
        with self.connection() as db:
            self.require_member(db, project_id, account_id)
            fields = ("run_id,project_id,status,error,result,created_at,finished_at,attempt,request,delivery_status,delivery_error"
                      if table == "runs" else "*")
            return [dict(r) for r in db.execute(f"SELECT {fields} FROM {table} WHERE project_id=? ORDER BY rowid DESC LIMIT 100", (project_id,))]

    def get_run(self, project_id, account_id, run_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id)
            row = db.execute("SELECT * FROM runs WHERE project_id=? AND run_id=?", (project_id, run_id)).fetchone()
            if not row:
                raise ProjectError("运行不存在。", 404)
            result = dict(row)
            result["calls"] = [dict(r) for r in db.execute("SELECT * FROM agent_calls WHERE run_id=? ORDER BY rowid", (run_id,))]
            return result

    def recover(self):
        with self.connection() as db:
            db.execute("UPDATE runs SET status='failed',error='网关在分析期间停止，可安全重试。' WHERE status='running'")
            db.execute("UPDATE agent_calls SET status='failed',error='网关在分析期间停止。' WHERE status='running'")
            db.execute("""UPDATE runs SET delivery_status='failed',delivery_error='网关停止前未确认回复结果；请检查群聊后按需重发。'
                WHERE status='succeeded' AND delivery_status='pending'""")
            return [dict(r) for r in db.execute("SELECT * FROM runs WHERE status='queued' ORDER BY rowid")]

    def retry(self, project_id, account_id, run_id):
        with self.connection() as db:
            self.require_member(db, project_id, account_id)
            row = db.execute("SELECT * FROM runs WHERE project_id=? AND run_id=?", (project_id, run_id)).fetchone()
            if not row:
                raise ProjectError("运行不存在。", 404)
            if row["status"] == "failed":
                db.execute("UPDATE runs SET status='queued',error=NULL,finished_at=NULL WHERE run_id=?", (run_id,))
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
            version = db.execute("SELECT state_version FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
            if version != row["base_version"]:
                raise ProjectError("项目状态已改变，请重新整理讨论。", 409)
            snapshot = json.loads(row["snapshot"])
            now = time.time()
            db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?)", (change_set_id, member["member_id"], decision, comment, snapshot_hash, now))
            if decision == "reject":
                db.execute("UPDATE change_sets SET status='rejected' WHERE change_set_id=?", (change_set_id,))
                return {"status": "rejected", "change_set_id": change_set_id}
            for item in snapshot["items"]:
                self._apply_item(db, project_id, change_set_id, item, version + 1, member["member_id"], now)
            db.execute("UPDATE projects SET state_version=state_version+1 WHERE project_id=?", (project_id,))
            db.execute("UPDATE change_sets SET status='applied' WHERE change_set_id=?", (change_set_id,))
            db.execute("UPDATE change_sets SET status='stale' WHERE project_id=? AND status='pending_review' AND change_set_id<>?",
                       (project_id, change_set_id))
            return {"status": "applied", "change_set_id": change_set_id, "state_version": version + 1}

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
            run = dict(row)
            db.execute("UPDATE runs SET status='running',attempt=attempt+1,error=NULL WHERE run_id=?", (run_id,))
            project_id = run["project_id"]
            memory = db.execute("SELECT * FROM discussion_memory WHERE project_id=?", (project_id,)).fetchone()
            if memory and memory["cursor"] > run["cutoff"]:
                memory = None
            cursor = memory["cursor"] if memory else 0
            rows = [dict(r) for r in db.execute("""SELECT i.message_id,i.seq,i.sender_id,i.sender_name,i.member_id,
                i.content,i.timestamp,m.display_name FROM inbox i LEFT JOIN members m ON m.member_id=i.member_id
                WHERE i.project_id=? AND i.seq>? AND i.seq<=? ORDER BY i.seq""", (project_id, cursor, run["cutoff"]))]
            # An explicit repeat can revisit the recent discussion even after the memory cursor advanced.
            if not rows:
                rows = [dict(r) for r in db.execute("""SELECT message_id,seq,sender_id,sender_name,member_id,content,timestamp
                    FROM (SELECT * FROM inbox WHERE project_id=? AND seq<=? ORDER BY seq DESC LIMIT 50) ORDER BY seq""",
                                                  (project_id, run["cutoff"]))]
            history = [dict(r) for r in db.execute("""SELECT * FROM (
                SELECT message_id,seq,sender_id,sender_name,member_id,content,timestamp FROM inbox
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
            db.execute("UPDATE runs SET context=? WHERE run_id=?", (encode(context), run_id))
            return context

    def start_call(self, run_id, role, context):
        call_id = uid("call")
        with self.connection() as db:
            db.execute("INSERT INTO agent_calls(call_id,run_id,role,status,input,started_at) VALUES(?,?,?,'running',?,?)",
                       (call_id, run_id, role, encode(context), time.time()))
        return call_id

    def finish_call(self, call_id, output=None, error=None, elapsed=0):
        with self.connection() as db:
            db.execute("UPDATE agent_calls SET status=?,output=?,error=?,elapsed=? WHERE call_id=?",
                       ("failed" if error else "succeeded", encode(output) if output else None, error, elapsed, call_id))

    def fail_run(self, run_id, error):
        with self.connection() as db:
            db.execute("UPDATE runs SET status='failed',error=?,finished_at=? WHERE run_id=?", (error[:4000], time.time(), run_id))

    def save_result(self, run_id, context, proposal: Proposal):
        allowed_sources = {m["message_id"] for m in [*context["messages"], *context.get("history_messages", [])]}
        if context["memory"]:
            allowed_sources.update(json.loads(context["memory"]["source_refs"]))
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
            result = {"summary": proposal.summary, "uncertainties": proposal.uncertainties, "change_set_id": change_set_id}
            db.execute("""UPDATE runs SET status='succeeded',result=?,finished_at=?,
                delivery_status=CASE WHEN trigger_key LIKE 'im:%' THEN 'pending' ELSE NULL END WHERE run_id=?""",
                       (encode(result), time.time(), run_id))
            return result

    def delivery(self, run_id, success, error=None):
        with self.connection() as db:
            db.execute("UPDATE runs SET delivery_status=?,delivery_error=? WHERE run_id=?",
                       ("sent" if success else "failed", error, run_id))
