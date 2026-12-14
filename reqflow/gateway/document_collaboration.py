"""Authenticated Yjs rooms backed by the project's SQLite database."""
import asyncio
import base64
import binascii
import hashlib
from collections import deque
from urllib.parse import quote

from fastapi import WebSocket
from pycrdt import Doc
from pycrdt.store import SQLiteYStore, YDocNotFound
from pycrdt.websocket import WebsocketServer, YRoom
from starlette.websockets import WebSocketDisconnect, WebSocketDisconnected

from reqflow.projects.models import ProjectError


class ProjectYStore(SQLiteYStore):
    def __init__(self, database_path, room_name):
        super().__init__(room_name)
        self.db_path = str(database_path)
        self.checkpoint_interval = 100
        self._write_lock = asyncio.Lock()
        self._recent_updates = deque(maxlen=2048)
        self._recent_update_hashes = set()

    @property
    def db_path(self) -> str:
        return self._y_store_path

    @db_path.setter
    def db_path(self, value: str) -> None:
        self._y_store_path = str(value)

    async def write(self, data: bytes) -> None:
        digest = hashlib.sha256(data).digest()
        async with self._write_lock:
            if digest in self._recent_update_hashes:
                return
            if len(self._recent_updates) == self._recent_updates.maxlen:
                self._recent_update_hashes.remove(self._recent_updates[0])
            await super().write(data)
            self._recent_updates.append(digest)
            self._recent_update_hashes.add(digest)


class ProjectYRooms(WebsocketServer):
    def __init__(self, database_path):
        super().__init__(auto_clean_rooms=True)
        self.database_path = database_path
        self.room_lock = asyncio.Lock()
        self.store_tasks = {}

    async def get_room(self, name: str) -> YRoom:
        async with self.room_lock:
            room = self.rooms.get(name)
            if room is None:
                store = ProjectYStore(self.database_path, name)
                task = asyncio.create_task(store.start())
                await store.started.wait()
                doc = Doc()
                try:
                    await store.apply_updates(doc)
                except YDocNotFound:
                    pass
                room = YRoom(ydoc=doc, ystore=store)
                self.rooms[name] = room
                self.store_tasks[name] = task
            await self.start_room(room)
            return room

    async def delete_room(self, *, name: str | None = None, room: YRoom | None = None) -> None:
        if name is None:
            if room is None:
                raise RuntimeError("A room or room name is required")
            name = self.get_room_name(room)
        current = self.rooms.get(name)
        if current is None:
            return
        if current.clients:
            return
        store = current.ystore
        if store is not None:
            await asyncio.sleep(0)
            await store.write(current.ydoc.get_update())
        await current.stop()
        if store is not None:
            await store.stop()
        task = self.store_tasks.pop(name, None)
        self.rooms.pop(name, None)
        if task is not None:
            await task


class ProjectDocumentChannel:
    def __init__(self, websocket: WebSocket, project_service, project_id, page_id, account_id, path,
                 can_edit: bool):
        self.websocket = websocket
        self.project_service = project_service
        self.project_id = project_id
        self.page_id = page_id
        self.account_id = account_id
        self.path = path
        self.can_edit = can_edit

    def __aiter__(self):
        return self

    async def __anext__(self) -> bytes:
        while True:
            try:
                message = await asyncio.wait_for(self.websocket.receive(), timeout=10)
            except asyncio.TimeoutError:
                try:
                    page = self._authorize()
                except ProjectError:
                    await self.websocket.close(code=4403, reason="Project access revoked")
                    raise StopAsyncIteration from None
                if self.can_edit and not page["can_edit"]:
                    await self.websocket.close(code=4403, reason="Document edit access revoked")
                    raise StopAsyncIteration from None
                continue
            if message["type"] == "websocket.disconnect":
                raise StopAsyncIteration from None
            data = message.get("bytes")
            if data is None:
                data = (message.get("text") or "").encode()
            try:
                page = self.project_service.store.document_page(self.project_id, self.account_id, self.page_id)
            except ProjectError:
                await self.websocket.close(code=4403, reason="Project access revoked")
                raise StopAsyncIteration from None
            if self.can_edit and not page["can_edit"]:
                await self.websocket.close(code=4403, reason="Document edit access revoked")
                raise StopAsyncIteration from None
            if self._is_document_update(data) and not page["can_edit"]:
                await self.websocket.close(code=4403, reason="Document edit access revoked")
                raise StopAsyncIteration from None
            if self._is_sync_step2(data) and not page["can_edit"]:
                continue
            return data

    async def send(self, message: bytes) -> None:
        try:
            await self.websocket.send_bytes(message)
        except (WebSocketDisconnect, WebSocketDisconnected):
            return

    def _authorize(self):
        return self.project_service.store.document_page(self.project_id, self.account_id, self.page_id)

    @staticmethod
    def _is_document_update(message: bytes) -> bool:
        if len(message) < 2:
            return False
        return message[0] == 0 and message[1] == 2

    @staticmethod
    def _is_sync_step2(message: bytes) -> bool:
        return len(message) >= 2 and message[0] == 0 and message[1] == 1


class DocumentCollaborationService:
    def __init__(self, project_service):
        self.project_service = project_service
        database_path = project_service.store.path.with_name("document-collaboration.sqlite3")
        self.rooms = ProjectYRooms(database_path)
        self.server_task = None
        self.page_locks: dict[str, asyncio.Lock] = {}

    async def start(self):
        self.server_task = asyncio.create_task(self.rooms.start())
        await self.rooms.started.wait()

    async def close(self):
        for room in list(self.rooms.rooms.values()):
            for channel in tuple(room.clients):
                websocket = getattr(channel, "websocket", None)
                if websocket is not None:
                    await websocket.close(code=1012, reason="Gateway restarting")
        for name, room in list(self.rooms.rooms.items()):
            while room.clients:
                await asyncio.sleep(0.01)
            await self.rooms.delete_room(name=name)
        if self.rooms._task_group is not None:
            await self.rooms.stop()
        if self.server_task is not None:
            await self.server_task

    async def close_project_rooms(self, project_id: str) -> None:
        prefix = quote(project_id, safe="") + "/"
        matching = [(name, room) for name, room in list(self.rooms.rooms.items()) if name.startswith(prefix)]
        for _, room in matching:
            for channel in tuple(room.clients):
                websocket = getattr(channel, "websocket", None)
                if websocket is not None:
                    await websocket.close(code=4403, reason="Project deleted")
        for name, room in matching:
            while room.clients:
                await asyncio.sleep(0.01)
            await self.rooms.delete_room(name=name)

    @staticmethod
    def _room_name(project_id, page_id):
        return quote(project_id, safe="") + "/" + quote(page_id, safe="")

    async def serve(self, websocket: WebSocket, project_id: str, page_id: str, account_id: str,
                    can_edit: bool):
        path = self._room_name(project_id, page_id)
        channel = ProjectDocumentChannel(websocket, self.project_service, project_id, page_id,
                                         account_id, path, can_edit)
        await self.rooms.serve(channel)

    async def initialize(self, project_id, account_id, page_id, encoded_update):
        lock = self.page_locks.setdefault(page_id, asyncio.Lock())
        async with lock:
            page = self.project_service.store.document_page(project_id, account_id, page_id)
            if not page["can_edit"] and not page["collaboration_initialized"]:
                return {"accepted": False, "initialized": False}
            room = await self.rooms.get_room(self._room_name(project_id, page_id))
            existing_state = room.ydoc.get_state()
            if not page["can_edit"]:
                if page["collaboration_initialized"] or existing_state != b"\x00":
                    return {"accepted": False, "initialized": True,
                            "state_update": self._encode(room.ydoc.get_update())}
                return {"accepted": False, "initialized": False}
            update = self._decode(encoded_update, 6_000_000)
            if page["collaboration_initialized"] or existing_state != b"\x00":
                if not page["collaboration_initialized"]:
                    self.project_service.store.mark_document_initialized(project_id, account_id, page_id)
                return {"accepted": False, "initialized": True,
                        "state_update": self._encode(room.ydoc.get_update())}
            if room.ystore is None:
                raise RuntimeError("Yjs room storage is not ready")
            await room.ystore.write(update)
            room.ydoc.apply_update(update)
            self.project_service.store.mark_document_initialized(project_id, account_id, page_id)
            return {"accepted": True, "initialized": True}

    async def project(self, project_id, account_id, page_id, content, encoded_update, encoded_state):
        update = self._decode(encoded_update, 6_000_000)
        state = self._decode(encoded_state, 768)
        page = self.project_service.store.document_page(project_id, account_id, page_id)
        if not page["can_edit"]:
            raise ProjectError("当前权限不允许编辑文档。", 403)
        room = await self.rooms.get_room(self._room_name(project_id, page_id))
        room.ydoc.apply_update(update)
        if self._decode_state_vector(room.ydoc.get_state()) != self._decode_state_vector(state):
            raise ProjectError("文档协作尚未同步完成，请稍后重试。", 409)
        if room.ystore is None:
            raise RuntimeError("Yjs room storage is not ready")
        await room.ystore.write(update)
        return self.project_service.store.project_document_page(project_id, account_id, page_id, content)

    @staticmethod
    def _decode(value: str, maximum: int) -> bytes:
        try:
            result = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ProjectError("Yjs 更新编码无效。", 422) from exc
        if not result or len(result) > maximum:
            raise ProjectError("Yjs 更新大小无效。", 413)
        return result

    @staticmethod
    def _decode_state_vector(value: bytes) -> dict[int, int]:
        offset = 0

        def read_var_uint() -> int:
            nonlocal offset
            result = 0
            shift = 0
            while offset < len(value):
                byte = value[offset]
                offset += 1
                result |= (byte & 0x7F) << shift
                if byte < 0x80 and result <= 0x1FFFFFFFFFFFFF:
                    return result
                shift += 7
                if shift >= 56:
                    break
            raise ValueError("Invalid Yjs state vector")

        try:
            count = read_var_uint()
            if count > (len(value) - offset) // 2:
                raise ValueError("Invalid Yjs state vector")
            state = {}
            for _ in range(count):
                client = read_var_uint()
                if client in state:
                    raise ValueError("Duplicate Yjs state vector client")
                state[client] = read_var_uint()
            if offset != len(value):
                raise ValueError("Trailing Yjs state vector data")
            return state
        except ValueError as exc:
            raise ProjectError("Yjs 状态向量无效。", 422) from exc

    @staticmethod
    def _encode(value: bytes) -> str:
        return base64.b64encode(value).decode("ascii")
