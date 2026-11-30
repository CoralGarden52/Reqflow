"""Concurrency contracts for reads, library scheduling and channel delivery."""
import asyncio
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from reqflow.projects.library_worker import ProjectLibraryWorker
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.mark.asyncio
async def test_project_reader_proceeds_while_another_connection_holds_write_lock(tmp_path):
    store = ProjectStore(tmp_path / "projects.db")
    pid = store.create_project("owner", "Read concurrency")["project_id"]
    ready, release = threading.Event(), threading.Event()

    def writer():
        db = sqlite3.connect(store.path)
        try:
            db.execute("BEGIN IMMEDIATE")
            ready.set()
            release.wait(5)
            db.rollback()
        finally:
            db.close()

    thread = threading.Thread(target=writer)
    thread.start()
    await asyncio.to_thread(ready.wait)
    reader = asyncio.create_task(asyncio.to_thread(store.detail, pid, "owner"))
    try:
        done, _ = await asyncio.wait({reader}, timeout=.25)
        assert done, "Read-only project detail waited for a write lock"
        assert reader.result()["project_id"] == pid
    finally:
        release.set()
        await asyncio.to_thread(thread.join)
        await reader


@pytest.mark.asyncio
async def test_slow_document_does_not_delay_wiki_dispatch():
    documents = [{"document_id": "slow"}]
    jobs = [{"project_id": "other-project"}]
    store = SimpleNamespace(recover_library=lambda: None,
        claim_document=lambda: documents.pop() if documents else None,
        claim_wiki_job=lambda **kwargs: jobs.pop() if jobs else None,
        claim_wiki_query=lambda: None)
    worker = ProjectLibraryWorker(store, compiler=SimpleNamespace())
    parsing, finish, compiled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def parse(document):
        parsing.set()
        await finish.wait()

    async def compile(job):
        compiled.set()

    worker.parse, worker.compile = parse, compile
    worker.start()
    try:
        await asyncio.wait_for(parsing.wait(), 1)
        await asyncio.wait_for(compiled.wait(), .25)
        assert not finish.is_set()
    finally:
        finish.set()
        await worker.close()


@pytest.mark.asyncio
async def test_unrelated_notification_targets_do_not_wait_for_slow_target(tmp_path):
    store = ProjectStore(tmp_path / "projects.db")
    for chat in ("slow", "fast"):
        pid = store.feishu_project("owner", "app", chat, chat)["project_id"]
        with store.connection() as db:
            store._queue_delivery(db, pid, chat, "feishu", {"channel_id": chat, "tenant_key": "app"}, chat)
    entered, release, delivered = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def send(channel, target, *args, **kwargs):
        if target == "slow":
            entered.set()
            await release.wait()
        else:
            delivered.set()
        return True

    service = ProjectService(store, SimpleNamespace(send=send, get_channel=lambda _: None))
    service.transport = SimpleNamespace(sync=lambda: None, receive=lambda: None, close=lambda: None)
    flushing = asyncio.create_task(service.flush_outbox())
    try:
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.wait_for(delivered.wait(), .25)
    finally:
        release.set()
        await flushing
        await service.close()


@pytest.mark.asyncio
async def test_concurrent_dashboard_requests_share_one_cold_computation(tmp_path, monkeypatch):
    monkeypatch.delenv("REQFLOW_REDIS_URL", raising=False)
    store = ProjectStore(tmp_path / "project.db")
    service = ProjectService(store, SimpleNamespace())
    service.infrastructure.cache = SimpleNamespace(get=lambda key: None, set=lambda *args, **kwargs: None, close=lambda: None)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def expensive(project_id, account_id):
        calls.append(project_id)
        entered.set()
        release.wait(2)
        return {"project": project_id}

    requests = [asyncio.create_task(service.cached_read(expensive, "p", "owner")) for _ in range(8)]
    try:
        await asyncio.to_thread(entered.wait)
        await asyncio.sleep(.05)
        release.set()
        assert all(result == {"project": "p"} for result in await asyncio.gather(*requests))
        assert calls == ["p"]
    finally:
        release.set()
        await service.close()
