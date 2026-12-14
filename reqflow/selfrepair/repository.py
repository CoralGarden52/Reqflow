"""Reuse Git worktrees; only a trusted patch applier writes candidate sources."""
import ast
import fnmatch
import hashlib
import subprocess
from pathlib import Path, PurePosixPath

from reqflow.peers.worktrees import ensure

from .models import RepairError
from .store import digest


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          encoding="utf-8", timeout=30).stdout.strip()


def source_identity(root):
    sha = git(root, "rev-parse", "HEAD")
    names = git(root, "ls-files", "reqflow").splitlines()
    content = []
    for name in names:
        path = root / name
        content.append((name, hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "deleted"))
    dirty = git(root, "status", "--porcelain", "--untracked-files=all", "--", "reqflow")
    return {"base_sha": sha, "source_hash": digest(content), "reproducible_version": not bool(dirty)}


def candidate_for(policy, job):
    tree = ensure(str(policy.repository), "selfrepair-" + job["id"] + "-" + str(job["attempts"]),
                  base=job["evidence"]["base_sha"], link=[])
    root = Path(tree.path).resolve()
    if git(root, "rev-parse", "HEAD") != job["evidence"]["base_sha"]:
        raise RepairError("worktree does not match the running version")
    if git(root, "status", "--porcelain", "--untracked-files=all"):
        raise RepairError("repair worktree is not clean")
    return root


def permitted(name, patterns):
    path = PurePosixPath(name)
    return (not path.is_absolute() and ".." not in path.parts and "\\" not in name
            and any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns))


def requires_review(names, policy, root=None, base_sha=None):
    sensitive = ("reqflow/selfrepair/*", "reqflow/security/*", "reqflow/*approval*", "reqflow/tools/*sandbox*",
                 "reqflow/agent/*approval*", "reqflow/config/*", "reqflow/projects/*")
    return (any(permitted(name, sensitive) or not permitted(name, policy.automatic_paths) for name in names)
            or root is None or not parameter_only(root, base_sha, names))


def parameter_only(root, base_sha, names):
    """Automatic publication is limited to positive, bounded numeric defaults.

    Path allowlists alone are insufficient: execute_tool.py also owns approvals
    and sandbox dispatch. Any body/permission/schema change requires review.
    """
    limits = {"timeout": 1800, "max_output_length": 1000000, "max_result_size_chars": 1000000,
              "max_foreground_timeout": 1800}

    class Defaults(ast.NodeTransformer):
        def visit_FunctionDef(self, node):
            args = [*node.args.posonlyargs, *node.args.args]
            pairs = list(zip(args[-len(node.args.defaults):], node.args.defaults, strict=True)) if node.args.defaults else []
            pairs += list(zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True))
            for argument, value in pairs:
                if (argument.arg in limits and isinstance(value, ast.Constant)
                        and type(value.value) in (int, float) and 0 < value.value <= limits[argument.arg]):
                    value.value = "<bounded-parameter-default>"
            return self.generic_visit(node)

        visit_AsyncFunctionDef = visit_FunctionDef

    for name in names:
        before = ast.parse(git(root, "show", base_sha + ":" + name))
        after = ast.parse((root / name).read_text(encoding="utf-8"))
        if ast.dump(Defaults().visit(before)) != ast.dump(Defaults().visit(after)):
            return False
    return True


def tracked_sources(root):
    return {name: (root / name).read_bytes() for name in git(root, "ls-files").splitlines()
            if name.startswith("reqflow/") and (root / name).is_file()}


def apply_proposal(root, proposal, policy):
    if len({edit.path for edit in proposal.edits}) > policy.max_files:
        raise RepairError("repair exceeds file budget")
    prepared = {}
    endings = {}
    tracked = set(git(root, "ls-files").splitlines())
    for edit in proposal.edits:
        name = edit.path
        if (name not in tracked or not name.startswith("reqflow/") or not permitted(name, policy.allowed_paths)
                or not name.endswith(".py")):
            raise RepairError("patch path is outside the source repair policy: " + name)
        target = root / name
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise RepairError("patch cannot follow links outside the candidate")
        content = prepared.get(name)
        if content is None:
            raw = target.read_bytes().decode("utf-8")
            endings[name] = "\r\n" if "\r\n" in raw else "\n"
            content = raw.replace("\r\n", "\n")
        if content.count(edit.before) != 1:
            raise RepairError("patch context must match exactly once: " + name)
        prepared[name] = content.replace(edit.before, edit.after, 1)
    if sum(len(value.encode()) for value in prepared.values()) > policy.max_patch_bytes * 4:
        raise RepairError("repair exceeds source budget")
    for name, content in prepared.items():
        (root / name).write_bytes(content.replace("\n", endings[name]).encode("utf-8"))
    return snapshot(root, policy)


def snapshot(root, policy):
    names = git(root, "diff", "HEAD", "--name-only").splitlines()
    if not names or len(names) > policy.max_files:
        raise RepairError("candidate must contain a bounded source patch")
    if git(root, "ls-files", "--others", "--exclude-standard"):
        raise RepairError("untracked candidate files are forbidden")
    for name in names:
        path = root / name
        if not permitted(name, policy.allowed_paths) or not name.startswith("reqflow/") or not name.endswith(".py"):
            raise RepairError("candidate changed a file outside policy: " + name)
        if not path.is_file() or path.is_symlink():
            raise RepairError("candidate changed a protected file: " + name)
    patch = git(root, "diff", "--binary", "HEAD")
    if len(patch.encode()) > policy.max_patch_bytes:
        raise RepairError("patch exceeds byte budget")
    return {"patch_hash": hashlib.sha256(patch.encode()).hexdigest(), "paths": names,
            "source_hash": digest([(name, hashlib.sha256(data).hexdigest()) for name, data in sorted(tracked_sources(root).items())])}
