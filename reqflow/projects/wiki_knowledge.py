"""Project knowledge lifecycle, configuration, reviews and durable answers."""
import json
import time
from uuid import uuid4

from .models import ProjectError

DEFAULT_SCHEMA = """将实际资料、成员原话和项目记忆整理为具体笔记，每页围绕一个功能、对象、选择或事件。
标题直接说明内容，正文用短段落或少量要点记录有来源的事实、要求、理由和变化；必要时保留说话人、时间与语境。
同一功能的输入、输出和限制合在同一笔记，不为每句话拆页。不反复附审批或信息缺失声明，来源没写的说话人、日期与细节直接省略。
不按项目概览、功能构成、技术选型、评分、治理状态等栏目生成报告，不补写来源未提到的方案、指标或风险。
只在有来源支持、以后会复用、无法自然并入已有笔记时才新建页面，优先更新同一主题。没有新事实就不生成文档。
空模板、占位稿、重复请求、整理过程、审批计数、状态条目清单、缺口分析和审核意见不建立知识页。
目录只是分类，不要求凑齐页面。实体放 wiki/entities/，具体需求放 wiki/requirements/，明确选择放 wiki/decisions/，其他笔记放 wiki/topics/；历史问答保存在 wiki/queries/。
原始资料在 raw/ 留存，不要求每份资料生成摘要。其他已有页面类型可按实际内容使用。
同一主题复用已有标识；新增证据更新原笔记，不重复建立同义页面，没有实质内容时不建页。
关系区分关联、依赖、支持、冲突、定义和决策。关系必须有可追溯依据。
成员提出的要求和反馈按原话记下，模型分析和推断不能当作事实。不推测组织归属、动机或因果；未提及的内容省略，不写未确认、缺少依据等审核段落。
不同说法只记录各自表达，不裁决、不追问。来源与版本保存在元数据，正文直接记事实，不重复标题或列来源章节。
人工页面不可覆盖，必要改动保留为人工内容更新建议；成员删除的页面不自动恢复。"""

COMPILATION_POLICY = "fact-notes-v1"

LEGACY_SCHEMA = """按项目问题组织知识，而不是按上传文件建立孤立摘要。
实体放 wiki/entities/，概念放 wiki/concepts/，来源摘要放 wiki/sources/，跨来源综合放 wiki/synthesis/，对比分析放 wiki/comparisons/。
需求、决策和风险分别放 wiki/requirements/、wiki/decisions/、wiki/risks/，其他主题放 wiki/topics/；历史问答保存在 wiki/queries/。
同一概念复用已有主题标识；新增证据更新原节点，不重复建立同义页面。
关系区分关联、依赖、支持、冲突、定义和决策。关系必须有可追溯依据。
讨论记忆属于待确认分析；已审批状态才是正式事实。保留分歧，不自动裁决。
每页保留来源，正文用中文及双向链接。人工页面不可覆盖，改动建议进入待确认。"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_wiki_settings (
 project_id TEXT PRIMARY KEY REFERENCES projects, purpose TEXT NOT NULL, schema TEXT NOT NULL,
 overview TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS project_wiki_relations (
 project_id TEXT NOT NULL REFERENCES projects, from_key TEXT NOT NULL, to_key TEXT NOT NULL,
 kind TEXT NOT NULL, description TEXT NOT NULL, source_refs TEXT NOT NULL,
 PRIMARY KEY(project_id,from_key,to_key,kind));
CREATE TABLE IF NOT EXISTS project_wiki_source_cache (
 project_id TEXT NOT NULL REFERENCES projects, path TEXT NOT NULL, digest TEXT NOT NULL,
 PRIMARY KEY(project_id,path));
CREATE TABLE IF NOT EXISTS project_wiki_reviews (
 review_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects, kind TEXT NOT NULL,
 title TEXT NOT NULL, detail TEXT NOT NULL, page_keys TEXT NOT NULL, source_refs TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'open', comment TEXT NOT NULL DEFAULT '',
 reviewed_by TEXT REFERENCES members, created_at REAL NOT NULL, updated_at REAL NOT NULL,
 UNIQUE(project_id,kind,title,detail));
CREATE TABLE IF NOT EXISTS project_wiki_queries (
 query_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects,
 question TEXT NOT NULL, sources_only INTEGER NOT NULL, status TEXT NOT NULL,
 answer TEXT, citations TEXT NOT NULL DEFAULT '[]', error TEXT,
 created_by TEXT NOT NULL REFERENCES members, created_at REAL NOT NULL, finished_at REAL);
CREATE INDEX IF NOT EXISTS project_wiki_queries_project ON project_wiki_queries(project_id,created_at);
"""


class WikiKnowledgeStore:
    @staticmethod
    def _migrate_wiki(db):
        for table in ("project_wiki_pages", "project_wiki_revisions"):
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            for name, definition in (("page_type", "TEXT NOT NULL DEFAULT 'topic'"), ("tags", "TEXT NOT NULL DEFAULT '[]'")):
                if name not in columns:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
        columns = {row[1] for row in db.execute("PRAGMA table_info(project_wiki_jobs)")}
        if "analysis" not in columns:
            db.execute("ALTER TABLE project_wiki_jobs ADD COLUMN analysis TEXT")
        columns = {row[1] for row in db.execute("PRAGMA table_info(project_wiki_pages)")}
        if "archived" not in columns:
            db.execute("ALTER TABLE project_wiki_pages ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")

    @staticmethod
    def _wiki_settings(db, project_id):
        row = db.execute("SELECT * FROM project_wiki_settings WHERE project_id=?", (project_id,)).fetchone()
        if row:
            settings = dict(row)
            if settings["schema"] == LEGACY_SCHEMA:
                settings["schema"] = DEFAULT_SCHEMA
            return settings
        project = db.execute("SELECT name,description FROM projects WHERE project_id=?", (project_id,)).fetchone()
        return {"purpose": project["description"] or project["name"], "schema": DEFAULT_SCHEMA, "overview": "", "version": 0}

    def save_wiki_settings(self, project_id, account_id, payload):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id, manage=True)
            current = self._wiki_settings(db, project_id)
            if current["version"] != payload["version"]:
                raise ProjectError("知识库规则已变化，请刷新后重试。", 409)
            db.execute("""INSERT INTO project_wiki_settings(project_id,purpose,schema,overview,version) VALUES(?,?,?,?,?)
                ON CONFLICT(project_id) DO UPDATE SET purpose=excluded.purpose,schema=excluded.schema,version=excluded.version""",
                       (project_id, payload["purpose"], payload["schema"], current["overview"], current["version"] + 1))
            self._queue_wiki(db, project_id, "knowledge_rules_updated")
            self._event(db, project_id, "wiki_rules_saved", "rules:" + uuid4().hex, {"member_id": member["member_id"]})
            return self._wiki_settings(db, project_id)

    @staticmethod
    def _wiki_reviews(db, project_id):
        result = []
        for row in db.execute("SELECT * FROM project_wiki_reviews WHERE project_id=? ORDER BY created_at DESC", (project_id,)):
            value = dict(row)
            for field in ("page_keys", "source_refs"):
                value[field] = json.loads(value[field])
            result.append(value)
        return result

    @staticmethod
    def _add_wiki_review(db, project_id, review):
        now = time.time()
        db.execute("""INSERT OR IGNORE INTO project_wiki_reviews
            (review_id,project_id,kind,title,detail,page_keys,source_refs,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?)""", ("review_" + uuid4().hex, project_id, review.kind, review.title, review.detail,
                                          json.dumps(review.page_keys), json.dumps(review.source_refs), now, now))

    def resolve_wiki_review(self, project_id, account_id, review_id, payload):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id, manage=True)
            self._owned_row(db, "project_wiki_reviews", "review_id", project_id, review_id)
            db.execute("UPDATE project_wiki_reviews SET status=?,comment=?,reviewed_by=?,updated_at=? WHERE review_id=?",
                       (payload["status"], payload["comment"], member["member_id"], time.time(), review_id))
            self._event(db, project_id, "wiki_reviewed", "review:" + uuid4().hex, {"review_id": review_id})
            return {"status": payload["status"]}

    def save_wiki_analysis(self, job_id, analysis):
        with self.connection() as db:
            db.execute("UPDATE project_wiki_jobs SET analysis=? WHERE job_id=? AND status='running'", (analysis.model_dump_json(), job_id))

    def begin_wiki_query(self, project_id, account_id, question, sources_only, queued=False):
        with self.connection() as db:
            member = self._collaborator(db, project_id, account_id)
            sources = self._library_sources(db, project_id) if sources_only else self._knowledge_sources(db, project_id)
            if not sources:
                raise ProjectError("当前项目还没有可查询的知识。")
            query_id = "query_" + uuid4().hex
            db.execute("""INSERT INTO project_wiki_queries
                (query_id,project_id,question,sources_only,status,created_by,created_at) VALUES(?,?,?,?,?,?,?)""",
                       (query_id, project_id, question, sources_only, "pending" if queued else "running", member["member_id"], time.time()))
            pages = [dict(row) for row in db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND archived=0", (project_id,))]
            relations = [dict(r) for r in db.execute("SELECT * FROM project_wiki_relations WHERE project_id=?", (project_id,))]
            return {"query_id": query_id, "project_id": project_id, "question": question, "sources_only": sources_only,
                    "sources": sources, "pages": pages, "relations": relations}

    def claim_wiki_query(self, query_id=None):
        with self.connection() as db:
            row = db.execute("""SELECT q.* FROM project_wiki_queries q WHERE status='pending' AND NOT EXISTS
                (SELECT 1 FROM project_wiki_queries active WHERE active.project_id=q.project_id AND active.status='running')
                AND (? IS NULL OR q.query_id=?) ORDER BY created_at LIMIT 1""", (query_id, query_id)).fetchone()
            if row is None:
                return None
            member = db.execute("SELECT account_id FROM members WHERE member_id=? AND active=1", (row["created_by"],)).fetchone()
            if member is None:
                db.execute("UPDATE project_wiki_queries SET status='failed',error='提问者已离开项目。',finished_at=? WHERE query_id=?", (time.time(), row["query_id"]))
                return None
            self._collaborator(db, row["project_id"], member["account_id"])
            sources = self._library_sources(db, row["project_id"]) if row["sources_only"] else self._knowledge_sources(db, row["project_id"])
            pages = [dict(r) for r in db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND archived=0", (row["project_id"],))]
            relations = [dict(r) for r in db.execute("SELECT * FROM project_wiki_relations WHERE project_id=?", (row["project_id"],))]
            db.execute("UPDATE project_wiki_queries SET status='running' WHERE query_id=?", (row["query_id"],))
            self._event(db, row["project_id"], "wiki_query_started", "started:" + row["query_id"], {"query_id": row["query_id"]})
            return {**dict(row), "account_id": member["account_id"], "sources": sources, "pages": pages, "relations": relations}

    def finish_wiki_query(self, query, result=None, error=None):
        sources = {s["ref"]: s for s in query["sources"]}
        refs = result.source_refs if result else []
        if not set(refs) <= sources.keys():
            raise ProjectError("问答引用了当前项目之外的知识。")
        citations = [{"ref": ref, "title": sources[ref]["title"], "path": sources[ref]["path"],
                      "excerpt": sources[ref]["content"][:1200]} for ref in refs]
        with self.connection() as db:
            db.execute("""UPDATE project_wiki_queries SET status=?,answer=?,citations=?,error=?,finished_at=?
                WHERE query_id=? AND status='running'""", ("failed" if error else "succeeded", result.answer if result else None,
                  json.dumps(citations, ensure_ascii=False), error, time.time(), query["query_id"]))
            self._event(db, query["project_id"], "wiki_answered", query["query_id"], {"query_id": query["query_id"]})

    def wiki_queries(self, project_id, account_id):
        with self.connection() as db:
            self._collaborator(db, project_id, account_id)
            return self._wiki_queries(db, project_id)

    @staticmethod
    def _wiki_queries(db, project_id):
        rows = []
        for row in db.execute("SELECT * FROM project_wiki_queries WHERE project_id=? ORDER BY created_at DESC LIMIT 30", (project_id,)):
            item = dict(row)
            item["citations"] = json.loads(item["citations"])
            rows.append(item)
        return rows
