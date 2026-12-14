"""Download BEIR SciFact and compare BM25, BGE embeddings and RRF fusion."""
import argparse
import csv
import hashlib
import importlib.metadata
import json
import platform
import sys
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from dotenv import dotenv_values

from evaluation.rag.metrics import mean_metrics, query_metrics
from reqflow.retrieval.embeddings import configured_embeddings
from reqflow.retrieval.hybrid import HybridIndex

DATA_URL = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip"
DATA_SHA256 = "536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165"
ROOT = Path(__file__).resolve().parent


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dataset(cache):
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / "scifact.zip"
    if not archive.exists():
        with urllib.request.urlopen(DATA_URL, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != DATA_SHA256:
            raise ValueError("SciFact download checksum mismatch")
        archive.write_bytes(data)
    if fingerprint(archive) != DATA_SHA256:
        raise ValueError("SciFact archive checksum mismatch")
    names = ["scifact/corpus.jsonl", "scifact/queries.jsonl", "scifact/qrels/test.tsv"]
    # Only extract the known files, never an arbitrary archive path.
    with zipfile.ZipFile(archive) as zipped:
        for name in names:
            zipped.extract(name, cache)
    sources = [{"ref": row["_id"], "title": row["title"], "content": row["text"]}
               for row in map(json.loads, (cache / names[0]).read_text(encoding="utf-8").splitlines())]
    queries = {row["_id"]: row["text"] for row in map(json.loads, (cache / names[1]).read_text(encoding="utf-8").splitlines())}
    qrels = {}
    with (cache / names[2]).open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            qrels.setdefault(row["query-id"], {})[row["corpus-id"]] = int(row["score"])
    corpus_ids = {source["ref"] for source in sources}
    if any(not set(rels) <= corpus_ids for rels in qrels.values()) or not set(qrels) <= queries.keys():
        raise ValueError("Dataset references missing query/document IDs")
    manifest = {"name": "BEIR SciFact", "split": "test", "url": DATA_URL, "archive_sha256": DATA_SHA256,
                "corpus_documents": len(sources), "all_queries": len(queries), "test_queries": len(qrels),
                "qrels_count": sum(map(len, qrels.values())),
                "files": {name: fingerprint(cache / name) for name in names}}
    return sources, queries, qrels, manifest


def percentiles(values):
    return {"mean": float(np.mean(values)), "p50": float(np.percentile(values, 50)), "p95": float(np.percentile(values, 95))}


def report(summary, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    results = summary["results"]
    metrics = ("Recall@5", "Recall@10", "MRR@10", "nDCG@10")
    fig, ax = plt.subplots(figsize=(9, 4.7), layout="constrained")
    x = np.arange(len(metrics))
    colors = ["#9ca3af", "#60a5fa", "#1d4ed8"]
    for i, (mode, data) in enumerate(results.items()):
        vals = [data["metrics"][key] for key in metrics]
        bars = ax.bar(x + (i - 1) * .25, vals, width=.23, label=mode, color=colors[i])
        ax.bar_label(bars, labels=[f"{v:.3f}" for v in vals], fontsize=8, padding=3)
    ax.set(xticks=x, xticklabels=metrics, ylim=(0, 1.1), ylabel="Macro-average (0–1)",
           title=f"ReqFlow retrieval — SciFact test ({summary['evaluated_queries']} queries / 5,183 documents)")
    ax.legend(loc="upper left", ncol=3, frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    ax.yaxis.grid(True, alpha=.15)
    ax.set_axisbelow(True)
    fig.savefig(output / "retrieval_metrics.png", dpi=180)
    plt.close(fig)
    rows = ["# ReqFlow RAG 实测报告", "", f"运行时间（UTC）：{summary['created_at_utc']}", "",
            f"数据集：BEIR SciFact 官方 test；完整语料 **{summary['dataset']['corpus_documents']:,} 篇**，"
            f"评测 **{summary['evaluated_queries']} 条查询**，分块 **{summary['chunks']:,} 个**。",
            f"Embedding：`{summary['embedding']['model']}`，{summary['embedding']['dimensions']} 维，真实 API 调用。",
            "", "| 方法 | Recall@5 | Recall@10 | Recall@20 | Hit@5 | Precision@5 | MRR@10 | nDCG@10 | 检索 P95 ms |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for mode, data in results.items():
        m = data["metrics"]
        rows.append("| " + mode + " | " + " | ".join(f"{m[key]:.4f}" for key in
                    ("Recall@5", "Recall@10", "Recall@20", "Hit@5", "Precision@5", "MRR@10", "nDCG@10"))
                    + f" | {data['retrieval_ms']['p95']:.2f} |")
    rows.extend(["", "![检索指标](retrieval_metrics.png)", "", "## 口径与复现", "",
                 "- 建索引仅使用 corpus；qrels 只用于确定官方 test 查询及评分，不筛选正例子语料、不用于调参。",
                 "- 三组共用 384-token 窗口、64-token 重叠、标题前缀、每路 Top-100 候选；RRF k=60。检索后按父文档去重。",
                 "- Recall@K = Top-K 中相关文档数 / 金标相关文档总数；Hit@K 只判断是否至少命中一个。所有查询宏平均。",
                 "- nDCG 使用金标相关度及 log2 位置折扣；MRR@10 使用前十个结果中第一个相关文档的倒数排名。",
                 "- 表中延迟是预计算 query 向量后的本地检索耗时，不能当作包含网络的端到端延迟。真实单条 API 延迟另列。",
                 "- 未配置或调用独立 Cross-encoder 重排；本次指标只表示检索质量，不表示生成答案正确率。",
                 "- `predictions.jsonl` 保存逐查询排名、分路分数、金标、指标与错误；`summary.json` 保存指纹、依赖和全部计时。",
                 "", "### 建库与 API 耗时", "",
                 f"- 分块与 BM25 建库：{summary['index_build_seconds']:.2f} s。",
                 f"- 文档向量阶段（含缓存读取）：{summary['document_embeddings']['wall_seconds']:.2f} s，"
                 f"新发 API 批次 {summary['document_embeddings']['api_batches']}，缓存命中 {summary['document_embeddings']['cache_hits']}。",
                 f"- 查询向量阶段（批量）：{summary['query_embeddings']['wall_seconds']:.2f} s，"
                 f"新发 API 批次 {summary['query_embeddings']['api_batches']}，缓存命中 {summary['query_embeddings']['cache_hits']}。"])
    live = summary["live_query_latency"]
    if live["samples"]:
        rows.extend([f"- 绕过缓存真实单条 API，{live['samples']} 条：Embedding P50 **{live['embedding_ms']['p50']:.2f} ms**，"
                     f"P95 **{live['embedding_ms']['p95']:.2f} ms**；索引已就绪时，Embedding + 混合检索 P95 **{live['hybrid_e2e_ms']['p95']:.2f} ms**。",
                     "- 以上不含 Wiki 每次查询的内存索引重建、快照导出、原文读取和 LLM 回答耗时，不是完整问答接口延迟。"])
    rows.extend(["", "```powershell", ".venv\\Scripts\\python.exe -m pip install -e '.[rag-eval]'",
                 ".venv\\Scripts\\python.exe -m evaluation.rag.run --env-file .env --output evaluation/rag/results/scifact",
                 "```", "", "重复运行会复用 `.cache/embeddings.sqlite3`；首次 API 与缓存重跑分别记账，不合并冒充冷启动结果。",
                 "", f"数据下载地址：{DATA_URL}", f"归档 SHA256：`{DATA_SHA256}`", ""])
    (output / "REPORT.zh-CN.md").write_text("\n".join(rows), encoding="utf-8")


def run(args):
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    cache = ROOT / ".cache"
    sources, queries, qrels, manifest = dataset(cache)
    print(f"Dataset: {len(sources)} documents, {len(qrels)} test queries", flush=True)
    # Use exactly the requested file, not the shell/global project's credentials.
    env = dotenv_values(Path(args.env_file).resolve())
    embeddings = configured_embeddings(cache / "embeddings.sqlite3", env)
    if embeddings is None:
        raise ValueError("The requested env file has no embedding configuration")
    index = HybridIndex(sources, embeddings)
    print(f"Index: {len(index.chunks)} chunks, BM25 build {index.build_seconds:.2f}s", flush=True)
    previous = [-1]
    def progress(done, total):
        bucket = done * 20 // total
        if bucket != previous[0]:
            print(f"Embedding corpus: {done}/{total}", flush=True)
            previous[0] = bucket
    index.embed(progress)
    document_stats = embeddings.last_stats.copy()
    ids = sorted(qrels, key=lambda value: int(value))
    if args.limit:
        ids = ids[:args.limit]
    vectors = embeddings.vectors([queries[qid] for qid in ids])
    query_stats = embeddings.last_stats.copy()
    collected = {mode: [] for mode in ("bm25", "dense", "hybrid")}
    elapsed = {mode: [] for mode in collected}
    errors = {mode: 0 for mode in collected}
    with (output / "predictions.jsonl").open("w", encoding="utf-8") as stream:
        for pos, qid in enumerate(ids):
            for mode in collected:
                try:
                    result = index.search(queries[qid], mode=mode, limit=20, query_vector=vectors[pos])
                    error = None
                except Exception as exc:  # A failed query remains in the metric denominator.
                    result, error = {"hits": [], "timings": {"total_ms": 0.0}}, type(exc).__name__
                    errors[mode] += 1
                m = query_metrics([hit["ref"] for hit in result["hits"]], qrels[qid])
                collected[mode].append(m)
                elapsed[mode].append(result["timings"]["total_ms"])
                hits = [{key: value for key, value in hit.items() if key != "text"} for hit in result["hits"]]
                stream.write(json.dumps({"query_id": qid, "question": queries[qid], "mode": mode,
                    "qrels": qrels[qid], "hits": hits, "metrics": m, "timings": result["timings"], "error": error}, ensure_ascii=False) + "\n")
    live_embed, live_e2e = [], []
    for qid in ids[:args.live_latency_samples]:
        started = time.perf_counter()
        # Intentionally bypass the cache; do not report cached lookup time as network latency.
        vector = embeddings._embed([queries[qid]])[0][0]
        embedding_ms = (time.perf_counter() - started) * 1000
        index.search(queries[qid], query_vector=vector)
        live_embed.append(embedding_ms)
        live_e2e.append((time.perf_counter() - started) * 1000)
    versions = {name: importlib.metadata.version(name) for name in ("numpy", "rank-bm25", "openai", "tiktoken", "matplotlib")}
    summary = {"created_at_utc": datetime.now(timezone.utc).isoformat(), "dataset": manifest,
        "evaluated_queries": len(ids), "chunks": len(index.chunks), "embedding": {"model": env["EMBEDDING_MODEL"],
        "dimensions": embeddings.dimensions}, "parameters": {"chunk_tokens": 384, "overlap_tokens": 64,
        "tokenizer": "cl100k_base", "candidates_per_route": 100, "rrf_k": 60, "title_prefix": True},
        "environment": {"python": sys.version, "platform": platform.platform(), "packages": versions},
        "code_sha256": {name: fingerprint(Path(name)) for name in ("reqflow/retrieval/hybrid.py", "reqflow/retrieval/embeddings.py", "evaluation/rag/metrics.py", "evaluation/rag/run.py")},
        "index_build_seconds": index.build_seconds, "document_embeddings": document_stats, "query_embeddings": query_stats,
        "live_query_latency": {"samples": len(live_embed), "embedding_ms": percentiles(live_embed) if live_embed else None,
                               "hybrid_e2e_ms": percentiles(live_e2e) if live_e2e else None},
        "results": {mode: {"metrics": mean_metrics(rows), "retrieval_ms": percentiles(elapsed[mode]), "errors": errors[mode]}
                    for mode, rows in collected.items()}}
    dump(output / "summary.json", summary)
    report(summary, output)
    print(json.dumps(summary["results"], indent=2), flush=True)
    print(f"Report: {output / 'REPORT.zh-CN.md'}", flush=True)
    if any(errors.values()):
        raise RuntimeError("Benchmark completed with retrieval errors; inspect predictions.jsonl")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--output", default=str(ROOT / "results" / "scifact"))
    parser.add_argument("--limit", type=int, default=0, help="0 = all official test queries; corpus is always complete")
    parser.add_argument("--live-latency-samples", type=int, default=20)
    args = parser.parse_args()
    if args.limit < 0 or args.live_latency_samples < 0:
        parser.error("Limits must be nonnegative")
    try:
        run(args)
    except Exception as exc:
        # Provider exceptions can contain request details; never persist credentials or raw exceptions.
        out = Path(args.output)
        out.mkdir(parents=True, exist_ok=True)
        failure = {"status": "failed", "error_type": type(exc).__name__, "http_status": getattr(exc, "status_code", None)}
        dump(out / "failure.json", failure)
        print(json.dumps(failure), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
