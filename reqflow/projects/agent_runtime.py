"""Project-scoped native sessions, compaction and workspace memory."""
import asyncio
import copy
from pathlib import Path

from reqflow.agent import Agent
from reqflow.agent.config import ToolConfig, WorkspaceMemoryConfig
from reqflow.compression.manager import parse_compact_token_limit
from reqflow.workspace import Workspace


class ProjectAgentRuntime:
    def __init__(self, database_path):
        self.root = Path(database_path).resolve().parent / "agent-context"
        self._pending = {}
        self._memory_locks = {}
        self._active = {}
        self._auxiliary = {}

    def tool_config(self, current=None):
        from reqflow.config.profiles import get_active_profile_name, get_profile, get_setting

        profile = get_profile(get_active_profile_name()) or {}
        cap = parse_compact_token_limit(profile.get("compact_token_limit"))
        if cap is None:
            cap = parse_compact_token_limit(get_setting("compact_token_limit", None))
        tools = copy.copy(current) if current is not None else ToolConfig()
        tools.enable_evict = bool(get_setting("enable_evict", True))
        tools.enable_auto_compact = bool(get_setting("enable_auto_compact", True))
        tools.compact_token_limit = cap
        tools.include_memory_tools = False
        return tools

    def create(self, project_id, role, *, scope=None, remember=False, reuse=False, **kwargs):
        if (remember or reuse) and scope is None:
            raise ValueError("A stateful project agent requires a workflow scope")
        key = (scope, project_id, role)
        if reuse and key in self._active:
            agent = self._active[key]
            if remember:
                self._pending.setdefault(scope, {})[role] = agent
            return agent
        self._active.pop(key, None)
        root = self.root / project_id
        workspace = Workspace(root, user_id=project_id)
        workspace.initialize()
        tools = self.tool_config(kwargs.pop("tool_config", None))
        kwargs.update(
            workspace=workspace, user_id=project_id, session_id=role,
            session_base_dir=str(root / "sessions"), enable_session_log=True,
            enable_long_term_memory=True, add_history_to_context=True,
            num_history_turns=None, tool_config=tools,
            long_term_memory_config=WorkspaceMemoryConfig(
                auto_archive=True, auto_extract_memory=remember,
                extract_every_n_turns=10, extract_min_seconds_between=60,
                recall_memories=True, recall_memory_candidates=True,
                recall_sessions=True, track_intents=remember,
                max_memory_entries=5,
            ),
        )
        kwargs.setdefault("work_dir", str(root))
        if remember:
            from reqflow.model.openai import OpenAIChat

            auxiliary = dict(kwargs.get("auxiliary_task_models") or {})
            memory_model = kwargs["model"].side_call_copy(max_output_tokens=4096)
            if isinstance(memory_model, OpenAIChat):
                memory_model.response_format = None
                memory_model.use_structured_outputs = False
            auxiliary["memory_extract"] = memory_model
            kwargs["auxiliary_task_models"] = auxiliary
            self._auxiliary.setdefault(scope, []).append((role, auxiliary["memory_extract"]))
        agent = Agent(**kwargs)
        if reuse:
            self._active[key] = agent
        if remember:
            # Keep the synthesis session, not every temporary model instance.
            self._pending.setdefault(scope, {})[role] = agent
        return agent

    async def commit(self, project_id, scope):
        """Flush only successful workflows, after their result and reply are durable."""
        agents = self._pending.pop(scope, {})
        self._release(scope)
        if not agents:
            return

        try:
            lock = self._memory_locks.setdefault(project_id, asyncio.Lock())
            async with lock:
                for agent in agents.values():
                    await agent.flush_pending()
        finally:
            await self._close_auxiliary(scope)

    async def discard(self, scope):
        self._pending.pop(scope, None)
        self._release(scope)
        await self._close_auxiliary(scope)

    async def discard_role(self, scope, role):
        self._pending.get(scope, {}).pop(role, None)
        for key in [key for key in self._active if key[0] == scope and key[2] == role]:
            del self._active[key]
        await self._close_auxiliary(scope, role)

    async def _close_auxiliary(self, scope, role=None):
        models = self._auxiliary.pop(scope, [])
        for name, model in models:
            if role is None or name == role:
                await model.close_client()
            else:
                self._auxiliary.setdefault(scope, []).append((name, model))

    def _release(self, scope):
        for key in [key for key in self._active if key[0] == scope]:
            del self._active[key]
