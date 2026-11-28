"""An open project event stream must not keep an obsolete library worker alive."""
import threading
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from reqflow.gateway import auth
from reqflow.gateway import main as gateway
from reqflow.projects.library_worker import ProjectLibraryWorker
from reqflow.projects.store import ProjectStore
from reqflow.projects.updates import project_update_stream


def test_shutdown_finishes_library_cleanup_with_an_open_event_stream(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    project_id = store.create_project("owner", "Shutdown test")["project_id"]
    worker = ProjectLibraryWorker(store)
    ready, closed = threading.Event(), threading.Event()

    @asynccontextmanager
    async def lifespan(app):
        worker.start()
        ready.set()
        try:
            yield
        finally:
            await worker.close()
            closed.set()

    app = FastAPI(lifespan=lifespan)

    @app.get("/events")
    async def events(request: Request):
        return StreamingResponse(project_update_stream(request, store, project_id, "owner"),
                                 media_type="text/event-stream")

    app.add_api_route("/shutdown", gateway.desktop_shutdown, methods=["POST"])
    monkeypatch.setattr(gateway, "app", app)
    monkeypatch.setattr(gateway, "_server", None)
    monkeypatch.setattr(gateway.settings, "host", "127.0.0.1")
    monkeypatch.setattr(gateway.settings, "port", 0)
    monkeypatch.setattr(gateway.settings, "parent_pid", None)
    monkeypatch.setattr(gateway.settings, "enabled_channels", None)
    monkeypatch.setattr(auth, "auth_enabled", lambda: False)
    thread = threading.Thread(target=gateway.main, args=(["--host", "127.0.0.1", "--port", "0"],), daemon=True)
    thread.start()
    try:
        assert ready.wait(10), "Gateway lifespan did not start"
        deadline = time.monotonic() + 10
        while not gateway._server.started and time.monotonic() < deadline:
            time.sleep(.01)
        assert gateway._server.started
        url = f"http://127.0.0.1:{gateway.settings.port}"
        with httpx.Client(trust_env=False, timeout=15) as client:
            with client.stream("GET", url + "/events") as stream:
                assert stream.status_code == 200
                lines = stream.iter_lines()
                assert next(lines) == "retry: 2000"
                assert client.post(url + "/shutdown").status_code == 200
                # Keep the stream open until the server has closed its workers.
                thread.join(10)
                assert not thread.is_alive(), "An open SSE connection kept the old gateway alive"
                assert closed.is_set() and worker.task is None
    finally:
        if gateway._server is not None:
            gateway._server.should_exit = True
        thread.join(10)
