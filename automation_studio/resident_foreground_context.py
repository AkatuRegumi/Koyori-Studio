from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""Transient foreground-window context for grounded Resident consultation.

This service samples Win32 foreground-window facts only. It is not a capture
producer and owns no Runner, RuntimePlan, input, shell, or execution authority.
Auxiliary Koyori surfaces may register their HWND so consultation can keep the
last recent external foreground window as the user's likely visual target while
that auxiliary surface itself has keyboard focus.
"""

from copy import deepcopy
from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, Mapping

from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService

RESIDENT_FOREGROUND_CONTEXT_SCHEMA = "resident_foreground_context_v0_1"
RESIDENT_FOREGROUND_CONTEXT_CONTRACT = (
    "transient_readonly_foreground_window_facts_with_registered_auxiliary_surface_exclusion_"
    "for_consultation_grounding_no_capture_no_runner_no_runtimeplan_no_input_no_shell_v0_1"
)
DEFAULT_FOREGROUND_SAMPLE_INTERVAL_MS = 200
DEFAULT_FOREGROUND_TARGET_RETENTION_MS = 15_000

NowMs = Callable[[], int]


def _rect_payload(rect: RectInfo | None) -> dict[str, int]:
    if rect is None:
        return {}
    return {
        "left": int(rect.left),
        "top": int(rect.top),
        "right": int(rect.right),
        "bottom": int(rect.bottom),
        "width": int(rect.width),
        "height": int(rect.height),
    }


def _window_payload(info: WindowInfo | None, *, sampled_at_ms: int, generation: int) -> dict[str, Any]:
    if info is None:
        return {}
    client = info.client_rect if info.client_rect and info.client_rect.width > 0 and info.client_rect.height > 0 else None
    visible = info.extended_frame_rect if info.extended_frame_rect and info.extended_frame_rect.width > 0 and info.extended_frame_rect.height > 0 else None
    target = client or visible or info.rect
    return {
        "hwnd": int(info.hwnd),
        "hwnd_hex": info.hwnd_hex,
        "title": str(info.title or "")[:512],
        "class_name": str(info.class_name or "")[:256],
        "process_id": int(info.process_id or 0),
        "process_executable": str(info.process_executable or "")[:1024],
        "dpi": int(info.dpi or 96),
        "rect": _rect_payload(info.rect),
        "client_rect_screen": _rect_payload(client),
        "visible_frame_rect_screen": _rect_payload(visible),
        "target_region_screen": _rect_payload(target),
        "sampled_at_ms": int(sampled_at_ms),
        "generation": int(generation),
        "transient_identity": True,
        "durable_hwnd": False,
    }


@dataclass(frozen=True)
class RegisteredAuxiliarySurface:
    surface_id: str
    hwnd: int
    process_id: int
    role: str
    registered_at_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "surface_id": self.surface_id,
            "hwnd": int(self.hwnd),
            "process_id": int(self.process_id),
            "role": self.role,
            "registered_at_ms": int(self.registered_at_ms),
            "transient": True,
        }


class ResidentForegroundContextService:
    def __init__(
        self,
        *,
        window_service: WindowService | None = None,
        now_ms: NowMs | None = None,
        sample_interval_ms: int = DEFAULT_FOREGROUND_SAMPLE_INTERVAL_MS,
        target_retention_ms: int = DEFAULT_FOREGROUND_TARGET_RETENTION_MS,
    ) -> None:
        self._window_service = window_service or WindowService()
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._sample_interval_ms = max(50, int(sample_interval_ms))
        self._target_retention_ms = max(1_000, int(target_retention_ms))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._current: dict[str, Any] = {}
        self._last_external: dict[str, Any] = {}
        self._generation = 0
        self._last_hwnd = 0
        self._auxiliary: dict[str, RegisteredAuxiliarySurface] = {}
        self._last_error = ""

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="resident-foreground-context", daemon=True)
            self._thread.start()

    def _is_auxiliary_locked(self, payload: Mapping[str, Any]) -> bool:
        hwnd = int(payload.get("hwnd", 0) or 0)
        pid = int(payload.get("process_id", 0) or 0)
        for item in self._auxiliary.values():
            if hwnd and int(item.hwnd) == hwnd:
                return True
            if pid and int(item.process_id) == pid:
                return True
        return False

    @observe_background_work('resident_foreground_context.ResidentForegroundContextService.sample_once', counter='')
    def sample_once(self) -> dict[str, Any]:
        now = int(self._now_ms())
        try:
            info = self._window_service.foreground_window()
            hwnd = int(getattr(info, "hwnd", 0) or 0)
            with self._lock:
                if hwnd != self._last_hwnd:
                    self._generation += 1
                    self._last_hwnd = hwnd
                payload = _window_payload(info, sampled_at_ms=now, generation=self._generation)
                self._current = payload
                if payload and not self._is_auxiliary_locked(payload):
                    self._last_external = deepcopy(payload)
                self._last_error = ""
                return deepcopy(payload)
        except Exception as exc:
            with self._lock:
                self._last_error = f"{type(exc).__name__}: {exc}"
            return {}

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample_once()
            self._stop.wait(self._sample_interval_ms / 1000.0)

    def register_auxiliary_surface(self, *, surface_id: str, hwnd: int, process_id: int = 0, role: str = "") -> dict[str, Any]:
        sid = str(surface_id or "").strip()[:256]
        if not sid or int(hwnd or 0) <= 0:
            raise ValueError("FOREGROUND_AUXILIARY_SURFACE_IDENTITY_REQUIRED")
        item = RegisteredAuxiliarySurface(
            surface_id=sid,
            hwnd=int(hwnd),
            process_id=max(0, int(process_id or 0)),
            role=str(role or "")[:128],
            registered_at_ms=int(self._now_ms()),
        )
        with self._lock:
            self._auxiliary[sid] = item
        return item.to_dict()

    def unregister_auxiliary_surface(self, surface_id: str) -> bool:
        with self._lock:
            return self._auxiliary.pop(str(surface_id or ""), None) is not None

    def snapshot(self, *, refresh: bool = False) -> dict[str, Any]:
        if refresh:
            self.sample_once()
        now = int(self._now_ms())
        with self._lock:
            current = deepcopy(self._current)
            last_external = deepcopy(self._last_external)
            current_aux = bool(current and self._is_auxiliary_locked(current))
            target: dict[str, Any] = {}
            reason = "NO_FOREGROUND_TARGET"
            if current and not current_aux:
                target = deepcopy(current)
                reason = "CURRENT_EXTERNAL_FOREGROUND"
            elif last_external:
                age = max(0, now - int(last_external.get("sampled_at_ms", 0) or 0))
                if age <= self._target_retention_ms:
                    target = deepcopy(last_external)
                    reason = "RECENT_EXTERNAL_BEFORE_AUXILIARY_SURFACE"
            if target:
                target["age_ms"] = max(0, now - int(target.get("sampled_at_ms", 0) or 0))
                target["fresh"] = int(target["age_ms"]) <= self._target_retention_ms
            return {
                "schema": RESIDENT_FOREGROUND_CONTEXT_SCHEMA,
                "contract": RESIDENT_FOREGROUND_CONTEXT_CONTRACT,
                "supported": bool(self._window_service.is_windows),
                "sample_interval_ms": int(self._sample_interval_ms),
                "target_retention_ms": int(self._target_retention_ms),
                "sampler_thread_alive": bool(self._thread and self._thread.is_alive()),
                "current": current,
                "current_is_registered_auxiliary": current_aux,
                "target": target,
                "target_reason": reason,
                "registered_auxiliary_surfaces": [item.to_dict() for item in self._auxiliary.values()],
                "last_error": self._last_error,
                "capture_authority": False,
                "execution_authority": False,
                "input_authority": False,
                "runner_authority": False,
                "runtime_plan_generation_authority": False,
                "shell_authority": False,
                "durable_hwnd": False,
            }

    def health(self) -> dict[str, Any]:
        return self.snapshot(refresh=False)

    def close(self, *, timeout_s: float = 0.5) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(timeout_s)))


__all__ = [
    "RESIDENT_FOREGROUND_CONTEXT_SCHEMA",
    "RESIDENT_FOREGROUND_CONTEXT_CONTRACT",
    "ResidentForegroundContextService",
]
