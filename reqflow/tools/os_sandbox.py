"""
@author:evelyn(2193436736@qq.com)
@description: Shared policy for Seatbelt, Linux namespaces/seccomp and Windows ACL/token.

This is the real boundary behind ``SandboxConfig.os_sandbox``, the same shape
Codex CLI uses for ``--sandbox workspace-write``: the kernel, not a regex,
decides what a command may touch.

- Modes: read-only or explicitly granted workspace roots, with private scratch.
- Git metadata is read-only. Other worktrees and global caches are not grants.
- Sensitive path components are denied; Linux/Windows resolve existing paths
  in the policy roots and home. This is a launch snapshot, not a filesystem watcher.
- Network off includes loopback. Windows requires WFP filter permissions and
  refuses to launch when it cannot enforce this, rather than relying on proxies.
- Windows uses the legacy restricted-token/ACL model; Everyone-writable shared
  paths require explicit read-only carveouts (see docs/SANDBOX_DESIGN.zh-CN.md).

A command that needs more runs again with ``execute(escalate=True)``, which
the approval layer always routes to a human (see ``reqflow.agent.approvals``).
"""
import asyncio
import base64
import ctypes.util
import json
import os
import shutil
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

_GIT_PROBE_TIMEOUT_SECONDS = 5
# Characters with a meaning in SBPL (POSIX extended) regex.
_REGEX_SPECIAL = set(".^$*+?()[]{}|\\")


@dataclass(frozen=True)
class SandboxPolicy:
    """What one sandboxed command may do. Paths are real (symlink-free) paths."""

    writable_roots: tuple[str, ...]
    read_only_paths: tuple[str, ...]
    blocked_components: tuple[str, ...]
    network_access: bool
    filesystem_mode: str = "workspace-write"

    def __post_init__(self) -> None:
        if self.filesystem_mode not in ("read-only", "workspace-write"):
            raise ValueError("invalid sandbox filesystem mode")


def unsupported_reason() -> str | None:
    """Why the OS sandbox cannot run on this machine, or None when it can."""
    if sys.platform == "darwin":
        if shutil.which("sandbox-exec") is None:
            return "sandbox-exec is not on PATH"
        return None
    if sys.platform.startswith("linux"):
        if shutil.which("bwrap") is None:
            return "bubblewrap (bwrap) is not installed — e.g. `apt install bubblewrap`"
        if ctypes.util.find_library("seccomp") is None:
            return "libseccomp is not installed — e.g. `apt install libseccomp2`"
        return None
    if sys.platform == "win32":
        if sys.getwindowsversion().major < 10:
            return "the Windows restricted-token sandbox requires Windows 10 or later"
        return None
    return f"no OS sandbox is implemented for platform {sys.platform!r}"


def _real(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path))


def path_within(path: str, root: str) -> bool:
    path, root = os.path.normcase(_real(path)), os.path.normcase(_real(root))
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def blocked_component(path: str, components) -> str | None:
    parts = tuple(os.path.normcase(p) for p in Path(path).parts)
    for component in components:
        sequence = tuple(os.path.normcase(p) for p in component.replace("\\", "/").split("/") if p)
        if sequence and any(parts[i:i + len(sequence)] == sequence for i in range(len(parts) - len(sequence) + 1)):
            return component
    return None


def _existing_blocked_paths(policy):
    hidden = set()
    home = Path.home()
    for component in policy.blocked_components:
        path = home / component
        if path.exists():
            hidden.add(str(path))
    for root in policy.writable_roots:
        for parent, dirs, files in os.walk(root, followlinks=False):
            for name in (*dirs, *files):
                path = os.path.join(parent, name)
                if blocked_component(path, policy.blocked_components):
                    hidden.add(path)
                    hidden.add(_real(path))
            dirs[:] = [name for name in dirs if os.path.join(parent, name) not in hidden]
    return sorted(hidden)


async def _git_lines(root: str, *args: str) -> list[str]:
    """stdout lines of ``git -C root <args>``; empty when ``root`` is no repository."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-C", root, *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return []
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=_GIT_PROBE_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return []
    if proc.returncode != 0:
        return []
    return out.decode("utf-8", errors="replace").splitlines()


async def _repository_paths(root: str) -> tuple[list[str], list[str]]:
    """``(writable, read_only)`` for the git repository ``root`` is in.

    No additional writable roots. Shared git metadata and the worktree's
    .git entry are read-only. Both empty when ``root`` is no repository.
    """
    common, top = await asyncio.gather(
        _git_lines(root, "rev-parse", "--path-format=absolute", "--git-common-dir"),
        _git_lines(root, "rev-parse", "--show-toplevel"),
    )
    git_dirs = [line for line in common if line]
    read_only = [*git_dirs, *(os.path.join(d, ".git") for d in top if d)]
    return [], read_only


async def resolve_policy_paths(dirs: Iterable[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(writable_roots, read_only_paths)`` as real paths, deduplicated, stable order.

    ``dirs`` that do not exist are dropped: neither backend can grant a path
    that is not there, and a root created later is created by an escalated
    command anyway. Read-only paths are kept even when missing: Seatbelt then
    stops a command from creating them.
    """
    base = [_real(d) for d in dirs if d]
    repos = await asyncio.gather(*(_repository_paths(d) for d in base if os.path.isdir(d)))
    candidates = list(base)
    read_only: list[str] = []
    for writable, protected in repos:
        candidates.extend(_real(p) for p in writable)
        read_only.extend(_real(p) for p in protected if _real(p) not in read_only)
    roots: list[str] = []
    for path in candidates:
        if os.path.exists(path) and path not in roots:
            roots.append(path)
    # Editable installs may sit inside the workspace. A child must not rewrite
    # code that the trusted host or a subsequent sandbox launch will import.
    for trusted in (str(Path(__file__).resolve().parents[1]), sys.prefix, sys.base_prefix):
        trusted = _real(trusted)
        if trusted not in read_only and any(path_within(trusted, root) for root in roots):
            read_only.append(trusted)
    return tuple(roots), tuple(read_only)


def _sbpl_regex(component: str) -> str:
    escaped = "".join("\\" + ch if ch in _REGEX_SPECIAL else ch for ch in component)
    return f'#"(^|/){escaped}(/|$)"'


def seatbelt_profile(policy: SandboxPolicy) -> str:
    """The SBPL profile. Paths arrive as ``-D WRITABLE_ROOT_<i>`` / ``READ_ONLY_<i>``.

    In SBPL the last matching rule wins, so each ``allow`` narrows the
    ``deny`` above it, and the read-only paths and blocked components come
    last to beat both.
    """
    lines = [
        "(version 1)", "(deny default)",
        "(allow process-exec process-fork)",
        "(allow signal (target same-sandbox))",
        "(allow process-info* (target same-sandbox))",
        "(allow sysctl-read)",
        "(allow file-read* file-map-executable)",
        "(allow ipc-posix-sem)",
        '(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))',
        "(deny file-write*)", "(allow file-write*",
        '  (subpath (param "SCRATCH_ROOT"))',
    ]
    lines.extend(
        f'  (subpath (param "WRITABLE_ROOT_{i}"))' for i in range(len(policy.writable_roots))
        if policy.filesystem_mode == "workspace-write"
    )
    lines.append(
        '  (literal "/dev/null") (literal "/dev/zero") (literal "/dev/stdout")'
        ' (literal "/dev/stderr") (literal "/dev/dtracehelper")'
        ' (regex #"^/dev/tty") (regex #"^/dev/fd/"))'
    )
    lines.extend(
        f'(deny file-write* (subpath (param "READ_ONLY_{i}")))'
        for i in range(len(policy.read_only_paths))
    )
    for component in policy.blocked_components:
        regex = _sbpl_regex(component)
        lines.append(f"(deny file-read-data (regex {regex}))")
        lines.append(f"(deny file-write* (regex {regex}))")
    if policy.network_access:
        lines.append("(allow network*)")
        lines.extend([
            "(allow system-socket (require-all (socket-domain AF_SYSTEM) (socket-protocol 2)))",
            "(allow mach-lookup",
            '  (global-name "com.apple.bsd.dirhelper")',
            '  (global-name "com.apple.system.opendirectoryd.membership")',
            '  (global-name "com.apple.SecurityServer")',
            '  (global-name "com.apple.networkd")',
            '  (global-name "com.apple.ocspd")',
            '  (global-name "com.apple.trustd.agent")',
            '  (global-name "com.apple.SystemConfiguration.DNSConfiguration")',
            '  (global-name "com.apple.SystemConfiguration.configd"))',
        ])
    return "\n".join(lines) + "\n"


def _seatbelt_argv(command: str, policy: SandboxPolicy) -> list[str]:
    argv = ["sandbox-exec", "-p", seatbelt_profile(policy)]
    for i, root in enumerate(policy.writable_roots):
        argv.extend(["-D", f"WRITABLE_ROOT_{i}={root}"])
    for i, path in enumerate(policy.read_only_paths):
        argv.extend(["-D", f"READ_ONLY_{i}={path}"])
    argv.extend(["/bin/sh", "-c", command])
    return argv


def _bwrap_argv(command: str, policy: SandboxPolicy) -> list[str]:
    argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for root in policy.writable_roots if policy.filesystem_mode == "workspace-write" else ():
        argv.extend(["--bind", root, root])
    # A bind needs an existing source, so a missing hooks dir stays creatable here.
    for path in policy.read_only_paths:
        if os.path.exists(path):
            argv.extend(["--ro-bind", path, path])
    for hidden in _existing_blocked_paths(policy):
        if os.path.isdir(hidden):
            argv.extend(["--tmpfs", hidden])
        elif os.path.exists(hidden):
            argv.extend(["--ro-bind", "/dev/null", hidden])
    if not policy.network_access:
        argv.append("--unshare-net")
    argv.extend(["--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
                 "--cap-drop", "ALL", "--new-session", "--die-with-parent", "--", "/bin/sh", "-c", command])
    return argv


def backend_argv(command: str, policy: SandboxPolicy, platform: str) -> list[str]:
    """Build the native POSIX invocation; the broker supplies private scratch."""
    if platform == "darwin":
        return _seatbelt_argv(command, policy)
    if platform.startswith("linux"):
        return _bwrap_argv(command, policy)
    raise RuntimeError(f"no OS sandbox is implemented for platform {platform!r}")


def wrap_command(command: str, policy: SandboxPolicy, platform: str = sys.platform) -> list[str]:
    """Trusted broker argv. Failure never retries the command on the host."""
    request = {"policy": asdict(policy), "command": command}
    filename = "sandbox_windows.py"
    if platform != "win32":
        request["argv"] = backend_argv(command, policy, platform)
        request["platform"] = platform
        filename = "sandbox_posix.py"
    payload = base64.urlsafe_b64encode(json.dumps(request).encode("utf-8")).decode("ascii")
    return [getattr(sys, "_base_executable", sys.executable), "-I", str(Path(__file__).with_name(filename)), payload]


def sandbox_environment(source=None):
    """Pass runtime essentials, never the gateway's/model's inherited secrets."""
    source = os.environ if source is None else source
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "HOME", "USERPROFILE",
               "TEMP", "TMP", "TMPDIR", "LANG", "LANGUAGE", "TZ", "TERM", "COLORTERM", "VIRTUAL_ENV",
               "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER"}
    return {key: value for key, value in source.items() if key.upper() in allowed or key.upper().startswith("LC_")}


def describe_policy(policy: SandboxPolicy, cwd: str | None) -> str:
    """One line for the model after a sandboxed command failed."""
    if policy.network_access:
        network = "on"
    else:
        network = "off (including loopback)"
    in_root = cwd is not None and any(
        _real(cwd) == r or _real(cwd).startswith(r + os.sep) for r in policy.writable_roots
    )
    where = "" if in_root else f" This call's work_dir {cwd} is read-only."
    return (
        f"[sandbox: mode {policy.filesystem_mode}; writes limited to "
        f"{', '.join(policy.writable_roots) if policy.filesystem_mode == 'workspace-write' else 'private scratch'}; "
        f"network {network}; reads of {', '.join(policy.blocked_components) or 'nothing'} "
        f"blocked.{where} If it failed because of that (typically 'Operation not "
        f"permitted', 'Read-only file system', or a connection error), call execute "
        f"again with the same command and escalate=true — that runs it outside the "
        f"sandbox and asks the user first. Do not work around the sandbox another way.]"
    )
