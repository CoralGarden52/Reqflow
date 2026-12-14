"""Acceptance is owned by a stable verifier, never by the patch author."""
import hashlib
from pathlib import Path

from reqflow.peers.worktrees import ensure

from .models import RepairError
from .process import ProbeProcess
from .repository import git, snapshot
from .store import digest


class Verifier:
    def __init__(self, policy, process=None):
        self.policy = policy
        self.process = process or ProbeProcess(policy)

    def suite_hash(self, tool):
        suite = self.policy.suites[tool]
        files = [suite.reproducer, *suite.regressions, suite.tool_replay, suite.task_replay]
        return digest({"spec": suite.model_dump(mode="json"), "scripts": [
            (str(path), hashlib.sha256(path.read_bytes()).hexdigest()) for path in files]})

    async def reproduce(self, job):
        evidence = job["evidence"]
        suite = self.policy.suites[evidence["tool"]]
        root = Path(ensure(str(self.policy.repository), "selfrepair-base-" + job["id"],
                           base=evidence["base_sha"], link=[]).path).resolve()
        if git(root, "rev-parse", "HEAD") != evidence["base_sha"] or git(root, "status", "--porcelain"):
            raise RepairError("baseline checkout changed")
        before = self.suite_hash(evidence["tool"])
        result = await self.process.check(root, suite.reproducer, evidence, suite.timeout)
        if result["status"] != "assertion_failed":
            raise RepairError("baseline must reproduce an assertion failure, not pass or fail to start")
        if before != self.suite_hash(evidence["tool"]):
            raise RepairError("verification suite changed during reproduction")
        return {"result": result, "suite_hash": before}

    async def verify(self, job, root, baseline):
        evidence = job["evidence"]
        suite = self.policy.suites[evidence["tool"]]
        if baseline["suite_hash"] != self.suite_hash(evidence["tool"]):
            raise RepairError("verification suite changed after baseline")
        before = snapshot(root, self.policy)
        reports = []
        probes = [("reproducer", suite.reproducer), *[("regression", path) for path in suite.regressions],
                  ("tool_replay", suite.tool_replay), ("task_replay", suite.task_replay), ("health", "health")]
        for stage, path in probes:
            result = await self.process.check(root, path, evidence, suite.timeout)
            reports.append({"stage": stage, "script": str(path), **result})
            if result["status"] != "passed":
                raise RepairError(stage + " did not pass: " + str(result))
        if before != snapshot(root, self.policy) or baseline["suite_hash"] != self.suite_hash(evidence["tool"]):
            raise RepairError("candidate or verification suite changed during validation")
        return {"base_sha": evidence["base_sha"], **before, "suite_version": suite.version,
                "suite_hash": baseline["suite_hash"], "baseline": baseline["result"], "checks": reports}

    def assert_fresh(self, job):
        proof = job["proof"]
        if not proof or not job["candidate"]:
            raise RepairError("candidate has no independent verification proof")
        root = Path(job["candidate"]).resolve(strict=True)
        if git(root, "rev-parse", "HEAD") != proof["base_sha"]:
            raise RepairError("candidate base revision changed")
        current = snapshot(root, self.policy)
        if any(current[field] != proof[field] for field in current):
            raise RepairError("patch changed after verification; verify again")
        if proof["suite_hash"] != self.suite_hash(job["evidence"]["tool"]):
            raise RepairError("test suite changed after verification; verify again")
        return root
