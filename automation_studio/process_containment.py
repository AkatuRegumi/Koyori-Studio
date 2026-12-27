from __future__ import annotations

from dataclasses import dataclass
import subprocess
import sys
from typing import Any

PROCESS_CONTAINMENT_SCHEMA = "process_containment_v0_1"
PROCESS_CONTAINMENT_CONTRACT = (
    "child_process_bound_to_parent_lifetime_with_windows_kill_on_job_close_v0_1"
)
WINDOWS_KILL_ON_JOB_CLOSE = "windows_job_kill_on_close"
UNSUPPORTED_PLATFORM = "unsupported_platform_no_parent_death_contract"
WINDOWS_CREATE_NO_WINDOW = 0x08000000


class ProcessContainmentError(RuntimeError):
    pass


@dataclass
class ProcessContainmentLease:
    process_id: int
    mode: str
    enabled: bool
    platform_supported: bool
    _handle: int | None = None

    def close(self) -> None:
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        if not sys.platform.startswith("win"):
            return
        try:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
        except Exception:
            pass

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": PROCESS_CONTAINMENT_SCHEMA,
            "contract": PROCESS_CONTAINMENT_CONTRACT,
            "process_id": int(self.process_id),
            "mode": str(self.mode),
            "enabled": bool(self.enabled),
            "platform_supported": bool(self.platform_supported),
        }


def hidden_worker_creationflags() -> int:
    """Hide product-owned Python worker console windows on Windows only.

    Stdout/stderr pipes and process lifetime semantics are unchanged. Non-Windows
    callers receive zero, which is the normal subprocess default.
    """

    if not sys.platform.startswith("win"):
        return 0
    return int(getattr(subprocess, "CREATE_NO_WINDOW", WINDOWS_CREATE_NO_WINDOW))


def _terminate_process_best_effort(process: subprocess.Popen[Any]) -> None:
    try:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1.0)
            except Exception:
                if process.poll() is None:
                    process.kill()
                    try:
                        process.wait(timeout=1.0)
                    except Exception:
                        pass
    except Exception:
        pass


def _attach_windows_kill_on_close_job(process: subprocess.Popen[Any]) -> ProcessContainmentLease:
    import ctypes
    from ctypes import wintypes

    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JobObjectExtendedLimitInformation = 9

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        error = ctypes.get_last_error()
        raise ProcessContainmentError(f"WINDOWS_JOB_CREATE_FAILED:{error}")

    job_value = int(getattr(job, "value", job) or 0)
    try:
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            error = ctypes.get_last_error()
            raise ProcessContainmentError(f"WINDOWS_JOB_LIMIT_FAILED:{error}")

        process_handle_raw = getattr(process, "_handle", None)
        if process_handle_raw is None:
            raise ProcessContainmentError("WINDOWS_PROCESS_HANDLE_UNAVAILABLE")
        process_handle = wintypes.HANDLE(int(process_handle_raw))
        ok = kernel32.AssignProcessToJobObject(job, process_handle)
        if not ok:
            error = ctypes.get_last_error()
            raise ProcessContainmentError(f"WINDOWS_JOB_ASSIGN_FAILED:{error}")

        return ProcessContainmentLease(
            process_id=int(getattr(process, "pid", 0) or 0),
            mode=WINDOWS_KILL_ON_JOB_CLOSE,
            enabled=True,
            platform_supported=True,
            _handle=job_value,
        )
    except Exception:
        kernel32.CloseHandle(job)
        raise


def attach_process_to_parent_lifetime(
    process: subprocess.Popen[Any],
    *,
    required_on_windows: bool = True,
) -> ProcessContainmentLease:
    """Bind ``process`` to this Python process lifetime on supported Windows.

    Windows uses a dedicated Job Object with ``KILL_ON_JOB_CLOSE``. The parent
    keeps the job handle alive for exactly as long as it owns the child. If the
    parent terminates abruptly, the kernel closes that handle and terminates the
    child. No run state, authorization, HWND, or input ownership is persisted.

    Non-Windows platforms return an explicit unsupported lease because Phase 15C
    product crash containment targets the current Windows resident product path.
    """

    if not sys.platform.startswith("win"):
        return ProcessContainmentLease(
            process_id=int(getattr(process, "pid", 0) or 0),
            mode=UNSUPPORTED_PLATFORM,
            enabled=False,
            platform_supported=False,
        )

    try:
        return _attach_windows_kill_on_close_job(process)
    except Exception as exc:
        if required_on_windows:
            _terminate_process_best_effort(process)
            if isinstance(exc, ProcessContainmentError):
                raise
            raise ProcessContainmentError(f"WINDOWS_PROCESS_CONTAINMENT_FAILED:{exc}") from exc
        return ProcessContainmentLease(
            process_id=int(getattr(process, "pid", 0) or 0),
            mode="windows_job_attach_failed",
            enabled=False,
            platform_supported=True,
        )


__all__ = [
    "PROCESS_CONTAINMENT_SCHEMA",
    "PROCESS_CONTAINMENT_CONTRACT",
    "WINDOWS_KILL_ON_JOB_CLOSE",
    "UNSUPPORTED_PLATFORM",
    "WINDOWS_CREATE_NO_WINDOW",
    "ProcessContainmentError",
    "ProcessContainmentLease",
    "attach_process_to_parent_lifetime",
    "hidden_worker_creationflags",
]
