"""Graph-expanded retrieval and cited answers without creating governance proposals."""
import asyncio
import json
import re
import shutil
import tempfile
from pathlib import Path

from .collaboration_models import WikiAnswer
from .governance import configured_model
from .library import atomic_text, tool_text
from .library_tools import ProjectLibraryTools
from .wiki_agent import run_knowledge_agent, validate_evidence
from .wiki_graph import wikilinks
from .wiki_retrieval import ranked_sources, wiki_embeddings
from .wiki_vault import page_path


def terms(text):
    result = set(re.findall(r"[a-z0-9_-]{2,}", text.lower()))
    for block in re.findall(r"[\u4e00-\u9fff]+", text):
        result.update(block[i:i + 2] for i in range(max(1, len(block) - 1)))
    return result


def retrieve_sources(query, budget=90000, ranked_refs=None):
    tokens = terms(query["question"])
    scored = sorted(query["sources"], key=lambda source: -sum(
        (5 if token in source["title"].lower() else 0) + source["content"].lower().count(token) for token in tokens))
    knowledge = [s for s in scored if s["ref"].startswith("wiki:")]
    if ranked_refs is None:
        seeds = (knowledge if knowledge and not query["sources_only"] else scored)[:6]
    else:
        authorized = {s["ref"]: s for s in query["sources"]}
        seeds = [authorized[ref] for ref in dict.fromkeys(ranked_refs) if ref in authorized]
    keys = set()
    for source in seeds:
        keys.update(wikilinks(source["content"]))
    seed_keys = {p["topic_key"] for p in query["pages"] if any(s["path"] == page_path(p) for s in seeds)}
    for relation in query["relations"]:
        if relation["from_key"] in seed_keys:
            keys.add(relation["to_key"])
        if relation["to_key"] in seed_keys:
            keys.add(relation["from_key"])
    page_ids = {p["page_id"] for p in query["pages"] if p["topic_key"] in keys}
    refs = {ref for p in query["pages"] if any(s["path"] == page_path(p) for s in seeds) or p["page_id"] in page_ids
            for ref in json.loads(p["source_refs"])}
    paths = {page_path(p) for p in query["pages"] if p["page_id"] in page_ids}
    expanded = [s for s in scored if s["ref"] in refs or s["path"] in paths]
    selected, seen, used = [], set(), 0
    for source in seeds + expanded + (scored if ranked_refs is None else []):
        if source["ref"] in seen:
            continue
        size = len(source["content"])
        if used + min(size, 20000) > budget:
            continue
        # Keep full files for paged reads; this budget limits preferred retrieval, not source truth.
        selected.append(source)
        seen.add(source["ref"])
        used += min(size, 20000)
    return selected


class WikiQueryRunner:
    def __init__(self, store, model_factory=configured_model, timeout=150, embedding_factory=wiki_embeddings):
        self.store, self.model_factory, self.timeout = store, model_factory, timeout
        self.embedding_factory = embedding_factory

    async def answer(self, query):
        root = Path(tempfile.mkdtemp(prefix="reqflow-wiki-query-"))
        try:
            embeddings = self.embedding_factory(self.store.library_root(query["project_id"]) / ".retrieval" / "embeddings.sqlite3")
            refs, trace = await asyncio.to_thread(ranked_sources, query, embeddings) if embeddings else (None, None)
            selected = retrieve_sources(query, ranked_refs=refs)
            for source in selected:
                atomic_text(root / source["path"], tool_text(f"# {source['title']}\n\n来源：{source['ref']}\n\n{source['content']}"))
            atomic_text(root / "index.md", "# 项目知识索引\n\n" + json.dumps({"retrieval": trace, "sources": [
                {key: value for key, value in source.items() if key != "content"} for source in selected]}, ensure_ascii=False, indent=2))
            tools = ProjectLibraryTools(root)
            result = await run_knowledge_agent(query["project_id"], root, tools, self.model_factory, WikiAnswer,
                "回答用户的项目知识问题。默认优先读取已积累的 wiki/ 知识页，通过页面链接和图谱关联检索；需要核对或当前无知识页时再读原始资料。\n"
                "历史问答属于分析成果，不能代替原始证据或审批。保留相互矛盾的说法，不能把待确认事项当结论。\n"
                "只回答用户所问的内容，用自然中文说明，并在句末以 [1]、[2] 对应 source_refs 的顺序引用。资料无法回答时简短说明，不主动扩展审核意见、缺口清单或核验任务。不要生成提案或改变知识。",
                query["question"], self.timeout, validator=lambda result: validate_evidence(result.source_refs, selected, tools),
                runtime=self.store.agent_runtime)
            return result
        finally:
            shutil.rmtree(root)
