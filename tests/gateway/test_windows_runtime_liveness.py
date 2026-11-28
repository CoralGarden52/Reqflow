"""Windows startup must recover a stale runtime without signalling processes."""
import os

import pytest

from reqflow.gateway import runtime

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Requires native Windows process handles")


def test_runtime_probe_and_stale_publish_never_send_console_events(tmp_path, monkeypatch):
    def unexpected_signal(*args):
        raise AssertionError("Windows liveness probes must not send console events")

    monkeypatch.setattr(os, "kill", unexpected_signal)
    monkeypatch.setattr(runtime, "RUNTIME_FILE", tmp_path / "runtime.json")
    assert runtime.is_pid_alive(os.getpid())
    assert not runtime.is_pid_alive(0x3FFFFFFF)
    runtime.publish(runtime.GatewayRuntime(pid=0x3FFFFFFF, host="127.0.0.1", port=1, token="test", version="test"))
    runtime.publish(runtime.GatewayRuntime(pid=os.getpid(), host="127.0.0.1", port=8881, token="test", version="test"))
    assert runtime.read().pid == os.getpid()
