"""Inbound routing, durable governance, explicit project execution, and replies."""
import asyncio
import os
import re
from contextlib import asynccontextmanager

from reqflow.utils.log import logger

from .governance import GovernanceRunner
from .models import ProjectError
from .presentation import public_text
from .transport import ProjectPeerTransport

COMMAND = re.compile(r"^/reqflow(?:\s|$)", re.IGNORECASE)


class ProjectService:
    def __init__(self, store, channel_manager, runner=None, executor=None):
        from .execution import ProjectExecutor

        self.store = store
        self.channel_manager = channel_manager
        self.runner = runner or GovernanceRunner(store)
        self.executor = executor or ProjectExecutor(store)
        from .work_agent import ProjectWorkAgent
        self.work_agent = ProjectWorkAgent(store)
        from .progress_responder import ProjectProgressResponder
        self.progress_responder = ProjectProgressResponder()
        self._locks = {}
        self._workspace_locks = {}
        self._tasks = {}
        self._notifications = set()
        self._reads = {}
        self.transport = ProjectPeerTransport(store)
        self._delivery_lock = asyncio.Lock()
        self._worker = None
        self._execution_worker = None
        self._closing = False
        self._started = False
        self.external_workers = bool(os.getenv("REQFLOW_RABBITMQ_URL"))
        from .library_worker import ProjectLibraryWorker
        self.library = ProjectLibraryWorker(store)
        from .infrastructure import ProjectInfrastructure
        self.infrastructure = ProjectInfrastructure(store)

    def start(self):
        if self._started:
            return
        self._started = True
        self._closing = False
        self.infrastructure.start()
        if not self.external_workers:
            self.library.start()
            for run in self.store.recover():
                self.schedule(run)
        for execution in self.store.recover_executions():
            self.schedule_execution(execution)
        if getattr(self.executor, "repair_policy", None) is not None:
            self._execution_worker = asyncio.create_task(self._poll_repaired_executions())
        if not self.external_workers:
            self._worker = asyncio.create_task(self._run_delivery_worker())

    async def close(self):
        self._closing = True
        await self.library.close()
        tasks = [*self._tasks.values(), *self._notifications, *([self._worker] if self._worker else []),
                 *([self._execution_worker] if self._execution_worker else [])]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._reads:
            await asyncio.gather(*self._reads.values(), return_exceptions=True)
        self.transport.close()
        self._worker = None
        self._execution_worker = None
        self._started = False
        await self.infrastructure.close()

    async def cached_read(self, method, *args):
        if self.infrastructure.cache is None:
            return await asyncio.to_thread(method, *args)
        stamp = await asyncio.to_thread(self.store.cache_stamp)
        key = (stamp, method.__name__, args)
        task = self._reads.get(key)
        if task is None:
            task = asyncio.create_task(asyncio.to_thread(self.infrastructure.read_at, stamp, method, *args))
            self._reads[key] = task
            task.add_done_callback(lambda _, key=key: self._reads.pop(key, None))
        return await asyncio.shield(task)

    @asynccontextmanager
    async def project_resource(self, project_id):
        if not self.external_workers:
            yield
            return
        from .jobs import WorkerJobs
        async with WorkerJobs(self.store).project_resource(project_id):
            yield

    async def _run_delivery_worker(self):
        while True:
            try:
                await self.flush_outbox()
            except Exception:
                logger.exception("Project delivery worker failed; pending records remain durable")
            await asyncio.sleep(1)

    async def flush_outbox(self):
        if self.external_workers:
            return
        async with self._delivery_lock:
            self.transport.sync()
            self.transport.receive()
            remaining = 50
            while remaining:
                batch, projects = [], []
                for _ in range(min(8, remaining)):
                    delivery = self.store.claim_delivery(exclude_projects=projects)
                    if delivery is None:
                        break
                    batch.append(delivery)
                    projects.append(delivery["project_id"])
                if not batch:
                    break
                await asyncio.gather(*(self.send_delivery(delivery) for delivery in batch))
                remaining -= len(batch)
            self.transport.receive()

    async def send_delivery(self, delivery):
        try:
            if delivery["channel"] in ("reqflow", "feishu"):
                delivery["body"] = public_text(delivery["body"])
            if delivery["channel"] == "reqflow":
                self.store.deliver_chat(delivery)
            elif delivery["channel"] == "project_peer":
                if delivery["target"].get("kind") == "progress_query_reply":
                    delivery["target"], context = self.store.prepare_progress_reply(delivery)
                    if context is not None:
                        answer = await self.progress_responder.summarize(context)
                        delivery["target"] = self.store.save_progress_answer(delivery, answer)
                self.transport.send(delivery)
            else:
                from reqflow.gateway.channels.base import ChannelType
                channel = self.channel_manager.get_channel(ChannelType.FEISHU)
                target = delivery["target"]
                if channel is not None and isinstance(getattr(channel, "app_id", None), str) and channel.app_id != target["tenant_key"]:
                    raise RuntimeError("Feishu application identity changed; delivery refused")
                success = await asyncio.wait_for(self.channel_manager.send("feishu", target["channel_id"],
                    delivery["body"], reply_to=target.get("reply_to")), timeout=30)
                if not success:
                    raise RuntimeError("飞书拒绝发送或连接不可用。")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            from reqflow.security.redact import redact_sensitive_text
            self.store.finish_delivery(delivery, error=redact_sensitive_text(str(exc)))
        else:
            self.store.finish_delivery(delivery, queued=delivery["channel"] == "project_peer")

    def schedule(self, run):
        if self.external_workers:
            return
        existing = self._tasks.get(run["run_id"])
        if run["status"] != "queued":
            return
        if existing and not existing.done():
            # A failed run may still be sending its notice when the user retries.
            # Start the durable retry after that old task releases its project lock.
            existing.add_done_callback(lambda _: self.schedule(run) if not self._closing else None)
            return
        task = asyncio.create_task(self._execute(run))
        self._tasks[run["run_id"]] = task
        def finished(done):
            if self._tasks.get(run["run_id"]) is done:
                self._tasks.pop(run["run_id"], None)
            if not done.cancelled() and done.exception():
                logger.error("Project worker failed for %s: %s", run["run_id"], done.exception())

        task.add_done_callback(finished)

    def notify(self, message, text, project_id=None):
        if project_id is not None:
            self.store.queue_notice(project_id, message, text)

        async def send():
            if project_id is not None:
                await self.flush_outbox()
                return
            try:
                await self.channel_manager.send("feishu", message.channel_id, text, reply_to=message.message_id)
            except Exception:
                logger.exception("Feishu project notice could not be sent")

        task = asyncio.create_task(send())
        self._notifications.add(task)
        task.add_done_callback(self._notifications.discard)

    async def handle(self, message):
        """Consume all Feishu group messages before peer bridge / assistant routing."""
        if message.channel.value != "feishu" or message.metadata.get("chat_type") != "group":
            return False
        if not message.message_id or not message.metadata.get("tenant_key"):
            logger.error("Feishu project message missing stable message ID or application namespace")
            return True
        trigger = "mention" if message.metadata.get("bot_mentioned") else (
            "command" if COMMAND.match(message.content.strip()) else "")
        from reqflow.gateway.config import settings
        result = self.store.ingest(message, trigger, settings.default_user_id)
        if result["run"]:
            self.schedule(result["run"])
        elif result.get("unmapped_trigger"):
            self.notify(message,
                "消息已保存，但你在此飞书会话中的整理权限已停用，请联系负责人确认。",
                result["project_id"],
            )
        return True

    def organize(self, project_id, account_id, request, key):
        run = self.store.enqueue(project_id, account_id, request, key)
        self.schedule(run)
        return run

    async def delete_project(self, project_id, account_id):
        """Cancel local in-flight work for a native group and remove all project state."""
        active = await asyncio.to_thread(self.store.authorize_delete, project_id, account_id)
        tasks = []
        for key in [*active["run_ids"], *active["execution_ids"]]:
            task = self._tasks.get(key)
            if task is not None and not task.done():
                tasks.append(task)
        for key in active["document_ids"]:
            task = self.library.parses.get(key)
            if task is not None and not task.done():
                tasks.append(task)
        compilation = self.library.compilations.get(project_id)
        if compilation is not None and not compilation.done():
            tasks.append(compilation)
        for key in active["query_ids"]:
            task = self.library.queries.get(key)
            if task is not None and not task.done():
                tasks.append(task)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        lock = self._locks.setdefault(project_id, asyncio.Lock())
        async with lock:
            result = await asyncio.to_thread(self.store.delete_project, project_id, account_id)
            session = self.transport.sessions.pop(project_id, None)
            if session is not None:
                session.unpublish()
            self._locks.pop(project_id, None)
            return result

    def post_chat(self, project_id, account_id, content, idempotency_key, mention_agent=False, mode="discuss"):
        result = self.store.post_chat(project_id, account_id, content, idempotency_key, mention_agent, mode)
        if result["run"]:
            self.schedule(result["run"])
        if result["execution"]:
            self.schedule_execution(result["execution"])
        return result

    async def _poll_repaired_executions(self):
        while True:
            try:
                for execution in await asyncio.to_thread(self.store.queued_executions):
                    self.schedule_execution(execution)
            except Exception:
                logger.exception("Execution recovery poll failed; queued tasks remain durable")
            await asyncio.sleep(1)

    def schedule_execution(self, execution):
        eid = execution["execution_id"]
        if execution["status"] != "queued" or eid in self._tasks:
            return
        task = asyncio.create_task(self._execute_project(execution))
        self._tasks[eid] = task

        def finished(done):
            self._tasks.pop(eid, None)
            if not done.cancelled() and done.exception():
                logger.error("Project execution worker failed for %s: %s", eid, done.exception())

        task.add_done_callback(finished)

    async def _execute_project(self, execution):
        from reqflow.selfrepair.hooks import RepairPending

        eid = execution["execution_id"]
        project_lock = self._locks.setdefault(execution["project_id"], asyncio.Lock())
        workspace_lock = self._workspace_locks.setdefault(execution["workspace_path"], asyncio.Lock())
        async with project_lock, workspace_lock, self.project_resource(execution["project_id"]):
            context = None
            try:
                context = self.store.begin_execution(eid)
                if context is None:
                    return
                result = await self.executor.execute(context)
                self.store.finish_execution(eid, result=result, attempt_token=context.get("attempt_token"))
            except RepairPending as exc:
                await self.store.agent_runtime.discard(eid)
                self.store.suspend_execution(eid, exc.repair_id)
            except asyncio.CancelledError:
                await self.store.agent_runtime.discard(eid)
                self.store.finish_execution(eid, error="项目执行已中断，文件可能已部分修改，请检查执行记录后重新发起。",
                                            attempt_token=context.get("attempt_token") if context is not None else None)
                raise
            except Exception as exc:
                await self.store.agent_runtime.discard(eid)
                from reqflow.security.redact import redact_sensitive_text

                logger.exception("Project execution failed for %s", eid)
                self.store.finish_execution(eid, error=redact_sensitive_text(f"{type(exc).__name__}: {exc}"),
                                            attempt_token=context.get("attempt_token") if context is not None else None)
            if not self._closing:
                await self.flush_outbox()
            await self.store.agent_runtime.commit(execution["project_id"], eid)

    def retry(self, project_id, account_id, run_id):
        run = self.store.retry(project_id, account_id, run_id)
        self.schedule(run)
        return run

    async def _execute(self, run):
        lock = self._locks.setdefault(run["project_id"], asyncio.Lock())
        async with lock:
            try:
                context = self.store.begin_run(run["run_id"])
                if context is None:
                    return
                proposal = await self.runner.analyze(run["run_id"], context)
                result = self.store.save_result(run["run_id"], context, proposal)
            except asyncio.CancelledError:
                await self.store.agent_runtime.discard(run["run_id"])
                self.store.interrupt_run(run["run_id"])
                raise
            except Exception as exc:
                await self.store.agent_runtime.discard(run["run_id"])
                logger.exception("Project governance failed for %s", run["run_id"])
                self.store.fail_run(run["run_id"], f"{type(exc).__name__}: {exc}")
                if not self._closing:
                    await self.flush_outbox()
                return
            if not self._closing:
                await self.flush_outbox()
            if result.get("warnings"):
                await self.store.agent_runtime.discard(run["run_id"])
            else:
                await self.store.agent_runtime.commit(run["project_id"], run["run_id"])

    async def resend(self, project_id, account_id, run_id):
        run = self.store.get_run(project_id, account_id, run_id)
        if not run["trigger_key"].startswith("im:") or run["status"] not in ("succeeded", "partial"):
            raise ProjectError("仅有分析结果的群聊触发运行支持重发群回复。", 409)
        if run["result"]:
            self.store.requeue_run_reply(project_id, account_id, run_id)
            await self.flush_outbox()
        return self.store.get_run(project_id, account_id, run_id)
