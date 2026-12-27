from __future__ import annotations

import ctypes
from contextlib import ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
import hashlib
from ctypes import wintypes

from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, perf_counter
from typing import Any

from .capture_contract import FrameSnapshot, HEADLESS_FRAME_SCHEMA


_region_capture = ContextVar("mss_region_capture", default=None)


@contextmanager
def reuse_region_capture():
    """Own native MSS handles on this thread only. No frame or geometry is cached."""
    with ExitStack() as stack:
        token = _region_capture.set((stack, {}))
        try:
            yield
        finally:
            _region_capture.reset(token)

SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA = "screen_mss_headless_capture_smoke_v0_1"
SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT = "screen_mss_headless_capture_contract_v0_1"
SCREEN_MSS_HEADLESS_PROVIDER_ID = "screen_mss_headless"
SCREEN_HEADLESS_CAPTURE_SMOKE_JSON = "screen_headless_capture_smoke.json"
SCREEN_HEADLESS_CAPTURE_SMOKE_TXT = "screen_headless_capture_smoke.txt"

RegionXYWH = tuple[int, int, int, int]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        if isinstance(value, bytes):
            return {"bytes": len(value)}
        return str(value)


def _normalize_region(region: str | RegionXYWH | None) -> RegionXYWH | None:
    if region is None or region == "":
        return None
    if isinstance(region, tuple):
        if len(region) != 4:
            raise ValueError("region tuple must be (x,y,w,h)")
        x, y, w, h = [int(v) for v in region]
    else:
        parts = [p.strip() for p in str(region).replace(";", ",").split(",") if p.strip()]
        if len(parts) != 4:
            raise ValueError("region must be x,y,w,h")
        x, y, w, h = [int(v) for v in parts]
    if w <= 0 or h <= 0:
        raise ValueError("region width/height must be positive")
    return x, y, w, h


@dataclass(frozen=True)
class ScreenHeadlessCaptureResult:
    ok: bool
    captured: bool
    provider_id: str = SCREEN_MSS_HEADLESS_PROVIDER_ID
    frame: FrameSnapshot | None = None
    elapsed_ms: float = 0.0
    error: str = ""
    warning: str = ""
    import_error: str = ""
    real_capture_available: bool = False
    synthetic_fallback: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(
            {
                "schema_version": SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA,
                "contract": SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT,
                "ok": bool(self.ok),
                "captured": bool(self.captured),
                "provider_id": self.provider_id,
                "real_capture_available": bool(self.real_capture_available),
                "synthetic_fallback": bool(self.synthetic_fallback),
                "elapsed_ms": float(self.elapsed_ms),
                "error": self.error,
                "warning": self.warning,
                "import_error": self.import_error,
                "frame_manifest": self.frame.to_manifest(include_data=False) if self.frame is not None else {},
                "metadata": dict(self.metadata or {}),
            }
        )


class ScreenMssHeadlessCaptureProvider:
    """Pure-data MSS screen capture provider prototype.

    V4.20.4 boundary:
      - returns FrameSnapshot bytes directly;
      - does not create QPixmap/QImage/QObject;
      - is not wired into normal RuntimePlan template_match routing yet;
      - falls back to a synthetic contract frame when MSS/display is unavailable
        unless the caller explicitly requires real capture.
    """

    provider_id = SCREEN_MSS_HEADLESS_PROVIDER_ID
    worker_safe = True

    def __init__(self) -> None:
        self._mss_module: Any | None = None
        self._import_error = ""
        try:
            import mss  # type: ignore

            self._mss_module = mss
        except Exception as exc:  # pragma: no cover - optional dependency
            self._import_error = str(exc)

    @property
    def import_error(self) -> str:
        return self._import_error

    def is_available(self) -> bool:
        return self._mss_module is not None

    @staticmethod
    def _monitor_identity(bounds: tuple[int, int, int, int]) -> dict[str, Any]:
        class MonitorInfo(ctypes.Structure):
            _fields_ = [
                ("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                ("work", wintypes.RECT), ("flags", wintypes.DWORD),
                ("device", wintypes.WCHAR * 32),
            ]

        user32 = ctypes.windll.user32
        monitor_from_point = user32.MonitorFromPoint
        monitor_from_point.argtypes = (wintypes.POINT, wintypes.DWORD)
        monitor_from_point.restype = wintypes.HMONITOR
        x, y, width, height = bounds
        handle = monitor_from_point(wintypes.POINT(x + width // 2, y + height // 2), 0)
        info = MonitorInfo()
        info.size = ctypes.sizeof(info)
        get_info = user32.GetMonitorInfoW
        get_info.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))
        if not handle or not get_info(handle, ctypes.byref(info)):
            raise RuntimeError("EXECUTION_SCOPE_MONITOR_IDENTITY_UNAVAILABLE")
        rect = info.monitor
        if (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top) != bounds:
            raise RuntimeError("EXECUTION_SCOPE_MONITOR_GEOMETRY_CHANGED")
        get_dpi = ctypes.windll.shcore.GetDpiForMonitor
        get_dpi.argtypes = (wintypes.HMONITOR, ctypes.c_int,
                            ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT))
        dpi_x, dpi_y = wintypes.UINT(), wintypes.UINT()
        if get_dpi(handle, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) != 0:
            raise RuntimeError("EXECUTION_SCOPE_MONITOR_DPI_UNAVAILABLE")
        return {"device": info.device, "handle": int(handle), "dpi": [dpi_x.value, dpi_y.value]}

    def _scope_geometry(self, monitors: Any, monitor_index: int) -> dict[str, Any]:
        bounds = [tuple(int(m[key]) for key in ("left", "top", "width", "height")) for m in monitors]
        if len(bounds) < 2 or not 0 <= monitor_index < len(bounds):
            raise RuntimeError("EXECUTION_SCOPE_MONITOR_NOT_FOUND")
        displays = [
            {"region": list(rect), **self._monitor_identity(rect)}
            for rect in bounds[1:]
        ]
        user32 = getattr(getattr(ctypes, "windll", None), "user32", None)
        topology_id = getattr(user32, "GetCurrentMonitorTopologyId", None)
        if topology_id is not None:
            topology_id.restype = wintypes.UINT
        generation = hashlib.sha256(json.dumps(
            [bounds[0], displays, topology_id() if topology_id is not None else None], sort_keys=True,
        ).encode()).hexdigest()
        return {
            "scope": "DISPLAY" if monitor_index else "DESKTOP",
            "monitor_index": monitor_index,
            "region": list(bounds[monitor_index]),
            "topology_generation": generation,
            "displays": [displays[monitor_index - 1]] if monitor_index else displays,
        }

    def scope_geometry(self, monitor_index: int) -> dict[str, Any]:
        if self._mss_module is None:
            raise RuntimeError("EXECUTION_SCOPE_TOPOLOGY_UNAVAILABLE")
        with self._mss_module.mss() as sct:
            return self._scope_geometry(sct.monitors, monitor_index)

    @interaction_diagnostics.observe_capture
    def capture_frame(
        self, *, region: RegionXYWH | None = None, frame_id: int = 1,
        monitor_index: int | None = None,
    ) -> ScreenHeadlessCaptureResult:
        started = perf_counter()
        if self._mss_module is None:
            return ScreenHeadlessCaptureResult(
                ok=False,
                captured=False,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error="optional dependency mss is unavailable",
                import_error=self._import_error,
                real_capture_available=False,
                metadata={"requires_install": "python -m pip install mss"},
            )
        try:
            context_started = perf_counter()
            scope = _region_capture.get() if region is not None and monitor_index is None else None
            if scope is None:
                capture = self._mss_module.mss()
            else:
                stack, handles = scope
                if self._mss_module not in handles:
                    handles[self._mss_module] = stack.enter_context(self._mss_module.mss())
                capture = nullcontext(handles[self._mss_module])
            with capture as sct:
                mss_context_ms = (perf_counter() - context_started) * 1000.0
                region_started = perf_counter()
                scope_geometry = None
                if monitor_index is not None:
                    scope_geometry = self._scope_geometry(sct.monitors, monitor_index)
                    frame_region = tuple(scope_geometry["region"])
                    monitor = dict(zip(("left", "top", "width", "height"), frame_region))
                elif region is not None:
                    x, y, w, h = region
                    monitor = {"left": int(x), "top": int(y), "width": int(w), "height": int(h)}
                    frame_region = (int(x), int(y), int(w), int(h))
                else:
                    # monitors[0] is the full virtual desktop and matches the
                    # global screen coordinate space used by Automation Studio.
                    mon = dict(sct.monitors[0])
                    monitor = {
                        "left": int(mon.get("left", 0)),
                        "top": int(mon.get("top", 0)),
                        "width": int(mon.get("width", 0)),
                        "height": int(mon.get("height", 0)),
                    }
                    frame_region = (int(monitor["left"]), int(monitor["top"]), int(monitor["width"]), int(monitor["height"]))
                monitor_resolve_ms = (perf_counter() - region_started) * 1000.0
                grab_started = perf_counter()
                shot = sct.grab(monitor)
                # Stamp the source frame in the exact monotonic clock domain
                # consumed later by Output Final Admission. Do this immediately
                # after the capture call returns, before template processing.
                captured_at_monotonic = monotonic()
                capture_grab_ms = (perf_counter() - grab_started) * 1000.0
                width = int(shot.width)
                height = int(shot.height)
                copy_started = perf_counter()
                bgra = bytes(shot.bgra)
                bgra_copy_ms = (perf_counter() - copy_started) * 1000.0
                capture_stage_timing_ms = {
                    "mss_context_ms": mss_context_ms,
                    "capture_region_resolve_ms": monitor_resolve_ms,
                    "capture_grab_ms": capture_grab_ms,
                    "capture_payload_copy_ms": bgra_copy_ms,
                }
                frame = FrameSnapshot(
                    width=width,
                    height=height,
                    pixel_format="bgra8",
                    data=bgra,
                    bytes_per_line=width * 4,
                    frame_id=int(frame_id),
                    timestamp=_now(),
                    source="screen_mss",
                    provider_id=self.provider_id,
                    coordinate_space="screen",
                    region=frame_region,
                    metadata={
                        "screen_mss_headless_capture_contract": SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT,
                        "no_qpixmap": True,
                        "no_qimage": True,
                        "no_qobject": True,
                        "no_qt_capture_service": True,
                        "monitor": monitor,
                        **({"execution_scope_geometry": scope_geometry} if scope_geometry else {}),
                        "capture_stage_timing_ms": capture_stage_timing_ms,
                    },
                    captured_at_monotonic=captured_at_monotonic,
                )
                return ScreenHeadlessCaptureResult(
                    ok=True,
                    captured=True,
                    frame=frame,
                    elapsed_ms=(perf_counter() - started) * 1000.0,
                    real_capture_available=True,
                    metadata={"monitor": monitor, "capture_stage_timing_ms": capture_stage_timing_ms},
                )
        except Exception as exc:  # pragma: no cover - depends on display/session
            return ScreenHeadlessCaptureResult(
                ok=False,
                captured=False,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=str(exc),
                real_capture_available=False,
            )


def build_synthetic_screen_frame(*, frame_id: int = 1, width: int = 64, height: int = 48) -> FrameSnapshot:
    data = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            offset = (y * width + x) * 4
            data[offset + 0] = (x * 3) % 256  # B
            data[offset + 1] = (y * 5) % 256  # G
            data[offset + 2] = (x + y) % 256  # R
            data[offset + 3] = 255
    return FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(data),
        bytes_per_line=width * 4,
        frame_id=frame_id,
        timestamp=_now(),
        source="synthetic_contract_fallback",
        provider_id="screen_mss_headless_contract_fallback",
        coordinate_space="screen",
        region=(0, 0, width, height),
        metadata={
            "screen_mss_headless_capture_contract": SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT,
            "synthetic_fallback": True,
            "no_qpixmap": True,
            "no_qimage": True,
            "no_qobject": True,
            "no_qt_capture_service": True,
        },
        captured_at_monotonic=monotonic(),
    )


def build_screen_mss_headless_capture_smoke(
    *,
    output_dir: str | Path = "runs/latest",
    region: str | RegionXYWH | None = None,
    require_real: bool = False,
    allow_synthetic_fallback: bool = True,
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        normalized_region = _normalize_region(region)
        region_error = ""
    except Exception as exc:
        normalized_region = None
        region_error = str(exc)
    if region_error:
        payload = {
            "schema_version": SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA,
            "contract": SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT,
            "ok": False,
            "captured": False,
            "real_capture_available": False,
            "synthetic_fallback": False,
            "provider_id": SCREEN_MSS_HEADLESS_PROVIDER_ID,
            "error": region_error,
            "frame_manifest": {},
            "boundary": _boundary_lines(),
        }
        write_screen_headless_capture_smoke_report(payload, output_dir=out)
        return _jsonable(payload)

    provider = ScreenMssHeadlessCaptureProvider()
    result = provider.capture_frame(region=normalized_region, frame_id=1)
    warning = ""
    if not result.ok and allow_synthetic_fallback and not require_real:
        frame = build_synthetic_screen_frame(frame_id=1)
        warning = result.error or result.import_error or "real screen capture unavailable; synthetic contract fallback used"
        result = ScreenHeadlessCaptureResult(
            ok=True,
            captured=False,
            provider_id="screen_mss_headless_contract_fallback",
            frame=frame,
            elapsed_ms=result.elapsed_ms,
            error="",
            warning=warning,
            import_error=provider.import_error,
            real_capture_available=False,
            synthetic_fallback=True,
            metadata={"fallback_from_provider": SCREEN_MSS_HEADLESS_PROVIDER_ID},
        )
    payload = result.to_dict()
    payload.update(
        {
            "ok": bool(result.ok and (result.captured or result.synthetic_fallback) and (not require_real or result.captured)),
            "require_real": bool(require_real),
            "headless_frame_schema": HEADLESS_FRAME_SCHEMA,
            "boundary": _boundary_lines(),
        }
    )
    write_screen_headless_capture_smoke_report(payload, output_dir=out)
    return _jsonable(payload)


def _boundary_lines() -> list[str]:
    return [
        "V4.20.4 validates a Screen MSS headless capture path into pure FrameSnapshot bytes.",
        "The smoke provider does not create QPixmap/QImage/QObject and does not call Qt CaptureService.",
        "The provider is not wired into normal Runtime Worker template_match routing yet.",
        "When mss/display is unavailable, the default CLI may use a synthetic contract fallback unless --require-real is passed.",
        "Bound window capture, YOLO/OCR and real input remain deferred.",
    ]


def render_screen_headless_capture_smoke_text(payload: dict[str, Any]) -> str:
    frame = payload.get("frame_manifest") if isinstance(payload.get("frame_manifest"), dict) else {}
    lines = [
        "Automation Studio Screen MSS Headless Capture Smoke v0.1",
        "========================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Captured: {payload.get('captured')}",
        f"Real capture available: {payload.get('real_capture_available')}",
        f"Synthetic fallback: {payload.get('synthetic_fallback')}",
        f"Provider: {payload.get('provider_id', '-') or '-'}",
        f"Frame: {frame.get('width', '-')}x{frame.get('height', '-')} {frame.get('pixel_format', '-')} bytes={frame.get('data_size', '-')}",
        f"Region: {frame.get('region', '-')}",
        f"Elapsed ms: {payload.get('elapsed_ms', 0.0)}",
        f"Warning: {payload.get('warning', '-') or '-'}",
        f"Error: {payload.get('error', '-') or '-'}",
        "",
        "Boundary:",
    ]
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_screen_headless_capture_smoke_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / SCREEN_HEADLESS_CAPTURE_SMOKE_JSON
    txt_path = out / SCREEN_HEADLESS_CAPTURE_SMOKE_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_screen_headless_capture_smoke_text(payload), encoding="utf-8")
    return {SCREEN_HEADLESS_CAPTURE_SMOKE_JSON: json_path, SCREEN_HEADLESS_CAPTURE_SMOKE_TXT: txt_path}


def check_screen_headless_capture_smoke_payload(payload: dict[str, Any], *, require_real: bool = False) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA:
        errors.append(f"schema_version must be {SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA}")
    if payload.get("contract") != SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT:
        errors.append(f"contract must be {SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT}")
    frame = payload.get("frame_manifest") if isinstance(payload.get("frame_manifest"), dict) else {}
    if frame.get("schema_version") != HEADLESS_FRAME_SCHEMA:
        errors.append("frame_manifest schema mismatch")
    if bool(frame.get("data_included", False)):
        errors.append("frame manifest must not include raw data")
    if not bool(payload.get("ok", False)):
        errors.append(f"smoke payload not ok: {payload.get('error') or payload.get('warning') or '-'}")
    if require_real and not bool(payload.get("captured", False)):
        errors.append("real screen capture required but not captured")
    meta = frame.get("metadata") if isinstance(frame.get("metadata"), dict) else {}
    for key in ("no_qpixmap", "no_qimage", "no_qobject", "no_qt_capture_service"):
        if meta.get(key) is not True:
            errors.append(f"frame metadata must declare {key}=True")
    return errors
