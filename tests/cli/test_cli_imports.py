# -*- coding: utf-8 -*-
"""
@author: evelyn(2193436736@qq.com)
@description: Unit tests for CLI module.
"""

import logging
import os
import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reqflow.model.cost import CostTracker
from reqflow.cli import (
    TOOL_ICONS,
    TOOL_REGISTRY,
)
from reqflow.cli import commands as cli_commands
from reqflow.cli import setup as cli_setup
from reqflow.agent.goals import CONTINUATION_PROMPT_PREFIX
from reqflow.memory.session_log import SessionLog



class TestCLIImports(unittest.TestCase):
    """Test cases for CLI module imports."""

    def test_can_import_cli_module(self):
        """Test CLI module can be imported."""
        try:
            import reqflow.cli

            self.assertTrue(True)
        except ImportError as e:
            self.fail(f"Failed to import cli module: {e}")

    def test_can_import_agent(self):
        """Test Agent can be imported from CLI."""
        try:
            from reqflow import Agent

            self.assertTrue(True)
        except ImportError as e:
            self.fail(f"Failed to import Agent: {e}")

    def test_public_cli_exports_in_a_fresh_process(self):
        """Import order and lazy registry must hold in a process that just started."""
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import reqflow.cli.main; "
                    "from reqflow.cli import main, MODEL_REGISTRY; "
                    "assert callable(main); "
                    "assert all(callable(v) for v in MODEL_REGISTRY.values())"
                ),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_anthropic_model_does_not_load_openai_sdk(self):
        """Selecting Anthropic should load only its provider SDK."""
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; "
                    "from reqflow.cli.runtime import get_model; "
                    "get_model('anthropic', 'claude-sonnet-4-5', api_key='fake'); "
                    "raise SystemExit(1 if 'openai' in sys.modules else 0)"
                ),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
