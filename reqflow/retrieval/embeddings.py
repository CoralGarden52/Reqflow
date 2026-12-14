"""Validated, content-addressed embeddings; credentials never enter the cache."""
import hashlib
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np

from reqflow.embedding.openai import OpenAIEmbedding


def normalized(vectors, dimensions):
    array = np.asarray(vectors, dtype=np.float32)
    if array.ndim != 2 or array.shape[1] != dimensions or not np.isfinite(array).all():
        raise ValueError("Embedding API returned invalid dimensions or non-finite values")
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    if (norms <= 0).any():
        raise ValueError("Embedding API returned a zero vector")
    return array / norms


class CachedEmbeddings:
    def __init__(self, embedder, path, namespace, dimensions, batch_size=32, workers=4):
        if dimensions < 1 or batch_size < 1 or workers < 1:
            raise ValueError("Embedding dimensions, batch size and workers must be positive")
        self.embedder, self.path = embedder, Path(path)
        self.namespace, self.dimensions = namespace, dimensions
        self.batch_size, self.workers = batch_size, workers
        self.last_stats = {}

    def _key(self, text):
        return hashlib.sha256((self.namespace + "\0" + text).encode()).hexdigest()

    def _embed(self, texts):
        started = time.perf_counter()
        vectors = normalized(self.embedder.get_embeddings(texts), self.dimensions)
        if len(vectors) != len(texts):
            raise ValueError("Embedding API returned the wrong number of vectors")
        return vectors, time.perf_counter() - started

    def vectors(self, texts, progress=None):
        started = time.perf_counter()
        keys = [self._key(text) for text in texts]
        unique = dict(zip(keys, texts, strict=True))
        found = {}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path, timeout=30) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS embeddings (key TEXT PRIMARY KEY, vector BLOB NOT NULL)")
            key_list = list(unique)
            for start in range(0, len(key_list), 900):
                part = key_list[start:start + 900]
                rows = db.execute(f"SELECT key,vector FROM embeddings WHERE key IN ({','.join('?' for _ in part)})", part)
                found.update((key, np.frombuffer(blob, dtype='<f4').copy()) for key, blob in rows)
            missing = [(key, text) for key, text in unique.items() if key not in found]
            batches = [missing[i:i + self.batch_size] for i in range(0, len(missing), self.batch_size)]
            api_seconds = 0.0
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                pending = {pool.submit(self._embed, [text for _, text in batch]): batch for batch in batches}
                for future in as_completed(pending):
                    batch = pending[future]
                    vectors, elapsed = future.result()
                    api_seconds += elapsed
                    for (key, _), vector in zip(batch, vectors, strict=True):
                        found[key] = vector
                        db.execute("INSERT OR REPLACE INTO embeddings VALUES (?,?)", (key, vector.astype('<f4').tobytes()))
                    db.commit()  # A failed later batch can resume without re-embedding completed batches.
                    if progress:
                        progress(len(found), len(unique))
        self.last_stats = {"texts": len(texts), "unique_texts": len(unique), "cache_hits": len(unique) - len(missing),
                           "api_batches": len(batches), "api_seconds_sum": api_seconds,
                           "wall_seconds": time.perf_counter() - started}
        if not keys:
            return np.empty((0, self.dimensions), dtype=np.float32)
        return normalized([found[key] for key in keys], self.dimensions)


def configured_embeddings(path, environ=None):
    """The Wiki keeps lexical retrieval only when no embedding configuration exists."""
    env = os.environ if environ is None else environ
    names = ("EMBEDDING_BASE_URL", "EMBEDDING_API_KEY", "EMBEDDING_MODEL", "EMBEDDING_DIMENSIONS")
    if not any(env.get(name) for name in names):
        return None
    missing = [name for name in names if not env.get(name)]
    if missing:
        raise ValueError("Incomplete embedding configuration: " + ", ".join(missing))
    dimensions = int(env["EMBEDDING_DIMENSIONS"])
    # Model/endpoint changes invalidate cached vectors; key rotation does not.
    namespace = json.dumps([env["EMBEDDING_BASE_URL"].rstrip('/'), env["EMBEDDING_MODEL"], dimensions, "float"], separators=(',', ':'))
    embedder = OpenAIEmbedding(model=env["EMBEDDING_MODEL"], dimensions=dimensions,
                              base_url=env["EMBEDDING_BASE_URL"], api_key=env["EMBEDDING_API_KEY"],
                              client_params={"timeout": 60, "max_retries": 2})
    return CachedEmbeddings(embedder, path, namespace, dimensions)
