"""Optional hybrid retrieval over the current project's authorized source snapshot."""
import os


def wiki_embeddings(path):
    names = ("EMBEDDING_BASE_URL", "EMBEDDING_API_KEY", "EMBEDDING_MODEL", "EMBEDDING_DIMENSIONS")
    if not any(os.getenv(name) for name in names):
        return None
    from reqflow.retrieval.embeddings import configured_embeddings

    return configured_embeddings(path)


def ranked_sources(query, embeddings):
    from reqflow.retrieval.hybrid import HybridIndex

    # No global index: removed sources and sources_only exclusions cannot reappear from a cache.
    index = HybridIndex(query["sources"], embeddings)
    index.embed()
    result = index.search(query["question"], limit=10)
    trace = {"method": "bm25+dense+rrf", "model": embeddings.embedder.model,
             "dimensions": embeddings.dimensions, "chunks": len(index.chunks),
             "timings": result["timings"],
             "hits": [{key: value for key, value in hit.items() if key != "text"} for hit in result["hits"]]}
    return [hit["ref"] for hit in result["hits"]], trace
