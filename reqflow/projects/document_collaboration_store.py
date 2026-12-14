"""Access rules and review data for live project documents."""
import hashlib
import secrets
import time
from uuid import uuid4

from .models import ProjectError

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_document_acl (
 page_id TEXT NOT NULL REFERENCES project_document_pages, member_id TEXT NOT NULL REFERENCES members,
 access TEXT NOT NULL CHECK(access IN ('edit','suggest','comment','view')),
 PRIMARY KEY(page_id,member_id));
CREATE TABLE IF NOT EXISTS project_document_public_links (
 token_hash TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES project_document_pages,
 created_by TEXT NOT NULL REFERENCES members, created_at REAL NOT NULL, expires_at REAL, revoked_at REAL);
CREATE TABLE IF NOT EXISTS project_document_attachments (
 attachment_id TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES project_document_pages,
 name TEXT NOT NULL, mime_type TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
 storage_path TEXT NOT NULL, created_by TEXT NOT NULL REFERENCES members, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS project_document_notifications (
 notification_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 page_id TEXT NOT NULL REFERENCES project_document_pages, account_id TEXT NOT NULL,
 kind TEXT NOT NULL, message TEXT NOT NULL, created_at REAL NOT NULL, read_at REAL);
CREATE INDEX IF NOT EXISTS document_notifications_account ON project_document_notifications(account_id,read_at,created_at);
CREATE TABLE IF NOT EXISTS project_document_suggestions (
 suggestion_id TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES project_document_pages,
 anchor_from TEXT NOT NULL, anchor_to TEXT NOT NULL, quote TEXT NOT NULL, replacement TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES members, status TEXT NOT NULL DEFAULT 'pending',
 created_at REAL NOT NULL, resolved_by TEXT REFERENCES members, resolved_at REAL);
CREATE INDEX IF NOT EXISTS document_suggestions_page ON project_document_suggestions(page_id,status,created_at);
CREATE TABLE IF NOT EXISTS project_document_named_versions (
 named_version_id TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES project_document_pages,
 version INTEGER NOT NULL, name TEXT NOT NULL, created_by TEXT NOT NULL REFERENCES members,
 created_at REAL NOT NULL, UNIQUE(page_id,version,name),
 FOREIGN KEY(page_id,version) REFERENCES project_document_revisions(page_id,version));
"""


class DocumentCollaborationStore:
    def document_acl(self, project_id, account_id, page_id):
        with self.read_connection() as db:
            page, _ = self._document_permission(db, project_id, account_id, page_id, "can_manage")
            rows = db.execute("""SELECT m.member_id,m.account_id,m.display_name,m.role,m.active,
                CASE WHEN m.role IN ('owner','manager') OR m.member_id=? THEN 'edit'
                     ELSE coalesce(a.access,?) END AS access,
                CASE WHEN m.role IN ('owner','manager') OR m.member_id=? THEN 0 ELSE 1 END AS can_change
                FROM members m LEFT JOIN project_document_acl a
                ON a.page_id=? AND a.member_id=m.member_id WHERE m.project_id=?
                ORDER BY m.role,m.display_name,m.member_id""",
                              (page["created_by"], page["member_access"], page["created_by"], page_id, project_id))
            return {"members": [dict(row) for row in rows]}

    def set_document_acl(self, project_id, account_id, page_id, assignments):
        with self.connection() as db:
            page, actor = self._document_permission(db, project_id, account_id, page_id, "can_manage")
            for assignment in assignments:
                target = db.execute("SELECT member_id,account_id,active,role FROM members WHERE project_id=? AND member_id=?",
                                    (project_id, assignment["member_id"])).fetchone()
                if target is None or not target["active"] or not target["account_id"]:
                    raise ProjectError("文档权限只能分配给当前项目中的有效 ReqFlow 账户。", 422)
                if target["role"] in ("owner", "manager") or target["member_id"] == page["created_by"]:
                    raise ProjectError("文档作者和项目管理员的权限不可降低。", 422)
            db.execute("DELETE FROM project_document_acl WHERE page_id=?", (page_id,))
            for assignment in assignments:
                if assignment["access"] != "inherit":
                    db.execute("INSERT INTO project_document_acl(page_id,member_id,access) VALUES(?,?,?)",
                               (page_id, assignment["member_id"], assignment["access"]))
            self._event(db, project_id, "document_acl_changed", "doc-acl:" + uuid4().hex,
                        {"page_id": page_id, "member_id": actor["member_id"]})
        return self.document_acl(project_id, account_id, page_id)

    def create_document_public_link(self, project_id, account_id, page_id):
        token = secrets.token_urlsafe(32)
        with self.connection() as db:
            _, actor = self._document_permission(db, project_id, account_id, page_id, "can_manage")
            db.execute("""INSERT INTO project_document_public_links
                (token_hash,page_id,created_by,created_at) VALUES(?,?,?,?)""",
                       (hashlib.sha256(token.encode()).hexdigest(), page_id, actor["member_id"], time.time()))
            self._event(db, project_id, "document_public_link_created", "doc-link:" + uuid4().hex,
                        {"page_id": page_id, "member_id": actor["member_id"]})
        return {"url_token": token, "access": "view"}

    def revoke_document_public_links(self, project_id, account_id, page_id):
        with self.connection() as db:
            _, actor = self._document_permission(db, project_id, account_id, page_id, "can_manage")
            db.execute("UPDATE project_document_public_links SET revoked_at=? WHERE page_id=? AND revoked_at IS NULL",
                       (time.time(), page_id))
            self._event(db, project_id, "document_public_link_revoked", "doc-link:" + uuid4().hex,
                        {"page_id": page_id, "member_id": actor["member_id"]})

    def document_public_link_status(self, project_id, account_id, page_id):
        with self.read_connection() as db:
            self._document_permission(db, project_id, account_id, page_id, "can_manage")
            active = db.execute("""SELECT 1 FROM project_document_public_links
                WHERE page_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?) LIMIT 1""",
                                (page_id, time.time())).fetchone()
            return {"active": active is not None}

    def public_document(self, token):
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with self.read_connection() as db:
            row = db.execute("""SELECT p.page_id,p.project_id,p.title,p.content,p.updated_at,
                l.token_hash FROM project_document_public_links l
                JOIN project_document_pages p ON p.page_id=l.page_id
                WHERE l.token_hash=? AND l.revoked_at IS NULL AND p.archived=0
                AND (l.expires_at IS NULL OR l.expires_at>?)""", (token_hash, time.time())).fetchone()
            if row is None:
                raise ProjectError("公开链接不存在、已撤销或已过期。", 404)
            return dict(row)

    def register_document_attachment(self, project_id, account_id, page_id, name, mime_type, size, digest, path):
        with self.connection() as db:
            _, member = self._document_permission(db, project_id, account_id, page_id, "can_edit")
            attachment_id = "att_" + uuid4().hex
            now = time.time()
            db.execute("""INSERT INTO project_document_attachments
                (attachment_id,page_id,name,mime_type,size,sha256,storage_path,created_by,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""", (attachment_id, page_id, name, mime_type, size, digest,
                                                   str(path), member["member_id"], now))
            self._event(db, project_id, "document_attachment_added", attachment_id,
                        {"page_id": page_id, "member_id": member["member_id"], "name": name})
            return {"attachment_id": attachment_id, "page_id": page_id, "name": name,
                    "mime_type": mime_type, "size": size, "created_at": now}

    def document_attachment(self, project_id, account_id, page_id, attachment_id):
        with self.read_connection() as db:
            self._document_permission(db, project_id, account_id, page_id, None)
            row = db.execute("SELECT * FROM project_document_attachments WHERE page_id=? AND attachment_id=?",
                             (page_id, attachment_id)).fetchone()
            if row is None:
                raise ProjectError("文档附件不存在。", 404)
            return dict(row)

    def document_attachments(self, project_id, account_id, page_id):
        with self.read_connection() as db:
            self._document_permission(db, project_id, account_id, page_id, None)
            rows = db.execute("""SELECT attachment_id,page_id,name,mime_type,size,created_at
                FROM project_document_attachments WHERE page_id=? ORDER BY created_at""", (page_id,))
            return [dict(row) for row in rows]

    def public_document_attachment(self, token, attachment_id):
        page = self.public_document(token)
        with self.read_connection() as db:
            row = db.execute("SELECT * FROM project_document_attachments WHERE page_id=? AND attachment_id=?",
                             (page["page_id"], attachment_id)).fetchone()
            if row is None:
                raise ProjectError("文档附件不存在。", 404)
            return dict(row)

    def public_document_attachments(self, token):
        page = self.public_document(token)
        with self.read_connection() as db:
            rows = db.execute("""SELECT attachment_id,page_id,name,mime_type,size,created_at
                FROM project_document_attachments WHERE page_id=? ORDER BY created_at""", (page["page_id"],))
            return [dict(row) for row in rows]

    def document_notifications(self, project_id, account_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            rows = db.execute("""SELECT n.notification_id,n.page_id,n.kind,n.message,n.created_at,n.read_at,p.title
                FROM project_document_notifications n JOIN project_document_pages p ON p.page_id=n.page_id
                WHERE n.project_id=? AND n.account_id=? ORDER BY n.created_at DESC LIMIT 50""",
                              (project_id, account_id))
            return {"notifications": [dict(row) for row in rows]}

    def mark_document_notifications_read(self, project_id, account_id):
        with self.connection() as db:
            self._collaborator(db, project_id, account_id)
            db.execute("UPDATE project_document_notifications SET read_at=? WHERE project_id=? AND account_id=? AND read_at IS NULL",
                       (time.time(), project_id, account_id))

    def create_document_suggestion(self, project_id, account_id, page_id, payload):
        with self.connection() as db:
            _, member = self._document_permission(db, project_id, account_id, page_id, "can_suggest")
            suggestion_id = "sug_" + uuid4().hex
            db.execute("""INSERT INTO project_document_suggestions
                (suggestion_id,page_id,anchor_from,anchor_to,quote,replacement,created_by,created_at)
                VALUES(?,?,?,?,?,?,?,?)""", (suggestion_id, page_id, payload["anchor_from"], payload["anchor_to"],
                                             payload["quote"], payload["replacement"], member["member_id"], time.time()))
            self.notify_document_collaborators(db, project_id, page_id, member["member_id"], "suggestion",
                                               payload["quote"] or "提交了文档建议")
            self._event(db, project_id, "document_suggestion_added", suggestion_id,
                        {"page_id": page_id, "member_id": member["member_id"]})
            return {"suggestion_id": suggestion_id}

    def document_suggestions(self, project_id, account_id, page_id):
        with self.read_connection() as db:
            self._document_permission(db, project_id, account_id, page_id, None)
            rows = db.execute("""SELECT s.*,m.display_name AS author_name FROM project_document_suggestions s
                JOIN members m ON m.member_id=s.created_by WHERE s.page_id=? ORDER BY s.created_at DESC""", (page_id,))
            return {"suggestions": [dict(row) for row in rows]}

    def resolve_document_suggestion(self, project_id, account_id, page_id, suggestion_id, status):
        with self.connection() as db:
            _, member = self._document_permission(db, project_id, account_id, page_id, "can_edit")
            row = db.execute("SELECT suggestion_id FROM project_document_suggestions WHERE page_id=? AND suggestion_id=? AND status='pending'",
                             (page_id, suggestion_id)).fetchone()
            if row is None:
                raise ProjectError("建议不存在或已处理。", 404)
            db.execute("UPDATE project_document_suggestions SET status=?,resolved_by=?,resolved_at=? WHERE suggestion_id=?",
                       (status, member["member_id"], time.time(), suggestion_id))
            self._event(db, project_id, "document_suggestion_resolved", "doc-suggestion:" + uuid4().hex,
                        {"page_id": page_id, "suggestion_id": suggestion_id, "status": status,
                         "member_id": member["member_id"]})
            return {"status": status}

    def create_named_document_version(self, project_id, account_id, page_id, name):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_edit")
            version = page["version"]
            named_id = "named_" + uuid4().hex
            db.execute("INSERT INTO project_document_named_versions VALUES(?,?,?,?,?,?)",
                       (named_id, page_id, version, name, member["member_id"], time.time()))
            self._event(db, project_id, "document_named_version_created", named_id,
                        {"page_id": page_id, "version": version, "member_id": member["member_id"]})
        return {"named_version_id": named_id, "version": version, "name": name}

    def named_document_versions(self, project_id, account_id, page_id):
        with self.read_connection() as db:
            self._document_permission(db, project_id, account_id, page_id, None)
            rows = db.execute("""SELECT n.named_version_id,n.version,n.name,n.created_at,m.display_name AS author_name
                FROM project_document_named_versions n JOIN members m ON m.member_id=n.created_by
                WHERE n.page_id=? ORDER BY n.created_at DESC""", (page_id,))
            return {"versions": [dict(row) for row in rows]}

    def move_document_page(self, project_id, account_id, page_id, parent_id):
        with self.connection() as db:
            page, member = self._document_permission(db, project_id, account_id, page_id, "can_manage")
            if parent_id:
                parent, _ = self._document_permission(db, project_id, account_id, parent_id, None)
                if parent_id == page_id:
                    raise ProjectError("文档不能成为自己的上级。", 422)
                ancestor = parent
                while ancestor["parent_page_id"]:
                    if ancestor["parent_page_id"] == page_id:
                        raise ProjectError("文档目录不能形成循环。", 422)
                    ancestor = self._document_page(db, project_id, ancestor["parent_page_id"])
            position = db.execute("SELECT coalesce(max(sort_order),0)+1 FROM project_document_pages WHERE project_id=? AND parent_page_id IS ? AND archived=0",
                                  (project_id, parent_id)).fetchone()[0]
            db.execute("UPDATE project_document_pages SET parent_page_id=?,sort_order=? WHERE page_id=?",
                       (parent_id, position, page_id))
            self._event(db, project_id, "document_page_moved", "doc-move:" + uuid4().hex,
                        {"page_id": page_id, "parent_page_id": parent_id, "member_id": member["member_id"]})
            return {"page_id": page_id, "parent_page_id": parent_id, "sort_order": position}

    def notify_document_collaborators(self, db, project_id, page_id, sender_member_id, kind, message, mentioned_accounts=()):
        recipients = {row[0] for row in db.execute("SELECT account_id FROM members WHERE project_id=? AND active=1 AND account_id IS NOT NULL",
                                                   (project_id,))
                      if row[0] != self._member_account(db, sender_member_id)}
        recipients.update(mentioned_accounts)
        now = time.time()
        for recipient in recipients:
            db.execute("""INSERT INTO project_document_notifications
                (notification_id,project_id,page_id,account_id,kind,message,created_at)
                VALUES(?,?,?,?,?,?,?)""", ("dn_" + uuid4().hex, project_id, page_id, recipient, kind, message[:500], now))

    @staticmethod
    def _member_account(db, member_id):
        row = db.execute("SELECT account_id FROM members WHERE member_id=?", (member_id,)).fetchone()
        return row[0] if row else None
