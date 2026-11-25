"""Native Windows command broker: restricted token + per-launch ACLs + Job Object.

Executed by absolute filename with ``python -I``. This broker stays outside the
restricted process; only the command and its descendants receive the token.
No administrator account or global firewall rule is created.
"""
from __future__ import annotations

import base64
import ctypes as C
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from ctypes import wintypes as W
from pathlib import Path


class SID_AND_ATTRIBUTES(C.Structure):
    _fields_ = [("Sid", C.c_void_p), ("Attributes", W.DWORD)]


class TRUSTEE(C.Structure):
    _fields_ = [("pMultipleTrustee", C.c_void_p), ("MultipleTrusteeOperation", W.DWORD),
                ("TrusteeForm", W.DWORD), ("TrusteeType", W.DWORD), ("ptstrName", C.c_void_p)]


class EXPLICIT_ACCESS(C.Structure):
    _fields_ = [("grfAccessPermissions", W.DWORD), ("grfAccessMode", W.DWORD),
                ("grfInheritance", W.DWORD), ("Trustee", TRUSTEE)]


class SECURITY_ATTRIBUTES(C.Structure):
    _fields_ = [("nLength", W.DWORD), ("lpSecurityDescriptor", C.c_void_p), ("bInheritHandle", W.BOOL)]


class STARTUPINFO(C.Structure):
    _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR),
                ("lpTitle", W.LPWSTR), ("dwX", W.DWORD), ("dwY", W.DWORD),
                ("dwXSize", W.DWORD), ("dwYSize", W.DWORD), ("dwXCountChars", W.DWORD),
                ("dwYCountChars", W.DWORD), ("dwFillAttribute", W.DWORD),
                ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
                ("lpReserved2", C.c_void_p), ("hStdInput", W.HANDLE),
                ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE)]


class STARTUPINFOEX(C.Structure):
    _fields_ = [("StartupInfo", STARTUPINFO), ("lpAttributeList", C.c_void_p)]


class PROCESS_INFORMATION(C.Structure):
    _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE),
                ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]


class IO_COUNTERS(C.Structure):
    _fields_ = [(name, C.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class BASIC_LIMITS(C.Structure):
    _fields_ = [("PerProcessUserTimeLimit", C.c_longlong), ("PerJobUserTimeLimit", C.c_longlong),
                ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", C.c_size_t),
                ("MaximumWorkingSetSize", C.c_size_t), ("ActiveProcessLimit", W.DWORD),
                ("Affinity", C.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]


class EXTENDED_LIMITS(C.Structure):
    _fields_ = [("BasicLimitInformation", BASIC_LIMITS), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", C.c_size_t), ("JobMemoryLimit", C.c_size_t),
                ("PeakProcessMemoryUsed", C.c_size_t), ("PeakJobMemoryUsed", C.c_size_t)]


FILE_READ_EXECUTE = 0x1200A9
FILE_MODIFY = 0x1301BF  # No WRITE_DAC, WRITE_OWNER or FILE_DELETE_CHILD.
FILE_WRITE_DENY = 0xD0156
FILE_ALL_ACCESS = 0x1F01FF


class WindowsApi:
    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("restricted-token sandbox is available only on Windows")
        self.kernel = C.WinDLL("kernel32", use_last_error=True)
        self.advapi = C.WinDLL("advapi32", use_last_error=True)
        self.user = C.WinDLL("user32", use_last_error=True)
        ptr = C.c_void_p
        self._bind(self.advapi, "OpenProcessToken", W.BOOL, [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)])
        self._bind(self.advapi, "CreateRestrictedToken", W.BOOL,
                   [W.HANDLE, W.DWORD, W.DWORD, ptr, W.DWORD, ptr, W.DWORD,
                    C.POINTER(SID_AND_ATTRIBUTES), C.POINTER(W.HANDLE)])
        self._bind(self.advapi, "CreateProcessWithLogonW", W.BOOL,
                   [W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, W.DWORD, W.LPCWSTR, W.LPWSTR,
                    W.DWORD, ptr, W.LPCWSTR, C.POINTER(STARTUPINFOEX), C.POINTER(PROCESS_INFORMATION)])
        self._bind(self.advapi, "GetTokenInformation", W.BOOL,
                   [W.HANDLE, W.DWORD, ptr, W.DWORD, C.POINTER(W.DWORD)])
        self._bind(self.advapi, "SetTokenInformation", W.BOOL, [W.HANDLE, W.DWORD, ptr, W.DWORD])
        self._bind(self.advapi, "ConvertSidToStringSidW", W.BOOL, [ptr, C.POINTER(W.LPWSTR)])
        self._bind(self.advapi, "ConvertStringSecurityDescriptorToSecurityDescriptorW", W.BOOL,
                   [W.LPCWSTR, W.DWORD, C.POINTER(ptr), ptr])
        self._bind(self.user, "CreateDesktopW", W.HANDLE,
                   [W.LPCWSTR, W.LPCWSTR, ptr, W.DWORD, W.DWORD, C.POINTER(SECURITY_ATTRIBUTES)])
        self._bind(self.user, "CloseDesktop", W.BOOL, [W.HANDLE])
        self._bind(self.advapi, "ConvertStringSidToSidW", W.BOOL, [W.LPCWSTR, C.POINTER(ptr)])
        self._bind(self.advapi, "GetNamedSecurityInfoW", W.DWORD,
                   [W.LPWSTR, W.DWORD, W.DWORD, ptr, ptr, C.POINTER(ptr), ptr, C.POINTER(ptr)])
        self._bind(self.advapi, "SetEntriesInAclW", W.DWORD,
                   [W.DWORD, C.POINTER(EXPLICIT_ACCESS), ptr, C.POINTER(ptr)])
        self._bind(self.advapi, "SetNamedSecurityInfoW", W.DWORD,
                   [W.LPWSTR, W.DWORD, W.DWORD, ptr, ptr, ptr, ptr])
        self._bind(self.kernel, "LocalFree", ptr, [ptr])
        self._bind(self.kernel, "CloseHandle", W.BOOL, [W.HANDLE])
        self._bind(self.kernel, "GetCurrentProcess", W.HANDLE, [])
        self._bind(self.kernel, "SetErrorMode", W.UINT, [W.UINT])
        self._bind(self.kernel, "GetStdHandle", W.HANDLE, [W.DWORD])
        self._bind(self.kernel, "DuplicateHandle", W.BOOL,
                   [W.HANDLE, W.HANDLE, W.HANDLE, C.POINTER(W.HANDLE), W.DWORD, W.BOOL, W.DWORD])
        self._bind(self.kernel, "CreateJobObjectW", W.HANDLE, [ptr, W.LPCWSTR])
        self._bind(self.kernel, "SetInformationJobObject", W.BOOL, [W.HANDLE, C.c_int, ptr, W.DWORD])
        self._bind(self.kernel, "InitializeProcThreadAttributeList", W.BOOL,
                   [ptr, W.DWORD, W.DWORD, C.POINTER(C.c_size_t)])
        self._bind(self.kernel, "UpdateProcThreadAttribute", W.BOOL,
                   [ptr, W.DWORD, C.c_size_t, ptr, C.c_size_t, ptr, ptr])
        self._bind(self.kernel, "DeleteProcThreadAttributeList", None, [ptr])
        self._bind(self.advapi, "CreateProcessAsUserW", W.BOOL,
                   [W.HANDLE, W.LPCWSTR, W.LPWSTR, ptr, ptr, W.BOOL, W.DWORD, ptr, W.LPCWSTR,
                    C.POINTER(STARTUPINFOEX), C.POINTER(PROCESS_INFORMATION)])
        self._bind(self.kernel, "ResumeThread", W.DWORD, [W.HANDLE])
        self._bind(self.kernel, "WaitForSingleObject", W.DWORD, [W.HANDLE, W.DWORD])
        self._bind(self.kernel, "GetExitCodeProcess", W.BOOL, [W.HANDLE, C.POINTER(W.DWORD)])
        self._bind(self.kernel, "TerminateJobObject", W.BOOL, [W.HANDLE, W.UINT])
        self._bind(self.kernel, "AssignProcessToJobObject", W.BOOL, [W.HANDLE, W.HANDLE])
        self._bind(self.kernel, "SetStdHandle", W.BOOL, [W.DWORD, W.HANDLE])
        self._bind(self.kernel, "OpenProcess", W.HANDLE, [W.DWORD, W.BOOL, W.DWORD])
        self._bind(self.kernel, "GetProcessTimes", W.BOOL,
                   [W.HANDLE, C.POINTER(W.FILETIME), C.POINTER(W.FILETIME), C.POINTER(W.FILETIME), C.POINTER(W.FILETIME)])
        self._bind(self.kernel, "CreateMutexW", W.HANDLE, [ptr, W.BOOL, W.LPCWSTR])
        self._bind(self.kernel, "ReleaseMutex", W.BOOL, [W.HANDLE])

    @staticmethod
    def _bind(lib, name, result, args):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args

    @staticmethod
    def check(ok, operation):
        if not ok:
            raise C.WinError(C.get_last_error(), operation)
        return ok

    @contextmanager
    def acl_lock(self):
        handle = self.check(self.kernel.CreateMutexW(None, False, "Local\\ReqflowSandboxAcl"), "CreateMutex")
        try:
            result = self.kernel.WaitForSingleObject(handle, 60000)
            if result not in (0, 0x80):
                raise RuntimeError("timed out acquiring the sandbox ACL lock")
            try:
                yield
            finally:
                self.check(self.kernel.ReleaseMutex(handle), "ReleaseMutex")
        finally:
            self.kernel.CloseHandle(handle)

    def acl(self, path, sid, mask=0, mode=1, inherit=True):
        """Merge/revoke this launch's SID, preserving every other principal."""
        old, descriptor, new = C.c_void_p(), C.c_void_p(), C.c_void_p()
        error = self.advapi.GetNamedSecurityInfoW(str(path), 1, 4, None, None,
                                                C.byref(old), None, C.byref(descriptor))
        if error:
            raise C.WinError(error, f"read ACL: {path}")
        try:
            entry = EXPLICIT_ACCESS(mask, mode, 3 if inherit and Path(path).is_dir() else 0,
                                    TRUSTEE(None, 0, 0, 1, sid))
            error = self.advapi.SetEntriesInAclW(1, C.byref(entry), old, C.byref(new))
            if not error:
                error = self.advapi.SetNamedSecurityInfoW(str(path), 1, 4, None, None, new, None)
            if error:
                raise C.WinError(error, f"update ACL: {path}")
        finally:
            if new:
                self.kernel.LocalFree(new)
            self.kernel.LocalFree(descriptor)


def _real(path):
    value = os.path.realpath(os.path.expanduser(str(path)))
    if value.startswith("\\\\") or ":" in value[2:] or not os.path.isabs(value):
        raise ValueError("sandbox paths must be local absolute filesystem paths")
    return value


def _blocked_paths(roots, components):
    """Resolve existing sensitive entries without traversing junctions/symlinks."""
    sequences = [tuple(p.replace("\\", "/").casefold().split("/")) for p in components]
    found = set()
    for root in roots:
        for parent, dirs, files in os.walk(root, followlinks=False):
            for name in dirs + files:
                path = Path(parent, name)
                parts = tuple(p.casefold() for p in path.parts)
                if any(parts[-len(seq):] == seq for seq in sequences if seq):
                    found.add(_real(path))
            dirs[:] = [d for d in dirs if not (
                Path(parent, d).lstat().st_file_attributes & 0x400
            ) and _real(Path(parent, d)) not in found]
    return found


def _prepare_acl(api, sid, logon_sid, policy, scratch, touched, save):
    writes = set(map(_real, policy["writable_roots"])) if policy.get("filesystem_mode") != "read-only" else set()
    writes.add(_real(scratch))
    # The broker and interpreter must never be modifiable by their own child.
    protected = {_real(Path(__file__).resolve().parents[1]), _real(sys.base_prefix), _real(Path(sys.executable).parent)}
    protected.add(_real(_state_dir()))
    protected = {p for p in protected if any(Path(p).is_relative_to(w) for w in writes)}
    for path in policy["read_only_paths"]:
        target = Path(_real(path))
        while not target.exists():
            target = target.parent
        protected.add(str(target))

    def apply(path, mask, mode=1, inherit=True, principal=None):
        identity = logon_sid if principal == "logon" else sid
        entry = (path, principal or "capability")
        if entry not in touched:
            touched.append(entry)
            save()
        api.acl(path, identity, mask, mode, inherit)

    with api.acl_lock():
        for root in sorted(set(map(_real, policy["writable_roots"])), key=len):
            if not Path(root).is_dir():
                raise ValueError(f"sandbox root is not a directory: {root}")
            apply(root, FILE_READ_EXECUTE, principal="logon")
        for root in sorted(writes, key=len):
            if not Path(root).is_dir():
                raise ValueError(f"sandbox root is not a directory: {root}")
            apply(root, FILE_MODIFY)
            apply(root, FILE_MODIFY, principal="logon")
        scan_roots = set(map(_real, policy["writable_roots"]))
        sensitive = _blocked_paths(scan_roots, policy["blocked_components"])
        home = Path.home()
        sensitive.update(_real(home / p) for p in policy["blocked_components"] if (home / p).exists())
        for path in sorted(protected | sensitive, key=len):
            if not Path(path).exists():
                continue
            apply(path, FILE_ALL_ACCESS if path in sensitive else FILE_WRITE_DENY, 3, principal="logon")
            for parent in Path(path).parents:
                if any(str(parent).casefold() == root.casefold() or parent.is_relative_to(root) for root in scan_roots):
                    apply(str(parent), 0x10040, 3, False, principal="logon")
                else:
                    break


def _launch(api, token, policy, command, scratch, desktop):
    job, info = None, PROCESS_INFORMATION()
    handles = []
    attr = None
    try:
        job = api.check(api.kernel.CreateJobObjectW(None, None), "CreateJobObject")
        limits = EXTENDED_LIMITS()
        limits.BasicLimitInformation.LimitFlags = 0x2000 | 0x400
        api.check(api.kernel.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)), "job limits")
        for number in (-10, -11, -12):
            duplicate = W.HANDLE()
            current = api.kernel.GetCurrentProcess()
            api.check(api.kernel.DuplicateHandle(current, api.kernel.GetStdHandle(number & 0xFFFFFFFF),
                                                 current, C.byref(duplicate), 0, True, 2), "duplicate standard handle")
            handles.append(duplicate)
        handles_array = (W.HANDLE * 3)(*[h.value for h in handles])
        job_array = (W.HANDLE * 1)(job)
        size = C.c_size_t()
        api.kernel.InitializeProcThreadAttributeList(None, 2, 0, C.byref(size))
        attr = C.create_string_buffer(size.value)
        api.check(api.kernel.InitializeProcThreadAttributeList(attr, 2, 0, C.byref(size)), "initialize process attributes")
        for key, value in ((0x20002, handles_array), (0x2000D, job_array)):
            api.check(api.kernel.UpdateProcThreadAttribute(attr, 0, key, C.byref(value), C.sizeof(value), None, None), "process attribute")
        startup = STARTUPINFOEX()
        startup.StartupInfo.cb = C.sizeof(startup)
        startup.StartupInfo.dwFlags = 0x101
        startup.StartupInfo.wShowWindow = 0
        startup.StartupInfo.lpDesktop = desktop
        startup.StartupInfo.hStdInput, startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = handles
        startup.lpAttributeList = C.cast(attr, C.c_void_p)
        env = dict(os.environ)
        env.pop("REQFLOW_COMMAND", None)
        env.update(TEMP=str(scratch), TMP=str(scratch), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        env_block = C.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in sorted(env.items(), key=lambda pair: pair[0].upper())) + "\0\0")
        shell = str(Path(os.environ["SystemRoot"], "System32", "cmd.exe"))
        cmdline = C.create_unicode_buffer(subprocess.list2cmdline([shell]) + ' /d /s /c "chcp 65001 >nul 2>nul & ' + command + '"')
        flags = 0x80000 | 0x400 | 0x10 | 4
        api.check(api.advapi.CreateProcessAsUserW(token, shell, cmdline, None, None, True, flags, env_block,
                                                os.getcwd(), C.byref(startup), C.byref(info)), "create restricted command")
        api.check(api.kernel.ResumeThread(info.hThread) != 0xFFFFFFFF, "resume sandbox command")
        if api.kernel.WaitForSingleObject(info.hProcess, 0xFFFFFFFF) != 0:
            raise C.WinError(C.get_last_error(), "wait for sandbox command")
        code = W.DWORD()
        api.check(api.kernel.GetExitCodeProcess(info.hProcess, C.byref(code)), "sandbox exit code")
        return code.value
    finally:
        if job:
            # Kill descendants even when the shell already exited.
            api.kernel.TerminateJobObject(job, 1)
        for handle in (info.hThread, info.hProcess, job, *handles):
            if handle:
                api.kernel.CloseHandle(handle)
        if attr:
            api.kernel.DeleteProcThreadAttributeList(attr)


def _logon_groups(api, token):
    size = W.DWORD()
    api.advapi.GetTokenInformation(token, 2, None, 0, C.byref(size))
    buffer = C.create_string_buffer(size.value)
    api.check(api.advapi.GetTokenInformation(token, 2, buffer, size, C.byref(size)), "token groups")
    count = C.cast(buffer, C.POINTER(W.DWORD))[0]
    offset = (C.sizeof(W.DWORD) + C.alignment(SID_AND_ATTRIBUTES) - 1) & ~(C.alignment(SID_AND_ATTRIBUTES) - 1)
    groups = set()
    for i in range(count):
        entry = SID_AND_ATTRIBUTES.from_buffer(buffer, offset + i * C.sizeof(SID_AND_ATTRIBUTES))
        if entry.Attributes & 0xC0000000 == 0xC0000000:
            text = W.LPWSTR()
            api.check(api.advapi.ConvertSidToStringSidW(entry.Sid, C.byref(text)), "logon SID text")
            try:
                groups.add(text.value)
            finally:
                api.kernel.LocalFree(C.cast(text, C.c_void_p))
    return groups


@contextmanager
def _restricted_token(api, capability, logon):
    base, token = W.HANDLE(), W.HANDLE()
    extra_logons = []
    try:
        api.check(api.advapi.OpenProcessToken(api.kernel.GetCurrentProcess(), 0x18B, C.byref(base)), "broker token")
        entries = [SID_AND_ATTRIBUTES(capability, 0), SID_AND_ATTRIBUTES(logon, 0)]
        world = C.c_void_p()
        api.check(api.advapi.ConvertStringSidToSidW("S-1-1-0", C.byref(world)), "world SID")
        extra_logons.append(world)
        entries.append(SID_AND_ATTRIBUTES(world, 0))
        restrictions = (SID_AND_ATTRIBUTES * len(entries))(*entries)
        # The platform's Everyone SID is needed by CRT/device initialization,
        # matching Codex's legacy restricted-token backend. Shared directories
        # with Everyone-write ACLs require explicit deny-write carveouts.
        api.check(api.advapi.CreateRestrictedToken(base, 0xD, 0, None, 0, None, len(entries), restrictions,
                                                  C.byref(token)), "create restricted token")
        acl = C.c_void_p()
        user_size = W.DWORD()
        api.advapi.GetTokenInformation(base, 1, None, 0, C.byref(user_size))
        user_info = C.create_string_buffer(user_size.value)
        api.check(api.advapi.GetTokenInformation(base, 1, user_info, user_size, C.byref(user_size)), "token user")
        user_sid = C.cast(user_info, C.POINTER(C.c_void_p))[0]
        system_sid = C.c_void_p()
        api.check(api.advapi.ConvertStringSidToSidW("S-1-5-18", C.byref(system_sid)), "system SID")
        extra_logons.append(system_sid)
        defaults = (EXPLICIT_ACCESS * 4)(*[
            EXPLICIT_ACCESS(0x10000000, 1, 0, TRUSTEE(None, 0, 0, 1, ptr))
            for ptr in (capability, logon, user_sid, system_sid)
        ])
        error = api.advapi.SetEntriesInAclW(4, defaults, None, C.byref(acl))
        if error:
            raise C.WinError(error, "token default ACL")
        try:
            api.check(api.advapi.SetTokenInformation(token, 6, C.byref(acl), C.sizeof(acl)), "token default ACL")
        finally:
            api.kernel.LocalFree(acl)
        yield token
    finally:
        for handle in (token, base):
            if handle:
                api.kernel.CloseHandle(handle)
        for ptr in extra_logons:
            api.kernel.LocalFree(ptr)


def _relay(path, fd, stop):
    with open(path, "rb", buffering=0) as stream:
        while True:
            chunk = stream.read(65536)
            if chunk:
                os.write(fd, chunk)
            elif stop.is_set():
                break
            else:
                stop.wait(0.02)


@contextmanager
def _private_desktop(api, capability, logon):
    name = "ReqflowSandbox-" + uuid.uuid4().hex
    descriptor = C.c_void_p()
    sddl = f"D:P(A;;GA;;;OW)(A;;GA;;;{capability})(A;;GA;;;{logon})"
    api.check(api.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, C.byref(descriptor), None), "private desktop ACL")
    attributes = SECURITY_ATTRIBUTES(C.sizeof(SECURITY_ATTRIBUTES), descriptor, False)
    desktop = None
    try:
        desktop = api.check(api.user.CreateDesktopW(name, None, None, 0, 0xF01FF, C.byref(attributes)), "private desktop")
        yield name
    finally:
        if desktop:
            api.user.CloseDesktop(desktop)
        api.kernel.LocalFree(descriptor)


def _broker(request):
    import msvcrt

    api = WindowsApi()
    api.kernel.SetErrorMode(0x1 | 0x2 | 0x8000)
    scratch = Path(request["scratch"])
    for fd, name, flags in ((0, os.devnull, os.O_RDONLY), (1, str(scratch / "stdout"), os.O_WRONLY | os.O_APPEND),
                            (2, str(scratch / "stderr"), os.O_WRONLY | os.O_APPEND)):
        handle = os.open(name, flags | os.O_BINARY)
        os.dup2(handle, fd)
        os.close(handle)
        api.check(api.kernel.SetStdHandle((-10 - fd) & 0xFFFFFFFF, msvcrt.get_osfhandle(fd)), "broker standard handle")
    current = W.HANDLE()
    api.check(api.advapi.OpenProcessToken(api.kernel.GetCurrentProcess(), 8, C.byref(current)), "broker identity")
    try:
        groups = list(_logon_groups(api, current))
    finally:
        api.kernel.CloseHandle(current)
    pending = scratch / "ready.tmp"
    pending.write_text(json.dumps(groups), encoding="utf-8")
    pending.replace(scratch / "ready")
    deadline = time.monotonic() + 45
    while not (scratch / "go").exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("sandbox policy handshake timed out; no command ran")
        time.sleep(0.02)
    capability, logon = C.c_void_p(), C.c_void_p()
    api.check(api.advapi.ConvertStringSidToSidW(request["capability"], C.byref(capability)), "capability SID")
    unique_groups = set(groups) - set(request["parent_logons"])
    if len(unique_groups) != 1:
        raise RuntimeError("broker logon is not isolated")
    logon_text = unique_groups.pop()
    api.check(api.advapi.ConvertStringSidToSidW(logon_text, C.byref(logon)), "broker logon SID")
    try:
        with _restricted_token(api, capability, logon) as token, _private_desktop(api, request["capability"], logon_text) as desktop:
            return _launch(api, token, request["policy"], request["command"], scratch, desktop)
    finally:
        api.kernel.LocalFree(capability)
        api.kernel.LocalFree(logon)


def _start_broker(api, request, scratch, job):
    request = {**request, "broker": True, "scratch": str(scratch)}
    payload = scratch / "request.json"
    payload.write_text(json.dumps(request), encoding="utf-8")
    interpreter = getattr(sys, "_base_executable", sys.executable)
    cmdline = C.create_unicode_buffer(subprocess.list2cmdline([interpreter, "-I", str(Path(__file__).resolve()), "--broker", str(payload)]))
    startup, info = STARTUPINFOEX(), PROCESS_INFORMATION()
    startup.StartupInfo.cb = C.sizeof(STARTUPINFO)
    api.check(api.advapi.CreateProcessWithLogonW("ReqflowSandbox", ".", uuid.uuid4().hex, 2,
              interpreter, cmdline, 0x400 | 0x08000000 | 4, None, os.getcwd(), C.byref(startup), C.byref(info)), "start isolated broker")
    try:
        api.check(api.kernel.AssignProcessToJobObject(job, info.hProcess), "contain broker process tree")
        api.check(api.kernel.ResumeThread(info.hThread) != 0xFFFFFFFF, "start broker")
        return info.hProcess
    except BaseException:
        api.kernel.TerminateJobObject(job, 125)
        api.kernel.CloseHandle(info.hProcess)
        raise
    finally:
        api.kernel.CloseHandle(info.hThread)


def _state_dir():
    return Path(tempfile.gettempdir(), "reqflow-sandbox-state")


def _birth(api, process):
    times = [W.FILETIME() for _ in range(4)]
    api.check(api.kernel.GetProcessTimes(process, *[C.byref(value) for value in times]), "sandbox process identity")
    return times[0].dwLowDateTime | times[0].dwHighDateTime << 32


def _save_journal(path, data):
    pending = path.with_suffix(".tmp")
    with open(pending, "w", encoding="utf-8") as stream:
        json.dump(data, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, path)


def _cleanup_acl(api, touched, capability, logon):
    failures = []
    with api.acl_lock():
        for path, principal in reversed(touched):
            if Path(path).exists():
                try:
                    api.acl(path, logon if principal == "logon" else capability, mode=4)
                except OSError as error:
                    failures.append(str(error))
    if failures:
        raise RuntimeError("sandbox ACL cleanup failed: " + "; ".join(failures))


def recover_stale(api):
    directory = _state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with api.acl_lock():
        for path in directory.glob("run-*.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            process = api.kernel.OpenProcess(0x1000, False, data["pid"])
            if process:
                try:
                    code = W.DWORD()
                    api.check(api.kernel.GetExitCodeProcess(process, C.byref(code)), "abandoned sandbox status")
                    if _birth(api, process) == data["birth"] and code.value == 259:
                        continue
                finally:
                    api.kernel.CloseHandle(process)
            elif C.get_last_error() not in (87, 1168):
                raise C.WinError(C.get_last_error(), "cannot verify abandoned sandbox owner")
            capability, logon = C.c_void_p(), C.c_void_p()
            try:
                api.check(api.advapi.ConvertStringSidToSidW(data["capability"], C.byref(capability)), "abandoned capability")
                api.check(api.advapi.ConvertStringSidToSidW(data["logon"], C.byref(logon)), "abandoned logon")
                _cleanup_acl(api, data["touched"], capability, logon)
                scratch = Path(data["scratch"])
                if scratch.exists() and scratch.name.startswith("reqflow-sandbox-") and scratch.parent.resolve() == Path(tempfile.gettempdir()).resolve():
                    shutil.rmtree(scratch, ignore_errors=False)
                path.unlink()
            finally:
                if capability:
                    api.kernel.LocalFree(capability)
                if logon:
                    api.kernel.LocalFree(logon)


def run(policy, command):
    api = WindowsApi()
    recover_stale(api)
    sid = C.c_void_p()
    numbers = [int.from_bytes(os.urandom(4), "little") for _ in range(4)]
    sid_text = "S-1-5-21-" + "-".join(map(str, numbers))
    api.check(api.advapi.ConvertStringSidToSidW(sid_text, C.byref(sid)), "launch SID")
    logon = C.c_void_p()
    current = W.HANDLE()
    api.check(api.advapi.OpenProcessToken(api.kernel.GetCurrentProcess(), 8, C.byref(current)), "parent token")
    try:
        original_groups = _logon_groups(api, current)
    finally:
        api.kernel.CloseHandle(current)
    touched = []
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sandbox_windows_network import block_network
    job = api.check(api.kernel.CreateJobObjectW(None, None), "broker Job Object")
    limits = EXTENDED_LIMITS()
    limits.BasicLimitInformation.LimitFlags = 0x2000
    api.check(api.kernel.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)), "broker job lifetime")
    process = None
    journal = _state_dir() / ("run-" + uuid.uuid4().hex + ".json")
    try:
        with tempfile.TemporaryDirectory(prefix="reqflow-sandbox-") as directory:
            scratch = Path(directory)
            for name in ("stdout", "stderr"):
                (scratch / name).touch()
            stop = threading.Event()
            relays = [threading.Thread(target=_relay, args=(scratch / name, fd, stop), daemon=True)
                      for fd, name in ((1, "stdout"), (2, "stderr"))]
            for thread in relays:
                thread.start()
            try:
                process = _start_broker(api, {"policy": policy, "command": command, "capability": sid_text,
                                              "parent_logons": list(original_groups)}, scratch, job)
                deadline = time.monotonic() + 30
                while not (scratch / "ready").exists():
                    if api.kernel.WaitForSingleObject(process, 20) == 0 or time.monotonic() > deadline:
                        raise RuntimeError("isolated broker did not report its identity; no command ran")
                groups = set(json.loads((scratch / "ready").read_text(encoding="utf-8"))) - original_groups
                if len(groups) != 1:
                    raise RuntimeError("Windows did not create an isolated logon SID")
                logon_text = groups.pop()
                api.check(api.advapi.ConvertStringSidToSidW(logon_text, C.byref(logon)), "logon SID")
                data = {"pid": os.getpid(), "birth": _birth(api, api.kernel.GetCurrentProcess()),
                        "capability": sid_text, "logon": logon_text, "scratch": str(scratch), "touched": touched}
                with block_network(api, logon_text, sid_text, policy["network_access"]):
                    try:
                        _prepare_acl(api, sid, logon, policy, scratch, touched, lambda: _save_journal(journal, data))
                        (scratch / "go").touch()
                        api.kernel.WaitForSingleObject(process, 0xFFFFFFFF)
                        code = W.DWORD()
                        api.check(api.kernel.GetExitCodeProcess(process, C.byref(code)), "broker exit")
                        return code.value
                    finally:
                        api.kernel.TerminateJobObject(job, 125)
                        api.kernel.WaitForSingleObject(process, 5000)
            finally:
                api.kernel.TerminateJobObject(job, 125)
                if process:
                    api.kernel.WaitForSingleObject(process, 5000)
                stop.set()
                for thread in relays:
                    thread.join(timeout=2)
                _cleanup_acl(api, touched, sid, logon)
                journal.unlink(missing_ok=True)
    finally:
        if process:
            api.kernel.CloseHandle(process)
        api.kernel.CloseHandle(job)
        api.kernel.LocalFree(sid)
        if logon:
            api.kernel.LocalFree(logon)


if __name__ == "__main__":
    try:
        request = (json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")) if sys.argv[1] == "--broker"
                   else json.loads(base64.urlsafe_b64decode(sys.argv[1]).decode("utf-8")))
        if request.get("broker"):
            raise SystemExit(_broker(request))
        command = os.environ.get("REQFLOW_COMMAND", request["command"])
        raise SystemExit(run(request["policy"], command))
    except (OSError, RuntimeError, ValueError) as error:
        print(f"[sandbox] Refused to run without isolation: {error}", file=sys.stderr)
        raise SystemExit(125) from None
