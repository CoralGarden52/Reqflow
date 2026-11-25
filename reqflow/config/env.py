# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description:
"""

import os
from dotenv import load_dotenv  # noqa

REQFLOW_HOME = os.path.expanduser(os.getenv("REQFLOW_HOME", "~/.reqflow"))
if REQFLOW_HOME:
    os.makedirs(REQFLOW_HOME, exist_ok=True)

# Load environment variables from .env file (project .env takes priority over global)
load_dotenv()
REQFLOW_DOTENV_PATH = os.path.expanduser(os.getenv("REQFLOW_DOTENV_PATH", f"{REQFLOW_HOME}/.env"))
load_dotenv(REQFLOW_DOTENV_PATH)

# Project the unified, hand-editable config (~/.reqflow/config.yaml) into the
# process environment. This is the single source of truth shared by the SDK and
# the CLI. It runs AFTER .env so precedence (highest first) is:
#     shell env  >  .env  >  config.yaml
# Injection uses setdefault semantics, so an already-set variable is never
# overwritten. The SDK keeps reading plain env vars; nothing else has to change.
from reqflow.config.profiles import apply_global_config, get_setting

try:
    apply_global_config()
except Exception:
    # Never let a malformed config.yaml break import of the SDK.
    pass

REQFLOW_SKILL_DIR = os.getenv("REQFLOW_SKILL_DIR", f"{REQFLOW_HOME}/skills")
REQFLOW_EXTRA_SKILL_PATHS = [
    os.path.expanduser(path) for path in os.getenv("REQFLOW_EXTRA_SKILL_PATH", "").split(os.pathsep) if path.strip()
]
REQFLOW_CRON_DIR = os.getenv("REQFLOW_CRON_DIR", f"{REQFLOW_HOME}/cron")
REQFLOW_WORKSPACE_DIR = os.getenv("REQFLOW_WORKSPACE_DIR", f"{REQFLOW_HOME}/workspace")
REQFLOW_PROJECTS_DIR = os.getenv("REQFLOW_PROJECTS_DIR", f"{REQFLOW_HOME}/projects")
# Shared cache root for regenerable, safe-to-delete scratch data: checkpoints,
# web/browser caches, vector-db local storage, pricing cache, CLI history,
# clipboard images/pastes, dir_history, etc.
REQFLOW_CACHE_DIR = os.getenv("REQFLOW_CACHE_DIR", f"{REQFLOW_HOME}/cache")
REQFLOW_LOG_LEVEL = os.getenv("REQFLOW_LOG_LEVEL", "INFO").upper()
REQFLOW_MAX_MEMORY_CHARACTER_COUNT = int(os.getenv("REQFLOW_MAX_MEMORY_CHARACTER_COUNT", "40000"))

# Default conversation history window (in turns/runs) for Agent/DeepAgent —
# the single SDK-wide default that the CLI and gateway (web) inherit unless a
# caller passes num_history_turns=... explicitly. Precedence (highest first):
# shell env > .env > config.yaml `settings.num_history_turns` > None (replay
# every run in the current context window; Layer 1/2 bounds token size).
_raw_num_history_turns = os.getenv("REQFLOW_NUM_HISTORY_TURNS") or get_setting("num_history_turns", None)
REQFLOW_NUM_HISTORY_TURNS = None if _raw_num_history_turns is None else int(_raw_num_history_turns)

# SDK default: no log file, logs only go to stdio. The CLI opts in by setting
# ``REQFLOW_LOG_FILE`` to a daily path in ``reqflow.cli.main`` — SDK users
# who ``import reqflow`` from library code should not have side-effect files
# created under ``~/.reqflow/logs/``. Setting the env var (including to an
# empty string) is always respected as-is.
user_log_file = os.getenv("REQFLOW_LOG_FILE")
REQFLOW_LOG_FILE = os.path.expanduser(user_log_file) if user_log_file else ""

# Langfuse configuration
LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY")
LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY")
LANGFUSE_BASE_URL = os.getenv("LANGFUSE_BASE_URL")
LANGFUSE_TIMEOUT = int(os.getenv("LANGFUSE_TIMEOUT", "300"))
