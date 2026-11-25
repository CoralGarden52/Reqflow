"""POSIX sandbox broker, intentionally independent of package imports."""
from __future__ import annotations

import base64
import ctypes as C
import ctypes.util
import errno
import json
import os
import subprocess
import sys
import tempfile


class Comparison(C.Structure):
    _fields_ = [("arg", C.c_uint), ("op", C.c_int), ("mask", C.c_uint64), ("value", C.c_uint64)]


def _seccomp_fd():
    library = ctypes.util.find_library("seccomp")
    if not library:
        raise RuntimeError("libseccomp is required; refusing to execute without syscall isolation")
    lib = C.CDLL(library, use_errno=True)
    lib.seccomp_init.argtypes, lib.seccomp_init.restype = [C.c_uint32], C.c_void_p
    lib.seccomp_release.argtypes = [C.c_void_p]
    lib.seccomp_syscall_resolve_name.argtypes = [C.c_char_p]
    lib.seccomp_rule_add.argtypes = [C.c_void_p, C.c_uint32, C.c_int, C.c_uint]
    lib.seccomp_rule_add_array.argtypes = [C.c_void_p, C.c_uint32, C.c_int, C.c_uint, C.POINTER(Comparison)]
    lib.seccomp_export_bpf.argtypes = [C.c_void_p, C.c_int]
    ctx = lib.seccomp_init(0x7FFF0000)
    if not ctx:
        raise OSError("cannot initialize seccomp")
    fd = None
    try:
        denied = ("mount", "umount2", "unshare", "setns", "pivot_root", "chroot", "ptrace",
                  "process_vm_readv", "process_vm_writev", "bpf", "kexec_load", "kexec_file_load",
                  "open_by_handle_at", "init_module", "finit_module", "delete_module", "keyctl",
                  "add_key", "request_key", "perf_event_open", "userfaultfd", "io_uring_setup")
        for name in (*denied, "clone3"):
            number = lib.seccomp_syscall_resolve_name(name.encode("ascii"))
            if number >= 0:
                result = lib.seccomp_rule_add(ctx, 0x50000 | (errno.ENOSYS if name == "clone3" else errno.EPERM), number, 0)
                if result < 0:
                    raise OSError(-result, f"cannot restrict syscall {name}")
        clone = lib.seccomp_syscall_resolve_name(b"clone")
        if clone >= 0:
            for flag in (0x20000, 0x2000000, 0x4000000, 0x8000000, 0x10000000, 0x20000000, 0x40000000):
                cmp = Comparison(0, 7, flag, flag)
                result = lib.seccomp_rule_add_array(ctx, 0x50000 | errno.EPERM, clone, 1, C.byref(cmp))
                if result < 0:
                    raise OSError(-result, "cannot restrict namespace creation")
        fd = os.memfd_create("reqflow-seccomp", 0)
        result = lib.seccomp_export_bpf(ctx, fd)
        if result < 0:
            raise OSError(-result, "cannot export seccomp filter")
        os.lseek(fd, 0, os.SEEK_SET)
        return fd
    except BaseException:
        if fd is not None:
            os.close(fd)
        raise
    finally:
        lib.seccomp_release(ctx)


def run(request):
    fd = None
    try:
        with tempfile.TemporaryDirectory(prefix="reqflow-sandbox-") as scratch:
            # Seatbelt matches canonical paths; macOS /var is a /private alias.
            scratch = os.path.realpath(scratch)
            argv = request["argv"]
            env = {**os.environ, "TMPDIR": scratch, "TMP": scratch, "TEMP": scratch}
            if request["platform"] == "darwin":
                argv = argv[:-3] + ["-D", f"SCRATCH_ROOT={scratch}"] + argv[-3:]
            else:
                fd = _seccomp_fd()
                libc = C.CDLL(None, use_errno=True)
                libc.prctl.argtypes = [C.c_int, C.c_ulong, C.c_ulong, C.c_ulong, C.c_ulong]
                if libc.prctl(38, 1, 0, 0, 0) != 0:
                    raise OSError(C.get_errno(), "cannot enable no_new_privs")
                split = argv.index("--")
                argv = argv[:split] + ["--bind", scratch, scratch, "--seccomp", str(fd)] + argv[split:]
            child = subprocess.Popen(argv, env=env, pass_fds=() if fd is None else (fd,))
            try:
                return child.wait()
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
    finally:
        if fd is not None:
            os.close(fd)


if __name__ == "__main__":
    try:
        request = json.loads(base64.urlsafe_b64decode(sys.argv[1]).decode("utf-8"))
        raise SystemExit(run(request))
    except (OSError, RuntimeError, ValueError) as error:
        print(f"[sandbox] Refused to run without isolation: {error}", file=sys.stderr)
        raise SystemExit(125) from None
