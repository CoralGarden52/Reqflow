"""Versioned project wiki with durable compilation jobs and source validation."""
import hashlib
import json
import time
from uuid import uuid4

from .models import ProjectError
from .wiki_graph import build_graph, related_pages
from .wiki_knowledge import COMPILATION_POLICY


def fingerprint(sources):
    return hashlib.sha256(json.dumps(sources, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class WikiStore:
    def _queue_wiki(self, db, project_id, reason):
        channel = db.execute("SELECT channel FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if channel is None or channel["channel"] != "reqflow":
            return None
        valid = {source["ref"] for source in self._library_sources(db, project_id)}
        for page in db.execute("SELECT page_id,source_refs FROM project_wiki_pages WHERE project_id=?", (project_id,)):
            if not set(json.loads(page["source_refs"])) <= valid:
                db.execute("UPDATE project_wiki_pages SET stale=1 WHERE page_id=?", (page["page_id"],))
        pending = db.execute("SELECT job_id FROM project_wiki_jobs WHERE project_id=? AND status='pending'", (project_id,)).fetchone()
        if pending:
            if reason != "chat_message":
                db.execute("UPDATE project_wiki_jobs SET reason=? WHERE job_id=?", (reason, pending["job_id"]))
            return pending["job_id"]
        job_id = "wiki_job_" + uuid4().hex
        db.execute("""INSERT INTO project_wiki_jobs(job_id,project_id,status,reason,created_at)
            VALUES(?,?,'pending',?,?)""", (job_id, project_id, reason, time.time()))
        return job_id

    def request_wiki(self, project_id, account_id, reason="member_request"):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            if not self._library_sources(db, project_id):
                raise ProjectError("请先上传资料、添加记事，或整理项目讨论后再更新 Wiki。")
            job_id = self._queue_wiki(db, project_id, reason)
            self._event(db, project_id, "wiki_requested", "wiki:" + uuid4().hex,
                        {"job_id": job_id, "member_id": member["member_id"]})
            return {"job_id": job_id, "status": "pending"}

    @staticmethod
    def _page(row):
        page = dict(row)
        page["source_refs"] = json.loads(page["source_refs"])
        page["tags"] = json.loads(page["tags"])
        return page

    def wiki_pages(self, project_id, account_id):
        with self.connection() as db:
            self._collaborator(db, project_id, account_id)
            raw_pages = [dict(row) for row in db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND archived=0 ORDER BY updated_at DESC", (project_id,))]
            sources = self._library_sources(db, project_id)
            relations = [dict(row) for row in db.execute("SELECT * FROM project_wiki_relations WHERE project_id=?", (project_id,))]
            graph, issues = build_graph(raw_pages, sources, relations)
            pages = [self._page(row) for row in raw_pages]
            for page in pages:
                del page["content"]
            jobs = [dict(row) for row in db.execute("""SELECT job_id,status,reason,result,error,created_at,finished_at
                FROM project_wiki_jobs WHERE project_id=? ORDER BY created_at DESC LIMIT 20""", (project_id,))]
            return {"pages": pages, "jobs": jobs, "graph": graph, "issues": issues,
                    "settings": self._wiki_settings(db, project_id), "reviews": self._wiki_reviews(db, project_id),
                    "queries": self._wiki_queries(db, project_id),
                    "sources": [{k: value for k, value in source.items() if k != "content"}
                                for source in self._library_sources(db, project_id)]}

    def wiki_page(self, project_id, account_id, page_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            page = self._owned_row(db, "project_wiki_pages", "page_id", project_id, page_id)
            if page["archived"]:
                raise ProjectError("笔记已删除。", 404)
            page["source_refs"] = json.loads(page["source_refs"])
            page["tags"] = json.loads(page["tags"])
            pages = [dict(row) for row in db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND archived=0", (project_id,))]
            relations = [dict(row) for row in db.execute("SELECT * FROM project_wiki_relations WHERE project_id=?", (project_id,))]
            graph, _ = build_graph(pages, self._library_sources(db, project_id), relations)
            page["related"] = related_pages(next(p for p in pages if p["page_id"] == page_id), pages, graph)
            page["backlinks"] = [edge for edge in graph["edges"] if edge["target"] == page_id and edge["kind"] not in ("cites", "shared_source")]
            page["revisions"] = [dict(row) for row in db.execute("""SELECT version,title,origin,updated_by,created_at
                FROM project_wiki_revisions WHERE page_id=? ORDER BY version DESC""", (page_id,))]
            return page

    def wiki_revision(self, project_id, account_id, page_id, version):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            self._owned_row(db, "project_wiki_pages", "page_id", project_id, page_id)
            row = db.execute("SELECT * FROM project_wiki_revisions WHERE page_id=? AND version=?", (page_id, version)).fetchone()
            if row is None:
                raise ProjectError("Wiki 历史版本不存在。", 404)
            return self._page(row)

    @staticmethod
    def _write_page(db, project_id, title, content, refs, origin, topic_key, member_id=None, old=None, page_type=None, tags=None):
        now = time.time()
        page_id = old["page_id"] if old else "wiki_" + uuid4().hex
        version = old["version"] + 1 if old else 1
        encoded_refs = json.dumps(refs, ensure_ascii=False)
        if old:
            db.execute("""UPDATE project_wiki_pages SET title=?,content=?,source_refs=?,origin=?,version=?,
                stale=0,updated_by=?,updated_at=? WHERE page_id=?""", (title, content, encoded_refs, origin, version, member_id, now, page_id))
        else:
            db.execute("""INSERT INTO project_wiki_pages
                (page_id,project_id,topic_key,title,content,source_refs,origin,version,updated_by,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""", (page_id, project_id, topic_key, title, content, encoded_refs, origin, version, member_id, now))
        kind = page_type if page_type is not None else old["page_type"] if old else "topic"
        labels = json.dumps(tags, ensure_ascii=False) if tags is not None else old["tags"] if old else "[]"
        db.execute("""INSERT INTO project_wiki_revisions
            (page_id,version,title,content,source_refs,origin,updated_by,created_at,page_type,tags)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (page_id, version, title, content, encoded_refs, origin, member_id, now, kind, labels))
        db.execute("UPDATE project_wiki_pages SET page_type=?,tags=? WHERE page_id=?", (kind, labels, page_id))
        return page_id

    def save_wiki_page(self, project_id, account_id, payload, page_id=None):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            valid = {source["ref"] for source in self._library_sources(db, project_id)}
            current_sources = valid.copy()
            old = self._owned_row(db, "project_wiki_pages", "page_id", project_id, page_id) if page_id else None
            if old and old["archived"]:
                raise ProjectError("笔记已删除。", 404)
            if old and payload["version"] != old["version"]:
                raise ProjectError("Wiki 已被修改，请刷新后重试。", 409)
            # Historic citations remain visible while a member revises an existing page.
            if old:
                valid.update(json.loads(old["source_refs"]))
            if not set(payload["source_refs"]) <= valid:
                raise ProjectError("Wiki 引用了不属于本项目的资料。")
            key = old["topic_key"] if old else "manual-" + uuid4().hex
            page_id = self._write_page(db, project_id, payload["title"], payload["content"], payload["source_refs"],
                                       "manual", key, member["member_id"], old, payload.get("page_type"), payload.get("tags"))
            if not set(payload["source_refs"]) <= current_sources:
                db.execute("UPDATE project_wiki_pages SET stale=1 WHERE page_id=?", (page_id,))
            self._event(db, project_id, "wiki_page_saved", "page:" + uuid4().hex,
                        {"page_id": page_id, "member_id": member["member_id"]})
        self.export_library(project_id)
        return self.wiki_page(project_id, account_id, page_id)

    def delete_wiki_page(self, project_id, account_id, page_id, version):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            page = self._owned_row(db, "project_wiki_pages", "page_id", project_id, page_id)
            if page["version"] != version:
                raise ProjectError("笔记已被修改，请刷新后重试。", 409)
            db.execute("UPDATE project_wiki_pages SET archived=1 WHERE page_id=?", (page_id,))
            db.execute("DELETE FROM project_wiki_relations WHERE project_id=? AND (from_key=? OR to_key=?)",
                       (project_id, page["topic_key"], page["topic_key"]))
            db.execute("UPDATE project_wiki_settings SET overview='' WHERE project_id=?", (project_id,))
            self._event(db, project_id, "wiki_page_deleted", "page:" + uuid4().hex,
                        {"page_id": page_id, "member_id": member["member_id"]})
        self.export_library(project_id)
        return {"status": "deleted"}

    def claim_wiki_job(self, exclude=(), settle_seconds=0, job_id=None):
        with self.connection() as db:
            rows = db.execute("""SELECT * FROM project_wiki_jobs AS jobs WHERE status='pending' AND NOT EXISTS
                (SELECT 1 FROM project_documents AS docs WHERE docs.project_id=jobs.project_id
                 AND docs.status IN ('pending','processing')) AND NOT EXISTS
                (SELECT 1 FROM project_wiki_jobs AS active WHERE active.project_id=jobs.project_id
                 AND active.status='running') AND (? IS NULL OR jobs.job_id=?) ORDER BY created_at""", (job_id, job_id)).fetchall()
            row = next((row for row in rows if row["project_id"] not in exclude and (
                row["reason"] != "chat_message" or db.execute(
                    "SELECT max(received_at) FROM inbox WHERE project_id=?", (row["project_id"],)).fetchone()[0] <= time.time() - settle_seconds)), None)
            if row is None:
                return None
            sources = self._library_sources(db, row["project_id"])
            settings = self._wiki_settings(db, row["project_id"])
            digests = {s["path"]: fingerprint([s, {"purpose": settings["purpose"], "schema": settings["schema"],
                                                   "policy": COMPILATION_POLICY}]) for s in sources}
            cached = {r["path"]: r["digest"] for r in db.execute("SELECT path,digest FROM project_wiki_source_cache WHERE project_id=?", (row["project_id"],))}
            pages = [dict(p) for p in db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND archived=0", (row["project_id"],))]
            deleted = [dict(p) for p in db.execute("SELECT topic_key,title FROM project_wiki_pages WHERE project_id=? AND archived=1", (row["project_id"],))]
            snapshot = {"fingerprint": fingerprint(sources),
                        "sources": [{k: value for k, value in source.items() if k != "content"} for source in sources],
                        "page_versions": {p["page_id"]: p["version"] for p in pages},
                        "settings_version": settings["version"], "digests": digests,
                        "changed_paths": [path for path, digest in digests.items() if cached.get(path) != digest],
                        "removed_paths": sorted(cached.keys() - digests.keys())}
            db.execute("UPDATE project_wiki_jobs SET status='running',snapshot=? WHERE job_id=?", (json.dumps(snapshot, ensure_ascii=False), row["job_id"]))
            self._event(db, row["project_id"], "wiki_started", row["job_id"], {"job_id": row["job_id"]})
            relations = [dict(r) for r in db.execute("SELECT * FROM project_wiki_relations WHERE project_id=?", (row["project_id"],))]
            return {**dict(row), "sources": sources, "pages": pages, "snapshot": snapshot, "settings": settings, "relations": relations, "deleted_topics": deleted}

    def finish_wiki_job(self, job_id, result=None, error=None):
        with self.connection() as db:
            job = db.execute("SELECT * FROM project_wiki_jobs WHERE job_id=? AND status='running'", (job_id,)).fetchone()
            if job is None:
                return
            project_id = job["project_id"]
            snapshot = json.loads(job["snapshot"])
            settings = self._wiki_settings(db, project_id)
            active_ids = {r[0] for r in db.execute("SELECT page_id FROM project_wiki_pages WHERE project_id=? AND archived=0", (project_id,))}
            stale = (fingerprint(self._library_sources(db, project_id)) != snapshot["fingerprint"]
                     or settings["version"] != snapshot["settings_version"]
                     or not snapshot["page_versions"].keys() <= active_ids)
            if not error and not stale:
                allowed = {source["ref"] for source in snapshot["sources"]}
                keys = set()
                existing_keys = {r[0] for r in db.execute("SELECT topic_key FROM project_wiki_pages WHERE project_id=? AND archived=0", (project_id,))}
                available = existing_keys | {p.key for p in result.pages}
                for relation in result.relations:
                    if relation.from_key not in available or relation.to_key not in available or relation.from_key == relation.to_key or not set(relation.source_refs) <= allowed:
                        raise ProjectError("知识关系端点或依据无效，原有图谱未改变。")
                for review in result.reviews:
                    if not set(review.source_refs) <= allowed or not set(review.page_keys) <= available:
                        raise ProjectError("待确认事项的节点或来源无效。")
                written = set()
                for page in result.pages:
                    if page.key in keys or not set(page.source_refs) <= allowed:
                        raise ProjectError("Wiki 输出包含重复主题或无效来源，原有页面未改变。")
                    keys.add(page.key)
                    old = db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND topic_key=?", (project_id, page.key)).fetchone()
                    if old and old["archived"]:
                        raise ProjectError("已删除的笔记不能由知识整理自动恢复。")
                    if old and (old["origin"] == "manual" or snapshot["page_versions"].get(old["page_id"]) != old["version"]):
                        from .collaboration_models import WikiReview
                        self._add_wiki_review(db, project_id, WikiReview(kind="manual_update", title="请复核「" + old["title"] + "」的新资料",
                            detail=page.content[:4000], page_keys=[page.key], source_refs=page.source_refs))
                        continue
                    self._write_page(db, project_id, page.title, page.content, page.source_refs, "agent", page.key,
                                     old=old, page_type=page.page_type, tags=page.tags)
                    written.add(page.key)
                for key in written:
                    db.execute("DELETE FROM project_wiki_relations WHERE project_id=? AND from_key=?", (project_id, key))
                for relation in result.relations:
                    if relation.from_key in written:
                        db.execute("INSERT OR REPLACE INTO project_wiki_relations VALUES(?,?,?,?,?,?)",
                                   (project_id, relation.from_key, relation.to_key, relation.kind, relation.description,
                                    json.dumps(relation.source_refs, ensure_ascii=False)))
                for review in result.reviews:
                    self._add_wiki_review(db, project_id, review)
                if result.overview:
                    db.execute("""INSERT INTO project_wiki_settings(project_id,purpose,schema,overview,version) VALUES(?,?,?,?,?)
                        ON CONFLICT(project_id) DO UPDATE SET overview=excluded.overview""",
                               (project_id, settings["purpose"], settings["schema"], result.overview, settings["version"]))
                db.execute("DELETE FROM project_wiki_source_cache WHERE project_id=?", (project_id,))
                db.executemany("INSERT INTO project_wiki_source_cache VALUES(?,?,?)", [(project_id, path, digest) for path, digest in snapshot["digests"].items()])
            if stale and not error:
                self._queue_wiki(db, project_id, "sources_changed")
            status = "failed" if error else "superseded" if stale else "succeeded"
            db.execute("UPDATE project_wiki_jobs SET status=?,result=?,error=?,finished_at=? WHERE job_id=?",
                       (status, result.summary if result else None, error, time.time(), job_id))
            self._event(db, project_id, "wiki_finished", "finished:" + job_id, {"job_id": job_id, "status": status})

    def wiki_tool_event(self, job_id, record):
        with self.connection() as db:
            db.execute("INSERT INTO project_wiki_tools(job_id,payload,created_at) VALUES(?,?,?)",
                       (job_id, json.dumps(record, ensure_ascii=False, default=str), time.time()))

    def wiki_job(self, project_id, account_id, job_id):
        with self.read_connection() as db:
            self._collaborator(db, project_id, account_id)
            job = self._owned_row(db, "project_wiki_jobs", "job_id", project_id, job_id)
            job["tools"] = [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM project_wiki_tools WHERE job_id=? ORDER BY seq", (job_id,))]
            return job

    def recover_library(self):
        with self.connection() as db:
            db.execute("UPDATE project_documents SET status='pending' WHERE status='processing'")
            db.execute("UPDATE project_wiki_queries SET status='pending' WHERE status='running'")
            for row in db.execute("SELECT job_id,project_id FROM project_wiki_jobs WHERE status='running'").fetchall():
                db.execute("UPDATE project_wiki_jobs SET status='interrupted',finished_at=? WHERE job_id=?", (time.time(), row["job_id"]))
                self._queue_wiki(db, row["project_id"], "recovery")
