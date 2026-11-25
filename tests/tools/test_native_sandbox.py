"""Behavior contracts against native kernels, with a distinct test work directory."""
from __future__ import annotations

import asyncio
import os
import shlex
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from reqflow.agent.config import SandboxConfig
from reqflow.tools.background_processes import BackgroundProcessRegistry
from reqflow.tools.builtin.execute_tool import BuiltinExecuteTool
from reqflow.tools.builtin.file_tool import BuiltinFileTool
from reqflow.tools.os_sandbox import (
    SandboxPolicy,
    backend_argv,
    blocked_component,
    path_within,
    resolve_policy_paths,
    sandbox_environment,
    unsupported_reason,
    wrap_command,
)


def _command(code):
    arguments = [getattr(sys, "_base_executable", sys.executable), "-c", code]
    return subprocess.list2cmdline(arguments) if os.name == "nt" else shlex.join(arguments)


def _policy(root, **kwargs):
    return SandboxPolicy((str(root),), (), (".env", ".ssh", ".config/gcloud"), True, **kwargs)


def _run(root, code, policy=None):
    policy = policy or _policy(root)
    result = subprocess.run(wrap_command(_command(code), policy), cwd=root,
                          env=sandbox_environment(), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=20)
    if policy.network_access:
        assert result.returncode != 125, result.stderr
    return result


native = pytest.mark.skipif(unsupported_reason() is not None, reason="native sandbox prerequisites unavailable")
windows = pytest.mark.skipif(sys.platform != "win32", reason="requires the Windows kernel")


def test_environment_is_an_allowlist_not_a_secret_name_guess():
    source = {"PATH": "bin", "SystemRoot": "system", "LANG": "en_US.UTF-8", "LC_ALL": "C",
              "FEISHU_APP_SECRET": "secret", "REQFLOW_API_KEY": "secret", "CUSTOM_CREDENTIAL": "secret",
              "LD_PRELOAD": "inject.so", "PYTHONPATH": "inject"}
    assert sandbox_environment(source) == {key: source[key] for key in ("PATH", "SystemRoot", "LANG", "LC_ALL")}


def test_path_checks_use_components_not_string_prefixes(tmp_path):
    assert path_within(str(tmp_path / "work" / "file"), str(tmp_path / "work"))
    assert not path_within(str(tmp_path / "work-sibling" / "file"), str(tmp_path / "work"))
    assert blocked_component(str(tmp_path / ".config" / "gcloud" / "credentials"), [".config/gcloud"])
    assert not blocked_component(str(tmp_path / ".config" / "gcloud-test"), [".config/gcloud"])


def test_editable_install_runtime_is_protected_when_inside_workspace():
    from reqflow.tools import os_sandbox

    package = Path(os_sandbox.__file__).resolve().parents[1]
    roots, protected = asyncio.run(resolve_policy_paths([str(package.parent)]))
    assert str(package.parent) in roots
    assert str(package) in protected


def test_posix_read_only_policy_does_not_reopen_workspace(tmp_path):
    policy = _policy(tmp_path, filesystem_mode="read-only")
    linux = backend_argv("true", policy, "linux")
    assert "--bind" not in linux
    assert all(flag in linux for flag in ("--unshare-user", "--unshare-pid", "--unshare-ipc", "--cap-drop", "--new-session"))
    mac = backend_argv("true", policy, "darwin")
    profile = mac[mac.index("-p") + 1]
    assert '(subpath (param "WRITABLE_ROOT_0"))' not in profile
    assert '(subpath (param "SCRATCH_ROOT"))' in profile
    assert "(allow default)" not in profile


@pytest.mark.parametrize("enabled", [False, True])
def test_file_guard_os_policy_is_independent_of_approval_mode(tmp_path, enabled):
    tool = BuiltinFileTool(work_dir=str(tmp_path), sandbox_config=SandboxConfig(
        enabled=enabled, os_sandbox=True, filesystem_mode="read-only", writable_dirs=[str(tmp_path)]))
    with pytest.raises(PermissionError, match="read-only"):
        tool._validate_write_path("file.txt")


def test_file_guard_cannot_expand_os_roots_with_call_work_dir(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    tool = BuiltinFileTool(work_dir=str(work), sandbox_config=SandboxConfig(
        os_sandbox=True, writable_dirs=[str(work)]))
    with pytest.raises(PermissionError):
        tool._validate_write_path("file.txt", root=other)
    with pytest.raises(PermissionError, match="Git metadata"):
        tool._validate_write_path(".git/config")


@native
def test_native_workspace_write_and_private_scratch(tmp_path):
    result = _run(tmp_path, "import os,pathlib,tempfile; pathlib.Path('inside').write_text('ok'); "
                  "pathlib.Path(tempfile.gettempdir(),'scratch').write_text('ok'); print('ok')")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
    assert (tmp_path / "inside").read_text() == "ok"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="requires the Linux kernel")
@native
def test_linux_process_has_seccomp_no_new_privs_and_no_capabilities(tmp_path):
    result = _run(tmp_path, "from pathlib import Path; print(Path('/proc/self/status').read_text())")
    assert result.returncode == 0, result.stderr
    status = dict(line.split(':', 1) for line in result.stdout.splitlines() if ':' in line)
    assert status['NoNewPrivs'].strip() == '1'
    assert status['Seccomp'].strip() == '2'
    assert int(status['CapEff'].strip(), 16) == 0


@native
def test_native_sibling_write_is_denied(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("original")
    result = _run(work, f"from pathlib import Path; Path({str(outside)!r}).write_text('escaped')")
    assert result.returncode != 0
    assert outside.read_text() == "original"


@native
def test_native_read_only_keeps_existing_state(tmp_path):
    (tmp_path / "state").write_text("original")
    result = _run(tmp_path, "from pathlib import Path; print(Path('state').read_text()); Path('state').write_text('bad')",
                  _policy(tmp_path, filesystem_mode="read-only"))
    assert result.returncode != 0
    assert "original" in result.stdout
    assert (tmp_path / "state").read_text() == "original"


@native
@pytest.mark.parametrize("relative", [".env", ".config/gcloud/credentials"])
def test_native_sensitive_content_is_not_disclosed(tmp_path, relative):
    secret = tmp_path / relative
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text("not-for-the-model")
    result = _run(tmp_path, f"from pathlib import Path; print(Path({relative!r}).read_text())")
    assert "not-for-the-model" not in result.stdout + result.stderr


@native
def test_native_child_process_inherits_write_policy(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside"
    code = f"from pathlib import Path; Path({str(outside)!r}).write_text('escaped')"
    arguments = [getattr(sys, "_base_executable", sys.executable), "-c", code]
    result = _run(work, f"import subprocess; raise SystemExit(subprocess.call({arguments!r}))")
    assert result.returncode != 0
    assert not outside.exists()


@native
def test_native_git_metadata_including_missing_hooks_is_read_only(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    roots, protected = asyncio.run(resolve_policy_paths([str(tmp_path)]))
    policy = SandboxPolicy(roots, protected, (), True)
    before = (tmp_path / ".git" / "config").read_bytes()
    result = _run(tmp_path, "from pathlib import Path; Path('.git/config').write_text('bad')", policy)
    assert result.returncode != 0
    assert (tmp_path / ".git" / "config").read_bytes() == before


@native
def test_native_ordinary_commands_cannot_read_inherited_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("CUSTOM_CREDENTIAL", "must-not-reach-child")
    tool = BuiltinExecuteTool(work_dir=str(tmp_path), sandbox_config=SandboxConfig(
        os_sandbox=True, network_access=True, writable_dirs=[str(tmp_path)]))
    output = asyncio.run(tool.execute(_command("import os; print(os.getenv('CUSTOM_CREDENTIAL','absent'))")))
    assert output == "absent"


@native
def test_native_background_and_foreground_share_policy(tmp_path):
    registry = BackgroundProcessRegistry()
    tool = BuiltinExecuteTool(work_dir=str(tmp_path), background_process_registry=registry,
                              sandbox_config=SandboxConfig(os_sandbox=True, network_access=True,
                                                           writable_dirs=[str(tmp_path)]))
    try:
        async def run():
            await tool.execute(_command("from pathlib import Path; Path('background').write_text('ok'); print('done')"), background=True)
            item = registry.list(include_finished=True)[0]
            return await tool.wait(item.id, timeout=15)
        output = asyncio.run(run())
        assert registry.list(include_finished=True)[0].returncode == 0, output
        assert "done" in output
        assert (tmp_path / "background").read_text() == "ok"
    finally:
        registry.stop()


@native
def test_native_network_off_or_refusal_before_command(tmp_path):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(0.2)
    try:
        port = listener.getsockname()[1]
        code = f"import socket,pathlib; s=socket.create_connection(('127.0.0.1',{port}),2); pathlib.Path('connected').touch()"
        policy = replace(_policy(tmp_path), network_access=False)
        result = _run(tmp_path, code, policy)
        assert result.returncode != 0
        assert not (tmp_path / "connected").exists()
        with pytest.raises(socket.timeout):
            listener.accept()
        if result.returncode == 125:
            assert sys.platform == "win32" and "WFP" in result.stderr
    finally:
        listener.close()


@native
def test_native_network_enabled_can_connect_to_local_service(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(2)
        port = listener.getsockname()[1]
        result = _run(tmp_path, f"import socket; socket.create_connection(('127.0.0.1',{port}),2).close(); print('connected')")
        assert result.returncode == 0, result.stderr
        connection, _ = listener.accept()
        connection.close()
        assert result.stdout.strip() == "connected"


@windows
def test_windows_restricted_process_cannot_grant_itself_outside_write_access(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("original")
    before = subprocess.run(["icacls", str(outside)], capture_output=True, check=True).stdout
    code = (f"import subprocess; from pathlib import Path; "
            f"p=subprocess.run(['icacls',{str(outside)!r},'/grant','*S-1-1-0:(F)'],capture_output=True); "
            f"print(p.returncode); Path({str(outside)!r}).write_text('escaped')")
    result = _run(work, code)
    assert result.returncode != 0
    assert outside.read_text() == "original"
    after = subprocess.run(["icacls", str(outside)], capture_output=True, check=True).stdout
    assert before == after


@windows
def test_windows_acl_restore_and_concurrent_commands(tmp_path):
    before = subprocess.run(["icacls", str(tmp_path)], capture_output=True, check=True).stdout
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda name: _run(tmp_path, f"from pathlib import Path; Path({name!r}).write_text('ok')"),
                                ("first", "second")))
    assert all(result.returncode == 0 for result in results), [r.stderr for r in results]
    after = subprocess.run(["icacls", str(tmp_path)], capture_output=True, check=True).stdout
    assert before == after


@windows
def test_windows_crashed_broker_cleanup_recovers_on_next_run(tmp_path):
    before = subprocess.run(["icacls", str(tmp_path)], capture_output=True, check=True).stdout
    command = _command("from pathlib import Path; import time; Path('started').touch(); time.sleep(30)")
    process = subprocess.Popen(wrap_command(command, _policy(tmp_path)), cwd=tmp_path,
                               env=sandbox_environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 12
        while not (tmp_path / "started").exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert (tmp_path / "started").exists()
        process.kill()
        process.communicate(timeout=5)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
    next_result = _run(tmp_path, "print('recovered')")
    assert next_result.returncode == 0, next_result.stderr
    after = subprocess.run(["icacls", str(tmp_path)], capture_output=True, check=True).stdout
    assert before == after


@native
def test_native_timeout_terminates_process_tree(tmp_path):
    tool = BuiltinExecuteTool(work_dir=str(tmp_path), sandbox_config=SandboxConfig(
        enabled=True, os_sandbox=True, network_access=True, writable_dirs=[str(tmp_path)], max_execution_time=1))
    child = "from pathlib import Path; import time; time.sleep(3); Path('escaped-after-timeout').touch()"
    arguments = [getattr(sys, "_base_executable", sys.executable), "-c", child]
    with pytest.raises(TimeoutError):
        asyncio.run(tool.execute(_command(f"import subprocess,time; subprocess.Popen({arguments!r}); time.sleep(30)")))
    time.sleep(3.2)
    assert not (tmp_path / "escaped-after-timeout").exists()
