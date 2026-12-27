from __future__ import annotations

"""Compact read-only desktop HUD and screen-space annotation overlay for Koyori.

The HUD is a pure visualization client. It polls only the R2 typed local
control operations ``state_projection`` / ``learning_status`` and reads the
bounded live activity feed written by canonical execution. It cannot submit
tasks, issue run commands, create RuntimePlan, own a Runner, send input,
execute shell commands, or mutate Resident state.

On Windows, both the status pill and the transparent screen-space annotation
overlay request ``WDA_EXCLUDEFROMCAPTURE`` via ``SetWindowDisplayAffinity`` so
Koyori's own WGC/DXGI/BitBlt screen capture never sees the HUD overlays. If
capture exclusion cannot be confirmed on Windows, the full-screen annotation
overlay stays disabled (fail-closed) while the corner card remains available.
"""

import argparse
import ctypes
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Mapping, Sequence

from automation_studio.hud_live_activity import read_hud_live_activity
from automation_studio.resident_hud_presenter import offline_hud_view, present_resident_state
from automation_studio.resident_local_control import (
    CONTROL_LEARNING_STATUS,
    CONTROL_STATE_PROJECTION,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import default_resident_state_dir

RESIDENT_STATUS_HUD_SCHEMA = "resident_status_hud_v0_1"
RESIDENT_STATUS_HUD_CONTRACT = (
    "read_only_semitransparent_desktop_projection_of_resident_state_why_intent_action_"
    "through_authenticated_local_control_no_runner_no_runtimeplan_no_input_no_shell_"
    "no_resident_mutation_v0_1"
)
HUD_STATUS_FILENAME = "koyori_resident_hud_status.json"
HUD_SHUTDOWN_REQUEST_FILENAME = "koyori_resident_hud_shutdown.request"
HUD_LOCK_FILENAME = "koyori_resident_hud.lock"

WDA_EXCLUDEFROMCAPTURE = 0x00000011

_STATE_ACCENTS = {
    "RUNNING": ("#38BDF8", "rgba(56, 189, 248, 36)", "#7DD3FC"),
    "OBSERVING": ("#A78BFA", "rgba(167, 139, 250, 32)", "#C4B5FD"),
    "LEARNING": ("#FBBF24", "rgba(251, 191, 36, 36)", "#FDE68A"),
    "THINKING": ("#FBBF24", "rgba(251, 191, 36, 32)", "#FDE68A"),
    "PAUSED": ("#FB923C", "rgba(251, 146, 60, 36)", "#FDBA74"),
    "STOPPING": ("#FB923C", "rgba(251, 146, 60, 32)", "#FDBA74"),
    "QUARANTINED": ("#FB7185", "rgba(251, 113, 133, 44)", "#FDA4AF"),
    "IDLE": ("#94A3B8", "rgba(148, 163, 184, 24)", "#CBD5E1"),
    "OFFLINE": ("#64748B", "rgba(100, 116, 139, 24)", "#94A3B8"),
    "SHUTTING_DOWN": ("#94A3B8", "rgba(148, 163, 184, 24)", "#CBD5E1"),
    "STOPPED": ("#64748B", "rgba(100, 116, 139, 24)", "#94A3B8"),
}


@dataclass(frozen=True)
class ScreenCoordinateMap:
    """Pairs one Qt logical screen rectangle with its physical pixel bounds."""

    logical_left: float
    logical_top: float
    logical_width: float
    logical_height: float
    physical_left: float
    physical_top: float
    physical_width: float
    physical_height: float
    dpr: float


def _win32_physical_monitors() -> list[tuple[int, int, int, int, bool]]:
    if os.name != "nt":
        return []
    try:
        from ctypes import wintypes

        class _RECT(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]

        monitors: list[tuple[int, int, int, int, bool]] = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(_RECT), wintypes.LPARAM)

        def _enum_proc(hmon, _hdc, _lprect, _lparam):
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                monitors.append((int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top), bool(info.dwFlags & 1)))
            return True

        ctypes.windll.user32.EnumDisplayMonitors(0, 0, callback_type(_enum_proc), 0)
        return monitors
    except Exception:
        return []


def build_screen_coordinate_maps(
    qt_screens: Sequence[tuple[float, float, float, float, float]],
    win32_monitors: Sequence[tuple[int, int, int, int, bool]] = (),
) -> tuple[ScreenCoordinateMap, ...]:
    """Match Qt logical screens to physical pixel rects for accurate DPI projection."""
    maps: list[ScreenCoordinateMap] = []
    remaining = list(win32_monitors)
    for lx, ly, lw, lh, raw_dpr in qt_screens:
        dpr = max(0.5, float(raw_dpr or 1.0))
        expected_pw = round(lw * dpr)
        expected_ph = round(lh * dpr)
        matched_idx = -1
        for idx, (mx, my, mw, mh, _primary) in enumerate(remaining):
            if abs(mw - expected_pw) <= 2 and abs(mh - expected_ph) <= 2:
                # Prefer matching coordinate sign/origin when multiple identical monitors exist.
                if (mx == 0 and lx == 0) or (mx < 0 and lx < 0) or (mx > 0 and lx > 0):
                    matched_idx = idx
                    break
                if matched_idx < 0:
                    matched_idx = idx
        if matched_idx >= 0:
            mx, my, mw, mh, _ = remaining.pop(matched_idx)
            maps.append(ScreenCoordinateMap(lx, ly, lw, lh, float(mx), float(my), float(mw), float(mh), dpr))
        else:
            maps.append(ScreenCoordinateMap(lx, ly, lw, lh, lx * dpr, ly * dpr, lw * dpr, lh * dpr, dpr))
    return tuple(maps)


def physical_to_logical_point(px: float, py: float, maps: Sequence[ScreenCoordinateMap]) -> tuple[float, float]:
    if not maps:
        return float(px), float(py)
    for item in maps:
        if (
            item.physical_left <= px < item.physical_left + item.physical_width
            and item.physical_top <= py < item.physical_top + item.physical_height
        ):
            return (
                item.logical_left + (px - item.physical_left) / item.dpr,
                item.logical_top + (py - item.physical_top) / item.dpr,
            )
    # Fallback to nearest monitor by center distance.
    nearest = min(
        maps,
        key=lambda m: (px - (m.physical_left + m.physical_width * 0.5)) ** 2
        + (py - (m.physical_top + m.physical_height * 0.5)) ** 2,
    )
    return (
        nearest.logical_left + (px - nearest.physical_left) / nearest.dpr,
        nearest.logical_top + (py - nearest.physical_top) / nearest.dpr,
    )


def physical_to_logical_rect(
    px: float, py: float, pw: float, ph: float, maps: Sequence[ScreenCoordinateMap]
) -> tuple[float, float, float, float]:
    x1, y1 = physical_to_logical_point(px, py, maps)
    x2, y2 = physical_to_logical_point(px + pw, py + ph, maps)
    return x1, y1, max(1.0, x2 - x1), max(1.0, y2 - y1)


def apply_capture_exclusion(hwnd: int) -> bool:
    """Ask Windows to hide this overlay HWND from WGC/DXGI/BitBlt capture.

    Returns True when capture exclusion is confirmed (or in non-Windows/offscreen
    environments where real Windows capture does not exist). Returns False on
    real Windows if ``SetWindowDisplayAffinity`` fails so callers fail closed.
    """
    if os.name != "nt":
        return True
    if str(os.environ.get("QT_QPA_PLATFORM", "") or "").strip().lower() == "offscreen":
        return True
    if not hwnd:
        return False
    try:
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(int(hwnd), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _write_status(state_dir: Path, *, process_state: str, connected: bool, resident_state: str = "", reason: str = "") -> None:
    _atomic_write_json(
        state_dir / HUD_STATUS_FILENAME,
        {
            "schema": RESIDENT_STATUS_HUD_SCHEMA,
            "contract": RESIDENT_STATUS_HUD_CONTRACT,
            "process_id": int(os.getpid()),
            "process_state": str(process_state),
            "connected": bool(connected),
            "resident_state": str(resident_state),
            "reason": str(reason),
            "updated_at_ms": int(time.time() * 1000),
            "read_only": True,
            "direct_runner_authority": False,
            "direct_input_authority": False,
            "runtime_plan_generation_authority": False,
            "shell_authority": False,
            "resident_mutation_authority": False,
        },
    )


def wait_for_hud_state(state_dir: Path, expected: str, *, timeout_s: float = 8.0) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.1, float(timeout_s))
    status_path = state_dir / HUD_STATUS_FILENAME
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        try:
            payload = json.loads(status_path.read_text(encoding="utf-8"))
            if isinstance(payload, Mapping):
                last = dict(payload)
                if str(last.get("process_state", "") or "") == str(expected):
                    return last
        except (OSError, json.JSONDecodeError):
            pass
        time.sleep(0.05)
    raise TimeoutError(f"KOYORI_RESIDENT_HUD_WAIT_TIMEOUT: expected={expected!r}; status={last!r}")


def request_hud_stop(state_dir: Path) -> int:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / HUD_SHUTDOWN_REQUEST_FILENAME
    path.write_text(f"requested_at_ms={int(time.time() * 1000)}\n", encoding="utf-8")
    print(f"[OK] Koyori Resident HUD stop requested: {path}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori Resident read-only state HUD")
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--poll-ms", type=int, default=200)
    parser.add_argument("--corner", choices=("top-left", "top-right", "bottom-left", "bottom-right"), default="top-right")
    parser.add_argument("--screen-index", type=int, default=0)
    parser.add_argument("--width", type=int, default=336)
    parser.add_argument("--opacity", type=float, default=0.96)
    parser.add_argument("--interactive", action="store_true", help="Accept mouse input instead of click-through mode")
    parser.add_argument("--no-overlay", action="store_true", help="Disable screen-space click/box/keycap annotations")
    parser.add_argument("--request-stop", action="store_true", help="Ask an already-running HUD process to exit")
    parser.add_argument("--wait-running", action="store_true")
    parser.add_argument("--wait-stopped", action="store_true")
    parser.add_argument("--wait-timeout-s", type=float, default=8.0)
    return parser


def _create_screen_overlay(app: Any) -> Any:
    from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
    from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
    from PySide6.QtWidgets import QWidget

    class ScreenAnnotationOverlay(QWidget):
        """Transparent click-through overlay painting fading clicks, boxes, drags, and keycaps."""

        def __init__(self) -> None:
            flags = (
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.WindowTransparentForInput
            )
            super().__init__(None, flags)
            self.setObjectName("KoyoriHudScreenOverlay")
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

            self._markers: dict[int, dict[str, Any]] = {}
            self._screen_maps: tuple[ScreenCoordinateMap, ...] = ()
            self._virtual_origin = (0.0, 0.0)
            self._keycap_anchor: tuple[float, float] | None = None
            self._capture_excluded = False
            self._enabled = True

            self._anim_timer = QTimer(self)
            self._anim_timer.setInterval(33)
            self._anim_timer.timeout.connect(self._tick)
            self.sync_geometry()

        @property
        def capture_excluded(self) -> bool:
            return self._capture_excluded

        @property
        def overlay_enabled(self) -> bool:
            return self._enabled and self._capture_excluded

        def set_keycap_anchor(self, global_x: float, global_y: float) -> None:
            self._keycap_anchor = (float(global_x), float(global_y))

        def sync_geometry(self) -> None:
            screens = app.screens()
            if not screens:
                return
            primary = app.primaryScreen() or screens[0]
            vgeo = primary.virtualGeometry()
            self.setGeometry(vgeo)
            self._virtual_origin = (float(vgeo.left()), float(vgeo.top()))
            qt_specs = [
                (
                    float(s.geometry().left()),
                    float(s.geometry().top()),
                    float(s.geometry().width()),
                    float(s.geometry().height()),
                    float(s.devicePixelRatio() or 1.0),
                )
                for s in screens
            ]
            self._screen_maps = build_screen_coordinate_maps(qt_specs, _win32_physical_monitors())

        def activate_capture_shield(self) -> bool:
            # Ensure native HWND exists before calling SetWindowDisplayAffinity.
            self.show()
            hwnd = int(self.winId())
            self._capture_excluded = apply_capture_exclusion(hwnd)
            if not self._capture_excluded:
                self.hide()
            return self._capture_excluded

        def set_user_enabled(self, enabled: bool) -> None:
            self._enabled = bool(enabled)
            if not self.overlay_enabled:
                self._anim_timer.stop()
                self._markers.clear()
                self.hide()
            else:
                self.sync_geometry()
                self.show()
                self.update()

        def ingest_markers(self, markers: Sequence[Mapping[str, Any]], *, now_ms: int | None = None) -> None:
            if not self.overlay_enabled:
                return
            now = int(time.time() * 1000) if now_ms is None else int(now_ms)
            added = False
            for raw in markers:
                seq = int(raw.get("seq", 0) or 0)
                if seq <= 0 or seq in self._markers:
                    continue
                ts_ms = int(raw.get("ts_ms", now) or now)
                ttl_ms = max(350, int(raw.get("ttl_ms", 900) or 900))
                if (now - ts_ms) > ttl_ms:
                    continue
                self._markers[seq] = {
                    **dict(raw),
                    "_born_mono": time.monotonic() - max(0.0, (now - ts_ms) / 1000.0),
                    "_ttl_s": ttl_ms / 1000.0,
                }
                added = True
            if added:
                if not self.isVisible():
                    self.sync_geometry()
                    self.show()
                if not self._anim_timer.isActive():
                    self._anim_timer.start()
                self.update()

        def _tick(self) -> None:
            now = time.monotonic()
            expired = [seq for seq, item in self._markers.items() if (now - item["_born_mono"]) >= item["_ttl_s"]]
            for seq in expired:
                self._markers.pop(seq, None)
            if not self._markers:
                self._anim_timer.stop()
            self.update()

        def _local_point(self, px: float, py: float) -> QPointF:
            lx, ly = physical_to_logical_point(px, py, self._screen_maps)
            return QPointF(lx - self._virtual_origin[0], ly - self._virtual_origin[1])

        def _local_rect(self, px: float, py: float, pw: float, ph: float) -> QRectF:
            lx, ly, lw, lh = physical_to_logical_rect(px, py, pw, ph, self._screen_maps)
            return QRectF(lx - self._virtual_origin[0], ly - self._virtual_origin[1], lw, lh)

        def _draw_pill(self, painter: QPainter, x: float, y: float, text: str, *, accent: QColor, alpha: float, font_pt: float = 9.0) -> None:
            if not text:
                return
            font = QFont()
            font.setPointSizeF(font_pt)
            font.setBold(True)
            painter.setFont(font)
            fm = QFontMetricsF(font)
            tw = fm.horizontalAdvance(text)
            th = fm.height()
            pad_x, pad_y = 8.0, 3.5
            rect = QRectF(x, y, tw + pad_x * 2, th + pad_y * 2)
            bg = QColor(14, 18, 26, int(225 * alpha))
            border = QColor(accent.red(), accent.green(), accent.blue(), int(220 * alpha))
            painter.setPen(QPen(border, 1.2))
            painter.setBrush(QBrush(bg))
            painter.drawRoundedRect(rect, 7.0, 7.0)
            painter.setPen(QColor(244, 247, 252, int(248 * alpha)))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        def paintEvent(self, _event) -> None:  # noqa: N802
            if not self._markers or not self.overlay_enabled:
                return
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            now = time.monotonic()

            latest_key: dict[str, Any] | None = None
            latest_key_alpha = 0.0

            for item in self._markers.values():
                progress = max(0.0, min(1.0, (now - item["_born_mono"]) / max(0.1, item["_ttl_s"])))
                if progress >= 1.0:
                    continue
                ease = 1.0 - (1.0 - progress) ** 3
                alpha = max(0.0, 1.0 - (progress ** 1.6))
                kind = str(item.get("kind", ""))
                ok = bool(item.get("ok", True))

                if kind in {"click", "double_click"}:
                    pt = self._local_point(float(item.get("x", 0)), float(item.get("y", 0)))
                    accent = QColor("#38BDF8") if ok else QColor("#FB7185")
                    radius = 8.0 + 28.0 * ease
                    ring_color = QColor(accent.red(), accent.green(), accent.blue(), int(225 * alpha))
                    fill_color = QColor(accent.red(), accent.green(), accent.blue(), int(42 * alpha))
                    painter.setPen(QPen(ring_color, 2.2))
                    painter.setBrush(QBrush(fill_color))
                    painter.drawEllipse(pt, radius, radius)
                    if kind == "double_click":
                        r2 = max(4.0, radius * 0.58)
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawEllipse(pt, r2, r2)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(QColor(245, 250, 255, int(245 * alpha))))
                    painter.drawEllipse(pt, 3.5, 3.5)
                    lbl = str(item.get("label", "") or "")
                    if lbl:
                        self._draw_pill(painter, pt.x() + 14.0, pt.y() - 28.0, lbl, accent=accent, alpha=alpha, font_pt=8.5)

                elif kind == "drag":
                    p1 = self._local_point(float(item.get("x", 0)), float(item.get("y", 0)))
                    p2 = self._local_point(float(item.get("x2", 0)), float(item.get("y2", 0)))
                    accent = QColor("#38BDF8") if ok else QColor("#FB7185")
                    pen = QPen(QColor(accent.red(), accent.green(), accent.blue(), int(230 * alpha)), 2.4, Qt.PenStyle.DashLine)
                    painter.setPen(pen)
                    painter.drawLine(p1, p2)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(QColor(accent.red(), accent.green(), accent.blue(), int(230 * alpha))))
                    painter.drawEllipse(p1, 4.5, 4.5)
                    angle = math.atan2(p2.y() - p1.y(), p2.x() - p1.x())
                    arrow = QPainterPath()
                    arrow.moveTo(p2)
                    arrow.lineTo(p2.x() - 11 * math.cos(angle - 0.45), p2.y() - 11 * math.sin(angle - 0.45))
                    arrow.lineTo(p2.x() - 11 * math.cos(angle + 0.45), p2.y() - 11 * math.sin(angle + 0.45))
                    arrow.closeSubpath()
                    painter.drawPath(arrow)

                elif kind == "box":
                    rect = self._local_rect(
                        float(item.get("x", 0)),
                        float(item.get("y", 0)),
                        float(item.get("width", 0)),
                        float(item.get("height", 0)),
                    )
                    accent = QColor("#34D399") if ok else QColor("#FBBF24")
                    painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(215 * alpha)), 1.8))
                    painter.setBrush(QBrush(QColor(accent.red(), accent.green(), accent.blue(), int(28 * alpha))))
                    painter.drawRoundedRect(rect, 5.0, 5.0)
                    # Crisp corner brackets
                    corner = min(12.0, rect.width() * 0.28, rect.height() * 0.28)
                    bracket_pen = QPen(QColor(accent.red(), accent.green(), accent.blue(), int(250 * alpha)), 2.6)
                    painter.setPen(bracket_pen)
                    l, t, r, b = rect.left(), rect.top(), rect.right(), rect.bottom()
                    for (x0, y0, x1, y1) in (
                        (l, t + corner, l, t), (l, t, l + corner, t),
                        (r - corner, t, r, t), (r, t, r, t + corner),
                        (l, b - corner, l, b), (l, b, l + corner, b),
                        (r - corner, b, r, b), (r, b, r, b - corner),
                    ):
                        painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
                    lbl = str(item.get("label", "") or "")
                    if lbl:
                        self._draw_pill(painter, l, max(4.0, t - 26.0), lbl, accent=accent, alpha=alpha, font_pt=8.5)

                elif kind == "key":
                    if latest_key is None or int(item.get("seq", 0)) > int(latest_key.get("seq", 0)):
                        latest_key = item
                        latest_key_alpha = alpha

            if latest_key is not None and self._keycap_anchor is not None:
                lbl = str(latest_key.get("label", "") or "").strip()
                if lbl:
                    ax = self._keycap_anchor[0] - self._virtual_origin[0]
                    ay = self._keycap_anchor[1] - self._virtual_origin[1]
                    accent = QColor("#38BDF8") if bool(latest_key.get("ok", True)) else QColor("#FB7185")
                    self._draw_pill(painter, ax, ay, f"⌨  {lbl}", accent=accent, alpha=latest_key_alpha, font_pt=9.5)

            painter.end()

    return ScreenAnnotationOverlay()


def run_hud(args: argparse.Namespace, state_dir: Path) -> int:
    try:
        from PySide6.QtCore import QLockFile, QPoint, QTimer, Qt
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import (
            QApplication,
            QFrame,
            QGraphicsDropShadowEffect,
            QHBoxLayout,
            QLabel,
            QPushButton,
            QVBoxLayout,
            QWidget,
        )
    except Exception as exc:
        print(f"[FAIL] PySide6 is required for Resident HUD: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4

    state_dir.mkdir(parents=True, exist_ok=True)
    shutdown_path = state_dir / HUD_SHUTDOWN_REQUEST_FILENAME
    try:
        shutdown_path.unlink()
    except FileNotFoundError:
        pass

    app = QApplication.instance() or QApplication(sys.argv[:1])
    lock = QLockFile(str(state_dir / HUD_LOCK_FILENAME))
    lock.setStaleLockTime(0)
    if not lock.tryLock(50):
        print("[FAIL] KOYORI_RESIDENT_HUD_ALREADY_RUNNING", file=sys.stderr)
        return 5

    flags = (
        Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Tool
        | Qt.WindowType.WindowDoesNotAcceptFocus
    )
    if not bool(args.interactive):
        flags |= Qt.WindowType.WindowTransparentForInput

    window = QWidget(None, flags)
    window.setObjectName("KoyoriResidentHud")
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    window.setWindowOpacity(max(0.45, min(1.0, float(args.opacity))))
    window.setFixedWidth(max(260, min(520, int(args.width))))

    # Separate tiny non-click-through control strip (overlay toggle + close)
    ctrl_flags = (
        Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Tool
        | Qt.WindowType.WindowDoesNotAcceptFocus
    )
    close_window = QWidget(None, ctrl_flags)
    close_window.setObjectName("KoyoriResidentHudClose")
    close_window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    close_window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    ctrl_layout = QHBoxLayout(close_window)
    ctrl_layout.setContentsMargins(0, 0, 0, 0)
    ctrl_layout.setSpacing(4)

    overlay_button = QPushButton("◎", close_window)
    overlay_button.setObjectName("KoyoriHudOverlayToggle")
    overlay_button.setCheckable(True)
    overlay_button.setChecked(not bool(getattr(args, "no_overlay", False)))
    overlay_button.setFixedSize(22, 22)
    overlay_button.setStyleSheet(
        "QPushButton { color: rgba(200,214,232,220); background: rgba(34,40,52,230); "
        "border: 1px solid rgba(255,255,255,40); border-radius: 11px; font-size: 12px; }"
        "QPushButton:checked { color: #38BDF8; background: rgba(18,48,68,235); border-color: rgba(56,189,248,150); }"
        "QPushButton:hover { background: rgba(56,66,84,240); }"
    )
    ctrl_layout.addWidget(overlay_button)

    close_button = QPushButton("×", close_window)
    close_button.setToolTip("关闭状态 HUD")
    close_button.setFixedSize(22, 22)
    close_button.setStyleSheet(
        "QPushButton { color: rgba(235,240,248,230); background: rgba(34,40,52,230); "
        "border: 1px solid rgba(255,255,255,40); border-radius: 11px; font-size: 14px; }"
        "QPushButton:hover { background: rgba(145,48,58,240); border-color: rgba(251,113,133,180); }"
    )
    close_button.clicked.connect(app.quit)
    ctrl_layout.addWidget(close_button)
    close_window.adjustSize()

    panel = QFrame(window)
    panel.setObjectName("panel")
    shadow = QGraphicsDropShadowEffect(panel)
    shadow.setBlurRadius(20.0)
    shadow.setOffset(0.0, 4.0)
    panel.setGraphicsEffect(shadow)

    root = QVBoxLayout(window)
    root.setContentsMargins(6, 6, 6, 6)
    root.addWidget(panel)

    layout = QVBoxLayout(panel)
    layout.setContentsMargins(14, 11, 14, 11)
    layout.setSpacing(6)

    # Row 1: Dot + コヨリ + State Pill + Mode/Progress Pill (leaves right margin for tiny controls)
    header = QHBoxLayout()
    header.setContentsMargins(0, 0, 52, 0)
    header.setSpacing(7)

    status_dot = QLabel("●", panel)
    status_dot.setObjectName("statusDot")
    header.addWidget(status_dot)

    brand = QLabel("コヨリ", panel)
    brand_font = QFont()
    brand_font.setPointSize(10)
    brand_font.setBold(True)
    brand.setFont(brand_font)
    brand.setObjectName("brand")
    header.addWidget(brand)

    state_pill = QLabel("未连接", panel)
    state_pill.setObjectName("statePill")
    header.addWidget(state_pill)

    meta_pill = QLabel("", panel)
    meta_pill.setObjectName("metaPill")
    meta_pill.hide()
    header.addWidget(meta_pill)

    header.addStretch(1)
    layout.addLayout(header)

    # Row 2: Crisp 1-line primary headline
    headline = QLabel("正在连接…", panel)
    headline.setObjectName("headline")
    hl_font = QFont()
    hl_font.setPointSize(10)
    hl_font.setBold(True)
    headline.setFont(hl_font)
    headline.setWordWrap(True)
    layout.addWidget(headline)

    # Optional concise subline (only shown when informative)
    subline = QLabel("", panel)
    subline.setObjectName("subline")
    subline.setWordWrap(True)
    subline.hide()
    layout.addWidget(subline)

    # Recent action feed (up to 3 compact rows, hidden when idle)
    divider = QFrame(panel)
    divider.setObjectName("divider")
    divider.setFixedHeight(1)
    divider.hide()
    layout.addWidget(divider)

    action_rows: list[QLabel] = []
    for idx in range(3):
        row = QLabel("", panel)
        row.setObjectName("actionPrimary" if idx == 0 else "actionSecondary")
        row.setWordWrap(False)
        row.hide()
        layout.addWidget(row)
        action_rows.append(row)

    warning = QLabel("", panel)
    warning.setObjectName("warning")
    warning.setWordWrap(True)
    warning.hide()
    layout.addWidget(warning)

    overlay = _create_screen_overlay(app)

    def _apply_theme(state_code: str) -> None:
        dot_color, pill_bg, pill_fg = _STATE_ACCENTS.get(state_code, _STATE_ACCENTS["IDLE"])
        panel.setStyleSheet(
            f"QFrame#panel {{ background: rgba(15, 18, 26, 240); "
            f"border: 1px solid rgba(255, 255, 255, 36); border-left: 3px solid {dot_color}; border-radius: 13px; }}"
            f"QLabel#statusDot {{ color: {dot_color}; font-size: 11px; background: transparent; }}"
            "QLabel#brand { color: #F1F5F9; background: transparent; }"
            f"QLabel#statePill {{ color: {pill_fg}; background: {pill_bg}; border-radius: 6px; padding: 1px 7px; font-size: 11px; font-weight: 600; }}"
            "QLabel#metaPill { color: #CBD5E1; background: rgba(255, 255, 255, 18); border-radius: 6px; padding: 1px 6px; font-size: 10px; }"
            "QLabel#headline { color: #F8FAFC; background: transparent; }"
            "QLabel#subline { color: #94A3B8; font-size: 11px; background: transparent; }"
            "QFrame#divider { background: rgba(255, 255, 255, 22); border: none; }"
            "QLabel#actionPrimary { color: #E0F2FE; font-size: 11px; font-weight: 600; background: transparent; }"
            "QLabel#actionSecondary { color: #94A3B8; font-size: 11px; background: transparent; }"
            "QLabel#warning { color: #FDE68A; font-size: 11px; background: transparent; }"
        )

    def place_window() -> None:
        screens = app.screens()
        if not screens:
            return
        index = max(0, min(int(args.screen_index), len(screens) - 1))
        geo = screens[index].availableGeometry()
        window.adjustSize()
        margin = 18
        if args.corner == "top-left":
            point = QPoint(geo.left() + margin, geo.top() + margin)
        elif args.corner == "top-right":
            point = QPoint(geo.right() - window.width() - margin + 1, geo.top() + margin)
        elif args.corner == "bottom-left":
            point = QPoint(geo.left() + margin, geo.bottom() - window.height() - margin + 1)
        else:
            point = QPoint(geo.right() - window.width() - margin + 1, geo.bottom() - window.height() - margin + 1)
        window.move(point)
        close_window.move(window.x() + window.width() - close_window.width() - 14, window.y() + 15)
        close_window.raise_()
        if args.corner.startswith("bottom"):
            overlay.set_keycap_anchor(window.x() + 10, max(12, window.y() - 36))
        else:
            overlay.set_keycap_anchor(window.x() + 10, window.y() + window.height() + 6)

    def _on_overlay_toggled(checked: bool) -> None:
        overlay.set_user_enabled(checked)
        if not overlay.capture_excluded:
            overlay_button.setChecked(False)
            overlay_button.setToolTip("当前系统未确认防截屏隔离，屏幕标注已安全关闭")
        else:
            overlay_button.setToolTip("屏幕标注（点击/识别框/键帽）· 已防截屏入镜" if checked else "已隐藏屏幕标注（点击开启）")

    overlay_button.toggled.connect(_on_overlay_toggled)

    client = ResidentLocalControlClient(state_dir, timeout_s=0.35)
    last_signature = ""
    last_state_code = ""

    def apply_view(view: Any) -> None:
        nonlocal last_signature, last_state_code
        if view.markers:
            overlay.ingest_markers(view.markers)
        signature = f"{view.connected}:{view.revision_signature}:{view.warning}"
        if signature == last_signature:
            return
        last_signature = signature
        if view.state != last_state_code:
            last_state_code = view.state
            _apply_theme(view.state)

        state_pill.setText(view.state_label)
        meta_parts = [part for part in (view.mode_badge, view.progress_badge) if part]
        if meta_parts:
            meta_pill.setText(" · ".join(meta_parts))
            meta_pill.show()
        else:
            meta_pill.hide()

        headline.setText(view.headline or view.intent or view.state_label)
        if view.subline:
            subline.setText(view.subline)
            subline.show()
        else:
            subline.hide()

        recent = tuple(view.recent_actions or ())
        divider.setVisible(bool(recent))
        for idx, row in enumerate(action_rows):
            if idx < len(recent):
                item = recent[idx]
                text = f"{item.get('icon', '•')}  {item.get('label', '')}"
                if item.get("detail"):
                    text += f"  {item['detail']}"
                if len(text) > 38:
                    text = text[:37] + "…"
                row.setText(text)
                row.show()
            else:
                row.hide()

        warning.setText(f"⚠ {view.warning}" if view.warning else "")
        warning.setVisible(bool(view.warning))
        window.adjustSize()
        place_window()
        _write_status(
            state_dir,
            process_state="RUNNING",
            connected=bool(view.connected),
            resident_state=str(view.state),
        )

    def poll() -> None:
        if shutdown_path.exists():
            try:
                shutdown_path.unlink()
            except OSError:
                pass
            app.quit()
            return
        live_activity = read_hud_live_activity(state_dir)
        try:
            response = client.request(CONTROL_STATE_PROJECTION)
            if not bool(response.get("ok", False)):
                raise RuntimeError(str(response.get("reason", "CONTROL_FAILED")))
            result = response.get("result", {})
            if not isinstance(result, Mapping):
                raise RuntimeError("invalid state projection response")
            learning_result: Mapping[str, Any] = {}
            try:
                learning_response = client.request(CONTROL_LEARNING_STATUS, {"refresh": False})
                candidate = learning_response.get("result", {}) if bool(learning_response.get("ok", False)) else {}
                if isinstance(candidate, Mapping):
                    learning_result = candidate
            except Exception:
                # Learning projection is supplemental HUD context only. A failure
                # must never turn an otherwise healthy Resident state projection offline.
                learning_result = {}
            apply_view(present_resident_state(result, learning_result, live_activity))
        except Exception as exc:
            apply_view(offline_hud_view(f"{type(exc).__name__}: {exc}", live_activity))

    timer = QTimer(window)
    timer.setInterval(max(120, int(args.poll_ms)))
    timer.timeout.connect(poll)

    _apply_theme("OFFLINE")
    _write_status(state_dir, process_state="STARTING", connected=False, resident_state="OFFLINE")
    window.show()
    close_window.show()
    # Exclude both status card and control buttons from Windows screen capture as well.
    apply_capture_exclusion(int(window.winId()))
    apply_capture_exclusion(int(close_window.winId()))
    shield_ok = overlay.activate_capture_shield()
    if bool(getattr(args, "no_overlay", False)) or not shield_ok:
        overlay.set_user_enabled(False)
        overlay_button.setChecked(False)
    _on_overlay_toggled(overlay_button.isChecked())

    poll()
    place_window()
    timer.start()

    try:
        rc = int(app.exec())
        return rc
    finally:
        timer.stop()
        overlay.set_user_enabled(False)
        overlay.close()
        close_window.close()
        _write_status(state_dir, process_state="STOPPED", connected=False, resident_state="OFFLINE", reason="hud_exit")
        try:
            shutdown_path.unlink()
        except FileNotFoundError:
            pass
        lock.unlock()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    state_dir = Path(args.state_dir).expanduser().resolve(strict=False) if args.state_dir else default_resident_state_dir()
    if args.request_stop:
        return request_hud_stop(state_dir)
    if args.wait_running:
        status = wait_for_hud_state(state_dir, "RUNNING", timeout_s=args.wait_timeout_s)
        print(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    if args.wait_stopped:
        status = wait_for_hud_state(state_dir, "STOPPED", timeout_s=args.wait_timeout_s)
        print(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    return run_hud(args, state_dir)


if __name__ == "__main__":
    raise SystemExit(main())
