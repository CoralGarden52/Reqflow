"""External release authority: verify, commit repair branch, health-check, switch."""
import hashlib
import json
import subprocess
from pathlib import Path

from reqflow.peers.worktrees import ensure

from .models import RepairError
from .pipeline import RepairPipeline
from .repository import git, requires_review, snapshot, source_identity, tracked_sources
from .store import RepairStore, digest, encode
from .verifier import Verifier


class Supervisor:
    def __init__(self, policy, *, verifier=None, pipeline=None):
        self.policy = policy
        self.store = RepairStore(policy.state_dir)
        self.verifier = verifier or Verifier(policy)
        self.pipeline = pipeline or RepairPipeline(policy, verifier=self.verifier)

    def active(self):
        with self.store.connection() as db:
            row = db.execute("SELECT value FROM control WHERE name='release'").fetchone()
        if row is None:
            raise RepairError("supervisor has not initialized a release")
        return json.loads(row[0])

    async def initialize(self):
        with self.store.connection() as db:
            row = db.execute("SELECT value FROM control WHERE name='release'").fetchone()
        if row:
            return json.loads(row[0])
        identity = source_identity(self.policy.repository)
        if not identity["reproducible_version"]:
            raise RepairError("initial running source is dirty; commit the intended runtime version first")
        root = Path(ensure(str(self.policy.repository), "selfrepair-stable-" + identity["base_sha"][:16],
                           base=identity["base_sha"], link=[]).path).resolve()
        release = {"id": "stable-" + identity["base_sha"], "path": str(root), **source_identity(root)}
        health = await self.verifier.process.check(root, "health", {}, 60)
        if health["status"] != "passed":
            raise RepairError("initial worker health check failed: " + str(health))
        with self.store.connection() as db:
            db.execute("INSERT OR IGNORE INTO control VALUES('release',?)", (encode(release),))
        return self.active()

    def assert_release(self, release):
        identity = source_identity(Path(release["path"]))
        if not identity["reproducible_version"] or any(identity[k] != release[k] for k in ("base_sha", "source_hash")):
            raise RepairError("active release sources changed")

    async def publish(self, repair_id, *, approved=False):
        job = self.store.get(repair_id)
        if job["status"] == "published":
            return self.active()
        if job["status"] not in ("verified", "pending_review"):
            raise RepairError("repair is not independently verified")
        root = self.verifier.assert_fresh(job)
        if requires_review(job["proof"]["paths"], self.policy, root, job["proof"]["base_sha"]) and not approved:
            if job["status"] == "verified":
                self.store.transition(repair_id, "verified", "pending_review")
            return None
        previous = self.active()
        self.assert_release(previous)
        if previous["base_sha"] != job["proof"]["base_sha"]:
            self.store.transition(repair_id, job["status"], "rejected", "active base changed; new reproduction is required")
            self.fail_waiting(self.store.get(repair_id))
            raise RepairError("active base changed; rebase and reverify this repair")
        # Publication uses another managed checkout. A crash after committing
        # must not invalidate the original candidate and its verification proof.
        stage = Path(ensure(str(self.policy.repository), "selfrepair-publish-" + repair_id,
                            base=job["proof"]["base_sha"], link=[]).path).resolve()
        head = git(stage, "rev-parse", "HEAD")
        if head == job["proof"]["base_sha"]:
            if not git(stage, "status", "--porcelain"):
                patch = git(root, "diff", "--binary", "HEAD") + "\n"
                subprocess.run(["git", "-C", str(stage), "apply", "--whitespace=nowarn", "-"],
                               input=patch, encoding="utf-8", capture_output=True, check=True, timeout=30)
            current_patch = snapshot(stage, self.policy)
            if any(current_patch[key] != job["proof"][key] for key in current_patch):
                raise RepairError("publication checkout differs from the verified candidate")
            git(stage, "add", "--", *job["proof"]["paths"])
            git(stage, "-c", "core.hooksPath=", "-c", "user.name=ReqFlow Repair Supervisor",
                "-c", "user.email=selfrepair@localhost", "commit", "-m", "selfrepair: " + repair_id)
        elif (git(stage, "rev-parse", "HEAD^") != job["proof"]["base_sha"]
              or git(stage, "log", "-1", "--format=%s") != "selfrepair: " + repair_id
              or git(stage, "status", "--porcelain")):
            raise RepairError("publication checkout has an unexpected history")
        sha = git(stage, "rev-parse", "HEAD")
        release_root = Path(ensure(str(self.policy.repository), "selfrepair-release-" + repair_id,
                                  base=sha, link=[]).path).resolve()
        # Recheck the published bytes as well as the tested candidate. Imports
        # use -B, so a release never needs mutable Python bytecode caches.
        code_hash = digest([(name, hashlib.sha256(data).hexdigest()) for name, data in sorted(tracked_sources(release_root).items())])
        if code_hash != job["proof"]["source_hash"]:
            raise RepairError("release source differs from the independently tested candidate")
        health = await self.verifier.process.check(release_root, "health", job["evidence"], 60)
        if health["status"] != "passed":
            raise RepairError("new release health check failed; active version is unchanged")
        self.verifier.assert_fresh(job)
        after_health = digest([(name, hashlib.sha256(data).hexdigest()) for name, data in sorted(tracked_sources(release_root).items())])
        if code_hash != after_health:
            raise RepairError("release changed during its health check")
        release = {"id": repair_id, "path": str(release_root), **source_identity(release_root),
                   "previous": {k: v for k, v in previous.items() if k != "previous"}}
        # Only this short compare-and-swap transaction publishes a release.
        with self.store.connection() as db:
            current = json.loads(db.execute("SELECT value FROM control WHERE name='release'").fetchone()[0])
            if current != previous:
                raise RepairError("release changed during publication")
            status = db.execute("SELECT status FROM repairs WHERE id=?", (repair_id,)).fetchone()[0]
            if status != job["status"]:
                raise RepairError("another supervisor already changed this repair")
            db.execute("UPDATE control SET value=? WHERE name='release'", (encode(release),))
            db.execute("UPDATE repairs SET status='published' WHERE id=?", (repair_id,))
            self.store._event(db, repair_id, "release.published", {"release": release, "approved": approved})
        self.resume(repair_id, release)
        return release

    def resume(self, repair_id, release):
        if self.policy.project_database is None:
            return []
        from reqflow.projects.store import ProjectStore

        return ProjectStore(self.policy.project_database).resume_repaired_executions(
            repair_id, release["base_sha"], self.policy.resume_attempts)

    def fail_waiting(self, job):
        if self.policy.project_database is not None:
            from reqflow.projects.store import ProjectStore

            ProjectStore(self.policy.project_database).fail_repair_executions(
                job["id"], "源码修复未发布：" + (job["error"] or job["status"]))

    async def rollback(self, *, expected_id=None):
        current = self.active()
        if expected_id is not None and current["id"] != expected_id:
            raise RepairError("cannot roll back a newer release")
        previous = current.get("previous")
        if previous is None:
            raise RepairError("no rollback release is available")
        self.assert_release(previous)
        health = await self.verifier.process.check(Path(previous["path"]), "health", {}, 60)
        if health["status"] != "passed":
            raise RepairError("rollback worker health check failed")
        with self.store.connection() as db:
            active = json.loads(db.execute("SELECT value FROM control WHERE name='release'").fetchone()[0])
            if active != current:
                raise RepairError("release changed during rollback")
            db.execute("UPDATE control SET value=? WHERE name='release'", (encode(previous),))
            db.execute("UPDATE repairs SET status='rolled_back' WHERE id=? AND status='published'", (current["id"],))
            self.store._event(db, current["id"], "release.rolled_back", {"release": previous})
        return previous

    async def tick(self):
        release = await self.initialize()
        try:
            self.assert_release(release)
            health = await self.verifier.process.check(Path(release["path"]), "health", {}, 60)
            if health["status"] != "passed":
                raise RepairError("active worker health check failed")
        except RepairError:
            if "previous" not in release:
                raise
            await self.rollback(expected_id=release["id"])
        result = await self.pipeline.once()
        # Also reconcile a crash after verification or after a successful switch.
        for job in self.store.list():
            if job["status"] == "verified":
                await self.publish(job["id"])
            elif job["status"] == "published" and self.active()["id"] == job["id"]:
                self.resume(job["id"], self.active())
            elif job["status"] in ("failed", "rejected", "rolled_back"):
                self.fail_waiting(job)
        return result
