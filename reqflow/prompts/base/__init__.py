# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: Base prompt modules

Core prompt components:
- soul: Behavioral guidelines + tone and style
- tools: Tool usage strategy (file tools vs shell pipelines, call batching)
- heartbeat: Iteration control and verification guidance
"""

from reqflow.prompts.base.goal import (
    GOAL_CONTINUATION_PROMPT_TEMPLATE,
    GOAL_JUDGE_SYSTEM_PROMPT,
    get_goal_judge_system_prompt,
    render_goal_continuation_prompt,
)
from reqflow.prompts.base.heartbeat import (
    HEARTBEAT_PROMPT,
    get_heartbeat_prompt,
    get_iteration_reminder,
)
from reqflow.prompts.base.soul import (
    SOUL_PROMPT,
    get_soul_prompt,
)
from reqflow.prompts.base.tools import (
    TOOLS_PRIORITY_PROMPT,
    get_tools_prompt,
)

__all__ = [
    "HEARTBEAT_PROMPT",
    "get_heartbeat_prompt",
    "get_iteration_reminder",
    "TOOLS_PRIORITY_PROMPT",
    "get_tools_prompt",
    "SOUL_PROMPT",
    "get_soul_prompt",
    "GOAL_JUDGE_SYSTEM_PROMPT",
    "GOAL_CONTINUATION_PROMPT_TEMPLATE",
    "get_goal_judge_system_prompt",
    "render_goal_continuation_prompt",
]
