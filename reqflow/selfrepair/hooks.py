"""Tool failure evidence and conservative, durable execution checkpoints."""
import asyncio

from reqflow.agent.hooks import RunHooks

from .models import RepairError
from .repository import source_identity
from .store import RepairStore, classify, redact


class RepairPending(RepairError):
    def __init__(self, repair_id):
        super().__init__("execution paused for verified source repair: " + repair_id)
        self.repair_id = repair_id


class SelfRepairHooks(RunHooks):
    def __init__(self, policy, project_store, context, *, runtime_root=None, parent_agent=None):
        self.policy, self.projects, self.context = policy, project_store, context
        self.store = RepairStore(policy.state_dir)
        self.runtime_root = runtime_root or policy.repository
        self.identity = source_identity(self.runtime_root)
        self.parent_agent = parent_agent
        self.pending = None
        old = context.get("checkpoint") or {}
        self.completed = list(old.get("completed", []))
        self.in_flight = {}
        self.unsafe = bool(old.get("unsafe", False))

    def checkpoint(self):
        return redact({"execution_id": self.context["execution_id"], "project_id": self.context["project_id"],
                       "request": self.context["request"], "completed": self.completed[-200:],
                       "in_flight": self.in_flight, "unsafe": self.unsafe,
                       "resume_safe": not self.unsafe and all(item["replay_safe"] for item in self.in_flight.values()),
                       "repair_id": self.pending, "runtime": self.identity})

    def persist(self):
        self.projects.save_execution_checkpoint(self.context["execution_id"], self.checkpoint(), self.context.get("attempt_token"))

    def input_guardrail(self):
        from reqflow.guardrails.tool import ToolGuardrailFunctionOutput, ToolInputGuardrail

        def check(data):
            self.projects.assert_execution_attempt(self.context["execution_id"], self.context["attempt_token"])
            return ToolGuardrailFunctionOutput.allow()

        return ToolInputGuardrail(name="current-execution-attempt", guardrail_function=check)

    async def on_tool_start(self, agent, tool_name="", tool_call_id="", tool_args=None, **kwargs):
        key = f"{agent.agent_id}:{tool_call_id}"
        safe = tool_name in self.policy.resume_tools
        self.in_flight[key] = {"tool": tool_name, "args": redact(tool_args or {}), "replay_safe": safe}
        # Once a side effect may have started, automatic continuation is disabled,
        # even when the call later reports an error or has no completed event.
        self.unsafe = self.unsafe or not safe
        self.persist()

    async def on_tool_end(self, agent, tool_name="", tool_call_id="", tool_args=None,
                          result=None, is_error=False, **kwargs):
        key = f"{agent.agent_id}:{tool_call_id}"
        self.in_flight.pop(key, None)
        self.unsafe = self.unsafe or tool_name not in self.policy.resume_tools
        self.completed.append({"call": key, "tool": tool_name, "args": redact(tool_args or {}),
                               "ok": not is_error, "result": redact(str(result))[:4000]})
        self.persist()
        if not is_error:
            return
        functions = getattr(agent.model, "functions", None) or {}
        function = functions.get(tool_name)
        schema = function.to_dict() if function is not None else {"name": tool_name, "parameters": None}
        evidence = {"tool": tool_name, "args": tool_args or {}, "error": str(result), "schema": schema,
                    "category": classify(str(result)), "checkpoint": self.checkpoint(),
                    "has_suite": tool_name in self.policy.suites, **self.identity}
        event_key = f"{self.context['execution_id']}:{agent.run_id}:{key}"
        job = await asyncio.to_thread(self.store.capture, evidence, event_key, self.policy.min_occurrences)
        if job["status"] in ("queued", "repairing", "verified", "pending_review"):
            self.pending = job["id"]
            self.persist()
            (self.parent_agent or agent).cancel()
