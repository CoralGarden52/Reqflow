"""Durable dispatch, fencing, native worker reuse and real optional broker contracts."""
import asyncio
import os
import time
from types import SimpleNamespace

import pytest

from reqflow.projects.jobs import CURRENT_LEASE, WorkerJobs
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


def queued_run(store):
    pid = store.create_project("owner", "Broker project")["project_id"]
    result = store.post_chat(pid, "owner", "@ReqFlow document the API", "request")
    return pid, result["run"]


def test_duplicate_messages_cannot_claim_an_active_job(tmp_path):
    store = ProjectStore(tmp_path / "project.db")
    _, run = queued_run(store)
    jobs = WorkerJobs(store)
    jobs.discover()
    row = next(row for row in jobs.publishable() if row["kind"] == "governance")
    first = jobs.claim(row["job_id"], {"governance"})
    assert first["source"]["run_id"] == run["run_id"]
    assert jobs.claim(row["job_id"], {"governance"}) is None
    assert WorkerJobs(ProjectStore(store.path)).claim(row["job_id"], {"governance"}) is None


def test_discovery_backlog_cannot_hide_another_project(tmp_path):
    store = ProjectStore(tmp_path / "project.db")
    pid, _ = queued_run(store)
    for index in range(99):
        store.post_chat(pid, "owner", "@ReqFlow summarize", f"backlog-{index}")
    jobs = WorkerJobs(store)
    jobs.discover()
    for row in jobs.publishable():
        jobs.published(row["job_id"])
    _, other = queued_run(store)
    jobs.discover()
    assert any(row["source_id"] == other["run_id"] for row in jobs.publishable())


def test_only_expired_jobs_recover_and_stale_owner_cannot_write(tmp_path):
    store = ProjectStore(tmp_path / "project.db")
    pid, run = queued_run(store)
    jobs = WorkerJobs(store)
    jobs.discover()
    row = next(row for row in jobs.publishable() if row["kind"] == "governance")
    first = jobs.claim(row["job_id"], {"governance"})
    store.begin_run(run["run_id"])
    assert jobs.recover_expired() == 0
    with store.connection() as db:
        db.execute("UPDATE project_worker_jobs SET lease_until=? WHERE job_id=?", (time.time() - 1, row["job_id"]))
    assert jobs.recover_expired() == 1
    token = CURRENT_LEASE.set((row["job_id"], first["owner"]))
    try:
        with pytest.raises(ProjectError, match="stale write"):
            store.rename_project(pid, "owner", "Stale rename")
    finally:
        CURRENT_LEASE.reset(token)
    second = jobs.claim(row["job_id"], {"governance"})
    assert second["owner"] != first["owner"]
    assert store.get_run(pid, "owner", run["run_id"])["status"] == "queued"


def test_same_project_has_one_native_worker_and_busy_job_is_not_delayed_by_publish_confirm(tmp_path):
    store = ProjectStore(tmp_path / "project.db")
    pid, _ = queued_run(store)
    store.post_chat(pid, "owner", "@ReqFlow summarize progress", "second")
    jobs = WorkerJobs(store)
    jobs.discover()
    rows = [row for row in jobs.publishable() if row["kind"] == "governance"]
    first = jobs.claim(rows[0]["job_id"], {"governance"})
    assert jobs.claim(rows[1]["job_id"], {"governance"}) is None
    jobs.published(rows[1]["job_id"])
    with store.read_connection() as db:
        second = db.execute("SELECT * FROM project_worker_jobs WHERE job_id=?", (rows[1]["job_id"],)).fetchone()
        assert second["status"] == "pending"
        assert second["published_at"] is None
    assert first["resource"] == f"project:{pid}"


@pytest.mark.asyncio
async def test_external_gateway_does_not_reset_or_execute_active_analysis(tmp_path, monkeypatch):
    monkeypatch.setenv("REQFLOW_RABBITMQ_URL", "amqp://unused")
    store = ProjectStore(tmp_path / "project.db")
    pid, run = queued_run(store)
    store.begin_run(run["run_id"])
    service = ProjectService(store, SimpleNamespace())
    service.start()
    try:
        await asyncio.sleep(0)
        assert store.get_run(pid, "owner", run["run_id"])["status"] == "running"
        assert not service._tasks
        assert service.library.task is None
    finally:
        await service.close()


def test_expired_wiki_does_not_conflict_with_new_pending_ingestion(tmp_path):
    store = ProjectStore(tmp_path / "project.db")
    pid = store.create_project("owner", "Wiki")["project_id"]
    store.post_chat(pid, "owner", "The API uses HTTPS", "source")
    store.request_wiki(pid, "owner")
    jobs = WorkerJobs(store)
    jobs.discover()
    row = next(row for row in jobs.publishable() if row["kind"] == "wiki")
    job = jobs.claim(row["job_id"], {"wiki"})
    store.claim_wiki_job(job_id=job["source_id"])
    store.request_wiki(pid, "owner")
    with store.connection() as db:
        db.execute("UPDATE project_worker_jobs SET lease_until=0 WHERE job_id=?", (row["job_id"],))
    jobs.recover_expired()
    with store.read_connection() as db:
        assert db.execute("SELECT count(*) FROM project_wiki_jobs WHERE project_id=? AND status='pending'", (pid,)).fetchone()[0] == 1


def test_deferred_wiki_claim_remains_dispatchable(tmp_path):
    store = ProjectStore(tmp_path / "project.db")
    pid = store.create_project("owner", "Wiki")["project_id"]
    store.post_chat(pid, "owner", "The API uses HTTPS", "source")
    store.request_wiki(pid, "owner")
    jobs = WorkerJobs(store)
    jobs.discover()
    row = next(row for row in jobs.publishable() if row["kind"] == "wiki")
    job = jobs.claim(row["job_id"], {"wiki"})
    # A document can arrive between publication and the targeted wiki claim.
    assert jobs.finish(job) == "pending"
    with store.read_connection() as db:
        assert db.execute("SELECT published_at FROM project_worker_jobs WHERE job_id=?", (row["job_id"],)).fetchone()[0] is None


def test_dead_job_exposes_failure_and_explicit_retry_can_republish(tmp_path):
    store = ProjectStore(tmp_path / "project.db")
    pid, run = queued_run(store)
    jobs = WorkerJobs(store)
    jobs.discover()
    row = next(row for row in jobs.publishable() if row["kind"] == "governance")
    job = jobs.claim(row["job_id"], {"governance"})
    with store.connection() as db:
        db.execute("UPDATE project_worker_jobs SET attempts=5 WHERE job_id=?", (row["job_id"],))
    assert jobs.finish(job, error="Unavailable worker dependency") == "dead"
    assert store.get_run(pid, "owner", run["run_id"])["status"] == "failed"
    store.retry(pid, "owner", run["run_id"])
    jobs.discover()
    assert any(item["job_id"] == job["job_id"] for item in jobs.publishable())


@pytest.mark.parametrize("status", ["sending", "queued"])
def test_dispatcher_exposes_expired_final_notification_attempt(tmp_path, status):
    store = ProjectStore(tmp_path / "project.db")
    pid, run = queued_run(store)
    with store.connection() as db:
        outbox_id = store._queue_delivery(db, pid, "final-attempt", "reqflow", {}, "Completed", run["run_id"])
        db.execute("""UPDATE project_outbox SET status=?,attempts=5,lease_until=0,next_attempt_at=0
            WHERE outbox_id=?""", (status, outbox_id))
    jobs = WorkerJobs(store)
    jobs.discover()
    assert store.outbox(pid, "owner")[0]["status"] == "dead"
    assert store.get_run(pid, "owner", run["run_id"])["delivery_status"] == "failed"
    assert not any(item["source_id"] == outbox_id for item in jobs.publishable())


@pytest.mark.asyncio
async def test_real_redis_cache_invalidates_after_member_removal(tmp_path):
    url = os.getenv("REQFLOW_TEST_REDIS_URL")
    if not url:
        pytest.skip("Set REQFLOW_TEST_REDIS_URL for isolated Redis integration")
    from reqflow.projects.infrastructure import ProjectInfrastructure

    store = ProjectStore(tmp_path / "project.db")
    pid = store.create_project("owner", "Redis")["project_id"]
    member = store.add_member(pid, "owner", {"account_id": "member", "display_name": "Member", "role": "member"})
    infra = ProjectInfrastructure(store, redis_url=url)
    try:
        await asyncio.to_thread(infra.read, store.detail, pid, "member")
        await asyncio.to_thread(infra.read, store.detail, pid, "member")
        assert infra.hits == 1
        store.remove_chat_member(pid, "owner", member["member_id"])
        with pytest.raises(ProjectError):
            await asyncio.to_thread(infra.read, store.detail, pid, "member")
    finally:
        await infra.close()


@pytest.mark.asyncio
async def test_real_redis_wakes_another_store_without_forwarding_chat_contents(tmp_path):
    url = os.getenv("REQFLOW_TEST_REDIS_URL")
    if not url:
        pytest.skip("Set REQFLOW_TEST_REDIS_URL for isolated Redis integration")
    from reqflow.projects.infrastructure import ProjectInfrastructure

    first = ProjectStore(tmp_path / "project.db")
    second = ProjectStore(first.path)
    a, b = ProjectInfrastructure(first, redis_url=url), ProjectInfrastructure(second, redis_url=url)
    a.start()
    b.start()
    try:
        await asyncio.sleep(.1)
        with second.updates.listen() as changed:
            first.create_project("owner", "Private title stays in SQLite")
            await asyncio.wait_for(changed.wait(), 2)
    finally:
        await a.close()
        await b.close()
