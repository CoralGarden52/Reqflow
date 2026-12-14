"""Isolated source checkout and operator-owned validation contracts."""
import os
import shlex
import sys
from pathlib import Path

import pytest

from reqflow.selfrepair.models import RepairPolicy
from reqflow.selfrepair.repository import git


@pytest.fixture
def policy(tmp_path):
    repo = tmp_path / "repository"
    (repo / "reqflow").mkdir(parents=True)
    (repo / "reqflow/__init__.py").write_text("", encoding="utf-8")
    (repo / "reqflow/tool.py").write_text("def tool(timeout=1):\n    return timeout\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env\n__pycache__/\n.reqflow/\n", encoding="utf-8")
    git(repo, "init")
    git(repo, "config", "user.name", "Repair Test")
    git(repo, "config", "user.email", "repair-test@localhost")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "baseline")
    probes = tmp_path / "trusted"
    probes.mkdir()
    repro = probes / "reproduce.py"
    repro.write_text("def check(evidence):\n    from reqflow.tool import tool\n    assert tool() == 3, 'timeout default is incorrect'\n    return True\n", encoding="utf-8")
    regression = probes / "regression.py"
    regression.write_text("def check(evidence):\n    from reqflow.tool import tool\n    assert tool(timeout=7) == 7\n    return True\n", encoding="utf-8")
    return RepairPolicy(repository=repo, state_dir=tmp_path / "state", python=Path(sys.executable),
        suites={"tool": {"version": "contracts-v1", "reproducer": repro, "regressions": [regression],
                          "tool_replay": repro, "task_replay": regression, "replay": "read_only"}},
        allowed_paths=["reqflow/tool.py"], automatic_paths=["reqflow/tool.py"])



@pytest.fixture
def process_transport(monkeypatch):
    # Exercise fresh interpreters and import isolation independently of the
    # platform kernel adapter. The native adapter has its own integration test.
    def direct(command, policy):
        return [part.strip('"') for part in shlex.split(command, posix=False)] if os.name == "nt" else shlex.split(command)

    monkeypatch.setattr("reqflow.selfrepair.process.wrap_command", direct)


