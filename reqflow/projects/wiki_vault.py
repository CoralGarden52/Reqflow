"""Markdown vault projections. The database remains the transactional source of truth."""
import json
import re

TYPE_DIRS = {"entity": "entities", "concept": "concepts", "source": "sources", "synthesis": "synthesis",
             "comparison": "comparisons", "decision": "decisions", "requirement": "requirements", "risk": "risks", "topic": "topics"}


def page_path(page):
    return f"wiki/{TYPE_DIRS[page['page_type']]}/{page['topic_key']}.md"


def frontmatter(metadata):
    return "---\n" + "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in metadata.items()) + "\n---\n\n"


def render_page(page, relations=()):
    metadata = {"title": page["title"], "key": page["topic_key"], "type": page["page_type"],
                "tags": json.loads(page["tags"]), "sources": json.loads(page["source_refs"]),
                "version": page["version"], "updated_at": page["updated_at"], "origin": page["origin"], "stale": bool(page["stale"])}
    related = [relation for relation in relations if relation["from_key"] == page["topic_key"]]
    metadata["relations"] = [{"target": r["to_key"], "kind": r["kind"], "sources": json.loads(r["source_refs"])} for r in related]
    links = "\n\n## 关联知识\n\n" + "\n".join(f"- [[{r['to_key']}]]：{r['description']}" for r in related) if related else ""
    return frontmatter(metadata) + f"# {page['title']}\n\n{page['content']}" + links + "\n"


def export_vault(store, project_id, db):
    from .library import atomic_text, datetime_label, tool_text
    from .wiki_graph import build_graph

    root = store.library_root(project_id)
    sources = store._library_sources(db, project_id)
    pages = [dict(r) for r in db.execute("SELECT * FROM project_wiki_pages WHERE project_id=? AND archived=0 ORDER BY topic_key", (project_id,))]
    relations = [dict(r) for r in db.execute("SELECT * FROM project_wiki_relations WHERE project_id=?", (project_id,))]
    jobs = [dict(r) for r in db.execute("SELECT * FROM project_wiki_jobs WHERE project_id=? ORDER BY created_at DESC LIMIT 200", (project_id,))]
    queries = [dict(r) for r in db.execute("SELECT * FROM project_wiki_queries WHERE project_id=? AND status='succeeded' ORDER BY created_at DESC", (project_id,))]
    settings = store._wiki_settings(db, project_id)
    for directory in ("raw/sources", "raw/assets", ".llm-wiki", ".obsidian", "wiki/queries", *(f"wiki/{d}" for d in TYPE_DIRS.values())):
        (root / directory).mkdir(parents=True, exist_ok=True)
    expected = {source["path"] for source in sources} | {page_path(page) for page in pages} | {f"wiki/queries/{q['query_id']}.md" for q in queries}
    manifest_path = root / ".llm-wiki" / "manifest.json"
    if manifest_path.exists():
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        for relative in previous["source_paths"] + previous["pages"]:
            if relative not in expected and re.fullmatch(r"raw/sources/(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.extracted\.md", relative):
                (root / relative).unlink(missing_ok=True)
            elif relative not in expected and re.fullmatch(r"wiki/[a-z]+/[a-z][a-z0-9-]{0,70}\.md", relative):
                (root / relative).unlink(missing_ok=True)
    for source in sources:
        atomic_text(root / source["path"], frontmatter({"title": source["title"], "ref": source["ref"], "type": "raw"})
                    + tool_text(f"# {source['title']}\n\n来源：{source['ref']}\n\n{source['content']}\n"))
    for document in db.execute("SELECT * FROM project_documents WHERE project_id=?", (project_id,)):
        old = root / "originals" / (document["document_id"] + document["extension"])
        target = root / "raw" / "sources" / (document["document_id"] + document["extension"])
        if old.exists() and not target.exists():
            old.replace(target)
    for page in pages:
        atomic_text(root / page_path(page), tool_text(render_page(page, relations)))
    for query in queries:
        citations = json.loads(query["citations"])
        atomic_text(root / f"wiki/queries/{query['query_id']}.md", frontmatter({"title": query["question"], "type": "query",
                    "sources": [c["ref"] for c in citations], "created_at": query["created_at"]}) + f"# {query['question']}\n\n{query['answer']}\n\n## 依据\n\n"
                    + "\n".join(f"{i + 1}. {c['title']}\n\n{c['excerpt']}" for i, c in enumerate(citations)))
    lines = ["# 项目知识索引", "", "## 知识页面"]
    lines += [f"- [[{p['topic_key']}|{p['title']}]] · {p['page_type']} · {page_path(p)}" for p in pages]
    lines += ["", "## 原始资料与项目记忆"] + [f"- [{s['title']}](../{s['path']}) — {s['ref']}" for s in sources]
    lines += ["", "## 问答与研究"] + [f"- [{q['question']}](queries/{q['query_id']}.md)" for q in queries]
    atomic_text(root / "wiki/index.md", "\n".join(lines) + "\n")
    atomic_text(root / "wiki/overview.md", settings["overview"] or "# 全局知识概览\n\n尚未完成知识摄入。\n")
    atomic_text(root / "wiki/log.md", "# 知识更新日志\n\n" + "\n".join(
        f"- {datetime_label(j['created_at'])} · {j['status']} · {j['result'] or j['reason']}" for j in jobs) + "\n")
    atomic_text(root / "purpose.md", settings["purpose"])
    atomic_text(root / "schema.md", settings["schema"])
    atomic_text(manifest_path, json.dumps({"version": 1, "project_id": project_id, "source_paths": [s["path"] for s in sources],
                "pages": [page_path(p) for p in pages]}, ensure_ascii=False, indent=2))
    graph, issues = build_graph(pages, sources, relations)
    atomic_text(root / ".llm-wiki/graph.json", json.dumps(graph, ensure_ascii=False))
    atomic_text(root / ".llm-wiki/reviews.json", json.dumps({"reviews": store._wiki_reviews(db, project_id), "lint": issues}, ensure_ascii=False))
    atomic_text(root / ".llm-wiki/source-cache.json", json.dumps({row["path"]: row["digest"] for row in db.execute(
        "SELECT path,digest FROM project_wiki_source_cache WHERE project_id=?", (project_id,))}, ensure_ascii=False, indent=2))
    if not (root / ".obsidian/app.json").exists():
        atomic_text(root / ".obsidian/app.json", '{"useMarkdownLinks":false}\n')
    return root
