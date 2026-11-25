# -*- coding: utf-8 -*-
"""
@author: evelyn(2193436736@qq.com)
@description: Agent Client Protocol (ACP) support for ReqFlow.

Enables ReqFlow to work as an ACP-compatible agent, allowing integration
with IDEs like Zed, JetBrains, etc.

Requires the [acp] extras:
    pip install reqflow[acp]

Usage:
    reqflow acp          # Start ACP server mode

Or configure in IDE:
    {
      "agent_servers": {
        "ReqFlow": {
          "command": "reqflow",
          "args": ["acp"],
          "env": {}
        }
      }
    }
"""
try:
    import websockets  # noqa: F401
except ImportError as e:
    raise ImportError(
        "reqflow.acp requires the [acp] extras. Install with:\n\n"
        "    pip install reqflow[acp]\n"
    ) from e

from reqflow.acp.server import ACPServer
from reqflow.acp.types import (
    ACPMessage,
    ACPRequest,
    ACPResponse,
    ACPTool,
    ACPToolCall,
    ACPToolResult,
    ACPErrorCode,
    ACPMethod,
)
from reqflow.acp.session import (
    SessionManager,
    ACPSession,
    SessionStatus,
    SessionMessage,
)
from reqflow.acp.permissions import (
    ToolPermissionPolicy,
    PermissionMode,
    PermissionDecision,
)

__all__ = [
    "ACPServer",
    # Types
    "ACPMessage",
    "ACPRequest",
    "ACPResponse",
    "ACPTool",
    "ACPToolCall",
    "ACPToolResult",
    "ACPErrorCode",
    "ACPMethod",
    # Session
    "SessionManager",
    "ACPSession",
    "SessionStatus",
    "SessionMessage",
    # Permissions
    "ToolPermissionPolicy",
    "PermissionMode",
    "PermissionDecision",
]
