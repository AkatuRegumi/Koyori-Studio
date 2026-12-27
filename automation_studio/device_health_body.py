from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""RTU0 product-owned device telemetry and body-health assessment.

This module is deliberately read-only.  Sampling is driven by the already-existing
``ResidentProductProcess`` poll loop; there is no background thread, scheduler,
Runner, RuntimePlan, input, model lifecycle, or process-control authority here.

The product contract is:

    bounded device telemetry
      -> freshness/support-aware health assessment
      -> read-only Body-state projection + transition receipt

Any later admission/quiesce behavior must consume these facts through existing
product lifecycle/authority boundaries.  This module does not perform those side
effects itself.
"""

from dataclasses import dataclass, field, replace
from copy import deepcopy
import ctypes
from ctypes import wintypes
import json
import math
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence
import xml.etree.ElementTree as ET


DEVICE_TELEMETRY_PROVIDER_SCHEMA = "device_telemetry_provider_snapshot_v0_1"
DEVICE_TELEMETRY_SNAPSHOT_SCHEMA = "device_telemetry_snapshot_v0_1"
DEVICE_HEALTH_POLICY_SCHEMA = "device_health_policy_v0_1"
DEVICE_HEALTH_SNAPSHOT_SCHEMA = "device_health_body_snapshot_v0_1"
DEVICE_HEALTH_RECEIPT_SCHEMA = "device_health_transition_receipt_v0_1"
DEVICE_HEALTH_CONTRACT = (
    "product_owned_readonly_device_telemetry_gpu_cpu_ram_storage_process_support_freshness_generation_"
    "health_assessment_hysteresis_cooldown_transition_receipt_existing_resident_product_poll_loop_"
    "no_background_scheduler_no_runner_runtimeplan_input_model_lifecycle_process_kill_fan_voltage_power_control_v0_1"
)

SUPPORT_SUPPORTED = "SUPPORTED"
SUPPORT_UNSUPPORTED = "UNSUPPORTED"
SUPPORT_ERROR = "ERROR"
SUPPORT_STALE = "STALE"
SUPPORT_STATES = frozenset({SUPPORT_SUPPORTED, SUPPORT_UNSUPPORTED, SUPPORT_ERROR, SUPPORT_STALE})

PROVIDER_OK = "OK"
PROVIDER_UNSUPPORTED = "UNSUPPORTED"
PROVIDER_ERROR = "ERROR"
PROVIDER_STATES = frozenset({PROVIDER_OK, PROVIDER_UNSUPPORTED, PROVIDER_ERROR})

HEALTH_UNKNOWN = "UNKNOWN"
HEALTH_HEALTHY = "HEALTHY"
HEALTH_ELEVATED = "ELEVATED"
HEALTH_HOT = "HOT"
HEALTH_CRITICAL = "CRITICAL"
HEALTH_DEGRADED = "DEGRADED"
HEALTH_COOLDOWN = "COOLDOWN"
HEALTH_STATES = frozenset(
    {
        HEALTH_UNKNOWN,
        HEALTH_HEALTHY,
        HEALTH_ELEVATED,
        HEALTH_HOT,
        HEALTH_CRITICAL,
        HEALTH_DEGRADED,
        HEALTH_COOLDOWN,
    }
)

_COMPONENT_SEVERITY = {
    HEALTH_UNKNOWN: -1,
    HEALTH_HEALTHY: 0,
    HEALTH_ELEVATED: 1,
    HEALTH_DEGRADED: 2,
    HEALTH_HOT: 3,
    HEALTH_CRITICAL: 4,
}

DEFAULT_POLICY_RELATIVE_PATH = Path("config") / "device_health_policy.json"
DEFAULT_SAMPLE_INTERVAL_MS = 2_000
DEFAULT_STALE_AFTER_MS = 8_000
DEFAULT_COOLDOWN_MIN_MS = 15_000
DEFAULT_COOLDOWN_HEALTHY_SAMPLES = 3
DEFAULT_MAX_COMPONENTS = 32
DEFAULT_EVENT_HISTORY = 32
DEFAULT_EVENT_LOG_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_EVENT_LOG_ARCHIVE_COUNT = 2


class DeviceHealthError(ValueError):
    pass


class DeviceTelemetryProvider(Protocol):
    provider_id: str

    def sample(self, *, now_ms: int) -> Mapping[str, Any]: ...


def _now_ms() -> int:
    return int(time.time() * 1000)


def _text(value: Any, *, code: str, limit: int = 512, allow_empty: bool = False) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > limit or any(ord(ch) < 32 for ch in result):
        raise DeviceHealthError(code)
    return result


def _finite_float(value: Any, *, code: str) -> float:
    if isinstance(value, bool):
        raise DeviceHealthError(code)
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DeviceHealthError(code) from exc
    if not math.isfinite(number):
        raise DeviceHealthError(code)
    return number


def _positive_int(value: Any, *, code: str, minimum: int = 1, maximum: int = 86_400_000) -> int:
    if isinstance(value, bool):
        raise DeviceHealthError(code)
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise DeviceHealthError(code) from exc
    if number < minimum or number > maximum:
        raise DeviceHealthError(code)
    return number


def _metric(
    metric_id: str,
    *,
    value: Any = None,
    unit: str = "",
    support: str = SUPPORT_SUPPORTED,
    reason: str = "",
    source: str = "",
) -> dict[str, Any]:
    metric = _text(metric_id, code="RTU0_METRIC_ID_INVALID", limit=128)
    support_state = str(support or "").strip().upper()
    if support_state not in SUPPORT_STATES:
        raise DeviceHealthError("RTU0_METRIC_SUPPORT_INVALID")
    payload: dict[str, Any] = {
        "metric_id": metric,
        "support": support_state,
        "unit": str(unit or "")[:32],
        "reason": str(reason or "")[:512],
        "source": str(source or "")[:128],
    }
    if support_state == SUPPORT_SUPPORTED:
        if isinstance(value, (int, float, bool)):
            payload["value"] = value
        elif value is not None:
            payload["value"] = str(value)[:512]
        else:
            payload["support"] = SUPPORT_ERROR
            payload["reason"] = payload["reason"] or "RTU0_METRIC_VALUE_MISSING"
    return payload


def _component(
    component_id: str,
    component_kind: str,
    *,
    identity: Mapping[str, Any] | None = None,
    metrics: Sequence[Mapping[str, Any]] = (),
    support: str = SUPPORT_SUPPORTED,
    reason: str = "",
) -> dict[str, Any]:
    return {
        "component_id": _text(component_id, code="RTU0_COMPONENT_ID_INVALID", limit=256),
        "component_kind": _text(component_kind, code="RTU0_COMPONENT_KIND_INVALID", limit=64).upper(),
        "identity": dict(identity or {}),
        "support": str(support or SUPPORT_SUPPORTED).upper(),
        "reason": str(reason or "")[:512],
        "metrics": [dict(item) for item in metrics],
    }


@dataclass(frozen=True, slots=True)
class MetricHealthPolicy:
    elevated: float
    hot: float
    critical: float
    hysteresis: float = 0.0
    elevated_samples: int = 2
    hot_samples: int = 2
    critical_samples: int = 1

    def __post_init__(self) -> None:
        elevated = _finite_float(self.elevated, code="RTU0_POLICY_ELEVATED_INVALID")
        hot = _finite_float(self.hot, code="RTU0_POLICY_HOT_INVALID")
        critical = _finite_float(self.critical, code="RTU0_POLICY_CRITICAL_INVALID")
        hysteresis = _finite_float(self.hysteresis, code="RTU0_POLICY_HYSTERESIS_INVALID")
        if not elevated < hot < critical or hysteresis < 0:
            raise DeviceHealthError("RTU0_POLICY_THRESHOLD_ORDER_INVALID")
        _positive_int(self.elevated_samples, code="RTU0_POLICY_ELEVATED_SAMPLES_INVALID", maximum=120)
        _positive_int(self.hot_samples, code="RTU0_POLICY_HOT_SAMPLES_INVALID", maximum=120)
        _positive_int(self.critical_samples, code="RTU0_POLICY_CRITICAL_SAMPLES_INVALID", maximum=120)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "MetricHealthPolicy":
        if not isinstance(raw, Mapping):
            raise DeviceHealthError("RTU0_POLICY_METRIC_OBJECT_REQUIRED")
        return cls(
            elevated=_finite_float(raw.get("elevated"), code="RTU0_POLICY_ELEVATED_INVALID"),
            hot=_finite_float(raw.get("hot"), code="RTU0_POLICY_HOT_INVALID"),
            critical=_finite_float(raw.get("critical"), code="RTU0_POLICY_CRITICAL_INVALID"),
            hysteresis=_finite_float(raw.get("hysteresis", 0.0), code="RTU0_POLICY_HYSTERESIS_INVALID"),
            elevated_samples=_positive_int(raw.get("elevated_samples", 2), code="RTU0_POLICY_ELEVATED_SAMPLES_INVALID", maximum=120),
            hot_samples=_positive_int(raw.get("hot_samples", 2), code="RTU0_POLICY_HOT_SAMPLES_INVALID", maximum=120),
            critical_samples=_positive_int(raw.get("critical_samples", 1), code="RTU0_POLICY_CRITICAL_SAMPLES_INVALID", maximum=120),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "elevated": self.elevated,
            "hot": self.hot,
            "critical": self.critical,
            "hysteresis": self.hysteresis,
            "elevated_samples": self.elevated_samples,
            "hot_samples": self.hot_samples,
            "critical_samples": self.critical_samples,
        }


@dataclass(frozen=True, slots=True)
class DeviceHealthPolicy:
    sample_interval_ms: int = DEFAULT_SAMPLE_INTERVAL_MS
    stale_after_ms: int = DEFAULT_STALE_AFTER_MS
    cooldown_min_ms: int = DEFAULT_COOLDOWN_MIN_MS
    cooldown_healthy_samples: int = DEFAULT_COOLDOWN_HEALTHY_SAMPLES
    metrics: Mapping[str, MetricHealthPolicy] = field(default_factory=dict)
    component_overrides: Mapping[str, Mapping[str, MetricHealthPolicy]] = field(default_factory=dict)
    schema: str = DEVICE_HEALTH_POLICY_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != DEVICE_HEALTH_POLICY_SCHEMA:
            raise DeviceHealthError("RTU0_POLICY_SCHEMA_INVALID")
        _positive_int(self.sample_interval_ms, code="RTU0_SAMPLE_INTERVAL_INVALID", minimum=250, maximum=60_000)
        _positive_int(self.stale_after_ms, code="RTU0_STALE_AFTER_INVALID", minimum=self.sample_interval_ms, maximum=10 * 60_000)
        _positive_int(self.cooldown_min_ms, code="RTU0_COOLDOWN_MIN_INVALID", minimum=0, maximum=60 * 60_000)
        _positive_int(self.cooldown_healthy_samples, code="RTU0_COOLDOWN_SAMPLES_INVALID", maximum=120)
        for key, policy in self.metrics.items():
            _text(key, code="RTU0_POLICY_METRIC_KEY_INVALID", limit=192)
            if not isinstance(policy, MetricHealthPolicy):
                raise DeviceHealthError("RTU0_POLICY_METRIC_VALUE_INVALID")
        for component_id, overrides in self.component_overrides.items():
            _text(component_id, code="RTU0_POLICY_COMPONENT_KEY_INVALID", limit=256)
            if not isinstance(overrides, Mapping):
                raise DeviceHealthError("RTU0_POLICY_COMPONENT_OVERRIDE_INVALID")
            for metric_id, policy in overrides.items():
                _text(metric_id, code="RTU0_POLICY_METRIC_KEY_INVALID", limit=128)
                if not isinstance(policy, MetricHealthPolicy):
                    raise DeviceHealthError("RTU0_POLICY_METRIC_VALUE_INVALID")

    @classmethod
    def default(cls) -> "DeviceHealthPolicy":
        # Generic validated defaults.  They are intentionally keyed by component
        # kind/metric rather than vendor, card model, model size, benchmark, or task.
        return cls(
            metrics={
                "GPU.temperature_core_c": MetricHealthPolicy(75.0, 84.0, 92.0, hysteresis=3.0, elevated_samples=2, hot_samples=2, critical_samples=1),
                "GPU.temperature_memory_c": MetricHealthPolicy(90.0, 100.0, 108.0, hysteresis=4.0, elevated_samples=2, hot_samples=2, critical_samples=1),
                "GPU.vram_used_pct": MetricHealthPolicy(85.0, 93.0, 98.0, hysteresis=3.0, elevated_samples=2, hot_samples=2, critical_samples=2),
                "CPU.temperature_package_c": MetricHealthPolicy(80.0, 90.0, 100.0, hysteresis=4.0, elevated_samples=2, hot_samples=2, critical_samples=1),
                "MEMORY.used_pct": MetricHealthPolicy(80.0, 90.0, 97.0, hysteresis=3.0, elevated_samples=2, hot_samples=2, critical_samples=2),
                "STORAGE.used_pct": MetricHealthPolicy(85.0, 93.0, 98.0, hysteresis=2.0, elevated_samples=1, hot_samples=1, critical_samples=1),
            }
        )

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "DeviceHealthPolicy":
        if not isinstance(raw, Mapping):
            raise DeviceHealthError("RTU0_POLICY_OBJECT_REQUIRED")
        schema = str(raw.get("schema", DEVICE_HEALTH_POLICY_SCHEMA) or "")
        if schema != DEVICE_HEALTH_POLICY_SCHEMA:
            raise DeviceHealthError("RTU0_POLICY_SCHEMA_INVALID")
        defaults = cls.default()
        metric_raw = raw.get("metrics", {})
        if not isinstance(metric_raw, Mapping):
            raise DeviceHealthError("RTU0_POLICY_METRICS_OBJECT_REQUIRED")
        metrics = dict(defaults.metrics)
        for key, value in metric_raw.items():
            metrics[str(key)] = MetricHealthPolicy.from_mapping(value)
        overrides_raw = raw.get("component_overrides", {})
        if not isinstance(overrides_raw, Mapping):
            raise DeviceHealthError("RTU0_POLICY_COMPONENT_OVERRIDES_OBJECT_REQUIRED")
        component_overrides: dict[str, dict[str, MetricHealthPolicy]] = {}
        for component_id, items in overrides_raw.items():
            if not isinstance(items, Mapping):
                raise DeviceHealthError("RTU0_POLICY_COMPONENT_OVERRIDE_INVALID")
            component_overrides[str(component_id)] = {
                str(metric_id): MetricHealthPolicy.from_mapping(policy)
                for metric_id, policy in items.items()
            }
        return cls(
            sample_interval_ms=_positive_int(raw.get("sample_interval_ms", defaults.sample_interval_ms), code="RTU0_SAMPLE_INTERVAL_INVALID", minimum=250, maximum=60_000),
            stale_after_ms=_positive_int(raw.get("stale_after_ms", defaults.stale_after_ms), code="RTU0_STALE_AFTER_INVALID", minimum=250, maximum=10 * 60_000),
            cooldown_min_ms=_positive_int(raw.get("cooldown_min_ms", defaults.cooldown_min_ms), code="RTU0_COOLDOWN_MIN_INVALID", minimum=0, maximum=60 * 60_000),
            cooldown_healthy_samples=_positive_int(raw.get("cooldown_healthy_samples", defaults.cooldown_healthy_samples), code="RTU0_COOLDOWN_SAMPLES_INVALID", maximum=120),
            metrics=metrics,
            component_overrides=component_overrides,
        )

    @classmethod
    def from_file(cls, path: str | Path | None) -> "DeviceHealthPolicy":
        if path is None or not str(path):
            return cls.default()
        resolved = Path(path).expanduser().resolve(strict=False)
        try:
            raw = json.loads(resolved.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls.default()
        except Exception as exc:
            raise DeviceHealthError(f"RTU0_POLICY_READ_FAILED:{type(exc).__name__}:{exc}") from exc
        return cls.from_mapping(raw)

    def metric_policy(self, component_id: str, component_kind: str, metric_id: str) -> MetricHealthPolicy | None:
        override = self.component_overrides.get(component_id, {}).get(metric_id)
        if override is not None:
            return override
        return self.metrics.get(f"{component_kind}.{metric_id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "sample_interval_ms": self.sample_interval_ms,
            "stale_after_ms": self.stale_after_ms,
            "cooldown_min_ms": self.cooldown_min_ms,
            "cooldown_healthy_samples": self.cooldown_healthy_samples,
            "metrics": {key: value.to_dict() for key, value in sorted(self.metrics.items())},
            "component_override_count": len(self.component_overrides),
        }


class SystemDeviceTelemetryProvider:
    """Standard-library system/process telemetry with explicit unsupported fields."""

    provider_id = "system.standard_library"

    def __init__(self, roots: Sequence[str | Path], *, process_id: int | None = None) -> None:
        self._roots = tuple(Path(item).expanduser().resolve(strict=False) for item in roots)
        self._process_id = int(process_id or os.getpid())
        self._generation = 0
        self._previous_cpu: tuple[int, int] | None = None

    @staticmethod
    def _windows_memory() -> tuple[int, int, int] | None:
        if os.name != "nt":
            return None

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return int(status.ullTotalPhys), int(status.ullAvailPhys), int(status.ullAvailPageFile)

    @staticmethod
    def _posix_memory() -> tuple[int, int, int] | None:
        if os.name == "nt":
            return None
        try:
            if Path("/proc/meminfo").is_file():
                values: dict[str, int] = {}
                for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
                    if ":" not in line:
                        continue
                    key, raw = line.split(":", 1)
                    token = raw.strip().split()[0]
                    values[key] = int(token) * 1024
                total = int(values.get("MemTotal", 0))
                available = int(values.get("MemAvailable", values.get("MemFree", 0)))
                commit = max(0, int(values.get("CommitLimit", 0)) - int(values.get("Committed_AS", 0)))
                if total > 0:
                    return total, available, commit
            page_size = int(os.sysconf("SC_PAGE_SIZE"))
            total = int(os.sysconf("SC_PHYS_PAGES")) * page_size
            available = int(os.sysconf("SC_AVPHYS_PAGES")) * page_size
            if total > 0:
                return total, available, 0
        except Exception:
            return None
        return None

    @staticmethod
    def _filetime_value(value: Any) -> int:
        return (int(value.dwHighDateTime) << 32) | int(value.dwLowDateTime)

    def _windows_cpu_utilization(self) -> float | None:
        if os.name != "nt":
            return None
        idle = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        idle_v = self._filetime_value(idle)
        total_v = self._filetime_value(kernel) + self._filetime_value(user)
        current = (idle_v, total_v)
        previous = self._previous_cpu
        self._previous_cpu = current
        if previous is None:
            return None
        idle_delta = idle_v - previous[0]
        total_delta = total_v - previous[1]
        if total_delta <= 0:
            return None
        return max(0.0, min(100.0, (1.0 - idle_delta / total_delta) * 100.0))

    def _posix_cpu_utilization(self) -> float | None:
        if os.name == "nt" or not Path("/proc/stat").is_file():
            return None
        try:
            first = Path("/proc/stat").read_text(encoding="utf-8", errors="replace").splitlines()[0]
            parts = [int(item) for item in first.split()[1:]]
            idle_v = parts[3] + (parts[4] if len(parts) > 4 else 0)
            total_v = sum(parts)
        except Exception:
            return None
        current = (idle_v, total_v)
        previous = self._previous_cpu
        self._previous_cpu = current
        if previous is None:
            return None
        idle_delta = idle_v - previous[0]
        total_delta = total_v - previous[1]
        if total_delta <= 0:
            return None
        return max(0.0, min(100.0, (1.0 - idle_delta / total_delta) * 100.0))

    @observe_background_work('device_health_body.SystemDeviceTelemetryProvider._child_process_count', counter='process_enumeration_calls')
    def _child_process_count(self) -> int | None:
        if os.name == "nt":
            TH32CS_SNAPPROCESS = 0x00000002
            MAX_PATH = 260

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * MAX_PATH),
                ]

            kernel32 = ctypes.windll.kernel32
            create = kernel32.CreateToolhelp32Snapshot
            create.argtypes = [wintypes.DWORD, wintypes.DWORD]
            create.restype = wintypes.HANDLE
            first = kernel32.Process32FirstW
            first.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            first.restype = wintypes.BOOL
            next_entry = kernel32.Process32NextW
            next_entry.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            next_entry.restype = wintypes.BOOL
            close = kernel32.CloseHandle
            close.argtypes = [wintypes.HANDLE]
            close.restype = wintypes.BOOL
            handle = create(TH32CS_SNAPPROCESS, 0)
            invalid = ctypes.c_void_p(-1).value
            if handle in (None, 0, invalid):
                return None
            try:
                entry = PROCESSENTRY32W()
                entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                if not first(handle, ctypes.byref(entry)):
                    return None
                count = 0
                while True:
                    if int(entry.th32ParentProcessID) == self._process_id:
                        count += 1
                    if not next_entry(handle, ctypes.byref(entry)):
                        break
                return count
            finally:
                close(handle)
        proc_root = Path("/proc")
        if proc_root.is_dir():
            count = 0
            try:
                for item in proc_root.iterdir():
                    if not item.name.isdigit():
                        continue
                    try:
                        # /proc/<pid>/stat: pid (comm) state ppid ... ; comm may contain spaces.
                        stat = (item / "stat").read_text(encoding="utf-8", errors="replace")
                        close_paren = stat.rfind(")")
                        if close_paren < 0:
                            continue
                        fields = stat[close_paren + 2 :].split()
                        if len(fields) >= 2 and int(fields[1]) == self._process_id:
                            count += 1
                    except (OSError, ValueError):
                        continue
                return count
            except OSError:
                return None
        return None

    def _process_memory(self) -> tuple[int, int] | None:
        if self._process_id != os.getpid():
            return None
        if os.name == "nt":
            class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS_EX()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
            try:
                get_current_process = ctypes.windll.kernel32.GetCurrentProcess
                get_current_process.restype = wintypes.HANDLE
                get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
                get_memory.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD)
                get_memory.restype = wintypes.BOOL
                ok = get_memory(get_current_process(), ctypes.byref(counters), counters.cb)
                if ok:
                    return int(counters.WorkingSetSize), int(counters.PrivateUsage)
            except Exception:
                return None
            return None
        try:
            statm = Path("/proc/self/statm").read_text(encoding="ascii").split()
            page_size = int(os.sysconf("SC_PAGE_SIZE"))
            rss = int(statm[1]) * page_size
            virtual = int(statm[0]) * page_size
            return rss, virtual
        except Exception:
            return None

    @staticmethod
    @observe_background_work('device_health_body.SystemDeviceTelemetryProvider.storage_usage')
    def _storage_usage(root: Path):
        return shutil.disk_usage(root if root.exists() else root.parent)

    @observe_background_work('device_health_body.SystemDeviceTelemetryProvider.sample', counter='')
    def sample(self, *, now_ms: int) -> Mapping[str, Any]:
        self._generation += 1
        components: list[dict[str, Any]] = []

        cpu_util = self._windows_cpu_utilization() if os.name == "nt" else self._posix_cpu_utilization()
        cpu_metrics = [
            _metric(
                "utilization_pct",
                value=round(cpu_util, 3) if cpu_util is not None else None,
                unit="pct",
                support=SUPPORT_SUPPORTED if cpu_util is not None else SUPPORT_UNSUPPORTED,
                reason="" if cpu_util is not None else "RTU0_CPU_UTILIZATION_FIRST_SAMPLE_OR_UNAVAILABLE",
                source=self.provider_id,
            ),
            _metric(
                "temperature_package_c",
                unit="celsius",
                support=SUPPORT_UNSUPPORTED,
                reason="RTU0_CPU_PACKAGE_TEMPERATURE_PROVIDER_UNAVAILABLE",
                source=self.provider_id,
            ),
            _metric("logical_processor_count", value=int(os.cpu_count() or 0), unit="count", source=self.provider_id),
        ]
        components.append(
            _component(
                "cpu:system",
                "CPU",
                identity={"architecture": platform.machine(), "processor": platform.processor()[:256]},
                metrics=cpu_metrics,
            )
        )

        memory = self._windows_memory() or self._posix_memory()
        if memory is not None:
            total, available, commit_or_headroom = memory
            used = max(0, total - available)
            used_pct = (used / total * 100.0) if total else 0.0
            components.append(
                _component(
                    "memory:physical",
                    "MEMORY",
                    metrics=(
                        _metric("total_bytes", value=total, unit="bytes", source=self.provider_id),
                        _metric("available_bytes", value=available, unit="bytes", source=self.provider_id),
                        _metric("used_bytes", value=used, unit="bytes", source=self.provider_id),
                        _metric("used_pct", value=round(used_pct, 3), unit="pct", source=self.provider_id),
                        _metric("commit_or_pagefile_headroom_bytes", value=max(0, commit_or_headroom), unit="bytes", source=self.provider_id),
                    ),
                )
            )
        else:
            components.append(
                _component(
                    "memory:physical",
                    "MEMORY",
                    support=SUPPORT_ERROR,
                    reason="RTU0_SYSTEM_MEMORY_TELEMETRY_UNAVAILABLE",
                    metrics=(_metric("used_pct", support=SUPPORT_ERROR, reason="RTU0_SYSTEM_MEMORY_TELEMETRY_UNAVAILABLE", source=self.provider_id),),
                )
            )

        seen_storage: set[str] = set()
        for root in self._roots:
            anchor = str(root.anchor or root)
            identity_key = anchor.casefold() if os.name == "nt" else anchor
            if identity_key in seen_storage:
                continue
            seen_storage.add(identity_key)
            try:
                usage = self._storage_usage(root)
                used_pct = ((usage.total - usage.free) / usage.total * 100.0) if usage.total else 0.0
                component_id = f"storage:{anchor or str(root)}"
                components.append(
                    _component(
                        component_id,
                        "STORAGE",
                        identity={"anchor": anchor[:256], "role_roots": [str(root)[:512]]},
                        metrics=(
                            _metric("total_bytes", value=int(usage.total), unit="bytes", source=self.provider_id),
                            _metric("free_bytes", value=int(usage.free), unit="bytes", source=self.provider_id),
                            _metric("used_pct", value=round(used_pct, 3), unit="pct", source=self.provider_id),
                            _metric("temperature_c", support=SUPPORT_UNSUPPORTED, reason="RTU0_STORAGE_TEMPERATURE_PROVIDER_UNAVAILABLE", source=self.provider_id),
                        ),
                    )
                )
            except Exception as exc:
                components.append(
                    _component(
                        f"storage:{anchor or str(root)}",
                        "STORAGE",
                        support=SUPPORT_ERROR,
                        reason=f"RTU0_STORAGE_USAGE_FAILED:{type(exc).__name__}",
                        metrics=(_metric("used_pct", support=SUPPORT_ERROR, reason="RTU0_STORAGE_USAGE_FAILED", source=self.provider_id),),
                    )
                )

        process_memory = self._process_memory()
        child_process_count = self._child_process_count()
        process_metrics = [
            _metric("process_id", value=self._process_id, unit="pid", source=self.provider_id),
            _metric(
                "working_set_bytes",
                value=(process_memory[0] if process_memory is not None else None),
                unit="bytes",
                support=SUPPORT_SUPPORTED if process_memory is not None else SUPPORT_UNSUPPORTED,
                reason="" if process_memory is not None else "RTU0_PROCESS_MEMORY_UNAVAILABLE",
                source=self.provider_id,
            ),
            _metric(
                "private_bytes",
                value=(process_memory[1] if process_memory is not None else None),
                unit="bytes",
                support=SUPPORT_SUPPORTED if process_memory is not None else SUPPORT_UNSUPPORTED,
                reason="" if process_memory is not None else "RTU0_PROCESS_MEMORY_UNAVAILABLE",
                source=self.provider_id,
            ),
            _metric(
                "child_process_count",
                value=child_process_count,
                unit="count",
                support=SUPPORT_SUPPORTED if child_process_count is not None else SUPPORT_UNSUPPORTED,
                reason="" if child_process_count is not None else "RTU0_CHILD_PROCESS_ENUMERATION_UNAVAILABLE",
                source=self.provider_id,
            ),
        ]
        components.append(
            _component(
                f"process:{self._process_id}",
                "PROCESS",
                identity={"process_id": self._process_id, "role": "koyori_resident_product"},
                metrics=process_metrics,
            )
        )

        return {
            "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
            "provider_id": self.provider_id,
            "provider_state": PROVIDER_OK,
            "source_generation": self._generation,
            "sampled_at_ms": int(now_ms),
            "components": components,
            "error": "",
            "read_only": True,
        }


class NvidiaSmiTelemetryProvider:
    """Bounded fixed-command NVIDIA telemetry provider.

    This is not a generic shell/subprocess surface.  The executable is resolved
    only from product-owned well-known locations (or injected explicitly in
    tests), argv is fixed to ``-q -x``, ``shell=False`` is mandatory, stdout is
    bounded, and no caller-controlled argv/cwd/environment is accepted.
    """

    provider_id = "gpu.nvidia_smi"
    MAX_XML_BYTES = 2 * 1024 * 1024

    def __init__(
        self,
        *,
        executable: str | Path | None = None,
        timeout_s: float = 1.5,
        runner: Callable[[Path, float], tuple[int, bytes, bytes]] | None = None,
    ) -> None:
        self._explicit_executable = Path(executable).expanduser().resolve(strict=False) if executable else None
        self._timeout_s = max(0.25, min(5.0, float(timeout_s)))
        self._runner = runner or self._run_fixed
        self._generation = 0

    def _resolve_executable(self) -> Path | None:
        if self._explicit_executable is not None:
            return self._explicit_executable if self._explicit_executable.is_file() else None
        candidates: list[Path] = []
        system_root = os.environ.get("SystemRoot", "")
        program_files = os.environ.get("ProgramFiles", "")
        if system_root:
            candidates.append(Path(system_root) / "System32" / "nvidia-smi.exe")
        if program_files:
            candidates.append(Path(program_files) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe")
        # Linux installations normally expose an immutable system path.
        if os.name != "nt":
            candidates.extend((Path("/usr/bin/nvidia-smi"), Path("/usr/local/bin/nvidia-smi")))
        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve(strict=False)
        return None

    @classmethod
    @observe_background_work('device_health_body.NvidiaSmiTelemetryProvider._run_fixed', counter='subprocess_calls')
    def _run_fixed(cls, executable: Path, timeout_s: float) -> tuple[int, bytes, bytes]:
        completed = subprocess.run(
            [str(executable), "-q", "-x"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            timeout=timeout_s,
            check=False,
            creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0),
        )
        return int(completed.returncode), bytes(completed.stdout[: cls.MAX_XML_BYTES]), bytes(completed.stderr[: 64 * 1024])

    @staticmethod
    def _number(text: str | None) -> float | None:
        raw = str(text or "").strip()
        if not raw or raw.upper() in {"N/A", "[N/A]", "NOT SUPPORTED"}:
            return None
        token = raw.split()[0].replace(",", "")
        try:
            value = float(token)
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    @staticmethod
    def _find_text(node: ET.Element, *paths: str) -> str:
        for path in paths:
            found = node.find(path)
            if found is not None and found.text:
                return found.text.strip()
        return ""

    @staticmethod
    def _redact_non_utf8_process_name_text(payload: bytes) -> tuple[bytes, int]:
        """Repair only NVIDIA's unused non-UTF8 process-name text.

        Some Windows NVIDIA drivers emit `nvidia-smi -q -x` with the document
        otherwise UTF-8/XML-safe but serialize `process_name` using the active
        local code page.  Health telemetry never consumes the process name, so
        after a strict XML parse failure it is safer to redact only text nodes
        that are demonstrably not UTF-8 than to guess/decode a system code page
        or weaken parsing for the rest of the document.
        """
        open_tag = b"<process_name>"
        close_tag = b"</process_name>"
        cursor = 0
        redacted = 0
        repaired = bytearray()

        while True:
            start = payload.find(open_tag, cursor)
            if start < 0:
                repaired.extend(payload[cursor:])
                break
            content_start = start + len(open_tag)
            end = payload.find(close_tag, content_start)
            if end < 0:
                # Structural damage is not an encoding-recovery case.
                return payload, 0

            repaired.extend(payload[cursor:content_start])
            content = payload[content_start:end]
            try:
                content.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                repaired.extend(b"[non-utf8-process-name]")
                redacted += 1
            else:
                repaired.extend(content)
            cursor = end

        if redacted < 1:
            return payload, 0
        return bytes(repaired), redacted

    @classmethod
    @observe_background_work('device_health_body.NvidiaSmiTelemetryProvider.xml_parse')
    def _parse_xml_with_process_name_recovery(cls, payload: bytes) -> ET.Element:
        """Strict parse first; one bounded retry may redact unused bad names."""
        try:
            return ET.fromstring(payload)
        except ET.ParseError as strict_error:
            repaired, redacted = cls._redact_non_utf8_process_name_text(payload)
            if redacted < 1:
                raise
            try:
                return ET.fromstring(repaired)
            except ET.ParseError:
                # Do not let the recovery hide unrelated malformed XML.
                raise strict_error

    def _parse_gpu(self, node: ET.Element, index: int) -> dict[str, Any]:
        name = self._find_text(node, "product_name")
        uuid = self._find_text(node, "uuid")
        identity = {
            "index": index,
            "name": name[:256],
            "uuid": uuid[:256],
            "vbios_version": self._find_text(node, "vbios_version")[:128],
            "driver_model_current": self._find_text(node, "driver_model/current_dm")[:128],
        }
        component_id = f"gpu:{uuid or index}"

        core_temp = self._number(self._find_text(node, "temperature/gpu_temp"))
        memory_temp = self._number(
            self._find_text(node, "temperature/memory_temp", "temperature/gpu_memory_temp", "temperature/memory_current_temp")
        )
        shutdown_temp = self._number(self._find_text(node, "temperature/gpu_temp_max_threshold"))
        slowdown_temp = self._number(self._find_text(node, "temperature/gpu_temp_slow_threshold"))
        if slowdown_temp is None:
            slowdown_temp = self._number(self._find_text(node, "temperature/gpu_temp_slowdown_threshold"))

        total_mib = self._number(self._find_text(node, "fb_memory_usage/total"))
        used_mib = self._number(self._find_text(node, "fb_memory_usage/used"))
        free_mib = self._number(self._find_text(node, "fb_memory_usage/free"))
        vram_used_pct = (used_mib / total_mib * 100.0) if total_mib and used_mib is not None else None

        util_gpu = self._number(self._find_text(node, "utilization/gpu_util"))
        util_mem = self._number(self._find_text(node, "utilization/memory_util"))
        fan = self._number(self._find_text(node, "fan_speed"))
        power_draw = self._number(self._find_text(node, "gpu_power_readings/power_draw", "power_readings/power_draw"))
        power_limit = self._number(self._find_text(node, "gpu_power_readings/current_power_limit", "power_readings/power_limit"))
        power_ratio = (power_draw / power_limit * 100.0) if power_draw is not None and power_limit and power_limit > 0 else None
        graphics_clock = self._number(self._find_text(node, "clocks/graphics_clock"))
        memory_clock = self._number(self._find_text(node, "clocks/mem_clock"))
        pstate = self._find_text(node, "performance_state")
        throttle = self._find_text(node, "clocks_throttle_reasons/active", "clocks_event_reasons/active")

        processes = []
        for process in node.findall("processes/process_info")[:128]:
            pid = self._number(self._find_text(process, "pid"))
            used = self._number(self._find_text(process, "used_memory"))
            if pid is None:
                continue
            processes.append({"pid": int(pid), "used_gpu_memory_mib": (used if used is not None else None)})

        def optional(metric_id: str, value: Any, unit: str, reason: str) -> dict[str, Any]:
            return _metric(
                metric_id,
                value=value,
                unit=unit,
                support=SUPPORT_SUPPORTED if value is not None else SUPPORT_UNSUPPORTED,
                reason="" if value is not None else reason,
                source=self.provider_id,
            )

        metrics = [
            optional("temperature_core_c", core_temp, "celsius", "RTU0_GPU_CORE_TEMPERATURE_UNSUPPORTED"),
            optional("temperature_memory_c", memory_temp, "celsius", "RTU0_GPU_MEMORY_TEMPERATURE_UNSUPPORTED"),
            optional("temperature_slowdown_limit_c", slowdown_temp, "celsius", "RTU0_GPU_SLOWDOWN_THRESHOLD_UNSUPPORTED"),
            optional("temperature_shutdown_limit_c", shutdown_temp, "celsius", "RTU0_GPU_SHUTDOWN_THRESHOLD_UNSUPPORTED"),
            optional("vram_total_mib", total_mib, "MiB", "RTU0_GPU_VRAM_TOTAL_UNSUPPORTED"),
            optional("vram_used_mib", used_mib, "MiB", "RTU0_GPU_VRAM_USED_UNSUPPORTED"),
            optional("vram_free_mib", free_mib, "MiB", "RTU0_GPU_VRAM_FREE_UNSUPPORTED"),
            optional("vram_used_pct", vram_used_pct, "pct", "RTU0_GPU_VRAM_USAGE_UNSUPPORTED"),
            optional("utilization_gpu_pct", util_gpu, "pct", "RTU0_GPU_UTILIZATION_UNSUPPORTED"),
            optional("utilization_memory_pct", util_mem, "pct", "RTU0_GPU_MEMORY_UTILIZATION_UNSUPPORTED"),
            optional("power_draw_w", power_draw, "watt", "RTU0_GPU_POWER_DRAW_UNSUPPORTED"),
            optional("power_limit_w", power_limit, "watt", "RTU0_GPU_POWER_LIMIT_UNSUPPORTED"),
            optional("power_limit_ratio_pct", power_ratio, "pct", "RTU0_GPU_POWER_RATIO_UNSUPPORTED"),
            optional("fan_speed_pct", fan, "pct", "RTU0_GPU_FAN_SPEED_UNSUPPORTED"),
            optional("clock_graphics_mhz", graphics_clock, "MHz", "RTU0_GPU_GRAPHICS_CLOCK_UNSUPPORTED"),
            optional("clock_memory_mhz", memory_clock, "MHz", "RTU0_GPU_MEMORY_CLOCK_UNSUPPORTED"),
            _metric("performance_state", value=pstate or None, unit="state", support=SUPPORT_SUPPORTED if pstate else SUPPORT_UNSUPPORTED, reason="" if pstate else "RTU0_GPU_PSTATE_UNSUPPORTED", source=self.provider_id),
            _metric("throttle_active", value=throttle or None, unit="state", support=SUPPORT_SUPPORTED if throttle else SUPPORT_UNSUPPORTED, reason="" if throttle else "RTU0_GPU_THROTTLE_REASON_UNSUPPORTED", source=self.provider_id),
            _metric("compute_process_count", value=len(processes), unit="count", source=self.provider_id),
        ]
        identity["compute_processes"] = processes[:32]
        return _component(component_id, "GPU", identity=identity, metrics=metrics)

    @observe_background_work('device_health_body.NvidiaSmiTelemetryProvider.sample', counter='')
    def sample(self, *, now_ms: int) -> Mapping[str, Any]:
        self._generation += 1
        executable = self._resolve_executable()
        if executable is None:
            return {
                "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
                "provider_id": self.provider_id,
                "provider_state": PROVIDER_UNSUPPORTED,
                "source_generation": self._generation,
                "sampled_at_ms": int(now_ms),
                "components": [],
                "error": "RTU0_NVIDIA_SMI_NOT_AVAILABLE",
                "read_only": True,
            }
        try:
            rc, stdout, stderr = self._runner(executable, self._timeout_s)
        except subprocess.TimeoutExpired:
            return {
                "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
                "provider_id": self.provider_id,
                "provider_state": PROVIDER_ERROR,
                "source_generation": self._generation,
                "sampled_at_ms": int(now_ms),
                "components": [],
                "error": "RTU0_NVIDIA_SMI_TIMEOUT",
                "read_only": True,
            }
        except Exception as exc:
            return {
                "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
                "provider_id": self.provider_id,
                "provider_state": PROVIDER_ERROR,
                "source_generation": self._generation,
                "sampled_at_ms": int(now_ms),
                "components": [],
                "error": f"RTU0_NVIDIA_SMI_EXEC_FAILED:{type(exc).__name__}",
                "read_only": True,
            }
        if rc != 0:
            return {
                "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
                "provider_id": self.provider_id,
                "provider_state": PROVIDER_ERROR,
                "source_generation": self._generation,
                "sampled_at_ms": int(now_ms),
                "components": [],
                "error": ("RTU0_NVIDIA_SMI_FAILED:" + stderr.decode("utf-8", errors="replace"))[:1024],
                "read_only": True,
            }
        try:
            root = self._parse_xml_with_process_name_recovery(stdout)
            driver_version = self._find_text(root, "driver_version")
            components = [self._parse_gpu(node, index) for index, node in enumerate(root.findall("gpu"))]
            for item in components:
                item.setdefault("identity", {})["driver_version"] = driver_version[:128]
        except Exception as exc:
            return {
                "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
                "provider_id": self.provider_id,
                "provider_state": PROVIDER_ERROR,
                "source_generation": self._generation,
                "sampled_at_ms": int(now_ms),
                "components": [],
                "error": f"RTU0_NVIDIA_SMI_XML_INVALID:{type(exc).__name__}",
                "read_only": True,
            }
        return {
            "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
            "provider_id": self.provider_id,
            "provider_state": PROVIDER_OK if components else PROVIDER_UNSUPPORTED,
            "source_generation": self._generation,
            "sampled_at_ms": int(now_ms),
            "components": components,
            "error": "" if components else "RTU0_NVIDIA_GPU_NOT_PRESENT",
            "read_only": True,
        }


@dataclass(slots=True)
class _MetricRuntimeState:
    state: str = HEALTH_HEALTHY
    elevated_streak: int = 0
    hot_streak: int = 0
    critical_streak: int = 0


class DeviceHealthBodyService:
    """Poll-loop-driven telemetry aggregation + freshness-aware health state."""

    def __init__(
        self,
        *,
        providers: Iterable[DeviceTelemetryProvider],
        policy: DeviceHealthPolicy | None = None,
        now_ms: Callable[[], int] | None = None,
        event_log_path: str | Path | None = None,
        max_components: int = DEFAULT_MAX_COMPONENTS,
    ) -> None:
        self._providers = tuple(providers)
        if not self._providers:
            raise DeviceHealthError("RTU0_PROVIDER_SET_EMPTY")
        provider_ids = [str(getattr(item, "provider_id", "") or "") for item in self._providers]
        if not all(provider_ids) or len(set(provider_ids)) != len(provider_ids):
            raise DeviceHealthError("RTU0_PROVIDER_ID_INVALID_OR_DUPLICATE")
        self._policy = policy or DeviceHealthPolicy.default()
        self._now_ms = now_ms or _now_ms
        self._event_log_path = Path(event_log_path).expanduser().resolve(strict=False) if event_log_path else None
        self._max_components = max(1, min(128, int(max_components)))
        self._lock = threading.RLock()
        # Slow provider probes are serialized separately from the canonical
        # committed-snapshot/state lock.  This is coordination only: it owns no
        # telemetry truth, cache, scheduler, or admission policy.
        self._sample_lock = threading.Lock()
        self._generation = 0
        self._last_sampled_at_ms = 0
        self._last_provider_snapshots: tuple[dict[str, Any], ...] = ()
        self._last_snapshot: dict[str, Any] = self._empty_snapshot()
        self._metric_states: dict[tuple[str, str], _MetricRuntimeState] = {}
        self._overall_state = HEALTH_UNKNOWN
        self._cooldown_started_at_ms = 0
        self._cooldown_healthy_streak = 0
        self._events: list[dict[str, Any]] = []
        self._last_receipt: dict[str, Any] = {}

    @property
    def policy(self) -> DeviceHealthPolicy:
        return self._policy

    def _empty_snapshot(self) -> dict[str, Any]:
        return {
            "schema": DEVICE_HEALTH_SNAPSHOT_SCHEMA,
            "contract": DEVICE_HEALTH_CONTRACT,
            "health_generation": 0,
            "telemetry_generation": 0,
            "sampled_at_ms": 0,
            "projected_at_ms": 0,
            "age_ms": 0,
            "fresh": False,
            "state": HEALTH_UNKNOWN,
            "raw_state": HEALTH_UNKNOWN,
            "reason_codes": ["HEALTH_NOT_SAMPLED"],
            "components": [],
            "provider_status": [],
            "risk_coverage": {
                "state": "NONE",
                "fresh": False,
                "policy_metric_count": 0,
                "evaluable_metric_count": 0,
                "unknown_metric_count": 0,
                "unknown_metric_refs": [],
            },
            "cooldown": {"active": False, "started_at_ms": 0, "healthy_streak": 0},
            "last_transition_receipt": {},
            "read_only": True,
            "admission_authority": False,
            "execution_authority": False,
            "model_lifecycle_authority": False,
            "process_kill_authority": False,
            "hardware_control_authority": False,
            "background_thread_present": False,
            "hidden_scheduler_present": False,
            "poll_loop_owned": True,
        }

    @staticmethod
    def _candidate_state(value: float, policy: MetricHealthPolicy, previous: str) -> str:
        critical_boundary = policy.critical - (policy.hysteresis if previous == HEALTH_CRITICAL else 0.0)
        hot_boundary = policy.hot - (policy.hysteresis if previous in {HEALTH_HOT, HEALTH_CRITICAL} else 0.0)
        elevated_boundary = policy.elevated - (policy.hysteresis if previous in {HEALTH_ELEVATED, HEALTH_HOT, HEALTH_CRITICAL} else 0.0)
        if value >= critical_boundary:
            return HEALTH_CRITICAL
        if value >= hot_boundary:
            return HEALTH_HOT
        if value >= elevated_boundary:
            return HEALTH_ELEVATED
        return HEALTH_HEALTHY

    def _assess_metric(
        self,
        *,
        component_id: str,
        component_kind: str,
        metric: Mapping[str, Any],
    ) -> tuple[str, str]:
        metric_id = str(metric.get("metric_id", "") or "")
        policy = self._policy.metric_policy(component_id, component_kind, metric_id)
        if policy is None or str(metric.get("support", "")) != SUPPORT_SUPPORTED:
            return HEALTH_UNKNOWN, ""
        value_raw = metric.get("value")
        if isinstance(value_raw, bool):
            return HEALTH_UNKNOWN, ""
        try:
            value = float(value_raw)
        except (TypeError, ValueError):
            return HEALTH_UNKNOWN, ""
        if not math.isfinite(value):
            return HEALTH_UNKNOWN, ""
        key = (component_id, metric_id)
        runtime = self._metric_states.setdefault(key, _MetricRuntimeState())
        candidate = self._candidate_state(value, policy, runtime.state)
        runtime.critical_streak = runtime.critical_streak + 1 if candidate == HEALTH_CRITICAL else 0
        runtime.hot_streak = runtime.hot_streak + 1 if candidate in {HEALTH_HOT, HEALTH_CRITICAL} else 0
        runtime.elevated_streak = runtime.elevated_streak + 1 if candidate in {HEALTH_ELEVATED, HEALTH_HOT, HEALTH_CRITICAL} else 0

        next_state = runtime.state
        if candidate == HEALTH_CRITICAL and runtime.critical_streak >= policy.critical_samples:
            next_state = HEALTH_CRITICAL
        elif candidate == HEALTH_HOT and runtime.hot_streak >= policy.hot_samples:
            next_state = HEALTH_HOT
        elif candidate == HEALTH_ELEVATED and runtime.elevated_streak >= policy.elevated_samples:
            next_state = HEALTH_ELEVATED
        elif candidate == HEALTH_HEALTHY:
            next_state = HEALTH_HEALTHY
        elif _COMPONENT_SEVERITY.get(candidate, -1) < _COMPONENT_SEVERITY.get(runtime.state, -1):
            next_state = candidate
        runtime.state = next_state
        if next_state == HEALTH_HEALTHY:
            return next_state, ""
        return next_state, f"{component_kind}_{metric_id.upper()}_{next_state}"

    def _assess_components(self, provider_snapshots: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], str, list[str], bool]:
        assessed: list[dict[str, Any]] = []
        provider_error = False
        provider_status: list[dict[str, Any]] = []
        any_evaluable = False
        overall = HEALTH_UNKNOWN
        reasons: list[str] = []

        for provider in provider_snapshots:
            state = str(provider.get("provider_state", PROVIDER_ERROR) or PROVIDER_ERROR)
            error = str(provider.get("error", "") or "")[:512]
            provider_status.append(
                {
                    "provider_id": str(provider.get("provider_id", "") or ""),
                    "provider_state": state,
                    "source_generation": int(provider.get("source_generation", 0) or 0),
                    "sampled_at_ms": int(provider.get("sampled_at_ms", 0) or 0),
                    "error": error,
                }
            )
            if state == PROVIDER_ERROR:
                provider_error = True
                code = error.split(":", 1)[0] if error else "HEALTH_PROVIDER_ERROR"
                if code not in reasons:
                    reasons.append(code)
            for component_raw in list(provider.get("components", []) or [])[: self._max_components - len(assessed)]:
                if not isinstance(component_raw, Mapping):
                    continue
                component = dict(component_raw)
                component_id = str(component.get("component_id", "") or "")
                component_kind = str(component.get("component_kind", "") or "").upper()
                component_support = str(component.get("support", SUPPORT_SUPPORTED) or SUPPORT_SUPPORTED).upper()
                metric_assessments: list[dict[str, Any]] = []
                component_state = HEALTH_UNKNOWN
                component_reasons: list[str] = []
                evaluable_count = 0
                supported_count = 0
                for metric_raw in list(component.get("metrics", []) or []):
                    if not isinstance(metric_raw, Mapping):
                        continue
                    metric = dict(metric_raw)
                    support = str(metric.get("support", "") or "")
                    if support == SUPPORT_SUPPORTED:
                        supported_count += 1
                    metric_state, reason = self._assess_metric(
                        component_id=component_id,
                        component_kind=component_kind,
                        metric=metric,
                    )
                    if metric_state != HEALTH_UNKNOWN:
                        evaluable_count += 1
                        any_evaluable = True
                        if _COMPONENT_SEVERITY[metric_state] > _COMPONENT_SEVERITY.get(component_state, -1):
                            component_state = metric_state
                    if reason and reason not in component_reasons:
                        component_reasons.append(reason)
                    metric_assessments.append(
                        {
                            **metric,
                            "health_state": metric_state,
                            "policy_applied": self._policy.metric_policy(component_id, component_kind, str(metric.get("metric_id", "") or "")) is not None,
                        }
                    )
                if component_support == SUPPORT_ERROR:
                    component_state = HEALTH_DEGRADED if component_state in {HEALTH_UNKNOWN, HEALTH_HEALTHY, HEALTH_ELEVATED} else component_state
                    if str(component.get("reason", "") or ""):
                        component_reasons.append(str(component.get("reason"))[:512])
                if evaluable_count == 0 and supported_count > 0 and component_kind == "PROCESS":
                    component_state = HEALTH_HEALTHY
                assessed.append(
                    {
                        "component_id": component_id,
                        "component_kind": component_kind,
                        "identity": dict(component.get("identity", {}) or {}),
                        "support": component_support,
                        "state": component_state,
                        "reason_codes": component_reasons,
                        "evaluable_metric_count": evaluable_count,
                        "supported_metric_count": supported_count,
                        "metrics": metric_assessments,
                    }
                )
                if component_state not in {HEALTH_UNKNOWN, HEALTH_COOLDOWN} and _COMPONENT_SEVERITY.get(component_state, -1) > _COMPONENT_SEVERITY.get(overall, -1):
                    overall = component_state
                for reason in component_reasons:
                    if reason and reason not in reasons:
                        reasons.append(reason)

        if provider_error and overall not in {HEALTH_HOT, HEALTH_CRITICAL}:
            overall = HEALTH_DEGRADED
        elif not any_evaluable and overall == HEALTH_UNKNOWN:
            overall = HEALTH_UNKNOWN
            if "HEALTH_RISK_METRICS_UNKNOWN" not in reasons:
                reasons.append("HEALTH_RISK_METRICS_UNKNOWN")
        elif overall == HEALTH_UNKNOWN:
            overall = HEALTH_HEALTHY
        if overall == HEALTH_HEALTHY and not reasons:
            reasons.append("HEALTH_WITHIN_POLICY")
        return assessed, overall, reasons, provider_error

    def _apply_cooldown(self, raw_state: str, now: int) -> str:
        previous = self._overall_state
        if raw_state in {HEALTH_CRITICAL, HEALTH_HOT}:
            self._cooldown_started_at_ms = 0
            self._cooldown_healthy_streak = 0
            return raw_state
        if previous in {HEALTH_CRITICAL, HEALTH_HOT}:
            self._cooldown_started_at_ms = now
            self._cooldown_healthy_streak = 1 if raw_state in {HEALTH_HEALTHY, HEALTH_ELEVATED} else 0
            return HEALTH_COOLDOWN
        if previous == HEALTH_COOLDOWN:
            if raw_state in {HEALTH_CRITICAL, HEALTH_HOT}:
                self._cooldown_started_at_ms = 0
                self._cooldown_healthy_streak = 0
                return raw_state
            if raw_state in {HEALTH_HEALTHY, HEALTH_ELEVATED}:
                self._cooldown_healthy_streak += 1
            else:
                self._cooldown_healthy_streak = 0
            elapsed = now - self._cooldown_started_at_ms if self._cooldown_started_at_ms else 0
            if (
                elapsed >= self._policy.cooldown_min_ms
                and self._cooldown_healthy_streak >= self._policy.cooldown_healthy_samples
            ):
                self._cooldown_started_at_ms = 0
                self._cooldown_healthy_streak = 0
                return raw_state
            return HEALTH_COOLDOWN
        return raw_state

    def _append_transition_event_log(self, receipt: Mapping[str, Any]) -> None:
        path = self._event_log_path
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            dict(receipt),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ) + "\n"
        encoded_size = len(line.encode("utf-8"))
        try:
            current_size = path.stat().st_size if path.is_file() else 0
        except OSError:
            current_size = 0
        if current_size > 0 and current_size + encoded_size > DEFAULT_EVENT_LOG_MAX_BYTES:
            for index in range(DEFAULT_EVENT_LOG_ARCHIVE_COUNT, 0, -1):
                source = path if index == 1 else path.with_name(f"{path.name}.{index - 1}")
                target = path.with_name(f"{path.name}.{index}")
                if not source.exists():
                    continue
                if index == DEFAULT_EVENT_LOG_ARCHIVE_COUNT and target.exists():
                    target.unlink(missing_ok=True)
                os.replace(source, target)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)

    def _record_transition(self, previous: str, current: str, *, now: int, reasons: Sequence[str]) -> dict[str, Any]:
        receipt = {
            "schema": DEVICE_HEALTH_RECEIPT_SCHEMA,
            "contract": DEVICE_HEALTH_CONTRACT,
            "transition_id": f"device.health.{self._generation}.{now}",
            "health_generation": self._generation,
            "previous_state": previous,
            "state": current,
            "sampled_at_ms": self._last_sampled_at_ms,
            "transitioned_at_ms": now,
            "reason_codes": list(reasons)[:32],
            "read_only": True,
            "admission_mutated": False,
            "execution_mutated": False,
            "model_lifecycle_mutated": False,
            "process_killed": False,
            "hardware_control_performed": False,
        }
        self._events.append(receipt)
        self._events = self._events[-DEFAULT_EVENT_HISTORY:]
        self._last_receipt = receipt
        if self._event_log_path is not None:
            try:
                self._append_transition_event_log(receipt)
            except OSError:
                # Telemetry persistence is diagnostic-only and must never seize the
                # Resident lifecycle.  The in-memory receipt remains available.
                pass
        return receipt

    def _sample_provider(self, provider: DeviceTelemetryProvider, now: int) -> dict[str, Any]:
        try:
            payload = provider.sample(now_ms=now)
            if not isinstance(payload, Mapping):
                raise DeviceHealthError("RTU0_PROVIDER_SNAPSHOT_OBJECT_REQUIRED")
            result = dict(payload)
            if result.get("schema") != DEVICE_TELEMETRY_PROVIDER_SCHEMA:
                raise DeviceHealthError("RTU0_PROVIDER_SNAPSHOT_SCHEMA_INVALID")
            result.setdefault("provider_id", str(getattr(provider, "provider_id", "") or ""))
            result.setdefault("provider_state", PROVIDER_ERROR)
            result.setdefault("source_generation", 0)
            result.setdefault("sampled_at_ms", now)
            result.setdefault("components", [])
            result.setdefault("error", "")
            return result
        except Exception as exc:
            return {
                "schema": DEVICE_TELEMETRY_PROVIDER_SCHEMA,
                "provider_id": str(getattr(provider, "provider_id", "") or "unknown"),
                "provider_state": PROVIDER_ERROR,
                "source_generation": 0,
                "sampled_at_ms": now,
                "components": [],
                "error": f"RTU0_PROVIDER_SAMPLE_FAILED:{type(exc).__name__}:{exc}"[:1024],
                "read_only": True,
            }

    @staticmethod
    def _risk_coverage(components: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        policy_metric_count = 0
        evaluable_metric_count = 0
        unknown_refs: list[str] = []
        for component in components:
            component_id = str(component.get("component_id", "") or "")
            component_kind = str(component.get("component_kind", "") or "")
            for metric in list(component.get("metrics", []) or []):
                if not isinstance(metric, Mapping) or not bool(metric.get("policy_applied", False)):
                    continue
                policy_metric_count += 1
                metric_id = str(metric.get("metric_id", "") or "")
                if str(metric.get("support", "") or "") == SUPPORT_SUPPORTED and str(metric.get("health_state", HEALTH_UNKNOWN) or HEALTH_UNKNOWN) != HEALTH_UNKNOWN:
                    evaluable_metric_count += 1
                elif len(unknown_refs) < 32:
                    unknown_refs.append(f"{component_kind}:{component_id}:{metric_id}")
        unknown_count = max(0, policy_metric_count - evaluable_metric_count)
        if policy_metric_count > 0 and unknown_count == 0:
            coverage_state = "COMPLETE"
        elif evaluable_metric_count > 0:
            coverage_state = "PARTIAL"
        else:
            coverage_state = "NONE"
        return {
            "state": coverage_state,
            "fresh": True,
            "policy_metric_count": policy_metric_count,
            "evaluable_metric_count": evaluable_metric_count,
            "unknown_metric_count": unknown_count,
            "unknown_metric_refs": unknown_refs,
        }

    @observe_background_work('device_health_body.DeviceHealthBodyService.sample_if_due', counter='')
    def sample_if_due(self, *, force: bool = False) -> dict[str, Any]:
        requested_at = int(self._now_ms())
        with self._lock:
            not_due = (
                not force
                and self._last_sampled_at_ms > 0
                and requested_at - self._last_sampled_at_ms < self._policy.sample_interval_ms
            )
        if not_due:
            return self.snapshot()

        # Only the existing DeviceHealth owner samples providers.  The probe
        # coordination lock prevents overlapping samples while keeping slow
        # provider calls completely outside the committed-state lock used by
        # hysteresis/cooldown/generation updates.
        with self._sample_lock:
            sample_started_at = int(self._now_ms())
            with self._lock:
                not_due = (
                    not force
                    and self._last_sampled_at_ms > 0
                    and sample_started_at - self._last_sampled_at_ms < self._policy.sample_interval_ms
                )
            if not_due:
                return self.snapshot()

            provider_snapshots = tuple(
                self._sample_provider(provider, sample_started_at)
                for provider in self._providers
            )

            with self._lock:
                self._generation += 1
                self._last_sampled_at_ms = sample_started_at
                self._last_provider_snapshots = tuple(dict(item) for item in provider_snapshots)
                components, raw_state, reasons, _provider_error = self._assess_components(provider_snapshots)
                risk_coverage = self._risk_coverage(components)
                current = self._apply_cooldown(raw_state, sample_started_at)
                if current == HEALTH_COOLDOWN and "COOLDOWN_ACTIVE" not in reasons:
                    reasons = list(reasons) + ["COOLDOWN_ACTIVE"]
                previous = self._overall_state
                self._overall_state = current
                if previous != current:
                    self._record_transition(previous, current, now=sample_started_at, reasons=reasons)
                # Publication is by replacement.  Published snapshots are never
                # mutated afterwards, so read-side projection can copy one
                # committed generation without waiting for a future slow probe.
                self._last_snapshot = {
                    "schema": DEVICE_HEALTH_SNAPSHOT_SCHEMA,
                    "contract": DEVICE_HEALTH_CONTRACT,
                    "health_generation": self._generation,
                    "telemetry_generation": self._generation,
                    "sampled_at_ms": sample_started_at,
                    "projected_at_ms": sample_started_at,
                    "age_ms": 0,
                    "fresh": True,
                    "state": current,
                    "raw_state": raw_state,
                    "reason_codes": list(reasons)[:64],
                    "components": components[: self._max_components],
                    "provider_status": [
                        {
                            "provider_id": str(item.get("provider_id", "") or ""),
                            "provider_state": str(item.get("provider_state", "") or ""),
                            "source_generation": int(item.get("source_generation", 0) or 0),
                            "sampled_at_ms": int(item.get("sampled_at_ms", 0) or 0),
                            "error": str(item.get("error", "") or "")[:512],
                        }
                        for item in provider_snapshots
                    ],
                    "risk_coverage": risk_coverage,
                    "cooldown": {
                        "active": current == HEALTH_COOLDOWN,
                        "started_at_ms": self._cooldown_started_at_ms,
                        "healthy_streak": self._cooldown_healthy_streak,
                        "minimum_ms": self._policy.cooldown_min_ms,
                        "required_healthy_samples": self._policy.cooldown_healthy_samples,
                    },
                    "policy": self._policy.to_dict(),
                    "last_transition_receipt": dict(self._last_receipt),
                    "read_only": True,
                    "admission_authority": False,
                    "execution_authority": False,
                    "model_lifecycle_authority": False,
                    "process_kill_authority": False,
                    "hardware_control_authority": False,
                    "background_thread_present": False,
                    "hidden_scheduler_present": False,
                    "poll_loop_owned": True,
                }
            # Project at the actual return time.  Probe duration therefore
            # contributes to age_ms instead of being hidden behind age_ms=0.
            return self.snapshot()

    def snapshot(self, *, now_ms: int | None = None) -> dict[str, Any]:
        # The sampler publishes _last_snapshot only by replacing the reference
        # after a complete state-machine commit.  Readers copy that committed
        # generation directly and never wait on a provider probe.
        payload = deepcopy(self._last_snapshot)
        payload["components"] = list(payload.get("components", []) or [])
        payload["provider_status"] = list(payload.get("provider_status", []) or [])
        payload["cooldown"] = dict(payload.get("cooldown", {}) or {})
        payload["last_transition_receipt"] = dict(payload.get("last_transition_receipt", {}) or {})
        now = int(self._now_ms() if now_ms is None else now_ms)
        sampled = int(payload.get("sampled_at_ms", 0) or 0)
        age = max(0, now - sampled) if sampled else 0
        payload["projected_at_ms"] = now
        payload["age_ms"] = age
        fresh = bool(sampled and age <= self._policy.stale_after_ms)
        payload["fresh"] = fresh
        if not fresh:
            payload["state"] = HEALTH_UNKNOWN
            payload["raw_state"] = HEALTH_UNKNOWN
            reasons = list(payload.get("reason_codes", []) or [])
            if "HEALTH_SENSOR_STALE" not in reasons:
                reasons.append("HEALTH_SENSOR_STALE")
            payload["reason_codes"] = reasons[:64]
            risk_coverage = dict(payload.get("risk_coverage", {}) or {})
            risk_coverage["fresh"] = False
            payload["risk_coverage"] = risk_coverage
            for component in payload["components"]:
                if component.get("state") not in {HEALTH_UNKNOWN}:
                    component["state"] = HEALTH_UNKNOWN
                for metric in list(component.get("metrics", []) or []):
                    if metric.get("support") == SUPPORT_SUPPORTED:
                        metric["freshness"] = SUPPORT_STALE
        return payload

    def new_work_admission(self, *, workload: str, device: str = "") -> dict[str, Any]:
        from automation_studio.device_health_admission import project_health_admission

        # Admission reads only the most recent fully committed immutable
        # generation. A concurrent slow provider probe publishes nothing until
        # its complete state-machine commit, so there is no partially sampled
        # state to race here and no reason to wait on the probe lock.
        #
        # Freshness/state/support policy remains fail-closed: if the committed
        # generation is stale, HOT/CRITICAL/COOLDOWN, UNKNOWN, or lacks required
        # support, project_health_admission rejects it exactly as before. Stop,
        # release, and cleanup never call this method.
        return project_health_admission(
            self.snapshot(),
            workload=workload,
            device=device,
        )

    def brain_projection(self) -> dict[str, Any]:
        snapshot = self.snapshot()
        components: list[dict[str, Any]] = []
        for component in list(snapshot.get("components", []) or [])[:16]:
            metrics = []
            for metric in list(component.get("metrics", []) or []):
                metric_id = str(metric.get("metric_id", "") or "")
                if metric_id in {
                    "temperature_core_c",
                    "temperature_memory_c",
                    "temperature_package_c",
                    "vram_used_pct",
                    "utilization_gpu_pct",
                    "utilization_pct",
                    "used_pct",
                    "free_bytes",
                    "working_set_bytes",
                    "private_bytes",
                    "power_draw_w",
                    "power_limit_w",
                    "fan_speed_pct",
                    "throttle_active",
                    "compute_process_count",
                }:
                    metrics.append(
                        {
                            "metric_id": metric_id,
                            "value": metric.get("value"),
                            "unit": metric.get("unit", ""),
                            "support": metric.get("support", SUPPORT_UNSUPPORTED),
                            "health_state": metric.get("health_state", HEALTH_UNKNOWN),
                            "reason": metric.get("reason", ""),
                        }
                    )
            identity = dict(component.get("identity", {}) or {})
            if "compute_processes" in identity:
                identity["compute_processes"] = list(identity.get("compute_processes", []) or [])[:8]
            components.append(
                {
                    "component_id": component.get("component_id", ""),
                    "component_kind": component.get("component_kind", ""),
                    "state": component.get("state", HEALTH_UNKNOWN),
                    "support": component.get("support", SUPPORT_UNSUPPORTED),
                    "reason_codes": list(component.get("reason_codes", []) or [])[:8],
                    "identity": identity,
                    "metrics": metrics,
                }
            )
        return {
            "schema": "device_health_body_brain_projection_v0_1",
            "contract": DEVICE_HEALTH_CONTRACT,
            "health_generation": int(snapshot.get("health_generation", 0) or 0),
            "sampled_at_ms": int(snapshot.get("sampled_at_ms", 0) or 0),
            "projected_at_ms": int(snapshot.get("projected_at_ms", 0) or 0),
            "age_ms": int(snapshot.get("age_ms", 0) or 0),
            "fresh": bool(snapshot.get("fresh", False)),
            "state": str(snapshot.get("state", HEALTH_UNKNOWN) or HEALTH_UNKNOWN),
            "raw_state": str(snapshot.get("raw_state", HEALTH_UNKNOWN) or HEALTH_UNKNOWN),
            "reason_codes": list(snapshot.get("reason_codes", []) or [])[:24],
            "components": components,
            "provider_status": [
                {
                    "provider_id": str(item.get("provider_id", "") or "")[:160],
                    "provider_state": str(item.get("provider_state", "") or "")[:64],
                    "source_generation": int(item.get("source_generation", 0) or 0),
                    "sampled_at_ms": int(item.get("sampled_at_ms", 0) or 0),
                    "error": str(item.get("error", "") or "")[:256],
                }
                for item in list(snapshot.get("provider_status", []) or [])[:8]
                if isinstance(item, Mapping)
            ],
            "risk_coverage": dict(snapshot.get("risk_coverage", {}) or {}),
            "cooldown": dict(snapshot.get("cooldown", {}) or {}),
            "last_transition_receipt": dict(snapshot.get("last_transition_receipt", {}) or {}),
            "read_only": True,
            "admission_authority": False,
            "execution_authority": False,
            "model_lifecycle_authority": False,
            "process_kill_authority": False,
            "hardware_control_authority": False,
            "background_thread_present": False,
            "hidden_scheduler_present": False,
        }

    def diagnostics(self) -> dict[str, Any]:
        snapshot = self.snapshot()
        return {
            "schema": "device_health_body_diagnostics_v0_1",
            "contract": DEVICE_HEALTH_CONTRACT,
            "provider_count": len(self._providers),
            "health_generation": int(snapshot.get("health_generation", 0) or 0),
            "state": snapshot.get("state", HEALTH_UNKNOWN),
            "fresh": bool(snapshot.get("fresh", False)),
            "event_count": len(self._events),
            "event_log_max_bytes": DEFAULT_EVENT_LOG_MAX_BYTES,
            "event_log_archive_count": DEFAULT_EVENT_LOG_ARCHIVE_COUNT,
            "last_transition_receipt": dict(self._last_receipt),
            "poll_loop_owned": True,
            "background_thread_present": False,
            "hidden_scheduler_present": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "model_lifecycle_authority": False,
            "process_kill_authority": False,
            "hardware_control_authority": False,
            "generic_shell_authority": False,
            "bounded_fixed_nvidia_smi_probe_only": True,
        }


def create_default_device_health_body_service(
    *,
    project_root: str | Path,
    state_dir: str | Path,
    policy_path: str | Path | None = None,
    now_ms: Callable[[], int] | None = None,
) -> DeviceHealthBodyService:
    root = Path(project_root).expanduser().resolve(strict=False)
    state = Path(state_dir).expanduser().resolve(strict=False)
    policy_file = Path(policy_path).expanduser() if policy_path is not None else (root / DEFAULT_POLICY_RELATIVE_PATH)
    if not policy_file.is_absolute():
        policy_file = root / policy_file
    policy = DeviceHealthPolicy.from_file(policy_file)
    roots = (root, state, Path(tempfile.gettempdir()))
    providers: tuple[DeviceTelemetryProvider, ...] = (
        SystemDeviceTelemetryProvider(roots, process_id=os.getpid()),
        NvidiaSmiTelemetryProvider(),
    )
    return DeviceHealthBodyService(
        providers=providers,
        policy=policy,
        now_ms=now_ms,
        event_log_path=state / "device_health" / "events.jsonl",
    )


def device_health_body_authority_facts() -> dict[str, Any]:
    return {
        "contract": DEVICE_HEALTH_CONTRACT,
        "device_telemetry_present": True,
        "gpu_telemetry_provider_present": True,
        "cpu_ram_storage_process_telemetry_provider_present": True,
        "support_state_present": True,
        "freshness_generation_present": True,
        "health_states": sorted(HEALTH_STATES),
        "hysteresis_present": True,
        "cooldown_present": True,
        "configurable_product_policy_present": True,
        "component_override_policy_present": True,
        "transition_receipt_present": True,
        "resident_product_poll_loop_owned": True,
        "background_thread_present": False,
        "hidden_scheduler_present": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "execution_authority": False,
        "input_authority": False,
        "model_lifecycle_authority": False,
        "process_kill_authority": False,
        "hardware_control_authority": False,
        "generic_shell_authority": False,
        "model_name_special_case_present": False,
        "gpu_model_special_case_present": False,
    }


__all__ = [
    "DEVICE_TELEMETRY_PROVIDER_SCHEMA",
    "DEVICE_TELEMETRY_SNAPSHOT_SCHEMA",
    "DEVICE_HEALTH_POLICY_SCHEMA",
    "DEVICE_HEALTH_SNAPSHOT_SCHEMA",
    "DEVICE_HEALTH_RECEIPT_SCHEMA",
    "DEVICE_HEALTH_CONTRACT",
    "SUPPORT_SUPPORTED",
    "SUPPORT_UNSUPPORTED",
    "SUPPORT_ERROR",
    "SUPPORT_STALE",
    "PROVIDER_OK",
    "PROVIDER_UNSUPPORTED",
    "PROVIDER_ERROR",
    "HEALTH_UNKNOWN",
    "HEALTH_HEALTHY",
    "HEALTH_ELEVATED",
    "HEALTH_HOT",
    "HEALTH_CRITICAL",
    "HEALTH_DEGRADED",
    "HEALTH_COOLDOWN",
    "HEALTH_STATES",
    "MetricHealthPolicy",
    "DeviceHealthPolicy",
    "SystemDeviceTelemetryProvider",
    "NvidiaSmiTelemetryProvider",
    "DeviceHealthBodyService",
    "DeviceHealthError",
    "create_default_device_health_body_service",
    "device_health_body_authority_facts",
]
