"""Route each new task to a versioned worker without hot-reloading Python."""
import asyncio
import json
import os
import tempfile
from pathlib import Path

from reqflow.utils.async_utils import close_subprocess_transport

from .hooks import RepairPending
from .models import RepairError
from .process_control import stop_process_tree
from .supervisor import Supervisor


class ReleaseExecutor:
    def __init__(self, policy, project_store, timeout):
        self.policy, self.projects, self.timeout = policy, project_store, timeout
        self.supervisor = Supervisor(policy)

    async def execute(self, context):
        release = self.supervisor.active()
        self.supervisor.assert_release(release)
        expected = context.get("resume_release_sha")
        if expected is not None and release["base_sha"] != expected:
            raise RepairError("checkpoint expects a different verified release")
        with tempfile.TemporaryDirectory(prefix="task-", dir=self.policy.state_dir) as tmp:
            request, report = Path(tmp) / "request.json", Path(tmp) / "report.json"
            request.write_text(json.dumps({"database": str(self.projects.path.resolve()), "context": context,
                "policy": self.policy.model_dump(mode="json"), "timeout": self.timeout}, ensure_ascii=False), encoding="utf-8")
            with (Path(tmp) / "worker.log").open("wb") as log:
                proc = await asyncio.create_subprocess_exec(str(self.policy.python), "-I", "-B",
                    str(Path(__file__).with_name("task_runner.py")), release["path"], str(request), str(report),
                    cwd=tmp, stdout=log, stderr=asyncio.subprocess.STDOUT,
                    start_new_session=os.name != "nt")
                try:
                    await asyncio.wait_for(proc.wait(), self.timeout + 30)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    await stop_process_tree(proc)
                    raise
                finally:
                    close_subprocess_transport(proc)
            if proc.returncode or not report.is_file():
                if "previous" in release:
                    await self.supervisor.rollback(expected_id=release["id"])
                raise RepairError("release worker crashed; inspect its runtime configuration")
            self.supervisor.assert_release(release)
            result = json.loads(report.read_text(encoding="utf-8"))
            if Path(result["origin"]).resolve() != Path(release["path"]).resolve():
                raise RepairError("task ran in the wrong release")
            if result["status"] == "awaiting_repair":
                raise RepairPending(result["repair_id"])
            if result["status"] != "succeeded":
                raise RepairError(result["error"])
            return result["result"]
