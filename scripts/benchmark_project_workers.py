"""Reproducible isolated project benchmarks; no external model or real messages."""
# ruff: noqa: E402
# Select the source checkout before importing its application modules.
import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

SOURCE = Path(os.environ.get("REQFLOW_BENCHMARK_SOURCE", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(SOURCE))

import httpx
from fastapi import FastAPI, Request

from reqflow.gateway import deps
from reqflow.gateway.routes.project_collaboration import router as collaboration_router
from reqflow.gateway.routes.projects import router
from reqflow.projects.library_worker import ProjectLibraryWorker
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


def percentile(values, fraction=.95):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)]


async def api_benchmark(root, requests, dataset="small"):
    store = ProjectStore(root / "api.sqlite3")
    pid = store.create_project("benchmark", "Benchmark")["project_id"]
    for index in range(30):
        store.post_chat(pid, "benchmark", f"message {index}", str(index))
    if dataset == "activity":
        with store.connection() as db:
            seed = dict(db.execute("SELECT * FROM inbox LIMIT 1").fetchone())
            columns = list(seed)
            rows = []
            for index in range(5000):
                row = {**seed, "seq": None, "message_id": f"load-{index}", "external_message_id": f"load-{index}"}
                rows.append(tuple(row[column] for column in columns))
            db.executemany(f"INSERT INTO inbox({','.join(columns)}) VALUES({','.join('?' for _ in columns)})", rows)
    svc = ProjectService(store, SimpleNamespace())
    deps.project_service = svc
    app = FastAPI()

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.principal = SimpleNamespace(user_id="benchmark")
        return await call_next(request)

    app.include_router(router)
    app.include_router(collaboration_router)
    raw_connect = sqlite3.connect
    waits = []

    class MeasuredConnection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            started = time.perf_counter()
            try:
                return super().execute(sql, *args, **kwargs)
            finally:
                if sql.startswith("BEGIN"):
                    waits.append((time.perf_counter() - started) * 1000)

    def connect(*args, **kwargs):
        kwargs["factory"] = MeasuredConnection
        return raw_connect(*args, **kwargs)

    stop = threading.Event()
    ready = threading.Event()

    def writer():
        with closing(raw_connect(store.path, timeout=15)) as db:
            while not stop.is_set():
                db.execute("BEGIN IMMEDIATE")
                ready.set()
                time.sleep(.008)
                db.execute("UPDATE projects SET description=description WHERE project_id=?", (pid,))
                db.commit()
                stop.wait(.008)

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    await asyncio.to_thread(ready.wait)
    durations = []
    gate = asyncio.Semaphore(8)
    sqlite3.connect = connect
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://benchmark") as client:
            async def request(index):
                async with gate:
                    started = time.perf_counter()
                    path = f"/api/projects/{pid}/dashboard" if dataset == "activity" else (
                        "/api/projects" if index % 2 else f"/api/projects/{pid}")
                    response = await client.get(path)
                    response.raise_for_status()
                    durations.append((time.perf_counter() - started) * 1000)

            await asyncio.gather(*(request(index) for index in range(requests)))
    finally:
        sqlite3.connect = raw_connect
        stop.set()
        await asyncio.to_thread(thread.join)
        await svc.close()
        deps.project_service = None
    infra = getattr(svc, "infrastructure", None)
    return {"http_p95_ms": percentile(durations), "sqlite_begin_p95_ms": percentile(waits),
            "http_requests": requests, "sqlite_transactions": len(waits), "dataset": dataset,
            "cache_hits": infra.hits if infra else None, "cache_misses": infra.misses if infra else None}


async def queue_benchmark():
    samples = []
    for _ in range(8):
        documents = [dict(document_id="benchmark")]
        jobs = [dict(project_id="benchmark")]
        store = SimpleNamespace(recover_library=lambda: None,
            claim_document=lambda documents=documents: documents.pop() if documents else None,
            claim_wiki_job=lambda jobs=jobs, **kwargs: jobs.pop() if jobs else None,
            claim_wiki_query=lambda: None)
        worker = ProjectLibraryWorker(store, compiler=SimpleNamespace())
        started = time.perf_counter()
        done = asyncio.Event()

        async def parse(document):
            await asyncio.sleep(.12)

        async def compile(job, started=started, done=done):
            samples.append((time.perf_counter() - started) * 1000)
            done.set()

        worker.parse, worker.compile = parse, compile
        worker.start()
        try:
            await asyncio.wait_for(done.wait(), 5)
        finally:
            await worker.close()
    return {"wiki_queue_p95_ms": percentile(samples), "queue_samples": len(samples),
            "simulated_document_ms": 120}


async def locking_benchmark(root):
    """Measure BEGIN acquisition with one reader and a known 40ms competing writer."""
    store = ProjectStore(root / "locks.sqlite3")
    pid = store.create_project("benchmark", "Lock probe")["project_id"]
    samples = []
    raw_connect = sqlite3.connect

    class ProbeConnection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            started = time.perf_counter()
            try:
                return super().execute(sql, *args, **kwargs)
            finally:
                if sql.startswith("BEGIN"):
                    samples.append((time.perf_counter() - started) * 1000)

    def connect(*args, **kwargs):
        kwargs['factory'] = ProbeConnection
        return raw_connect(*args, **kwargs)

    for _ in range(8):
        ready = threading.Event()

        def writer(ready=ready):
            with closing(raw_connect(store.path)) as db:
                db.execute('BEGIN IMMEDIATE')
                ready.set()
                time.sleep(.04)
                db.rollback()

        thread = threading.Thread(target=writer)
        thread.start()
        await asyncio.to_thread(ready.wait)
        sqlite3.connect = connect
        try:
            await asyncio.to_thread(store.detail, pid, 'benchmark')
        finally:
            sqlite3.connect = raw_connect
            await asyncio.to_thread(thread.join)
    return {'sqlite_contended_begin_p95_ms': percentile(samples), 'lock_samples': len(samples), 'competing_writer_hold_ms': 40}


async def delivery_benchmark(root, count=24):
    store = ProjectStore(root / "delivery.sqlite3")
    for index in range(count):
        pid = store.feishu_project("benchmark", "benchmark-app", f"chat-{index}", f"Project {index}")["project_id"]
        with store.connection() as db:
            store._queue_delivery(db, pid, f"delivery-{index}", "feishu",
                                  {"channel_id": f"chat-{index}", "tenant_key": "benchmark-app"}, "benchmark")
    latencies = []
    started = time.perf_counter()

    async def send(*args, **kwargs):
        await asyncio.sleep(.025)
        latencies.append((time.perf_counter() - started) * 1000)
        return True

    svc = ProjectService(store, SimpleNamespace(send=send, get_channel=lambda _: None))
    svc.transport = SimpleNamespace(sync=lambda: None, receive=lambda: None, close=lambda: None)
    try:
        await svc.flush_outbox()
    finally:
        await svc.close()
    elapsed = time.perf_counter() - started
    assert len(latencies) == count, (len(latencies), count)
    return {"notification_p95_ms": percentile(latencies), "completed_per_minute": count / elapsed * 60,
            "notifications": count, "simulated_send_ms": 25, "delivery_elapsed_seconds": elapsed}


async def main(args):
    if args.worker_kind:
        await worker_child(args)
        return
    with tempfile.TemporaryDirectory(prefix="reqflow-benchmark-") as directory:
        root = Path(directory)
        result = {"phase": args.phase, "python": platform.python_version(), "platform": platform.platform(),
                  "scope": "Isolated application microbenchmark; simulated parser and channel, no model calls",
                  "source_revision": subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=SOURCE, text=True).strip(),
                  "source_tree_sha256": hashlib.sha256(b''.join(path.read_bytes() for path in sorted((SOURCE / 'reqflow/projects').glob('*.py')))).hexdigest(),
                  **await api_benchmark(root, args.requests, args.dataset), **await queue_benchmark(),
                  **await delivery_benchmark(root), **await locking_benchmark(root)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


async def worker_child(args):
    """Exercise production worker processes with explicitly simulated model and channel I/O."""
    from reqflow.projects.broker import RabbitBroker
    from reqflow.projects.collaboration_models import WikiCompilation
    from reqflow.projects.models import Proposal
    from reqflow.projects.worker import ProjectWorker

    class Runner:
        async def analyze(self, run_id, context):
            await asyncio.sleep(.5 if context["request"] == "@ReqFlow test recovery" else .04)
            return Proposal(summary="Benchmark analysis completed")

    class Compiler:
        async def compile(self, job):
            await asyncio.sleep(.04)
            return WikiCompilation(summary="No additional facts to preserve")

    async def send(*args, **kwargs):
        await asyncio.sleep(.025)
        return True

    store = ProjectStore(args.database)
    service = ProjectService(store, SimpleNamespace(send=send, get_channel=lambda _: None), runner=Runner())
    service.library.compiler = Compiler()
    service.transport = SimpleNamespace(sync=lambda: None, receive=lambda: None, close=lambda: None)
    namespace, _ = store.cache_stamp()
    broker = RabbitBroker(os.environ['REQFLOW_RABBITMQ_URL'], namespace, prefetch=4)
    await broker.open()
    try:
        args.ready_file.write_text(str(os.getpid()), encoding='utf-8')
        await ProjectWorker(service, broker, args.worker_kind, lease_seconds=6).run()
    finally:
        await broker.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase")
    parser.add_argument("--requests", type=int, default=120)
    parser.add_argument("--dataset", choices=['small', 'activity'], default='small')
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker-kind", choices=['dispatcher', 'documents', 'wiki', 'governance', 'notifications'])
    parser.add_argument("--database", type=Path)
    parser.add_argument("--ready-file", type=Path)
    args = parser.parse_args()
    if not args.worker_kind and (not args.output or not args.phase):
        parser.error('benchmark mode requires --phase and --output')
    asyncio.run(main(args))
