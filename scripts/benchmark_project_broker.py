"""Real Redis/RabbitMQ and five native Windows/Linux worker processes, isolated data."""
# ruff: noqa: E402
import argparse
import asyncio
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reqflow.projects.broker import RabbitBroker
from reqflow.projects.store import ProjectStore


async def benchmark(root):
    database = root / "projects.db"
    store = ProjectStore(database)
    namespace, _ = store.cache_stamp()
    broker = RabbitBroker(os.environ["REQFLOW_RABBITMQ_URL"], namespace)
    children, handles = {}, []
    environment = {**os.environ, "REQFLOW_HOME": str(root / "home"), "REQFLOW_LOG_LEVEL": "ERROR"}
    helper = Path(__file__).with_name("benchmark_project_workers.py")
    try:
        await broker.open()
        for kind in ("dispatcher", "documents", "wiki", "governance", "notifications"):
            handle = (root / f"{kind}.log").open("w", encoding="utf-8")
            handles.append(handle)
            children[kind] = subprocess.Popen([sys.executable, str(helper), "--worker-kind", kind,
                "--database", str(database), "--ready-file", str(root / f"{kind}.ready")],
                stdout=handle, stderr=subprocess.STDOUT, env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        deadline = time.monotonic() + 60
        while not all((root / f"{kind}.ready").exists() for kind in children):
            for kind, child in children.items():
                if child.poll() is not None:
                    raise RuntimeError(f"{kind} exited: " + (root / f"{kind}.log").read_text(encoding="utf-8")[-3000:])
            if time.monotonic() > deadline:
                raise TimeoutError("Worker processes did not start")
            await asyncio.sleep(.05)
        started = time.perf_counter()
        for index in range(8):
            pid = store.create_project("benchmark", f"Analysis {index}")["project_id"]
            store.post_chat(pid, "benchmark", "@ReqFlow summarize this requirement", f"run-{index}")
        for index in range(4):
            pid = store.create_project("benchmark", f"Document {index}")["project_id"]
            staged = root / f"input-{index}.txt"
            data = f"Project {index} uses HTTPS.\n".encode()
            staged.write_bytes(data)
            store.register_document(pid, "benchmark", staged.name, staged, hashlib.sha256(data).hexdigest(), len(data))
        for index in range(24):
            pid = store.feishu_project("benchmark", "benchmark-app", f"chat-{index}", f"Notification {index}")["project_id"]
            with store.connection() as db:
                store._queue_delivery(db, pid, f"delivery-{index}", "feishu",
                    {"channel_id": f"chat-{index}", "tenant_key": "benchmark-app"}, "benchmark")
        deadline = time.monotonic() + 60
        while True:
            for kind, child in children.items():
                if child.poll() is not None:
                    raise RuntimeError(f"{kind} exited: " + (root / f"{kind}.log").read_text(encoding="utf-8")[-3000:])
            with store.read_connection() as db:
                runs = db.execute("SELECT count(*) FROM runs WHERE status='succeeded'").fetchone()[0]
                docs = db.execute("SELECT count(*) FROM project_documents WHERE status='ready'").fetchone()[0]
                wiki = db.execute("SELECT count(*) FROM project_wiki_jobs WHERE status='succeeded'").fetchone()[0]
                sent = db.execute("SELECT count(*) FROM project_outbox WHERE status='sent'").fetchone()[0]
                busy = db.execute("SELECT count(*) FROM project_worker_jobs WHERE status IN ('pending','published','running')").fetchone()[0]
                failures = list(db.execute("SELECT kind,error FROM project_worker_jobs WHERE error IS NOT NULL"))
            if runs == 8 and docs == 4 and wiki >= 4 and sent >= 32 and not busy:
                break
            if time.monotonic() > deadline:
                tails = {kind: (root / f"{kind}.log").read_text(encoding="utf-8")[-1500:] for kind in children}
                raise TimeoutError(json.dumps({"runs": runs, "docs": docs, "wiki": wiki, "sent": sent,
                    "busy": busy, "failures": [dict(row) for row in failures], "logs": tails}))
            await asyncio.sleep(.1)
        elapsed = time.perf_counter() - started
        with store.read_connection() as db:
            queue = [row[0] for row in db.execute("SELECT (started_at-created_at)*1000 FROM project_worker_jobs WHERE started_at IS NOT NULL")]
            notification = [row[0] for row in db.execute("SELECT (sent_at-created_at)*1000 FROM project_outbox WHERE channel='feishu' AND status='sent'")]
        queue.sort()
        notification.sort()
        result = {"scope": "Real RabbitMQ, Redis and five OS worker processes; simulated model=40ms/channel=25ms",
                  "workers": {kind: child.pid for kind, child in children.items()},
                  "successful_runs": runs, "parsed_documents": docs, "wiki_jobs": wiki, "sent_notifications": sent,
                  "elapsed_seconds": elapsed, "worker_queue_p95_ms": queue[max(0, math.ceil(len(queue) * .95) - 1)],
                  "notification_end_to_end_p95_ms": notification[max(0, math.ceil(len(notification) * .95) - 1)],
                  "completed_jobs_per_minute": (runs + docs + wiki + sent) / elapsed * 60}
        # Recovery contract: kill only our analysis child while it owns a live lease.
        pid = store.create_project("benchmark", "Crash recovery")["project_id"]
        run = store.post_chat(pid, "benchmark", "@ReqFlow test recovery", "recovery")["run"]
        deadline = time.monotonic() + 10
        while True:
            with store.read_connection() as db:
                active = db.execute("""SELECT j.job_id FROM project_worker_jobs j JOIN runs r ON r.run_id=j.source_id
                    WHERE j.source_id=? AND j.status='running' AND r.status='running'""", (run["run_id"],)).fetchone()
            if active:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("Recovery test did not claim its analysis")
            await asyncio.sleep(.005)
        old = children["governance"]
        old.terminate()
        await asyncio.to_thread(old.wait, 10)
        assert store.get_run(pid, "benchmark", run["run_id"])["status"] == "running"
        recovery_started = time.perf_counter()
        (root / "governance.ready").unlink()
        handle = (root / "governance-restarted.log").open("w", encoding="utf-8")
        handles.append(handle)
        children["governance"] = subprocess.Popen([sys.executable, str(helper), "--worker-kind", "governance",
            "--database", str(database), "--ready-file", str(root / "governance.ready")],
            stdout=handle, stderr=subprocess.STDOUT, env=environment,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        deadline = time.monotonic() + 60
        while store.get_run(pid, "benchmark", run["run_id"])["status"] != "succeeded":
            if time.monotonic() > deadline:
                raise TimeoutError("Expired worker lease did not recover: " + (root / "governance-restarted.log").read_text(encoding="utf-8")[-2000:])
            await asyncio.sleep(.05)
        result["crash_recovery_seconds"] = time.perf_counter() - recovery_started
        with store.read_connection() as db:
            result["recovered_run_count"] = db.execute("SELECT count(*) FROM runs WHERE run_id=?", (run["run_id"],)).fetchone()[0]
            result["recovery_job_attempts"] = db.execute("SELECT attempts FROM project_worker_jobs WHERE job_id=?", (active["job_id"],)).fetchone()[0]
            result["recovery_reply_count"] = db.execute("SELECT count(*) FROM project_outbox WHERE idempotency_key=?", (f"run:{run['run_id']}:result",)).fetchone()[0]
        assert result["recovered_run_count"] == 1
        assert result["recovery_job_attempts"] == 2
        assert result["recovery_reply_count"] == 1
        return result
    finally:
        for child in children.values():
            if child.poll() is None:
                child.terminate()
        for child in children.values():
            await asyncio.to_thread(child.wait, 15)
        for handle in handles:
            handle.close()
        if broker.channel is not None and not broker.channel.is_closed:
            for queue in broker.queues.values():
                await broker.channel.queue_delete(queue.name, if_unused=False, if_empty=False)
                await broker.channel.queue_delete(queue.name + ".dead", if_unused=False, if_empty=False)
            await broker.channel.exchange_delete(f"reqflow.{namespace}.dead")
        await broker.close()


async def main(output):
    with tempfile.TemporaryDirectory(prefix="reqflow-broker-benchmark-") as directory:
        result = await benchmark(Path(directory))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    asyncio.run(main(parser.parse_args().output))
