import json
from types import SimpleNamespace

import pytest

from reqflow.projects.collaboration_models import WikiAnswer
from reqflow.projects.models import ProjectError
from reqflow.projects.wiki_query import WikiQueryRunner, retrieve_sources
from reqflow.retrieval.embeddings import CachedEmbeddings


def test_ranked_seeds_keep_graph_evidence_but_not_unrelated_sources():
    query = {"question": "认证", "sources_only": False,
             "sources": [{"ref": "wiki:a", "title": "A", "path": "wiki/concepts/a.md", "content": "[[b]]"},
                         {"ref": "raw", "title": "证据", "path": "raw/r.md", "content": "事实"},
                         {"ref": "unrelated", "title": "无关", "path": "raw/u.md", "content": "别的事"}],
             "pages": [{"topic_key": "a", "page_id": "a", "page_type": "concept", "source_refs": '["raw"]'},
                       {"topic_key": "b", "page_id": "b", "page_type": "concept", "source_refs": '[]'}], "relations": []}
    assert [source["ref"] for source in retrieve_sources(query, ranked_refs=["wiki:a", "unauthorized"])] == ["wiki:a", "raw"]


@pytest.mark.asyncio
async def test_runner_uses_real_hybrid_path_and_preserves_body_read_validation(tmp_path, monkeypatch):
    from reqflow.projects import wiki_query

    calls = []
    class Embedder:
        model = "fixture"
        def get_embeddings(self, texts):
            calls.extend(texts)
            return [[1., .1] if "canine" in text or "dog" in text else [.1, 1.] for text in texts]
    source = {"ref": "dog", "title": "Animals", "path": "raw/dog.md", "content": "A dog lives here."}
    query = {"project_id": "a", "question": "canine", "sources": [source], "sources_only": True, "pages": [], "relations": []}
    store = SimpleNamespace(library_root=lambda pid: tmp_path / pid, agent_runtime=None)
    async def agent(pid, root, tools, *args, **kwargs):
        await tools.read_file("index.md")
        metadata = json.loads((root / "index.md").read_text(encoding="utf-8").split("\n\n", 1)[1])
        assert metadata["retrieval"]["method"] == "bm25+dense+rrf"
        assert metadata["retrieval"]["hits"][0]["ref"] == "dog"
        result = WikiAnswer(answer="Dog [1]", source_refs=["dog"])
        with pytest.raises(ProjectError, match="未实际读取"):
            kwargs["validator"](result)
        await tools.read_file("raw/dog.md")
        kwargs["validator"](result)
        return result
    monkeypatch.setattr(wiki_query, "run_knowledge_agent", agent)
    result = await WikiQueryRunner(store, embedding_factory=lambda path: CachedEmbeddings(Embedder(), path, "fixture", 2)).answer(query)
    assert result.source_refs == ["dog"]
    assert "canine" in calls and "Animals\n\nA dog lives here." in calls
    assert (tmp_path / "a/.retrieval/embeddings.sqlite3").exists()
