# -*- coding: utf-8 -*-
"""Process configuration: env paths, config.yaml profiles, per-project files.

``env`` is imported first so ``REQFLOW_*`` exists on this package. Profiles
and the project store are submodules; import them from there.

``importlib.reload`` of this package must re-read the environment. The
constants live in ``env``; reloading only this module would re-bind the
already-computed values.
"""

import importlib

from reqflow.config import env as _env

if globals().get("_RELOAD_ENV"):
    _env = importlib.reload(_env)
else:
    _RELOAD_ENV = True

from reqflow.config.env import (
    REQFLOW_CACHE_DIR,
    REQFLOW_CRON_DIR,
    REQFLOW_DOTENV_PATH,
    REQFLOW_EXTRA_SKILL_PATHS,
    REQFLOW_HOME,
    REQFLOW_LOG_FILE,
    REQFLOW_LOG_LEVEL,
    REQFLOW_MAX_MEMORY_CHARACTER_COUNT,
    REQFLOW_NUM_HISTORY_TURNS,
    REQFLOW_PROJECTS_DIR,
    REQFLOW_SKILL_DIR,
    REQFLOW_WORKSPACE_DIR,
    LANGFUSE_BASE_URL,
    LANGFUSE_PUBLIC_KEY,
    LANGFUSE_SECRET_KEY,
    LANGFUSE_TIMEOUT,
    apply_global_config,
    get_setting,
)

__all__ = [
    "REQFLOW_CACHE_DIR",
    "REQFLOW_CRON_DIR",
    "REQFLOW_DOTENV_PATH",
    "REQFLOW_EXTRA_SKILL_PATHS",
    "REQFLOW_HOME",
    "REQFLOW_LOG_FILE",
    "REQFLOW_LOG_LEVEL",
    "REQFLOW_MAX_MEMORY_CHARACTER_COUNT",
    "REQFLOW_NUM_HISTORY_TURNS",
    "REQFLOW_PROJECTS_DIR",
    "REQFLOW_SKILL_DIR",
    "REQFLOW_WORKSPACE_DIR",
    "LANGFUSE_BASE_URL",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_TIMEOUT",
    "apply_global_config",
    "get_setting",
]
