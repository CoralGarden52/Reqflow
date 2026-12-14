"""Leased repair generation and independent verification; no deployment here."""
import asyncio
import json
import os
import tempfile
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from reqflow.security.redact import redact_sensitive_text
from reqflow.utils.async_utils import close_subprocess_transport

from .models import Proposal, RepairError
from .process_control import stop_process_tree
from .repository import apply_proposal, candidate_for, permitted, source_identity, tracked_sources
from .store import RepairStore, redact
from .verifier import Verifier


@lru_cache(maxsize=1)
def stable_runtime():
    root = Path(__file__).resolve().parents[2]
    return root, source_identity(root)


class RepairPipeline:
    def __init__(self, policy, *, verifier=None, author=None):
        self.policy = policy
        self.store = RepairStore(policy.state_dir)
        self.verifier = verifier or Verifier(policy)
        self.author = author or self._author
        self.stable = stable_runtime() if author is None else None

    @asynccontextmanager
    async def lease(self, job):
        async def heartbeat():
            while True:
                await asyncio.sleep(self.policy.lease_seconds / 3)
                await asyncio.to_thread(self.store.renew, job["id"], job["owner"], self.policy.lease_seconds)

        task = asyncio.create_task(heartbeat())
        current = asyncio.current_task()

        def lost(done):
            if not done.cancelled() and done.exception():
                current.cancel()

        task.add_done_callback(lost)
        try:
            yield
            if task.done():
                task.result()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _author(self, root, job):
        from reqflow.peers.worktrees import ensure

        running_root, identity = self.stable
        if not identity["reproducible_version"] or source_identity(running_root) != identity:
            raise RepairError("stable repair runtime must be a clean, unchanged source version")
        stable_root = Path(ensure(str(running_root), "selfrepair-author-" + identity["base_sha"][:16],
                                  base=identity["base_sha"], link=[]).path).resolve()
        sources = {name: value.decode("utf-8") for name, value in tracked_sources(root).items()
                   if permitted(name, self.policy.allowed_paths) and name.endswith(".py")}
        if sum(len(value.encode()) for value in sources.values()) > 256000:
            raise RepairError("narrow allowed_paths: repair source context exceeds 256 KB")
        with tempfile.TemporaryDirectory(prefix="author-", dir=self.policy.state_dir) as tmp:
            request, output = Path(tmp) / "request.json", Path(tmp) / "proposal.json"
            sources = {name: redact_sensitive_text(value) for name, value in sources.items()}
            request.write_text(json.dumps({"evidence": job["evidence"], "sources": sources}, ensure_ascii=False), encoding="utf-8")
            with (Path(tmp) / "worker.log").open("wb") as log:
                proc = await asyncio.create_subprocess_exec(str(self.policy.python), "-I", "-B",
                    str(Path(__file__).with_name("worker_bootstrap.py")), str(stable_root), str(request), str(output),
                    cwd=str(tmp), stdout=log, stderr=asyncio.subprocess.STDOUT,
                    start_new_session=os.name != "nt")
                try:
                    await asyncio.wait_for(proc.wait(), 200)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    await stop_process_tree(proc)
                    raise
                finally:
                    close_subprocess_transport(proc)
            if proc.returncode or not output.is_file():
                detail = (Path(tmp) / "worker.log").read_bytes()[-8000:].decode("utf-8", errors="replace")
                raise RepairError("stable repair worker failed: " + str(redact(detail)))
            return Proposal.model_validate_json(output.read_text(encoding="utf-8"))

    async def once(self):
        job = self.store.claim(self.policy.lease_seconds, self.policy.max_attempts)
        if job is None:
            return None
        root = None
        try:
            async with self.lease(job):
                baseline = await self.verifier.reproduce(job)
                root = await asyncio.to_thread(candidate_for, self.policy, job)
                proposal = Proposal.model_validate(await self.author(root, job))
                await asyncio.to_thread(apply_proposal, root, proposal, self.policy)
                proof = await self.verifier.verify(job, root, baseline)
                proof["hypothesis"] = proposal.hypothesis
                self.store.finish(job["id"], job["owner"], "verified", candidate=str(root), proof=proof)
        except asyncio.CancelledError:
            # Leave an interrupted lease for recovery; never submit under a lost token.
            raise
        except Exception as exc:
            self.store.finish(job["id"], job["owner"], "failed", candidate=str(root) if root else None,
                              error=f"{type(exc).__name__}: {exc}")
        return self.store.get(job["id"])
