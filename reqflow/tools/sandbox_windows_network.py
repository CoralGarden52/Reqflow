"""Per-logon WFP network policy; never substitutes proxy variables for a firewall."""
from __future__ import annotations

import ctypes as C
import uuid
from contextlib import contextmanager
from ctypes import wintypes as W


class GUID(C.Structure):
    _fields_ = [("data", C.c_ubyte * 16)]

    @classmethod
    def parse(cls, value):
        return cls((C.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le))


class DISPLAY(C.Structure):
    _fields_ = [("name", W.LPWSTR), ("description", W.LPWSTR)]


class BLOB(C.Structure):
    _fields_ = [("size", W.DWORD), ("data", C.c_void_p)]


class VALUE_DATA(C.Union):
    _fields_ = [("pointer", C.c_void_p), ("uint8", C.c_ubyte), ("padding", C.c_uint64)]


class VALUE(C.Structure):
    _fields_ = [("type", W.DWORD), ("data", VALUE_DATA)]


class CONDITION(C.Structure):
    _fields_ = [("key", GUID), ("match", W.DWORD), ("value", VALUE)]


class ACTION(C.Structure):
    _fields_ = [("type", W.DWORD), ("key", GUID)]


class CONTEXT(C.Union):
    _fields_ = [("raw", C.c_uint64), ("provider", GUID)]


class FILTER(C.Structure):
    _fields_ = [("key", GUID), ("display", DISPLAY), ("flags", W.DWORD),
                ("provider", C.c_void_p), ("provider_data", BLOB), ("layer", GUID),
                ("sublayer", GUID), ("weight", VALUE), ("condition_count", W.DWORD),
                ("conditions", C.POINTER(CONDITION)), ("action", ACTION), ("context", CONTEXT),
                ("reserved", C.c_void_p), ("id", C.c_uint64), ("effective_weight", VALUE)]


class SESSION(C.Structure):
    _fields_ = [("key", GUID), ("display", DISPLAY), ("flags", W.DWORD),
                ("timeout", W.DWORD), ("pid", W.DWORD), ("sid", C.c_void_p),
                ("username", W.LPWSTR), ("kernel_mode", W.BOOL)]


# Microsoft SDK fwpmu.h identifiers, shared by Codex's WFP backend.
ALE_USER_ID = "af043a0a-b34d-4f86-979c-c90371af6e66"
LAYERS = (
    "c38d57d1-05a7-4c33-904f-7fbceee60e82",  # AUTH_CONNECT v4
    "4a72393b-319f-44bc-84c3-ba54dcb3b6b4",  # AUTH_CONNECT v6
    "e1cd9fe7-f4b5-4273-96c0-592e487b8650",  # AUTH_RECV_ACCEPT v4
    "a3b42c97-9f04-4672-b87e-cee9c483257f",  # AUTH_RECV_ACCEPT v6
)


@contextmanager
def block_network(api, logon_sid, capability_sid, enabled):
    if enabled:
        yield
        return
    wfp = C.WinDLL("fwpuclnt", use_last_error=True)
    api._bind(wfp, "FwpmEngineOpen0", W.DWORD,
              [W.LPCWSTR, W.UINT, C.c_void_p, C.POINTER(SESSION), C.POINTER(W.HANDLE)])
    api._bind(wfp, "FwpmEngineClose0", W.DWORD, [W.HANDLE])
    api._bind(wfp, "FwpmFilterAdd0", W.DWORD,
              [W.HANDLE, C.POINTER(FILTER), C.c_void_p, C.POINTER(C.c_uint64)])
    api._bind(api.advapi, "GetSecurityDescriptorLength", W.DWORD, [C.c_void_p])
    session = SESSION()
    session.display.name = "Reqflow sandbox network isolation"
    session.flags, session.timeout = 1, 5000  # Dynamic: no persistent/global firewall edits.
    engine, descriptor = W.HANDLE(), C.c_void_p()
    try:
        error = wfp.FwpmEngineOpen0(None, 10, None, C.byref(session), C.byref(engine))
        if error:
            raise OSError(error, "cannot open Windows Filtering Platform")
        sddl = f"D:(A;;0x1;;;{logon_sid})(A;;0x1;;;{capability_sid})"
        api.check(api.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, C.byref(descriptor), None), "network identity descriptor")
        blob = BLOB(api.advapi.GetSecurityDescriptorLength(descriptor), descriptor)
        condition = CONDITION(GUID.parse(ALE_USER_ID), 0, VALUE(14, VALUE_DATA(pointer=C.addressof(blob))))
        for layer in LAYERS:
            rule = FILTER()
            rule.display.name = "Reqflow isolated logon: deny network"
            rule.layer = GUID.parse(layer)
            rule.sublayer = GUID.parse("eebecc03-ced4-4380-819a-2734397b2b74")
            rule.weight = VALUE(1, VALUE_DATA(uint8=15))
            rule.condition_count, rule.conditions = 1, C.pointer(condition)
            rule.action.type = 0x1001  # FWP_ACTION_BLOCK
            identifier = C.c_uint64()
            error = wfp.FwpmFilterAdd0(engine, C.byref(rule), None, C.byref(identifier))
            if error:
                raise OSError(error, "Windows network isolation requires WFP filter permissions; "
                              "no command ran. Use a provisioned/elevated broker or explicitly "
                              "enable sandbox_network_access if network access is acceptable")
        yield
    finally:
        if engine:
            wfp.FwpmEngineClose0(engine)
        if descriptor:
            api.kernel.LocalFree(descriptor)
