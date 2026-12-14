"""Token-window chunks, BM25/cosine candidates and explicit reciprocal rank fusion."""
import hashlib
import re
import time
from dataclasses import asdict, dataclass

import numpy as np
import tiktoken
from rank_bm25 import BM25Okapi


def tokenize(text):
    tokens = re.findall(r"[a-z0-9]+(?:[_-][a-z0-9]+)*", text.lower())
    for block in re.findall(r"[\u4e00-\u9fff]+", text):
        tokens.extend(block if len(block) == 1 else [block[i:i + 2] for i in range(len(block) - 1)])
    return tokens


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    ref: str
    title: str
    text: str
    start: int
    end: int


def chunk_sources(sources, chunk_tokens=384, overlap_tokens=64):
    if not 0 <= overlap_tokens < chunk_tokens:
        raise ValueError("Chunk overlap must be smaller than the positive token window")
    encoder = tiktoken.get_encoding("cl100k_base")
    chunks, refs = [], set()
    for source in sources:
        ref, title, content = source["ref"], source["title"], source["content"]
        if ref in refs:
            raise ValueError("Duplicate source reference: " + ref)
        refs.add(ref)
        encoded = encoder.encode_ordinary(content)
        if not encoded:
            continue
        _, offsets = encoder.decode_with_offsets(encoded)
        for first in range(0, len(encoded), chunk_tokens - overlap_tokens):
            last = min(first + chunk_tokens, len(encoded))
            start, end = offsets[first], offsets[last] if last < len(offsets) else len(content)
            text = title + "\n\n" + content[start:end]
            digest = hashlib.sha256(f"{ref}\0{start}\0{text}".encode()).hexdigest()
            chunks.append(Chunk(digest, ref, title, text, start, end))
            if last == len(encoded):
                break
    return chunks


def rrf(rankings, rank_constant=60):
    if rank_constant < 1:
        raise ValueError("RRF rank constant must be positive")
    scores = {}
    for ranking in rankings:
        # Each route contributes once per candidate, even when a backend repeats an ID.
        for rank, key in enumerate(dict.fromkeys(ranking), 1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (rank_constant + rank)
    return sorted(scores, key=lambda key: (-scores[key], key)), scores


class HybridIndex:
    def __init__(self, sources, embeddings=None, chunk_tokens=384, overlap_tokens=64):
        started = time.perf_counter()
        self.chunks = chunk_sources(sources, chunk_tokens, overlap_tokens)
        self.embeddings = embeddings
        tokens = [tokenize(chunk.text) for chunk in self.chunks]
        self.bm25 = BM25Okapi(tokens) if any(tokens) else None
        self.vectors = None
        self.build_seconds = time.perf_counter() - started

    def embed(self, progress=None):
        if self.embeddings is None:
            raise ValueError("Dense retrieval requires configured embeddings")
        self.vectors = self.embeddings.vectors([chunk.text for chunk in self.chunks], progress)

    def search(self, question, mode="hybrid", limit=10, candidates=100, rank_constant=60, query_vector=None):
        if mode not in {"bm25", "dense", "hybrid"}:
            raise ValueError("Unknown retrieval mode: " + mode)
        if limit < 1 or candidates < limit:
            raise ValueError("Candidate count must be at least the positive result limit")
        started = time.perf_counter()
        if not question.strip() or not self.chunks:
            return {"hits": [], "timings": {"total_ms": 0.0}}
        lexical, dense, bm25_scores, dense_scores = [], [], None, None
        query_embed_ms = 0.0
        if mode in {"dense", "hybrid"}:
            if self.vectors is None:
                raise ValueError("Call embed() before vector retrieval")
            if query_vector is None:
                t0 = time.perf_counter()
                query_vector = self.embeddings.vectors([question])[0]
                query_embed_ms = (time.perf_counter() - t0) * 1000
            query_vector = np.asarray(query_vector, dtype=np.float32)
            if query_vector.shape != (self.vectors.shape[1],) or not np.isfinite(query_vector).all():
                raise ValueError("Invalid query vector")
            norm = np.linalg.norm(query_vector)
            if norm <= 0:
                raise ValueError("Invalid zero query vector")
            t0 = time.perf_counter()
            dense_scores = self.vectors @ (query_vector / norm)
            dense = np.argsort(-dense_scores, kind="stable")[:candidates].tolist()
            dense_ms = (time.perf_counter() - t0) * 1000
        else:
            dense_ms = 0.0
        t0 = time.perf_counter()
        if mode in {"bm25", "hybrid"} and self.bm25:
            bm25_scores = self.bm25.get_scores(tokenize(question))
            lexical = [int(i) for i in np.argsort(-bm25_scores, kind="stable") if bm25_scores[i] > 0][:candidates]
        bm25_ms = (time.perf_counter() - t0) * 1000
        t0 = time.perf_counter()
        if mode == "hybrid":
            ranking, scores = rrf([lexical, dense], rank_constant)
        else:
            ranking = lexical if mode == "bm25" else dense
            raw = bm25_scores if mode == "bm25" else dense_scores
            scores = {i: float(raw[i]) for i in ranking}
        ranks = [{key: rank for rank, key in enumerate(route, 1)} for route in (lexical, dense)]
        hits, seen = [], set()
        for i in ranking:
            chunk = self.chunks[i]
            if chunk.ref in seen:
                continue
            seen.add(chunk.ref)
            hits.append({**asdict(chunk), "score": scores[i], "bm25_rank": ranks[0].get(i),
                         "dense_rank": ranks[1].get(i),
                         "bm25_score": float(bm25_scores[i]) if bm25_scores is not None else None,
                         "dense_score": float(dense_scores[i]) if dense_scores is not None else None})
            if len(hits) == limit:
                break
        return {"hits": hits, "timings": {"query_embedding_ms": query_embed_ms, "bm25_ms": bm25_ms,
                "dense_ms": dense_ms, "fusion_ms": (time.perf_counter() - t0) * 1000,
                "total_ms": (time.perf_counter() - started) * 1000}}
