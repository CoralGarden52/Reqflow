# -*- coding: utf-8 -*-
"""Keep eval-harness unit tests out of the real ~/.reqflow tree."""
import os
import tempfile

import pytest

os.environ.setdefault("OPENAI_API_KEY", "test-key")
os.environ.setdefault("REQFLOW_LOG_FILE", "")


@pytest.fixture(autouse=True)
def _isolate_reqflow_dirs(monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        monkeypatch.setenv("REQFLOW_PROJECTS_DIR", tmpdir)
        monkeypatch.setenv("REQFLOW_CACHE_DIR", tmpdir)
        yield
