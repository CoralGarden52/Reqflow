"""
@author:evelyn(2193436736@qq.com)
@description:
Feishu (Lark) channel implementation using WebSocket long-polling.

Connects to the Feishu Open Platform via the ``lark_oapi`` SDK's WebSocket
client. Incoming messages are received on a dedicated background thread and
forwarded to the main asyncio event loop for durable ingestion before acknowledgement.
"""
import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from reqflow.utils.log import logger

from ..config import settings
from .base import Channel, ChannelType, Message

# Feishu SDK globals (lazy-imported to avoid hard dependency)
lark = None
CreateMessageRequest = None
CreateMessageRequestBody = None
_lark_executor = None


def _get_lark_executor():
    """Return the dedicated thread pool for Feishu SDK initialization.

    A single-threaded executor is used to isolate the Feishu SDK's internal
    event loop from the main application's event loop.
    """
    global _lark_executor
    if _lark_executor is None:
        _lark_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lark-ws")
    return _lark_executor


def _init_lark_in_thread():
    """Import and initialize ``lark_oapi`` in a dedicated thread.

    The Feishu SDK creates its own event loop internally; running the import
    in a separate thread prevents conflicts with the main asyncio loop.
    """
    global lark, CreateMessageRequest, CreateMessageRequestBody

    # Create a thread-local event loop for the Feishu SDK
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    import lark_oapi
    from lark_oapi.api.im.v1 import (
        CreateMessageRequest as LarkCreateMessageRequest,
    )
    from lark_oapi.api.im.v1 import (
        CreateMessageRequestBody as LarkCreateMessageRequestBody,
    )
    lark = lark_oapi
    CreateMessageRequest = LarkCreateMessageRequest
    CreateMessageRequestBody = LarkCreateMessageRequestBody


def _ensure_lark_sdk():
    """Ensure the Feishu SDK has been imported (lazy, thread-safe)."""
    global lark
    if lark is None:
        # Initialize in a dedicated thread to avoid event loop conflicts
        executor = _get_lark_executor()
        future = executor.submit(_init_lark_in_thread)
        future.result()  # Block until import completes


class FeishuChannel(Channel):
    """Feishu (Lark) messaging channel.

    Uses the SDK's WebSocket client for receiving messages in real-time.
    Outgoing messages are sent via the IM v1 ``create_message`` API.
    """

    def __init__(
        self,
        app_id: str | None = None,
        app_secret: str | None = None,
        allowed_users: list[str] | None = None,
        allowed_groups: list[str] | None = None,
    ):
        super().__init__(allowed_users=settings.feishu_allowed_users if allowed_users is None else allowed_users)
        self.app_id = app_id or settings.feishu_app_id
        self.app_secret = app_secret or settings.feishu_app_secret
        self.allowed_groups = settings.feishu_allowed_groups if allowed_groups is None else allowed_groups
        self.bot_open_id = ""
        self._ws_loop = None
        self._stopping = False
        self._client = None
        self._ws_client = None
        self._ws_thread = None
        self._main_loop = None

    @property
    def channel_type(self) -> ChannelType:
        return ChannelType.FEISHU

    @property
    def is_connected(self) -> bool:
        return bool(self._connected and self._ws_client and self._ws_client._conn is not None)

    @property
    def can_send(self) -> bool:
        return self._client is not None

    async def prepare_sender(self):
        """Initialize outbound HTTP only; notification workers must not receive events."""
        if not self.app_id or not self.app_secret:
            raise RuntimeError("Feishu sender credentials are not configured")
        await asyncio.to_thread(_ensure_lark_sdk)
        self._client = (lark.Client.builder().app_id(self.app_id).app_secret(self.app_secret).timeout(10).build())

    async def connect(self) -> bool:
        """Establish the WebSocket connection to Feishu Open Platform."""
        if not self.app_id or not self.app_secret:
            logger.warning("Feishu: Missing credentials, skipped")
            return False

        try:
            await self.prepare_sender()
            self.bot_open_id = await self._resolve_bot_identity()
            if not self.bot_open_id:
                logger.error("Feishu: bot identity unavailable; refusing unsafe mention detection")
                return False
            self._stopping = False

            # Save reference to the main event loop for cross-thread dispatch
            self._main_loop = asyncio.get_running_loop()

            # Build the event dispatcher for incoming messages
            event_handler = (
                lark.EventDispatcherHandler.builder("", "")
                .register_p2_im_message_receive_v1(self._on_message)
                .register_p1_customized_event("im.message.message_read_v1", lambda _: None)
                .build()
            )

            # Create the WebSocket long-polling client
            self._ws_client = lark.ws.Client(
                self.app_id,
                self.app_secret,
                event_handler=event_handler,
                log_level=lark.LogLevel.WARNING,
            )

            # Run the WebSocket client in a background daemon thread
            # to avoid blocking the main asyncio event loop
            self._ws_thread = threading.Thread(
                target=self._run_ws_client,
                daemon=True,
            )
            self._connected = True
            self._ws_thread.start()
            logger.info("Feishu: WebSocket client started")
            return True

        except ImportError as e:
            logger.error(f"Feishu: SDK not installed: {e}")
            return False
        except Exception as e:
            logger.error(f"Feishu: Connect failed: {e}")
            return False

    def _run_ws_client(self):
        """Run the Feishu WebSocket client (called in a background thread)."""
        try:
            from lark_oapi.ws.client import loop
            self._ws_loop = loop
            asyncio.set_event_loop(loop)
            # The lark_oapi SDK manages its own module-level event loop internally
            self._ws_client.start()
        except (Exception, asyncio.CancelledError) as e:
            if not self._stopping:
                logger.error(f"Feishu: WebSocket error: {e}")
            self._connected = False

    async def _resolve_bot_identity(self):
        from requests.exceptions import ConnectionError, Timeout

        for attempt in range(3):
            try:
                return await asyncio.to_thread(self._get_bot_open_id)
            except (ConnectionError, Timeout) as exc:
                if attempt == 2:
                    raise
                logger.warning(
                    "Feishu: bot identity lookup interrupted (%s); retrying (%s/3)",
                    type(exc).__name__, attempt + 2,
                )
                await asyncio.sleep(2 ** attempt)

    def _get_bot_open_id(self):
        request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
                   .uri("/open-apis/bot/v3/info").token_types({lark.AccessTokenType.TENANT}).build())
        response = self._client.request(request)
        if not response.success():
            logger.error("Feishu: cannot resolve bot identity: %s %s", response.code, response.msg)
            return ""
        payload = json.loads(response.raw.content)
        return (payload.get("bot") or {}).get("open_id", "")

    async def disconnect(self):
        """Stop the dedicated SDK loop and release the WebSocket before shutdown."""
        self._stopping = True
        self._connected = False
        if self._ws_loop and self._ws_loop.is_running():
            async def stop_ws():
                # lark-oapi exposes no public stop() in its WebSocket client.
                self._ws_client._auto_reconnect = False
                await self._ws_client._disconnect()
                for task in asyncio.all_tasks(self._ws_loop):
                    if task is not asyncio.current_task():
                        task.cancel()
                self._ws_loop.call_soon(self._ws_loop.stop)

            future = asyncio.run_coroutine_threadsafe(stop_ws(), self._ws_loop)
            await asyncio.wait_for(asyncio.wrap_future(future), timeout=10)
        if self._ws_thread:
            await asyncio.to_thread(self._ws_thread.join, 5)
        self._main_loop = None
        self._client = None
        logger.info("Feishu: Disconnected")

    async def send(self, channel_id: str, content: str, **kwargs) -> bool:  # noqa: ARG002
        """Send a text message to a Feishu chat.

        Long messages are automatically split into chunks of 4000 characters
        to stay within the Feishu API's per-message size limit.
        """
        if not self._client:
            logger.warning("Feishu: Not connected")
            return False

        try:
            return await asyncio.to_thread(self._send_sync, channel_id, content, kwargs.get("reply_to"))
        except Exception as e:
            logger.error(f"Feishu: Send error: {e} channel_id={channel_id}")
            return False

    def _send_sync(self, channel_id, content, reply_to=None):
        try:

            # Split long messages into chunks
            for chunk in self.split_text(content, 4000):
                if reply_to:
                    from lark_oapi.api.im.v1 import ReplyMessageRequest, ReplyMessageRequestBody
                    request = (ReplyMessageRequest.builder().message_id(reply_to)
                        .request_body(ReplyMessageRequestBody.builder().msg_type("text")
                            .content(json.dumps({"text": chunk}, ensure_ascii=False)).build()).build())
                    response = self._client.im.v1.message.reply(request)
                    if not response.success():
                        logger.error("Feishu: reply failed: %s %s", response.code, response.msg)
                        return False
                    continue
                request = (
                    CreateMessageRequest.builder()
                    .receive_id_type("chat_id")
                    .request_body(
                        CreateMessageRequestBody.builder()
                        .receive_id(channel_id)
                        .msg_type("text")
                        .content(json.dumps({"text": chunk}))
                        .build()
                    )
                    .build()
                )
                response = self._client.im.v1.message.create(request)

                if not response.success():
                    logger.error(f"Feishu: Send failed: code={response.code} msg={response.msg} channel_id={channel_id}")
                    return False

            return True

        except Exception as e:
            logger.error(f"Feishu: Send error: {e} channel_id={channel_id}")
            return False

    def _on_message(self, data) -> None:
        """Handle an incoming Feishu message (sync callback, runs in the WS thread).

        Parses the message, applies the user allowlist filter, converts to the
        unified ``Message`` format, and dispatches to the main event loop.
        """
        try:
            msg = data.event.message
            sender = data.event.sender

            if getattr(sender, "sender_type", "user") != "user":
                return
            if msg.chat_type == "group" and self.allowed_groups and msg.chat_id not in self.allowed_groups:
                return
            user_id = getattr(sender.sender_id, "user_id", "") or ""
            open_id = getattr(sender.sender_id, "open_id", "") or ""
            if not open_id or not msg.message_id:
                logger.error("Feishu: dropping invalid event without open_id/message_id")
                return
            if open_id == self.bot_open_id:
                return
            allowed = self.check_allowlist(open_id) or (bool(user_id) and self.check_allowlist(user_id))
            # Project collection and permission to start governance are separate decisions.
            if msg.chat_type != "group" and not allowed:
                return
            content = json.loads(msg.content or "{}")
            text = self._message_text(msg.message_type, content)
            mentions = []
            bot_mentioned = False
            for mention in getattr(msg, "mentions", None) or []:
                mentioned_id = getattr(getattr(mention, "id", None), "open_id", "") or ""
                mentions.append({"key": mention.key, "open_id": mentioned_id, "name": mention.name})
                if self.bot_open_id and mentioned_id == self.bot_open_id:
                    bot_mentioned = True
                if mention.key:
                    text = text.replace(mention.key, "@" + (mention.name or mentioned_id))
            if not text:
                return
            # Convert to unified message format
            message = Message(
                channel=ChannelType.FEISHU,
                channel_id=msg.chat_id,
                sender_id=open_id,
                sender_name=open_id,
                content=text,
                message_id=msg.message_id,
                timestamp=float(getattr(msg, "create_time", 0) or time.time() * 1000) / 1000,
                reply_to=getattr(msg, "parent_id", None),
                metadata={
                    "chat_type": msg.chat_type,
                    "tenant_key": self.app_id,
                    "platform_tenant_key": getattr(sender, "tenant_key", None),
                    "open_id": open_id,
                    "user_id": user_id,
                    "bot_mentioned": bot_mentioned and msg.message_type in ("text", "post"),
                    "trigger_allowed": bool(allowed),
                    "mentions": mentions,
                    "message_type": msg.message_type,
                    "thread_id": getattr(msg, "thread_id", None),
                    "root_id": getattr(msg, "root_id", None),
                    "raw_content": content,
                }
            )

            if self._message_handler and self._main_loop and not self._main_loop.is_closed():
                # Wait only for durable ingest/queueing, never for LLM work. Raising lets
                # the SDK report failed processing instead of falsely acknowledging a DB failure.
                future = asyncio.run_coroutine_threadsafe(self._emit_message(message), self._main_loop)
                future.result(timeout=30)

        except Exception:
            logger.exception("Feishu: event processing failed")
            raise

    @staticmethod
    def _message_text(message_type, content):
        if message_type == "text":
            return str(content.get("text", "")).strip()
        if message_type == "post":
            post = content
            if "content" not in post:
                post = next((v for v in content.values() if isinstance(v, dict) and "content" in v), {})
            lines = [post.get("title", "")]
            for row in post.get("content", []):
                lines.append("".join(str(part.get("text") or part.get("user_name") or
                    ("[图片]" if part.get("tag") == "img" else "")) for part in row))
            return "\n".join(line for line in lines if line).strip()
        return f"[暂不解析的飞书消息：{message_type}]"
