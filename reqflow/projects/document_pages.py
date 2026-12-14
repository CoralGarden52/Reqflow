"""Versioned online documents; SQLite serializes saves and retains review history."""
import time
from uuid import uuid4

from .models import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_document_pages (
 page_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 title TEXT NOT NULL, content TEXT NOT NULL, member_access TEXT NOT NULL DEFAULT 'edit',
 created_by TEXT NOT NULL REFERENCES members, updated_by TEXT NOT NULL REFERENCES members,
 version INTEGER NOT NULL DEFAULT 1, archived INTEGER NOT NULL DEFAULT 0,
 collaboration_initialized INTEGER NOT NULL DEFAULT 0, parent_page_id TEXT, sort_order REAL NOT NULL DEFAULT 0,
 created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS document_pages_project ON project_document_pages(project_id,archived,updated_at);
CREATE TABLE IF NOT EXISTS project_document_revisions (
 page_id TEXT NOT NULL REFERENCES project_document_pages, version INTEGER NOT NULL,
 title TEXT NOT NULL, content TEXT NOT NULL, member_access TEXT NOT NULL,
 updated_by TEXT NOT NULL REFERENCES members, created_at REAL NOT NULL,
 PRIMARY KEY(page_id,version));
CREATE TABLE IF NOT EXISTS project_document_comments (
 comment_id TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES project_document_pages,
 parent_id TEXT REFERENCES project_document_comments, body TEXT NOT NULL, quote TEXT NOT NULL,
 document_version INTEGER NOT NULL, created_by TEXT NOT NULL REFERENCES members,
 resolved INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, anchor_from TEXT, anchor_to TEXT,
 FOREIGN KEY(page_id,document_version) REFERENCES project_document_revisions(page_id,version));
CREATE INDEX IF NOT EXISTS document_comments_page ON project_document_comments(page_id,created_at);
"""


class DocumentPageStore:
    @staticmethod
    def _document_page(db, project_id, page_id, archived=False):
        row = db.execute("""SELECT p.*,m.display_name AS updated_by_name FROM project_document_pages p
            JOIN members m ON m.member_id=p.updated_by WHERE p.project_id=? AND p.page_id=?""",
                         (project_id, page_id)).fetchone()
        if row is None or (row["archived"] and not archived):
            raise ProjectError("文档不存在或已删除。", 404)
        return dict(row)

    @staticmethod
    def _document_capabilities(page, member):
        manage = member["role"] in ("owner", "manager") or page["created_by"] == member["member_id"]
        access = page["viewer_access"] if "viewer_access" in page.keys() else page["member_access"]
        return {"can_manage": manage, "can_edit": manage or access == "edit",
                "can_comment": manage or access in ("edit", "comment", "suggest"),
                "can_suggest": manage or access in ("edit", "suggest")}

    @staticmethod
    def _check_document_version(page, version):
        if page["version"] != version:
            raise ProjectError("文档已被其他成员修改。本地内容已保留，请查看最新版本后再保存。", 409)

    def _document_permission(self, db, project_id, account_id, page_id, permission, archived=False):
        member = self._collaborator(db, project_id, account_id)
        page = self._document_page(db, project_id, page_id, archived)
        access = db.execute("SELECT access FROM project_document_acl WHERE page_id=? AND member_id=?",
                            (page_id, member["member_id"])).fetchone()
        page["viewer_access"] = access["access"] if access else page["member_access"]
        if permission and not self._document_capabilities(page, member)[permission]:
            raise ProjectError("没有此文档的编辑、评论或管理权限。", 403)
        return page, member

    @staticmethod
    def _save_document_revision(db, page_id):
        db.execute("""INSERT INTO project_document_revisions
            (page_id,version,title,content,member_access,updated_by,created_at)
            SELECT page_id,version,title,content,member_access,updated_by,updated_at
            FROM project_document_pages WHERE page_id=?""", (page_id,))

    @staticmethod
    def _invalidate_document_source(db, project_id, page):
        ref = f"document:{page['page_id']}:{page['version']}"
        db.execute("""UPDATE project_wiki_pages SET stale=1 WHERE project_id=? AND EXISTS
            (SELECT 1 FROM json_each(project_wiki_pages.source_refs) WHERE value=?)""", (project_id, ref))

    def document_pages(self, project_id, account_id):
        with self.read_connection() as db:
            member = self._collaborator(db, project_id, account_id)
            rows = db.execute("""SELECT p.page_id,p.title,p.member_access,p.created_by,p.updated_by,p.version,
                p.created_at,p.updated_at,p.parent_page_id,p.sort_order,p.collaboration_initialized,m.display_name AS updated_by_name,
                coalesce((SELECT a.access FROM project_document_acl a WHERE a.page_id=p.page_id AND a.member_id=?),p.member_access) AS viewer_access,
                (SELECT count(*) FROM project_document_comments c WHERE c.page_id=p.page_id
                 AND c.parent_id IS NULL AND c.resolved=0) AS open_comments
                FROM project_document_pages p JOIN members m ON m.member_id=p.updated_by
                WHERE p.project_id=? AND p.archived=0 ORDER BY coalesce(p.parent_page_id,''),p.sort_order,p.updated_at DESC,p.page_id""",
                               (member["member_id"], project_id))
            return [{**dict(row), **self._document_capabilities(row, member)} for row in rows]

    def document_page(self, project_id, account_id, page_id):
        with self.read_connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, None)
            page.update(self._document_capabilities(page, member))
            page["viewer_account_id"] = account_id
            page["viewer_display_name"] = member["display_name"]
            page["revisions"] = [dict(r) for r in db.execute("""SELECT r.version,r.title,r.created_at,
                m.display_name AS updated_by_name FROM project_document_revisions r
                JOIN members m ON m.member_id=r.updated_by WHERE r.page_id=? ORDER BY r.version DESC""", (page_id,))]
            return page

    def create_document_page(self, project_id, account_id, payload):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            page_id, now = "page_" + uuid4().hex, time.time()
            db.execute("""INSERT INTO project_document_pages
                (page_id,project_id,title,content,created_by,updated_by,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?)""", (page_id, project_id, payload["title"], payload["content"],
                                           member["member_id"], member["member_id"], now, now))
            self._save_document_revision(db, page_id)
            self._event(db, project_id, "document_page_created", page_id, {"member_id": member["member_id"]})
        return self.document_page(project_id, account_id, page_id)

    def update_document_page(self, project_id, account_id, page_id, payload):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_edit")
            if page["collaboration_initialized"]:
                raise ProjectError("正文已启用实时协作，请通过协作编辑器提交更改。", 409)
            self._check_document_version(page, payload["version"])
            if (page["title"], page["content"]) != (payload["title"], payload["content"]):
                self._invalidate_document_source(db, project_id, page)
                db.execute("""UPDATE project_document_pages SET title=?,content=?,version=version+1,
                    updated_by=?,updated_at=? WHERE page_id=?""", (payload["title"], payload["content"],
                                                               member["member_id"], time.time(), page_id))
                self._save_document_revision(db, page_id)
                self._event(db, project_id, "document_page_saved", "doc-save:" + uuid4().hex,
                            {"page_id": page_id, "member_id": member["member_id"]})
        return self.document_page(project_id, account_id, page_id)

    def mark_document_initialized(self, project_id, account_id, page_id):
        with self.connection() as db:
            page, _ = self._document_permission(db, project_id, account_id, page_id, "can_edit")
            if not page["collaboration_initialized"]:
                db.execute("UPDATE project_document_pages SET collaboration_initialized=1 WHERE page_id=?", (page_id,))
                self._event(db, project_id, "document_collaboration_initialized", page_id,
                            {"page_id": page_id})
        return self.document_page(project_id, account_id, page_id)

    def project_document_page(self, project_id, account_id, page_id, content):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_edit")
            db.execute("UPDATE project_document_pages SET collaboration_initialized=1 WHERE page_id=?", (page_id,))
            if page["content"] != content:
                self._invalidate_document_source(db, project_id, page)
                db.execute("""UPDATE project_document_pages SET content=?,version=version+1,
                    updated_by=?,updated_at=? WHERE page_id=?""", (content, member["member_id"], time.time(), page_id))
                self._save_document_revision(db, page_id)
                self._event(db, project_id, "document_page_saved", "doc-save:" + uuid4().hex,
                            {"page_id": page_id, "member_id": member["member_id"]})
        return self.document_page(project_id, account_id, page_id)

    def update_document_title(self, project_id, account_id, page_id, title, version):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_edit")
            self._check_document_version(page, version)
            if page["title"] != title:
                self._invalidate_document_source(db, project_id, page)
                db.execute("UPDATE project_document_pages SET title=?,version=version+1,updated_by=?,updated_at=? WHERE page_id=?",
                           (title, member["member_id"], time.time(), page_id))
                self._save_document_revision(db, page_id)
                self._event(db, project_id, "document_page_saved", "doc-title:" + uuid4().hex,
                            {"page_id": page_id, "member_id": member["member_id"]})
        return self.document_page(project_id, account_id, page_id)

    def set_document_access(self, project_id, account_id, page_id, payload):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_manage")
            self._check_document_version(page, payload["version"])
            if page["member_access"] != payload["member_access"]:
                self._invalidate_document_source(db, project_id, page)
                db.execute("""UPDATE project_document_pages SET member_access=?,version=version+1,
                    updated_by=?,updated_at=? WHERE page_id=?""", (payload["member_access"], member["member_id"], time.time(), page_id))
                self._save_document_revision(db, page_id)
                self._event(db, project_id, "document_access_changed", "doc-access:" + uuid4().hex,
                            {"page_id": page_id, "member_id": member["member_id"], "member_access": payload["member_access"]})
        return self.document_page(project_id, account_id, page_id)

    def document_revision(self, project_id, account_id, page_id, version):
        with self.read_connection() as db:
            self._document_permission(db, project_id, account_id, page_id, None, archived=True)
            row = db.execute("SELECT * FROM project_document_revisions WHERE page_id=? AND version=?", (page_id, version)).fetchone()
            if row is None:
                raise ProjectError("历史版本不存在。", 404)
            return dict(row)

    def restore_document_page(self, project_id, account_id, page_id, payload):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_edit")
            if page["collaboration_initialized"]:
                raise ProjectError("正文已启用实时协作，请在协作编辑器中恢复历史内容。", 409)
            self._check_document_version(page, payload["version"])
            old = db.execute("SELECT title,content FROM project_document_revisions WHERE page_id=? AND version=?",
                             (page_id, payload["revision"])).fetchone()
            if old is None:
                raise ProjectError("历史版本不存在。", 404)
            self._invalidate_document_source(db, project_id, page)
            db.execute("""UPDATE project_document_pages SET title=?,content=?,version=version+1,
                updated_by=?,updated_at=? WHERE page_id=?""", (old["title"], old["content"], member["member_id"], time.time(), page_id))
            self._save_document_revision(db, page_id)
            self._event(db, project_id, "document_page_restored", "doc-restore:" + uuid4().hex,
                        {"page_id": page_id, "revision": payload["revision"], "member_id": member["member_id"]})
        return self.document_page(project_id, account_id, page_id)

    def archive_document_page(self, project_id, account_id, page_id, version):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_manage")
            self._check_document_version(page, version)
            db.execute("UPDATE project_document_pages SET archived=1 WHERE page_id=?", (page_id,))
            self._queue_wiki(db, project_id, "document_page_archived")
            self._event(db, project_id, "document_page_archived", "doc-archive:" + uuid4().hex,
                        {"page_id": page_id, "member_id": member["member_id"]})
            return {"deleted": True}

    def document_comments(self, project_id, account_id, page_id):
        with self.read_connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, None)
            capabilities = self._document_capabilities(page, member)
            rows = db.execute("""SELECT c.*,m.display_name AS author_name FROM project_document_comments c
                JOIN members m ON m.member_id=c.created_by WHERE c.page_id=? ORDER BY c.created_at,c.comment_id""", (page_id,))
            return [{**dict(r), "can_resolve": capabilities["can_comment"] and
                     (capabilities["can_edit"] or r["created_by"] == member["member_id"])} for r in rows]

    def add_document_comment(self, project_id, account_id, page_id, payload):
        with self.connection() as db:
            _, member = self._document_permission(db, project_id, account_id, page_id, "can_comment")
            if not db.execute("SELECT 1 FROM project_document_revisions WHERE page_id=? AND version=?",
                              (page_id, payload["version"])).fetchone():
                raise ProjectError("评论引用的文档版本不存在。", 404)
            if payload["parent_id"]:
                parent = db.execute("SELECT * FROM project_document_comments WHERE page_id=? AND comment_id=? AND parent_id IS NULL",
                                    (page_id, payload["parent_id"])).fetchone()
                if parent is None:
                    raise ProjectError("评论主题不存在。", 404)
                if parent["resolved"]:
                    raise ProjectError("请先重新打开此评论主题。", 409)
            comment_id = "comment_" + uuid4().hex
            db.execute("""INSERT INTO project_document_comments
                (comment_id,page_id,parent_id,body,quote,document_version,created_by,created_at,anchor_from,anchor_to)
                VALUES(?,?,?,?,?,?,?,?,?,?)""", (comment_id, page_id, payload["parent_id"], payload["body"], payload["quote"],
                                           payload["version"], member["member_id"], time.time(), payload.get("anchor_from"), payload.get("anchor_to")))
            mentions = set(payload.get("mentions", []))
            if mentions:
                valid = {row[0] for row in db.execute("SELECT account_id FROM members WHERE project_id=? AND active=1 AND account_id IS NOT NULL",
                                                       (project_id,))}
                if not mentions <= valid:
                    raise ProjectError("提及对象必须是当前项目成员。", 422)
            self.notify_document_collaborators(db, project_id, page_id, member["member_id"],
                                               "comment_reply" if payload["parent_id"] else "comment",
                                               payload["body"], mentions)
            self._event(db, project_id, "document_comment_added", comment_id,
                        {"page_id": page_id, "member_id": member["member_id"]})
            return {"comment_id": comment_id}

    def resolve_document_comment(self, project_id, account_id, page_id, comment_id, resolved):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_comment")
            row = db.execute("SELECT * FROM project_document_comments WHERE page_id=? AND comment_id=? AND parent_id IS NULL",
                             (page_id, comment_id)).fetchone()
            if row is None:
                raise ProjectError("评论主题不存在。", 404)
            if row["created_by"] != member["member_id"] and not self._document_capabilities(page, member)["can_edit"]:
                raise ProjectError("仅评论作者或文档编辑者可以处理评论。", 403)
            db.execute("UPDATE project_document_comments SET resolved=? WHERE comment_id=?", (int(resolved), comment_id))
            self._event(db, project_id, "document_comment_resolved", "doc-comment:" + uuid4().hex,
                        {"page_id": page_id, "comment_id": comment_id, "resolved": resolved, "member_id": member["member_id"]})
            return {"resolved": resolved}
