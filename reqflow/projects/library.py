"""Project-scoped document storage. SQLite owns metadata and extracted text."""
import json
import os
import re
import time
from pathlib import Path
from uuid import uuid4

from .models import ProjectError

FORMATS = {".pdf", ".txt", ".md", ".markdown", ".csv", ".json", ".html", ".htm", ".docx", ".xlsx", ".pptx"}
MAX_TEXT = 2_000_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS project_documents (
 document_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 name TEXT NOT NULL, extension TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
 status TEXT NOT NULL, content TEXT, error TEXT, created_by TEXT NOT NULL REFERENCES members,
 created_at REAL NOT NULL, updated_at REAL NOT NULL, UNIQUE(project_id,sha256));
CREATE INDEX IF NOT EXISTS project_documents_status ON project_documents(status,created_at);
CREATE TABLE IF NOT EXISTS project_wiki_pages (
 page_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects, topic_key TEXT NOT NULL,
 title TEXT NOT NULL, content TEXT NOT NULL, source_refs TEXT NOT NULL,
 origin TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1,
 updated_by TEXT REFERENCES members, updated_at REAL NOT NULL, UNIQUE(project_id,topic_key));
CREATE TABLE IF NOT EXISTS project_wiki_revisions (
 page_id TEXT NOT NULL REFERENCES project_wiki_pages, version INTEGER NOT NULL,
 title TEXT NOT NULL, content TEXT NOT NULL, source_refs TEXT NOT NULL,
 origin TEXT NOT NULL, updated_by TEXT REFERENCES members, created_at REAL NOT NULL,
 PRIMARY KEY(page_id,version));
CREATE TABLE IF NOT EXISTS project_wiki_jobs (
 job_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 status TEXT NOT NULL, reason TEXT NOT NULL, snapshot TEXT, result TEXT, error TEXT,
 created_at REAL NOT NULL, finished_at REAL);
CREATE UNIQUE INDEX IF NOT EXISTS project_wiki_pending ON project_wiki_jobs(project_id) WHERE status='pending';
CREATE TABLE IF NOT EXISTS project_wiki_tools (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES project_wiki_jobs,
 payload TEXT NOT NULL, created_at REAL NOT NULL);
"""


def atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def tool_text(text):
    """Keep every character readable through the native line-paged file tool."""
    return "\n".join(chunk for line in text.split("\n")
                     for chunk in ([line[i:i + 1500] for i in range(0, len(line), 1500)] if line else [""]))


class LibraryStore:
    def library_root(self, project_id):
        if not re.fullmatch(r"prj_[a-f0-9]{32}", project_id):
            raise ProjectError("项目编号无效。", 404)
        return self.path.parent / "libraries" / project_id

    def library_access(self, project_id, account_id):
        with self.read_connection() as db:
            return self._collaborator(db, project_id, account_id)

    def register_document(self, project_id, account_id, name, staged, digest, size):
        extension = Path(name).suffix.lower()
        if not name or len(name) > 240 or any(c in name for c in '/\\\x00\r\n') or extension not in FORMATS:
            raise ProjectError("请选择支持的文档格式：PDF、TXT、Markdown、CSV、JSON、HTML、DOCX、XLSX 或 PPTX。")
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            previous = db.execute("SELECT document_id FROM project_documents WHERE project_id=? AND sha256=?", (project_id, digest)).fetchone()
            if previous:
                return self._document(db, project_id, previous["document_id"])
            document_id = "doc_" + uuid4().hex
            target = self.library_root(project_id) / "raw" / "sources" / (document_id + extension)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged, target)
            now = time.time()
            db.execute("""INSERT INTO project_documents
                (document_id,project_id,name,extension,size,sha256,status,created_by,created_at,updated_at)
                VALUES(?,?,?,?,?,?,'pending',?,?,?)""", (document_id, project_id, name, extension, size, digest, member["member_id"], now, now))
            self._event(db, project_id, "document_uploaded", document_id,
                        {"document_id": document_id, "member_id": member["member_id"], "name": name})
            return self._document(db, project_id, document_id)

    @staticmethod
    def _document(db, project_id, document_id):
        row = db.execute("""SELECT document_id,project_id,name,extension,size,sha256,status,error,
            created_by,created_at,updated_at FROM project_documents WHERE project_id=? AND document_id=?""", (project_id, document_id)).fetchone()
        if row is None:
            raise ProjectError("文档不存在。", 404)
        return dict(row)

    def documents(self, project_id, account_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            ids = [r[0] for r in db.execute("SELECT document_id FROM project_documents WHERE project_id=? ORDER BY created_at DESC", (project_id,))]
            return [self._document(db, project_id, document_id) for document_id in ids]

    def document_file(self, project_id, account_id, document_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            row = self._document(db, project_id, document_id)
            return row, self.document_path(row)

    def document_path(self, document):
        root = self.library_root(document["project_id"])
        filename = document["document_id"] + document["extension"]
        target = root / "raw" / "sources" / filename
        return target if target.exists() else root / "originals" / filename

    def retry_document(self, project_id, account_id, document_id):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            row = self._document(db, project_id, document_id)
            if row["status"] != "failed":
                raise ProjectError("只有解析失败的文档需要重试。", 409)
            db.execute("UPDATE project_documents SET status='pending',error=NULL,updated_at=? WHERE document_id=?", (time.time(), document_id))
            self._event(db, project_id, "document_retry", "retry:" + uuid4().hex, {"member_id": member["member_id"]})
            return self._document(db, project_id, document_id)

    def delete_document(self, project_id, account_id, document_id):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            row = self._document(db, project_id, document_id)
            if row["created_by"] != member["member_id"] and member["role"] not in ("owner", "manager"):
                raise ProjectError("仅上传者或项目管理员可以删除文档。", 403)
            db.execute("DELETE FROM project_documents WHERE document_id=?", (document_id,))
            for page in db.execute("SELECT page_id,source_refs FROM project_wiki_pages WHERE project_id=?", (project_id,)):
                if document_id in json.loads(page["source_refs"]):
                    db.execute("UPDATE project_wiki_pages SET stale=1 WHERE page_id=?", (page["page_id"],))
            self._queue_wiki(db, project_id, "document_deleted")
            self._event(db, project_id, "document_deleted", "doc:" + uuid4().hex,
                        {"document_id": document_id, "member_id": member["member_id"]})
        root = self.library_root(project_id)
        (root / "raw" / "sources" / (document_id + row["extension"])).unlink(missing_ok=True)
        (root / "originals" / (document_id + row["extension"])).unlink(missing_ok=True)
        (root / "raw" / "sources" / (document_id + ".extracted.md")).unlink(missing_ok=True)
        (root / "content" / "sources" / (document_id + ".md")).unlink(missing_ok=True)
        return {"deleted": True}

    def claim_document(self, document_id=None):
        with self.connection() as db:
            row = db.execute("""SELECT * FROM project_documents WHERE status='pending'
                AND (? IS NULL OR document_id=?) ORDER BY created_at LIMIT 1""", (document_id, document_id)).fetchone()
            if row is None:
                return None
            db.execute("UPDATE project_documents SET status='processing',updated_at=? WHERE document_id=?", (time.time(), row["document_id"]))
            return dict(row)

    def finish_document(self, document_id, content=None, error=None):
        with self.connection() as db:
            row = db.execute("SELECT * FROM project_documents WHERE document_id=? AND status='processing'", (document_id,)).fetchone()
            if row is None:
                return
            db.execute("UPDATE project_documents SET status=?,content=?,error=?,updated_at=? WHERE document_id=?",
                       ("failed" if error else "ready", content, error, time.time(), document_id))
            if not error:
                self._queue_wiki(db, row["project_id"], "document_ready")
            self._event(db, row["project_id"], "document_parsed", "parsed:" + uuid4().hex,
                        {"document_id": document_id, "error": error})

    @staticmethod
    def _library_sources(db, project_id):
        sources = [{"ref": r["document_id"], "path": "raw/sources/" + r["document_id"] + ".extracted.md", "title": r["name"], "content": r["content"]}
                   for r in db.execute("SELECT * FROM project_documents WHERE project_id=? AND status='ready' ORDER BY document_id", (project_id,))]
        sources.extend({"ref": f"document:{r['page_id']}:{r['version']}",
                        "path": f"raw/sources/{r['page_id']}.extracted.md", "title": r["title"], "content": r["content"]}
                       for r in db.execute("""SELECT page_id,title,content,version FROM project_document_pages
                           WHERE project_id=? AND archived=0 AND content!='' ORDER BY page_id""", (project_id,)))
        memory = db.execute("SELECT * FROM discussion_memory WHERE project_id=?", (project_id,)).fetchone()
        if memory:
            sources.append({"ref": "memory:discussion:" + str(memory["version"]), "path": "raw/sources/memory-discussion.extracted.md",
                            "title": "项目讨论记忆（分析摘要，未经审批）", "content": memory["summary"] + "\n\n消息来源：\n" + memory["source_refs"]})
        state = list(db.execute("SELECT * FROM state_objects WHERE project_id=? ORDER BY object_id", (project_id,)))
        if state:
            version = db.execute("SELECT state_version FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
            approved = {"approval_status": "approved", "state_version": version,
                        "object_status_meaning": "business_workflow",
                        "objects": [{**dict(row), "content": json.loads(row["content"]),
                                     "source_refs": json.loads(row["source_refs"]), "approval_status": "approved"}
                                    for row in state]}
            sources.append({"ref": "state:" + str(version), "path": "raw/sources/approved-state.extracted.md", "title": "已审批的项目状态",
                            "content": json.dumps(approved, ensure_ascii=False, indent=2)})
        for row in db.execute("SELECT * FROM project_notes WHERE project_id=? ORDER BY note_id", (project_id,)):
            sources.append({"ref": f"note:{row['note_id']}:{row['version']}", "path": "raw/sources/" + row["note_id"] + ".extracted.md",
                            "title": row["title"], "content": row["body"]})
        messages = db.execute("SELECT seq,message_id,sender_name,content,timestamp FROM inbox WHERE project_id=? AND source_channel='reqflow' ORDER BY seq", (project_id,)).fetchall()
        for start in range(0, len(messages), 40):
            batch = messages[start:start + 40]
            sources.append({"ref": f"chat:{batch[0]['seq']}:{batch[-1]['seq']}",
                            "path": f"raw/sources/chats/chat-{batch[0]['seq']}.extracted.md", "title": f"群聊记录 {start + 1}–{start + len(batch)}（成员原话）",
                            "content": "\n\n".join(f"{r['sender_name']} · {datetime_label(r['timestamp'])} · {r['message_id']}\n{r['content']}" for r in batch)})
        return sources

    def export_library(self, project_id):
        """Rebuild disposable Markdown projections from committed project records."""
        with self.library_lock:
            return self._export_library(project_id)

    @classmethod
    def _knowledge_sources(cls, db, project_id):
        from .wiki_vault import page_path
        sources = cls._library_sources(db, project_id)
        sources.extend({"ref": f"wiki:{p['page_id']}:{p['version']}", "path": page_path(p),
                        "title": p["title"], "content": p["content"]}
                       for p in db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND archived=0 ORDER BY page_id", (project_id,)))
        sources.extend({"ref": "query:" + q["query_id"], "path": f"wiki/queries/{q['query_id']}.md",
                        "title": q["question"], "content": q["answer"] + "\n\n历史问答依据：\n" + q["citations"]}
                       for q in db.execute("SELECT * FROM project_wiki_queries WHERE project_id=? AND status='succeeded' ORDER BY query_id", (project_id,)))
        return sources

    def knowledge_snapshot(self, project_id, manifest):
        with self.read_connection() as db:
            sources = self._knowledge_sources(db, project_id)
            current = [{k: v for k, v in source.items() if k != "content"} for source in sources]
            if current != manifest:
                raise ProjectError("项目资料已变化，请重新发起整理以读取最新内容。", 409)
            return sources

    def _export_library(self, project_id):
        from .wiki_vault import export_vault
        with self.read_connection() as db:
            return export_vault(self, project_id, db)


def datetime_label(stamp):
    from datetime import datetime, timezone

    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds")
