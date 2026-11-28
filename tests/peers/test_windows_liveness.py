"""Native Windows liveness checks must never send console control events."""
import os

import pytest


@pytest.mark.skipif(os.name != "nt", reason="Windows process handles require a native Windows host")
def test_peer_liveness_queries_real_process_without_sending_signal(monkeypatch):
    from reqflow import peers

    def unexpected_signal(*args):
        raise AssertionError("A Windows liveness check must not signal a process")

    monkeypatch.setattr(peers.os, "kill", unexpected_signal)
    assert peers._pid_alive(os.getpid())
    assert not peers._pid_alive(0)
    assert not peers._pid_alive(0x3FFFFFFF)
