"""Single-host dispatcher and separate document/wiki/governance/notification workers."""
import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from reqflow.utils.log import logger

from .broker import QUEUES, RabbitBroker
from .jobs import CURRENT_LEASE, WorkerJobs
from .models import ProjectError


class ProjectWorker:
    def __init__(self, service, broker, category, *, lease_seconds=90):
        self.service, self.broker, self.category = service, broker, category
        self.store = service.store
        self.jobs = WorkerJobs(self.store, lease_seconds)
        self.kinds = {kind for kind, queue in QUEUES.items() if queue == category}
        self.service.external_workers = True
        self.active = set()

    async def dispatch_once(self):
        await asyncio.to_thread(self.jobs.recover_expired)
        await asyncio.to_thread(self.jobs.discover)
        for job in await asyncio.to_thread(self.jobs.publishable):
            await self.broker.publish(job)
            await asyncio.to_thread(self.jobs.published, job["job_id"])

    async def renew(self, job):
        while True:
            await asyncio.sleep(self.jobs.lease_seconds / 3)
            if not await asyncio.to_thread(self.jobs.renew, job):
                raise ProjectError("Worker lost its task lease", 409)

    async def execute(self, job):
        token = CURRENT_LEASE.set((job["job_id"], job["owner"]))
        try:
            kind, source = job["kind"], job["source_id"]
            if kind == "governance":
                await self.service._execute(job["source"])
            elif kind == "document":
                document = await asyncio.to_thread(self.store.claim_document, source)
                if document is not None:
                    await self.service.library.parse(document)
            elif kind == "wiki":
                wiki = await asyncio.to_thread(self.store.claim_wiki_job, job_id=source)
                if wiki is not None:
                    await self.service.library.compile(wiki)
            elif kind == "query":
                query = await asyncio.to_thread(self.store.claim_wiki_query, source)
                if query is not None:
                    await self.service.library.answer(query)
            else:
                delivery = await asyncio.to_thread(self.store.claim_delivery, outbox_id=source)
                if delivery is not None:
                    self.service.transport.sync()
                    await self.service.send_delivery(delivery)
                    self.service.transport.receive()
        finally:
            CURRENT_LEASE.reset(token)

    async def process(self, message):
        from reqflow.security.redact import redact_sensitive_text

        task = asyncio.current_task()
        self.active.add(task)
        job, business, heartbeat = None, None, None
        try:
            payload = json.loads(message.body)
            if not isinstance(payload, dict) or set(payload) != {"job_id"} or not isinstance(payload["job_id"], str):
                raise ValueError("Invalid worker message")
            job = await asyncio.to_thread(self.jobs.claim, payload["job_id"], self.kinds)
            if job is None:
                await message.ack()
                return
            business = asyncio.create_task(self.execute(job))
            heartbeat = asyncio.create_task(self.renew(job))
            done, _ = await asyncio.wait({business, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
            if heartbeat in done:
                await heartbeat
            await business
            await asyncio.to_thread(self.jobs.finish, job)
            await message.ack()
        except asyncio.CancelledError:
            # Unacked messages return to RabbitMQ; only expired DB leases may be recovered.
            raise
        except Exception as exc:
            error = redact_sensitive_text(f"{type(exc).__name__}: {exc}")[:2000]
            logger.error("Project worker task failed: %s", error)
            if job is None:
                await message.reject(requeue=False)
            else:
                for pending in (business, heartbeat):
                    if pending is not None:
                        pending.cancel()
                await asyncio.gather(*(item for item in (business, heartbeat) if item is not None), return_exceptions=True)
                status = await asyncio.to_thread(self.jobs.finish, job, error)
                if status == "dead":
                    await message.reject(requeue=False)
                else:
                    await message.ack()
        finally:
            for pending in (business, heartbeat):
                if pending is not None:
                    pending.cancel()
            await asyncio.gather(*(item for item in (business, heartbeat) if item is not None), return_exceptions=True)
            self.active.discard(task)

    async def run(self, stop=None):
        from aio_pika.exceptions import AMQPException

        stop = stop if stop is not None else asyncio.Event()
        self.service.infrastructure.start()
        try:
            if self.category == "dispatcher":
                while not stop.is_set():
                    try:
                        await self.dispatch_once()
                    except (AMQPException, ConnectionError, TimeoutError):
                        logger.warning("Project broker unavailable; dispatch records remain in the database")
                    await asyncio.sleep(.25)
            else:
                queue = self.broker.queues[self.category]
                tag = await queue.consume(self.process)
                try:
                    if self.category == "notifications":
                        while not stop.is_set():
                            self.service.transport.sync()
                            self.service.transport.receive()
                            await asyncio.sleep(1)
                    else:
                        await stop.wait()
                finally:
                    await queue.cancel(tag)
                    for task in list(self.active):
                        task.cancel()
                    await asyncio.gather(*self.active, return_exceptions=True)
        finally:
            await self.service.close()


async def serve(args):
    from reqflow.config import REQFLOW_PROJECTS_DIR
    from reqflow.gateway.config import settings
    from reqflow.gateway.services.channel_manager import ChannelManager

    from .service import ProjectService
    from .store import ProjectStore

    url = os.getenv("REQFLOW_RABBITMQ_URL")
    if not url:
        raise RuntimeError("Set REQFLOW_RABBITMQ_URL before starting a project worker")
    database = args.database if args.database is not None else Path(os.getenv("REQFLOW_PROJECTS_DIR", REQFLOW_PROJECTS_DIR)) / "governance.sqlite3"
    store = ProjectStore(database)
    jobs = WorkerJobs(store)
    if args.recover_legacy:
        with store.read_connection() as db:
            if db.execute("SELECT 1 FROM project_worker_jobs WHERE status='running' AND lease_until>strftime('%s','now')").fetchone():
                raise RuntimeError("Stop active workers before recovering legacy jobs")
        store.recover()
        store.recover_library()
    if args.status:
        print(json.dumps(jobs.snapshot(), ensure_ascii=False, indent=2))
        return
    channels = ChannelManager()
    if args.kind == "notifications" and settings.feishu_app_id and settings.feishu_app_secret:
        from reqflow.gateway.channels.feishu import FeishuChannel
        sender = FeishuChannel()
        await sender.prepare_sender()
        channels.register(sender)
    service = ProjectService(store, channels)
    namespace, _ = store.cache_stamp()
    broker = RabbitBroker(url, namespace, prefetch=args.concurrency)
    try:
        await broker.open()
        logger.info("Project worker ready: kind=%s concurrency=%s", args.kind, args.concurrency)
        await ProjectWorker(service, broker, args.kind, lease_seconds=args.lease_seconds).run()
    finally:
        await broker.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=["all", "dispatcher", "documents", "wiki", "governance", "notifications"], required=True)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--concurrency", type=int)
    parser.add_argument("--lease-seconds", type=float, default=90)
    parser.add_argument("--recover-legacy", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    if (args.concurrency is not None and args.concurrency < 1) or args.lease_seconds < 3:
        parser.error("concurrency must be positive and lease-seconds must be at least 3")
    if args.kind == "all":
        if args.status or not os.getenv("REQFLOW_RABBITMQ_URL"):
            parser.error("--kind all requires REQFLOW_RABBITMQ_URL and cannot be combined with --status")
        if args.recover_legacy:
            parser.error("Recover legacy tasks with --kind dispatcher --recover-legacy --status before starting --kind all")
        supervise(args)
        return
    if args.concurrency is None:
        args.concurrency = 8 if args.kind == "notifications" else 2
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        pass


def supervise(args):
    """Keep five separate worker processes together without opening console windows."""
    children = []
    try:
        for kind in ("dispatcher", "documents", "wiki", "governance", "notifications"):
            command = [sys.executable, "-m", "reqflow.projects.worker", "--kind", kind,
                       "--lease-seconds", str(args.lease_seconds)]
            if args.database is not None:
                command.extend(["--database", str(args.database.resolve())])
            if args.concurrency is not None:
                command.extend(["--concurrency", str(args.concurrency)])
            children.append(subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0))
        import time
        while all(child.poll() is None for child in children):
            time.sleep(.5)
        raise RuntimeError("A project worker exited; stopping the worker group")
    except KeyboardInterrupt:
        pass
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            child.wait(timeout=15)


if __name__ == "__main__":
    main()
