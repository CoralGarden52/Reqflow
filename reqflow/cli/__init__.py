# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: command line interface for reqflow
"""

import importlib

from reqflow.cli.main import main


_EXPORTS = {
    "TOOL_ICONS": ("reqflow.cli.runtime", "TOOL_ICONS"),
    "TOOL_REGISTRY": ("reqflow.cli.runtime", "TOOL_REGISTRY"),
    "MODEL_REGISTRY": ("reqflow.cli.runtime", "MODEL_REGISTRY"),
    "EXAMPLE_MODELS": ("reqflow.cli.runtime", "EXAMPLE_MODELS"),
    "BUILTIN_TOOLS": ("reqflow.cli.runtime", "BUILTIN_TOOLS"),
    "history_file": ("reqflow.cli.runtime", "history_file"),
    "console": ("reqflow.cli.runtime", "console"),
    "get_console": ("reqflow.cli.runtime", "get_console"),
    "set_active_console": ("reqflow.cli.runtime", "set_active_console"),
    "parse_args": ("reqflow.cli.runtime", "parse_args"),
    "configure_tools": ("reqflow.cli.runtime", "configure_tools"),
    "get_model": ("reqflow.cli.runtime", "get_model"),
    "create_agent": ("reqflow.cli.runtime", "create_agent"),
    "COLORS": ("reqflow.cli.display", "COLORS"),
    "StreamDisplayManager": ("reqflow.cli.display", "StreamDisplayManager"),
    "format_tool_display": ("reqflow.cli.display", "format_tool_display"),
    "display_user_message": ("reqflow.cli.display", "display_user_message"),
    "display_token_stats": ("reqflow.cli.display", "display_token_stats"),
    "display_diff": ("reqflow.cli.display", "display_diff"),
    "render_markdown_response": ("reqflow.cli.display", "render_markdown_response"),
    "show_help": ("reqflow.cli.display", "show_help"),
    "print_header": ("reqflow.cli.display", "print_header"),
    "run_interactive": ("reqflow.cli.interactive", "run_interactive"),
    "resolve_model_config": ("reqflow.cli.setup", "resolve_model_config"),
    "run_onboarding": ("reqflow.cli.setup", "run_onboarding"),
    "PROVIDER_PRESETS": ("reqflow.cli.setup", "PROVIDER_PRESETS"),
}

_SUBMODULES = {
    "commands": "reqflow.cli.commands",
    "setup": "reqflow.cli.setup",
    "self_manage": "reqflow.cli.self_manage",
}


def __getattr__(name: str):
    if name in _EXPORTS:
        module_path, attr_name = _EXPORTS[name]
        return getattr(importlib.import_module(module_path), attr_name)
    if name in _SUBMODULES:
        return importlib.import_module(_SUBMODULES[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    eager_names = [name for name in globals() if not name.startswith("_")]
    return sorted(set(eager_names) | set(_EXPORTS) | set(_SUBMODULES) | {"main"})


__all__ = [
    "TOOL_ICONS",
    "TOOL_REGISTRY",
    "MODEL_REGISTRY",
    "EXAMPLE_MODELS",
    "history_file",
    "console",
    "parse_args",
    "configure_tools",
    "get_model",
    "create_agent",
    "COLORS",
    "StreamDisplayManager",
    "format_tool_display",
    "display_user_message",
    "display_token_stats",
    "display_diff",
    "render_markdown_response",
    "show_help",
    "print_header",
    "run_interactive",
    "resolve_model_config",
    "run_onboarding",
    "PROVIDER_PRESETS",
    "main",
]
