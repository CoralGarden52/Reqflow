"""Contracts for the same hybrid retriever used by Wiki and the public benchmark."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from reqflow.embedding.openai import OpenAIEmbedding
from reqflow.retrieval.embeddings import CachedEmbeddings, configured_embeddings
from reqflow.retrieval.hybrid import HybridIndex, chunk_sources, rrf, tokenize


class SemanticEmbedding:
    model = "semantic-fixture"

    def __init__(self):
        self.calls = []

    def get_embeddings(self, texts):
        self.calls.extend(texts)
        return [[1.0, 0.1] if any(word in text.lower() for word in ("canine", "dog")) else [0.1, 1.0] for text in texts]


def cache(path, namespace="fixture"):
    return CachedEmbeddings(SemanticEmbedding(), path, namespace, 2)


def test_rrf_sums_independent_ranks_without_duplicate_votes():
    ranking, scores = rrf([["a", "b", "b"], ["b", "c"]])
    assert ranking == ["b", "a", "c"]
    assert scores["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert rrf([[], ["a"]])[0] == ["a"]


def test_overlapping_chunks_preserve_unicode_offsets_and_change_identity():
    source = {"ref": "a", "title": "资料", "content": "知识检索与测试。" * 30}
    chunks = chunk_sources([source], chunk_tokens=24, overlap_tokens=6)
    assert len(chunks) > 1 and chunks[0].start == 0 and chunks[-1].end == len(source["content"])
    assert chunks[1].start < chunks[0].end
    assert all(chunk.text.endswith(source["content"][chunk.start:chunk.end]) for chunk in chunks)
    changed = chunk_sources([{**source, "content": "变化" + source["content"]}], 24, 6)
    assert chunks[0].chunk_id != changed[0].chunk_id
    assert "向量" in tokenize("向量检索 BGE-m3") and "bge-m3" in tokenize("向量检索 BGE-m3")


def test_batched_api_response_is_ordered_and_indices_are_validated():
    client = MagicMock()
    client.embeddings.create.return_value.data = [SimpleNamespace(index=1, embedding=[0., 1.]), SimpleNamespace(index=0, embedding=[1., 0.])]
    emb = OpenAIEmbedding(openai_client=client, model="BAAI/bge-m3", dimensions=2)
    assert emb.get_embeddings(["a", "b"]) == [[1., 0.], [0., 1.]]
    assert client.embeddings.create.call_args.kwargs["input"] == ["a", "b"]
    assert "dimensions" not in client.embeddings.create.call_args.kwargs
    client.embeddings.create.return_value.data[0].index = 0
    with pytest.raises(ValueError, match="indices"):
        emb.get_embeddings(["a", "b"])
    assert emb.get_embeddings([]) == []


def test_cache_reuses_identical_text_and_invalidates_content_and_model(tmp_path):
    first = cache(tmp_path / "a.sqlite3")
    first.vectors(["dog", "dog", "server"])
    assert sorted(first.embedder.calls) == ["dog", "server"]
    reopened = cache(first.path)
    np.testing.assert_allclose(reopened.vectors(["dog"])[0], [1 / np.sqrt(1.01), .1 / np.sqrt(1.01)], rtol=1e-6)
    assert reopened.embedder.calls == [] and reopened.last_stats["cache_hits"] == 1
    reopened.vectors(["changed dog"])
    assert reopened.embedder.calls == ["changed dog"]
    changed_model = cache(first.path, "another-model")
    changed_model.vectors(["dog"])
    assert changed_model.embedder.calls == ["dog"]
    assert b"changed dog" not in first.path.read_bytes()  # Cache holds hashes/vectors, not source text.


@pytest.mark.parametrize("vectors", [[[0., 0.]], [[float('nan'), 1.]], [[1., 2., 3.]], [[1., 2.], [3., 4.]]])
def test_invalid_api_vectors_are_rejected_without_caching(tmp_path, vectors):
    emb = cache(tmp_path / "invalid.sqlite3")
    emb.embedder = SimpleNamespace(get_embeddings=lambda texts: vectors)
    with pytest.raises(ValueError):
        emb.vectors(["a"])
    fresh = cache(emb.path)
    fresh.vectors(["a"])
    assert fresh.embedder.calls == ["a"]


def test_unconfigured_and_partially_configured_embedding_are_distinct(tmp_path):
    assert configured_embeddings(tmp_path / "none", {}) is None
    with pytest.raises(ValueError, match="Incomplete"):
        configured_embeddings(tmp_path / "partial", {"EMBEDDING_MODEL": "bge"})


def test_semantic_retrieval_and_document_deduplication(tmp_path):
    sources = [{"ref": "dog", "title": "Animal", "content": "The dog is a domestic animal. " * 100},
               {"ref": "server", "title": "Server", "content": "Distributed systems store data."},
               {"ref": "cat", "title": "Cat", "content": "The cat sleeps."}]
    index = HybridIndex(sources, cache(tmp_path / "semantic.sqlite3"), chunk_tokens=48, overlap_tokens=8)
    index.embed()
    result = index.search("canine", mode="hybrid")
    assert result["hits"][0]["ref"] == "dog"
    assert result["hits"][0]["dense_rank"] == 1 and result["hits"][0]["bm25_rank"] is None
    assert len([hit for hit in result["hits"] if hit["ref"] == "dog"]) == 1
    assert index.search("", mode="dense")["hits"] == []


def test_cached_deleted_or_other_project_sources_cannot_reappear(tmp_path):
    old = {"ref": "deleted", "title": "Dog", "content": "A dog."}
    current = {"ref": "current", "title": "Server", "content": "A server."}
    a = cache(tmp_path / "project-a.sqlite3")
    first = HybridIndex([old, current], a)
    first.embed()
    after_delete = HybridIndex([current], a)
    after_delete.embed()
    assert [hit["ref"] for hit in after_delete.search("canine")["hits"]] == ["current"]
    b = cache(tmp_path / "project-b.sqlite3")
    b.vectors(["A dog."])
    assert b.last_stats["cache_hits"] == 0 and b.embedder.calls == ["A dog."]


def test_empty_index_does_not_call_embedding_api(tmp_path):
    embeddings = cache(tmp_path / "empty.sqlite3")
    index = HybridIndex([], embeddings)
    index.embed()
    assert index.search("something")["hits"] == [] and embeddings.embedder.calls == []
