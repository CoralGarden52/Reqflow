"""Bounded fresh-process execution using ReqFlow's existing kernel sandbox."""
import asyncio
import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

from reqflow.agent.config import SandboxConfig
from reqflow.tools.os_sandbox import SandboxPolicy, resolve_policy_paths, sandbox_environment, wrap_command
from reqflow.utils.async_utils import close_subprocess_transport

from .models import RepairError
from .process_control import stop_process_tree
from .store import redact


class ProbeProcess:
    def __init__(self, policy):
        self.policy = policy
        policy.state_dir.mkdir(parents=True, exist_ok=True)

    async def check(self, root, script, evidence, timeout):
        with tempfile.TemporaryDirectory(prefix="probe-", dir=self.policy.state_dir) as tmp:
            scratch = Path(tmp)
            source = scratch / "evidence.json"
            report = scratch / "report.json"
            source.write_text(json.dumps(redact(evidence), ensure_ascii=False), encoding="utf-8")
            argv = [str(self.policy.python), "-I", "-B", str(Path(__file__).with_name("probe_runner.py")),
                    str(root), str(script), str(source), str(report)]
            command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
            read_roots = [str(root), str(Path(__file__).parent)]
            if str(script) != "health":
                read_roots.append(str(Path(script).parent))
            _, readonly = await resolve_policy_paths(read_roots)
            # Windows needs an explicit read/traverse grant for checkout and
            # verifier paths. Deny-write carveouts keep those grants read-only.
            sandbox = SandboxPolicy(tuple([str(scratch), *read_roots]), (*read_roots, str(source), *readonly),
                                    tuple(SandboxConfig().blocked_paths), False)
            wrapped = await asyncio.to_thread(wrap_command, command, sandbox)
            env = sandbox_environment()
            env.update(REQFLOW_LOG_FILE="", REQFLOW_HOOKS_ENABLED="0", PYTHONDONTWRITEBYTECODE="1",
                       REQFLOW_HOME=str(scratch / "home"), REQFLOW_CACHE_DIR=str(scratch / "cache"),
                       REQFLOW_PROJECTS_DIR=str(scratch / "projects"),
                       HOME=str(scratch), USERPROFILE=str(scratch), TMP=str(scratch), TEMP=str(scratch))
            with (scratch / "output.log").open("wb") as output:
                proc = await asyncio.create_subprocess_exec(*wrapped, cwd=str(scratch), env=env, stdout=output,
                    stderr=asyncio.subprocess.STDOUT, start_new_session=os.name != "nt")
                try:
                    await asyncio.wait_for(proc.wait(), timeout)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    await stop_process_tree(proc)
                    raise
                finally:
                    close_subprocess_transport(proc)
            if not report.is_file():
                output = (scratch / "output.log").read_bytes()[-8000:].decode("utf-8", errors="replace")
                raise RepairError("verification process did not produce a report: " + str(redact(output)))
            result = json.loads(report.read_text(encoding="utf-8"))
            if (result.get("status") == "passed") != (proc.returncode == 0):
                raise RepairError("verification result disagrees with process exit status")
            return redact(result)
