"""Smoke tests for the renamed public namespace."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _run(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["REQFLOW_HOME"] = str(home)
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_reqflow_import_and_version_are_available(tmp_path: Path) -> None:
    result = _run(tmp_path, "-c", "import reqflow; print(reqflow.__version__)")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()


def test_reqflow_cli_and_gateway_modules_show_help(tmp_path: Path) -> None:
    cli = _run(tmp_path, "-m", "reqflow.cli.main", "--help")
    gateway = _run(tmp_path, "-m", "reqflow.gateway.main", "--help")

    assert cli.returncode == 0, cli.stderr
    assert gateway.returncode == 0, gateway.stderr
    assert "reqflow" in cli.stdout.lower()
    assert "reqflow" in gateway.stdout.lower()
