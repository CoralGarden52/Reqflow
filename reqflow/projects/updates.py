"""Wake project subscribers after commits; SQLite remains the source of truth."""
import asyncio
import json
import threading
from contextlib import contextmanager

from .models import ProjectError


class ProjectUpdates:
    def __init__(self):
        self._listeners = {}
        self._lock = threading.Lock()
        self.forward = None

    @contextmanager
    def listen(self):
        event, loop = asyncio.Event(), asyncio.get_running_loop()
        with self._lock:
            self._listeners[event] = loop
        try:
            yield event
        finally:
            with self._lock:
                self._listeners.pop(event, None)

    def publish(self, *, remote=False):
        with self._lock:
            listeners = list(self._listeners.items())
        for event, loop in listeners:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                # A subscriber's loop can close between a commit and its cleanup.
                with self._lock:
                    self._listeners.pop(event, None)
        if not remote and self.forward is not None:
            self.forward()


async def project_update_stream(request, store, project_id, account_id, after="", heartbeat=15):
    """Send invalidations, not chat contents; clients fetch with their own cursors."""
    with store.updates.listen() as changed:
        yield "retry: 2000\n\n"
        previous = after
        while not await request.is_disconnected():
            changed.clear()
            try:
                cursor = await asyncio.to_thread(store.update_cursor, project_id, account_id)
            except ProjectError:
                yield 'event: access_revoked\ndata: {}\n\n'
                return
            current = f"{cursor['event_seq']}:{cursor['chat_seq']}"
            if current != previous:
                previous = current
                yield f"id: {current}\nevent: project.updated\ndata: {json.dumps(cursor)}\n\n"
            try:
                await asyncio.wait_for(changed.wait(), timeout=heartbeat)
            except asyncio.TimeoutError:
                # Also discovers writes from another process/store after a missed wakeup.
                yield ": keepalive\n\n"
