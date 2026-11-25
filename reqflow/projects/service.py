"""Inbound routing, durable work, and replies; never uses personal-assistant tools."""
import asyncio
import json
import re

from reqflow.utils.log import logger

from .governance import GovernanceRunner
from .models import ProjectError

COMMAND = re.compile(r"^/reqflow(?:\s|$)", re.IGNORECASE)


class ProjectService:
    def __init__(self, store, channel_manager, runner=None):
        self.store = store
        self.channel_manager = channel_manager
        self.runner = runner or GovernanceRunner(store)
        self._locks = {}
        self._tasks = {}
        self._notifications = set()

    def start(self):
        for run in self.store.recover():
            self.schedule(run)

    async def close(self):
        tasks = [*self._tasks.values(), *self._notifications]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def schedule(self, run):
        existing = self._tasks.get(run["run_id"])
        if run["status"] != "queued" or (existing and not existing.done()):
            return
        task = asyncio.create_task(self._execute(run))
        self._tasks[run["run_id"]] = task
        def finished(done):
            if self._tasks.get(run["run_id"]) is done:
                self._tasks.pop(run["run_id"], None)
            if not done.cancelled() and done.exception():
                logger.error("Project worker failed for %s: %s", run["run_id"], done.exception())

        task.add_done_callback(finished)

    def notify(self, message, text):
        async def send():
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
        result = self.store.ingest(message, trigger)
        if result is None:
            # Full-group subscriptions must not turn arbitrary discussion into assistant invocations.
            if trigger and message.metadata.get("trigger_allowed", True):
                self.notify(message, "此飞书群尚未绑定 ReqFlow 项目。请先在 Web「项目协作」中创建项目并绑定：\n"
                    f"App ID：{message.metadata['tenant_key']}\n群 Chat ID：{message.channel_id}\n"
                    "绑定后，普通消息会进入 Inbox；项目成员 @ReqFlow 或输入 /reqflow 才会发起整理。")
            return True
        if result["run"]:
            self.schedule(result["run"])
        elif result.get("unmapped_trigger"):
            self.notify(message,
                "消息已收入项目 Inbox。你的飞书身份尚未关联项目成员，请让 Owner/Manager 在项目设置中绑定后再发起整理。",
            )
        return True

    def organize(self, project_id, account_id, request, key):
        run = self.store.enqueue(project_id, account_id, request, key)
        self.schedule(run)
        return run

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
                self.store.fail_run(run["run_id"], "网关停止，分析未完成；可安全重试。")
                raise
            except Exception as exc:
                logger.exception("Project governance failed for %s", run["run_id"])
                self.store.fail_run(run["run_id"], f"{type(exc).__name__}: {exc}")
                await self._reply(run, "本次整理失败，原始群消息已保存，正式状态未改变。可在 Web 项目的治理运行中查看错误并重试。")
                return
            text = f"ReqFlow 讨论整理（覆盖 {len(context['messages'])} 条消息）\n\n{result['summary']}"
            if proposal.items:
                text += "\n\n候选变更（尚未生效）："
                for item in proposal.items:
                    title = item.after.title if item.after else item.target_ref
                    text += f"\n• [{item.kind}/{item.operation}] {title}\n  来源：{', '.join(item.source_refs)}"
                text += f"\n\n提案：{result['change_set_id']}\n请由 Owner/Manager 在 Web 项目的「待审批」中审核。"
            if proposal.uncertainties:
                text += "\n\n待确认：\n" + "\n".join(f"• {q}" for q in proposal.uncertainties)
            await self._reply(run, text)

    async def _reply(self, run, text):
        if not run["trigger_key"].startswith("im:"):
            return
        with self.store.connection() as db:
            original = db.execute("SELECT * FROM inbox WHERE message_id=?", (run["trigger_key"][3:],)).fetchone()
        if not original:
            return
        try:
            success = await self.channel_manager.send("feishu", original["channel_id"], text,
                reply_to=original["external_message_id"])
            self.store.delivery(run["run_id"], success, None if success else "飞书拒绝发送或连接不可用。")
        except Exception as exc:
            self.store.delivery(run["run_id"], False, str(exc)[:2000])

    async def resend(self, project_id, account_id, run_id):
        run = self.store.get_run(project_id, account_id, run_id)
        if not run["trigger_key"].startswith("im:") or run["status"] != "succeeded":
            raise ProjectError("仅已成功的飞书触发运行支持重发群回复。", 409)
        if run["status"] == "succeeded" and run["result"]:
            result = json.loads(run["result"])
            await self._reply(run, "ReqFlow 讨论整理\n\n" + result["summary"] +
                              (f"\n待审批提案：{result['change_set_id']}" if result["change_set_id"] else ""))
        return self.store.get_run(project_id, account_id, run_id)
