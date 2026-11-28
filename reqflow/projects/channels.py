"""Independent channel contexts; platform routing never attaches to a native group."""
import time
from uuid import uuid4

from .groups import group_number
from .models import ProjectError


def identifier(prefix):
    return prefix + "_" + uuid4().hex


class ChannelStore:
    @staticmethod
    def require_channel(db, project_id, channel):
        row = db.execute("SELECT channel FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if row is None or row[0] != channel:
            raise ProjectError("两个渠道相互独立，不能从此入口访问另一渠道的群聊。", 409)

    @staticmethod
    def require_open(db, project_id):
        row = db.execute("SELECT channel FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if row is None or row[0] == "archived":
            raise ProjectError("旧混合会话已归档，仅供查看历史，请进入独立渠道继续工作。", 409)

    @staticmethod
    def _new_context(db, owner, name, description, channel):
        pid = identifier("prj")
        db.execute("INSERT INTO projects(project_id,name,description,created_at,channel,group_code) VALUES(?,?,?,?,?,?)",
                   (pid, name, description, time.time(), channel, group_number(db)))
        db.execute("INSERT INTO members(member_id,project_id,display_name,role,account_id) VALUES(?,?,?,'owner',?)",
                   (identifier("mem"), pid, owner, owner))
        return pid

    @staticmethod
    def _route(db, project_id, tenant, chat, channel):
        binding = dict(binding_id=identifier("route"), project_id=project_id, tenant_key=tenant,
                       channel_id=chat, active=1, bound_at=time.time(), channel=channel)
        db.execute("""INSERT INTO bindings(binding_id,project_id,tenant_key,channel_id,active,bound_at,channel)
            VALUES(:binding_id,:project_id,:tenant_key,:channel_id,:active,:bound_at,:channel)""", binding)
        return binding

    def _ensure_feishu(self, db, owner, tenant, chat, name=""):
        row = db.execute("""SELECT b.* FROM bindings b JOIN projects p USING(project_id)
            WHERE b.tenant_key=? AND b.channel_id=? AND b.active=1 AND b.channel='feishu' AND p.channel='feishu'""",
                         (tenant, chat)).fetchone()
        if row:
            return dict(row)
        pid = self._new_context(db, owner, name or "飞书群 " + chat[-8:], "飞书渠道独立会话", "feishu")
        return self._route(db, pid, tenant, chat, "feishu")

    def feishu_project(self, owner, tenant, chat, name=""):
        """Provision a platform-only context; no native group ID is accepted."""
        with self.connection() as db:
            pid = self._ensure_feishu(db, owner, tenant, chat, name)["project_id"]
        return self.detail(pid, owner)

    @staticmethod
    def _feishu_member(db, project_id, tenant, sender, display_name):
        row = db.execute("""SELECT m.* FROM identities i JOIN members m ON m.member_id=i.member_id
            WHERE i.project_id=? AND i.tenant_key=? AND i.external_user_id=?""", (project_id, tenant, sender)).fetchone()
        if row:
            return dict(row) if row["active"] else None
        member_id = identifier("mem")
        db.execute("INSERT INTO members(member_id,project_id,display_name,role) VALUES(?,?,?,'member')",
                   (member_id, project_id, display_name or sender))
        db.execute("INSERT INTO identities VALUES(?,?,?,?)", (project_id, member_id, tenant, sender))
        return dict(db.execute("SELECT * FROM members WHERE member_id=?", (member_id,)).fetchone())

    def _split_legacy_context(self, db, project):
        """Keep mixed analyses as read-only history; move only original messages to clean contexts."""
        old = project["project_id"]
        members = list(db.execute("SELECT * FROM members WHERE project_id=? AND account_id IS NOT NULL", (old,)))
        owners = [m for m in members if m["role"] == "owner" and m["active"]]
        owner = owners[0]["account_id"] if owners else "default"
        db.execute("UPDATE projects SET channel='archived' WHERE project_id=?", (old,))
        db.execute("UPDATE bindings SET active=0 WHERE project_id=?", (old,))
        sources = [("reqflow", "reqflow", "")]
        sources += [("feishu", r[0], r[1]) for r in db.execute(
            "SELECT DISTINCT tenant_key,channel_id FROM inbox WHERE project_id=? AND source_channel='feishu'", (old,))]
        for channel, tenant, chat in sources:
            pid = self._new_context(db, owner, project["name"] + (" · 站内" if channel == "reqflow" else " · 飞书"),
                                    project["description"], channel)
            member_map = {}
            for member in members:
                if member["account_id"] == owner:
                    new_member = db.execute("SELECT member_id FROM members WHERE project_id=? AND account_id=?", (pid, owner)).fetchone()[0]
                elif channel == "reqflow" or member["role"] in ("owner", "manager"):
                    new_member = identifier("mem")
                    db.execute("INSERT INTO members VALUES(?,?,?,?,?,?)", (new_member, pid, member["display_name"],
                               member["role"], member["account_id"], member["active"]))
                else:
                    continue
                member_map[member["member_id"]] = new_member
            route = self._route(db, pid, tenant, chat or pid, channel)
            rows = db.execute("""SELECT * FROM inbox WHERE project_id=? AND source_channel=?
                AND (?='reqflow' OR (tenant_key=? AND channel_id=?)) ORDER BY seq""",
                              (old, channel, channel, tenant, chat)).fetchall()
            for message in rows:
                member_id = member_map.get(message["member_id"])
                if channel == "feishu":
                    participant = self._feishu_member(db, pid, tenant, message["sender_id"], message["sender_name"])
                    member_id = participant["member_id"] if participant else None
                    previous = db.execute("""SELECT m.active FROM identities i JOIN members m USING(member_id)
                        WHERE i.project_id=? AND i.tenant_key=? AND i.external_user_id=?""",
                                          (old, tenant, message["sender_id"])).fetchone()
                    if previous and not previous[0] and member_id:
                        db.execute("UPDATE members SET active=0 WHERE member_id=?", (member_id,))
                db.execute("""UPDATE inbox SET project_id=?,binding_id=?,member_id=?,tenant_key=?,channel_id=?
                    WHERE message_id=?""", (pid, route["binding_id"], member_id, tenant, chat or pid, message["message_id"]))
        db.execute("UPDATE runs SET status='cancelled' WHERE project_id=? AND status IN ('queued','running')", (old,))
        db.execute("""UPDATE runs SET delivery_status='cancelled' WHERE project_id=?
            AND delivery_status IN ('pending','failed')""", (old,))
        db.execute("""UPDATE agent_calls SET status='cancelled',error='旧混合会话已归档。'
            WHERE status='running' AND run_id IN (SELECT run_id FROM runs WHERE project_id=?)""", (old,))
        db.execute("UPDATE project_events SET status='archived' WHERE project_id=? AND status IN ('pending','processing')", (old,))

    def _migrate_channels(self, db):
        columns = {r[1] for r in db.execute("PRAGMA table_info(projects)")}
        if "channel" not in columns:
            db.execute("ALTER TABLE projects ADD COLUMN channel TEXT NOT NULL DEFAULT 'legacy'")
        for project in db.execute("SELECT * FROM projects WHERE channel='legacy'").fetchall():
            pid = project["project_id"]
            sources = {r[0] for r in db.execute("SELECT DISTINCT source_channel FROM inbox WHERE project_id=?", (pid,))}
            route = db.execute("SELECT * FROM bindings WHERE project_id=? AND active=1 AND channel='feishu'", (pid,)).fetchone()
            if sources == {"feishu", "reqflow"}:
                self._split_legacy_context(db, project)
                continue
            channel = "feishu" if "feishu" in sources or (route and not sources) else "reqflow"
            db.execute("UPDATE projects SET channel=? WHERE project_id=?", (channel, pid))
            if channel == "reqflow" and route:
                db.execute("UPDATE bindings SET active=0 WHERE binding_id=?", (route["binding_id"],))
                owner = db.execute("SELECT account_id FROM members WHERE project_id=? AND role='owner' AND account_id IS NOT NULL", (pid,)).fetchone()
                self._ensure_feishu(db, owner[0] if owner else "default", route["tenant_key"], route["channel_id"])
        # This table is a native-chat projection; Feishu remains solely in its own Inbox.
        db.execute("DELETE FROM project_chat_messages WHERE source_channel!='reqflow' OR project_id IN (SELECT project_id FROM projects WHERE channel!='reqflow')")
        db.execute("""INSERT OR IGNORE INTO project_chat_messages
            (message_id,project_id,dedup_key,inbox_message_id,sender_id,sender_name,kind,content,source_channel,created_at)
            SELECT 'chat_'||i.message_id,i.project_id,'inbox:'||i.message_id,i.message_id,i.sender_id,i.sender_name,
                'user',i.content,'reqflow',i.received_at FROM inbox i JOIN projects p USING(project_id)
            WHERE i.source_channel='reqflow' AND p.channel='reqflow' ORDER BY i.seq""")
        db.execute("""UPDATE project_connections SET status='revoked' WHERE status IN ('pending','active') AND
            ((SELECT channel FROM projects WHERE project_id=project_a)!=(SELECT channel FROM projects WHERE project_id=project_b)
             OR project_a IN (SELECT project_id FROM projects WHERE channel='archived')
             OR project_b IN (SELECT project_id FROM projects WHERE channel='archived'))""")
        db.execute("""UPDATE project_outbox SET status='cancelled',lease_token=NULL,lease_until=NULL
            WHERE status NOT IN ('sent','cancelled') AND
            (project_id IN (SELECT project_id FROM projects WHERE channel='archived')
             OR connection_id IN (SELECT connection_id FROM project_connections WHERE status='revoked')
             OR (channel IN ('feishu','reqflow') AND channel!=(SELECT channel FROM projects p WHERE p.project_id=project_outbox.project_id)))""")
