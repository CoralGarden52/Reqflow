# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: CLI display package entry — common rendering helpers for the TUI
"""

from reqflow.cli.display.console import (
    COLORS,
    clear_truncated_blocks,
    display_agent_execution_error,
    get_last_truncated,
    get_truncated_blocks,
    remember_truncated,
)
from reqflow.cli.display.help_header import (
    format_session_summary,
    print_header,
    resumable_session_id,
    show_help,
)
from reqflow.cli.display.messages import (
    display_diff,
    display_peer_messages,
    display_user_message,
    get_file_completions,
    inject_file_contents,
    parse_file_mentions,
    render_markdown_response,
)
from reqflow.cli.display.status_bar import (
    build_context_bar,
    build_status_bar_fragments,
    display_token_stats,
    format_duration_compact,
)
from reqflow.cli.display.stream import StreamDisplayManager
from reqflow.cli.display.tool_format import format_tool_display

__all__ = [
    "COLORS",
    "StreamDisplayManager",
    "build_context_bar",
    "build_status_bar_fragments",
    "clear_truncated_blocks",
    "display_agent_execution_error",
    "display_diff",
    "display_peer_messages",
    "display_token_stats",
    "display_user_message",
    "format_duration_compact",
    "format_session_summary",
    "format_tool_display",
    "get_file_completions",
    "get_last_truncated",
    "get_truncated_blocks",
    "inject_file_contents",
    "parse_file_mentions",
    "print_header",
    "remember_truncated",
    "render_markdown_response",
    "resumable_session_id",
    "show_help",
]
