# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: Guardrails package for ReqFlow.

Unified guardrail abstraction with three layers:
- core.py: Base exception, output, guard class, execution engine
- agent.py: Agent-level Input/Output guardrails (inherits core)
- tool.py: Tool-level Input/Output guardrails (inherits core)
"""

# Core abstractions
from reqflow.guardrails.core import (
    GuardrailTriggered,
    GuardrailOutput,
    BaseGuardrail,
    run_guardrails,
)

# Agent-level guardrails
from reqflow.guardrails.agent import (
    InputGuardrailTripwireTriggered,
    OutputGuardrailTripwireTriggered,
    InputGuardrail,
    OutputGuardrail,
    InputGuardrailResult,
    OutputGuardrailResult,
    run_input_guardrails,
    run_output_guardrails,
    input_guardrail,
    output_guardrail,
)

# Tool-level guardrails
from reqflow.guardrails.tool import (
    ToolGuardrailTripwireTriggered,
    ToolInputGuardrailTripwireTriggered,
    ToolOutputGuardrailTripwireTriggered,
    ToolInputGuardrail,
    ToolOutputGuardrail,
    ToolGuardrailFunctionOutput,
    ToolContext,
    ToolInputGuardrailData,
    ToolOutputGuardrailData,
    ToolInputGuardrailResult,
    ToolOutputGuardrailResult,
    run_tool_input_guardrails,
    run_tool_output_guardrails,
    tool_input_guardrail,
    tool_output_guardrail,
)

__all__ = [
    # Core
    "GuardrailTriggered",
    "GuardrailOutput",
    "BaseGuardrail",
    "run_guardrails",
    # Agent-level
    "InputGuardrailTripwireTriggered",
    "OutputGuardrailTripwireTriggered",
    "InputGuardrail",
    "OutputGuardrail",
    "InputGuardrailResult",
    "OutputGuardrailResult",
    "run_input_guardrails",
    "run_output_guardrails",
    "input_guardrail",
    "output_guardrail",
    # Tool-level
    "ToolGuardrailTripwireTriggered",
    "ToolInputGuardrailTripwireTriggered",
    "ToolOutputGuardrailTripwireTriggered",
    "ToolInputGuardrail",
    "ToolOutputGuardrail",
    "ToolGuardrailFunctionOutput",
    "ToolContext",
    "ToolInputGuardrailData",
    "ToolOutputGuardrailData",
    "ToolInputGuardrailResult",
    "ToolOutputGuardrailResult",
    "run_tool_input_guardrails",
    "run_tool_output_guardrails",
    "tool_input_guardrail",
    "tool_output_guardrail",
]
