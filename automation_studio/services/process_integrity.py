from __future__ import annotations

"""Windows process-integrity facts for real-input privilege parity.

This module is deliberately read-only. It never elevates Koyori, launches a
replacement process, changes a token, or grants execution authority.  Its only
job is to expose the Windows integrity boundary that can make a technically
valid input transport or global command appear to fail when the target process
runs at a higher integrity level than the Koyori process issuing the action.
"""

from dataclasses import dataclass, asdict
import os
import platform
from typing import Any, Callable


PROCESS_INTEGRITY_SCHEMA = "windows_process_integrity_v0_1"
PROCESS_INTEGRITY_PARITY_SCHEMA = "windows_process_integrity_parity_v0_1"

PARITY_COMPATIBLE = "COMPATIBLE"
PARITY_TARGET_HIGHER = "PRIVILEGE_LEVEL_MISMATCH"
PARITY_UNKNOWN = "UNKNOWN"
PARITY_UNSUPPORTED = "UNSUPPORTED"

# Windows mandatory-integrity RID bands.
SECURITY_MANDATORY_UNTRUSTED_RID = 0x0000
SECURITY_MANDATORY_LOW_RID = 0x1000
SECURITY_MANDATORY_MEDIUM_RID = 0x2000
SECURITY_MANDATORY_MEDIUM_PLUS_RID = 0x2100
SECURITY_MANDATORY_HIGH_RID = 0x3000
SECURITY_MANDATORY_SYSTEM_RID = 0x4000
SECURITY_MANDATORY_PROTECTED_PROCESS_RID = 0x5000


@dataclass(frozen=True)
class ProcessIntegritySnapshot:
    process_id: int
    supported: bool
    probe_ok: bool
    integrity_rid: int = 0
    integrity_name: str = "unknown"
    elevated: bool = False
    error: str = ""
    win32_error: int = 0
    schema: str = PROCESS_INTEGRITY_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def integrity_name_from_rid(rid: int) -> str:
    value = max(0, int(rid or 0))
    if value >= SECURITY_MANDATORY_PROTECTED_PROCESS_RID:
        return "protected"
    if value >= SECURITY_MANDATORY_SYSTEM_RID:
        return "system"
    if value >= SECURITY_MANDATORY_HIGH_RID:
        return "high"
    if value >= SECURITY_MANDATORY_MEDIUM_PLUS_RID:
        return "medium_plus"
    if value >= SECURITY_MANDATORY_MEDIUM_RID:
        return "medium"
    if value >= SECURITY_MANDATORY_LOW_RID:
        return "low"
    return "untrusted"


def _windows_integrity_rid(process_id: int) -> tuple[int, str, int]:
    """Return (integrity_rid, error_text, win32_error) for one Windows PID."""

    import ctypes
    from ctypes import wintypes

    pid = int(process_id)
    if pid <= 0:
        return 0, "PROCESS_ID_INVALID", 0

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TOKEN_INTEGRITY_LEVEL = 25

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("Sid", wintypes.LPVOID),
            ("Attributes", wintypes.DWORD),
        ]

    class TOKEN_MANDATORY_LABEL(ctypes.Structure):
        _fields_ = [("Label", SID_AND_ATTRIBUTES)]

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.GetSidSubAuthorityCount.argtypes = [wintypes.LPVOID]
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthority.argtypes = [wintypes.LPVOID, wintypes.DWORD]
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

    process_handle = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION,
        False,
        pid,
    )
    if not process_handle:
        error = int(ctypes.get_last_error() or 0)
        return 0, "OPEN_PROCESS_FAILED", error

    token_handle = wintypes.HANDLE()
    try:
        if not advapi32.OpenProcessToken(
            process_handle,
            TOKEN_QUERY,
            ctypes.byref(token_handle),
        ):
            error = int(ctypes.get_last_error() or 0)
            return 0, "OPEN_PROCESS_TOKEN_FAILED", error

        try:
            needed = wintypes.DWORD(0)
            advapi32.GetTokenInformation(
                token_handle,
                TOKEN_INTEGRITY_LEVEL,
                None,
                0,
                ctypes.byref(needed),
            )
            if int(needed.value or 0) <= 0:
                error = int(ctypes.get_last_error() or 0)
                return 0, "TOKEN_INTEGRITY_SIZE_QUERY_FAILED", error

            buffer = ctypes.create_string_buffer(int(needed.value))
            if not advapi32.GetTokenInformation(
                token_handle,
                TOKEN_INTEGRITY_LEVEL,
                buffer,
                needed,
                ctypes.byref(needed),
            ):
                error = int(ctypes.get_last_error() or 0)
                return 0, "TOKEN_INTEGRITY_QUERY_FAILED", error

            mandatory = ctypes.cast(
                buffer,
                ctypes.POINTER(TOKEN_MANDATORY_LABEL),
            ).contents
            sid = mandatory.Label.Sid
            if not sid:
                return 0, "TOKEN_INTEGRITY_SID_MISSING", 0

            count_pointer = advapi32.GetSidSubAuthorityCount(sid)
            if not count_pointer:
                error = int(ctypes.get_last_error() or 0)
                return 0, "TOKEN_INTEGRITY_SUBAUTH_COUNT_FAILED", error
            count = int(count_pointer.contents.value)
            if count <= 0:
                return 0, "TOKEN_INTEGRITY_SUBAUTH_EMPTY", 0

            rid_pointer = advapi32.GetSidSubAuthority(sid, count - 1)
            if not rid_pointer:
                error = int(ctypes.get_last_error() or 0)
                return 0, "TOKEN_INTEGRITY_RID_FAILED", error
            return int(rid_pointer.contents.value), "", 0
        finally:
            if token_handle:
                kernel32.CloseHandle(token_handle)
    finally:
        kernel32.CloseHandle(process_handle)


def probe_process_integrity(
    process_id: int | None = None,
    *,
    platform_name: str | None = None,
) -> dict[str, Any]:
    pid = int(process_id if process_id is not None else os.getpid())
    effective_platform = str(platform_name or platform.system()).strip().casefold()
    if effective_platform != "windows":
        return ProcessIntegritySnapshot(
            process_id=pid,
            supported=False,
            probe_ok=False,
            error="PROCESS_INTEGRITY_UNSUPPORTED_PLATFORM",
        ).to_dict()

    try:
        rid, error, win32_error = _windows_integrity_rid(pid)
    except Exception as exc:
        return ProcessIntegritySnapshot(
            process_id=pid,
            supported=True,
            probe_ok=False,
            error=f"PROCESS_INTEGRITY_PROBE_EXCEPTION:{type(exc).__name__}:{exc}",
        ).to_dict()

    if error:
        return ProcessIntegritySnapshot(
            process_id=pid,
            supported=True,
            probe_ok=False,
            error=error,
            win32_error=int(win32_error or 0),
        ).to_dict()

    name = integrity_name_from_rid(rid)
    return ProcessIntegritySnapshot(
        process_id=pid,
        supported=True,
        probe_ok=True,
        integrity_rid=int(rid),
        integrity_name=name,
        elevated=int(rid) >= SECURITY_MANDATORY_HIGH_RID,
    ).to_dict()


def project_process_integrity_parity(
    target_process_id: int,
    *,
    host_process_id: int | None = None,
    probe: Callable[[int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare the issuing host process against one exact target PID.

    A higher target integrity level is a factual Windows boundary and is
    reported as PRIVILEGE_LEVEL_MISMATCH.  Unknown/unreadable integrity stays
    UNKNOWN rather than being guessed from process names or game identity.
    """

    target_pid = max(0, int(target_process_id or 0))
    host_pid = int(host_process_id if host_process_id is not None else os.getpid())
    reader = probe or (lambda pid: probe_process_integrity(pid))

    host = dict(reader(host_pid) or {})
    target = (
        dict(reader(target_pid) or {})
        if target_pid > 0
        else ProcessIntegritySnapshot(
            process_id=target_pid,
            supported=bool(host.get("supported", False)),
            probe_ok=False,
            error="TARGET_PROCESS_ID_MISSING",
        ).to_dict()
    )

    if not bool(host.get("supported", False)):
        status = PARITY_UNSUPPORTED
    elif not bool(host.get("probe_ok", False)) or not bool(target.get("probe_ok", False)):
        status = PARITY_UNKNOWN
    elif int(target.get("integrity_rid", 0) or 0) > int(host.get("integrity_rid", 0) or 0):
        status = PARITY_TARGET_HIGHER
    else:
        status = PARITY_COMPATIBLE

    mismatch = status == PARITY_TARGET_HIGHER
    return {
        "schema": PROCESS_INTEGRITY_PARITY_SCHEMA,
        "status": status,
        "compatible": status == PARITY_COMPATIBLE,
        "mismatch": mismatch,
        "host": host,
        "target": target,
        "target_process_id": target_pid,
        "input_may_be_blocked_by_windows_integrity": mismatch,
        "global_hotkey_may_be_blocked_by_windows_integrity": mismatch,
        "admin_launch_recommended": mismatch,
        "automatic_elevation_attempted": False,
        "game_specific_rule": False,
    }


__all__ = [
    "PARITY_COMPATIBLE",
    "PARITY_TARGET_HIGHER",
    "PARITY_UNKNOWN",
    "PARITY_UNSUPPORTED",
    "PROCESS_INTEGRITY_PARITY_SCHEMA",
    "PROCESS_INTEGRITY_SCHEMA",
    "ProcessIntegritySnapshot",
    "integrity_name_from_rid",
    "probe_process_integrity",
    "project_process_integrity_parity",
]
