"""Execute one project task with the selected release in a fresh process."""
import asyncio
import json
import sys
from pathlib import Path


async def execute(root, input_path, output_path):
    sys.path.insert(0, str(root))
    import reqflow
    from reqflow.projects.execution import ProjectExecutor
    from reqflow.projects.store import ProjectStore
    from reqflow.selfrepair.hooks import RepairPending
    from reqflow.selfrepair.models import RepairPolicy

    if not Path(reqflow.__file__).resolve().is_relative_to(root):
        raise RuntimeError("task worker imported a different release")
    request = json.loads(input_path.read_text(encoding="utf-8"))
    store = ProjectStore(request["database"])
    policy = RepairPolicy.model_validate(request["policy"])
    context = request["context"]
    executor = ProjectExecutor(store, timeout=request["timeout"], repair_policy=policy, route_releases=False)
    try:
        result = await executor.execute(context)
        await store.agent_runtime.commit(context["project_id"], context["execution_id"])
        response = {"status": "succeeded", "result": result, "origin": str(root)}
    except RepairPending as exc:
        await store.agent_runtime.discard(context["execution_id"])
        response = {"status": "awaiting_repair", "repair_id": exc.repair_id, "origin": str(root)}
    except Exception as exc:
        from reqflow.security.redact import redact_sensitive_text

        await store.agent_runtime.discard(context["execution_id"])
        response = {"status": "failed", "error": redact_sensitive_text(f"{type(exc).__name__}: {exc}"), "origin": str(root)}
    output_path.write_text(json.dumps(response, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(execute(*(Path(arg).resolve() for arg in sys.argv[1:4])))
