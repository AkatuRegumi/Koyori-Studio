"""Bounded, read-only live activity feed for the Koyori desktop status HUD.

This module is pure visualization telemetry. It owns no Runner, RuntimePlan,
capture, input, or Resident mutation authority. When no HUD process is active
(and no explicit override env var is set), all emitters short-circuit with zero
disk I/O.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Mapping, Sequence

HUD_LIVE_ACTIVITY_SCHEMA = "koyori_hud_live_activity_v1"
HUD_ACTIVITY_FILENAME = "koyori_hud_live_activity.json"
HUD_ACTIVITY_PATH_ENV = "AUTOMATION_STUDIO_HUD_ACTIVITY_PATH"
_RESIDENT_STATE_DIR_ENV = "AUTOMATION_STUDIO_RESIDENT_STATE_DIR"
_RESIDENT_STATE_DIR_NAME = "resident_state"
_HUD_STATUS_FILENAME = "koyori_resident_hud_status.json"

MAX_RECENT_ACTIONS = 6
MAX_OVERLAY_MARKERS = 8
_ACTIVE_CHECK_INTERVAL_S = 0.5
_PROGRESS_WRITE_INTERVAL_S = 0.16
_MATCH_DEDUP_MS = 350

_KEY_LABELS = {
    "escape": "Esc",
    "esc": "Esc",
    "return": "Enter",
    "enter": "Enter",
    "space": "Space",
    "tab": "Tab",
    "backspace": "Backspace",
    "delete": "Del",
    "control": "Ctrl",
    "ctrl": "Ctrl",
    "shift": "Shift",
    "alt": "Alt",
    "win": "Win",
    "left": "←",
    "right": "→",
    "up": "↑",
    "down": "↓",
}


def resolve_hud_activity_path(state_dir: str | Path | None = None) -> Path:
    explicit = str(os.environ.get(HUD_ACTIVITY_PATH_ENV, "") or "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve(strict=False)
    if state_dir is not None:
        base = Path(state_dir).expanduser().resolve(strict=False)
    else:
        configured = str(os.environ.get(_RESIDENT_STATE_DIR_ENV, "") or "").strip()
        base = (
            Path(configured).expanduser().resolve(strict=False)
            if configured
            else (Path.cwd() / _RESIDENT_STATE_DIR_NAME).expanduser().resolve(strict=False)
        )
    return base / HUD_ACTIVITY_FILENAME


def format_key_label(key: str) -> str:
    raw = str(key or "").strip()
    if not raw:
        return ""
    lower = raw.lower()
    if lower in _KEY_LABELS:
        return _KEY_LABELS[lower]
    if len(raw) == 1:
        return raw.upper()
    if lower.startswith("f") and lower[1:].isdigit():
        return raw.upper()
    return raw


def clean_blueprint_title(project_name: str = "", source_path: str = "") -> str:
    name = str(project_name or "").strip()
    if name:
        return name
    raw = str(source_path or "").strip()
    if not raw:
        return ""
    leaf = Path(raw).name
    for suffix in (".blueprint_v2.json", ".blueprint.json", ".json"):
        if leaf.endswith(suffix):
            leaf = leaf[: -len(suffix)]
            break
    return leaf


def clean_node_label(node_id: str) -> str:
    raw = str(node_id or "").strip()
    if not raw:
        return ""
    if "/" in raw:
        raw = raw.rsplit("/", 1)[-1]
    return raw


def _now_ms() -> int:
    return int(time.time() * 1000)


def _finite_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            ival = int(round(float(value)))
            return ival
        except (ValueError, OverflowError):
            return None
    return None


@dataclass
class _EmitterState:
    lock: threading.Lock
    seq: int
    run: dict[str, Any]
    recent: deque[dict[str, Any]]
    markers: deque[dict[str, Any]]
    last_active_check_mono: float
    last_active_path: Path | None
    last_active_result: bool
    last_progress_write_mono: float
    last_match_ts_by_node: dict[str, int]


_STATE = _EmitterState(
    lock=threading.Lock(),
    seq=0,
    run={},
    recent=deque(maxlen=MAX_RECENT_ACTIONS),
    markers=deque(maxlen=MAX_OVERLAY_MARKERS),
    last_active_check_mono=0.0,
    last_active_path=None,
    last_active_result=False,
    last_progress_write_mono=0.0,
    last_match_ts_by_node={},
)


def reset_hud_live_activity_cache() -> None:
    """Clear in-process telemetry state (primarily for deterministic unit tests)."""
    _drain_hud_writer()
    with _STATE.lock:
        _STATE.seq = 0
        _STATE.run = {}
        _STATE.recent.clear()
        _STATE.markers.clear()
        _STATE.last_active_check_mono = 0.0
        _STATE.last_active_path = None
        _STATE.last_active_result = False
        _STATE.last_progress_write_mono = 0.0
        _STATE.last_match_ts_by_node.clear()


def _hud_active_locked(target_path: Path) -> bool:
    if str(os.environ.get(HUD_ACTIVITY_PATH_ENV, "") or "").strip():
        return True
    now = time.monotonic()
    if (
        _STATE.last_active_path == target_path
        and (now - _STATE.last_active_check_mono) < _ACTIVE_CHECK_INTERVAL_S
    ):
        return _STATE.last_active_result
    _STATE.last_active_path = target_path
    _STATE.last_active_check_mono = now
    status_path = target_path.parent / _HUD_STATUS_FILENAME
    try:
        if not status_path.is_file():
            _STATE.last_active_result = False
            return False
        payload = json.loads(status_path.read_text(encoding="utf-8"))
        active = isinstance(payload, Mapping) and str(payload.get("process_state", "")) == "RUNNING"
        _STATE.last_active_result = active
        return active
    except (OSError, json.JSONDecodeError, ValueError):
        _STATE.last_active_result = False
        return False


def is_hud_live_activity_active(state_dir: str | Path | None = None) -> bool:
    target_path = resolve_hud_activity_path(state_dir)
    with _STATE.lock:
        return _hud_active_locked(target_path)


_WRITER_LOCK = threading.Lock()
_WRITER_CV = threading.Condition(_WRITER_LOCK)
_WRITER_PENDING: tuple[Path, str] | None = None
_WRITER_INFLIGHT = False
_WRITER_THREAD: threading.Thread | None = None


def _write_hud_snapshot_sync(target_path: Path, text: str) -> None:
    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        temp = target_path.with_name(f".{target_path.name}.{os.getpid()}.tmp")
        temp.write_text(text, encoding="utf-8")
        for attempt in range(3):
            try:
                os.replace(temp, target_path)
                break
            except PermissionError:
                if attempt == 2:
                    temp.unlink(missing_ok=True)
                else:
                    time.sleep(0.005)
    except OSError:
        # Telemetry must never disrupt execution.
        pass


def _hud_writer_loop() -> None:
    global _WRITER_PENDING, _WRITER_INFLIGHT
    while True:
        with _WRITER_CV:
            while _WRITER_PENDING is None:
                _WRITER_INFLIGHT = False
                _WRITER_CV.notify_all()
                _WRITER_CV.wait()
            target_path, text = _WRITER_PENDING
            _WRITER_PENDING = None
            _WRITER_INFLIGHT = True
        _write_hud_snapshot_sync(target_path, text)


def _enqueue_hud_write(target_path: Path, text: str) -> None:
    global _WRITER_PENDING, _WRITER_THREAD
    with _WRITER_CV:
        _WRITER_PENDING = (target_path, text)
        if _WRITER_THREAD is None or not _WRITER_THREAD.is_alive():
            _WRITER_THREAD = threading.Thread(
                target=_hud_writer_loop,
                name="koyori-hud-telemetry-writer",
                daemon=True,
            )
            _WRITER_THREAD.start()
        _WRITER_CV.notify_all()


def _drain_hud_writer(timeout_s: float = 0.5) -> None:
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    with _WRITER_CV:
        while _WRITER_PENDING is not None or _WRITER_INFLIGHT:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                return
            _WRITER_CV.wait(timeout=remaining)


def _flush_locked(target_path: Path) -> None:
    now = _now_ms()
    # Prune expired markers before writing to keep the file compact.
    kept = deque(
        (m for m in _STATE.markers if now - int(m.get("ts_ms", 0)) <= max(1500, int(m.get("ttl_ms", 1000)) + 500)),
        maxlen=MAX_OVERLAY_MARKERS,
    )
    _STATE.markers = kept
    payload = {
        "schema": HUD_LIVE_ACTIVITY_SCHEMA,
        "updated_at_ms": now,
        "process_id": int(os.getpid()),
        "run": dict(_STATE.run),
        "recent": list(_STATE.recent),
        "markers": list(_STATE.markers),
    }
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    _enqueue_hud_write(target_path, text)


def record_hud_run_state(
    *,
    run_id: str,
    project_name: str = "",
    source_blueprint_path: str = "",
    active: bool,
    state: str = "",
    dry_run: bool = False,
    real_input: bool = False,
    current_node: str = "",
    task_progress: Mapping[str, Any] | None = None,
    force: bool = False,
) -> None:
    target_path = resolve_hud_activity_path()
    with _STATE.lock:
        if not _hud_active_locked(target_path):
            return
        now_mono = time.monotonic()
        is_new_run = str(run_id or "") != str(_STATE.run.get("run_id", ""))
        if is_new_run and active:
            _STATE.recent.clear()
            _STATE.markers.clear()
            _STATE.last_match_ts_by_node.clear()
        elif not force and active and (now_mono - _STATE.last_progress_write_mono) < _PROGRESS_WRITE_INTERVAL_S:
            return
        progress = dict(task_progress) if isinstance(task_progress, Mapping) else {}
        title = clean_blueprint_title(project_name, source_blueprint_path) or str(_STATE.run.get("title", "") or "")
        _STATE.run = {
            "run_id": str(run_id or ""),
            "title": title,
            "active": bool(active),
            "state": str(state or ("running" if active else "finished")),
            "dry_run": bool(dry_run),
            "real_input": bool(real_input),
            "current_node": clean_node_label(current_node or str(progress.get("current_node", "") or "")),
            "current_round": int(progress.get("current_round", _STATE.run.get("current_round", 0)) or 0),
            "target_rounds": int(progress.get("target_rounds", _STATE.run.get("target_rounds", 0)) or 0),
            "completed_rounds": int(progress.get("completed_rounds", _STATE.run.get("completed_rounds", 0)) or 0),
            "verified_rounds": int(progress.get("verified_rounds", _STATE.run.get("verified_rounds", 0)) or 0),
            "elapsed_ms": int(progress.get("elapsed_ms", _STATE.run.get("elapsed_ms", 0)) or 0),
            "updated_at_ms": _now_ms(),
        }
        _STATE.last_progress_write_mono = now_mono
        _flush_locked(target_path)


def record_hud_input_action(
    *,
    action: str,
    ok: bool,
    dry_run: bool = False,
    screen_x: int | None = None,
    screen_y: int | None = None,
    end_x: int | None = None,
    end_y: int | None = None,
    button: str = "left",
    key: str = "",
    keys: Sequence[str] = (),
    hold_ms: int = 0,
    text: str = "",
    dx: int | None = None,
    dy: int | None = None,
    delta: int | None = None,
    node_id: str = "",
    target_label: str = "",
) -> None:
    target_path = resolve_hud_activity_path()
    with _STATE.lock:
        if not _hud_active_locked(target_path):
            return
        ts = _now_ms()
        _STATE.seq += 1
        seq = _STATE.seq
        sx, sy = _finite_int(screen_x), _finite_int(screen_y)
        ex, ey = _finite_int(end_x), _finite_int(end_y)
        act = str(action or "")
        btn_label = {"left": "", "right": "右键", "middle": "中键"}.get(str(button or "left").lower(), str(button))
        prefix = "演练 " if dry_run else ""

        kind = "action"
        label = act
        detail = ""
        marker: dict[str, Any] | None = None

        if act in {"mouse_click", "mouse_double_click", "mouse_press", "mouse_down"}:
            kind = "double_click" if act == "mouse_double_click" else "click"
            verb = "双击" if kind == "double_click" else ("按下" if act == "mouse_down" else "点击")
            target_part = f"「{target_label}」" if target_label else ""
            coord_part = f"({sx}, {sy})" if sx is not None and sy is not None else ""
            label = f"{prefix}{btn_label}{verb} {target_part}{coord_part}".strip()
            if sx is not None and sy is not None:
                marker = {
                    "seq": seq,
                    "ts_ms": ts,
                    "ttl_ms": 800,
                    "kind": kind,
                    "label": target_label or f"{btn_label}{verb}",
                    "x": sx,
                    "y": sy,
                    "ok": bool(ok),
                }
        elif act == "mouse_drag":
            kind = "drag"
            label = f"{prefix}拖拽"
            if sx is not None and sy is not None and ex is not None and ey is not None:
                detail = f"({sx},{sy})→({ex},{ey})"
                marker = {
                    "seq": seq,
                    "ts_ms": ts,
                    "ttl_ms": 950,
                    "kind": "drag",
                    "label": "拖拽",
                    "x": sx,
                    "y": sy,
                    "x2": ex,
                    "y2": ey,
                    "ok": bool(ok),
                }
        elif act == "mouse_scroll":
            kind = "scroll"
            direction = "向上滚轮" if (delta or 0) > 0 else "向下滚轮"
            label = f"{prefix}{direction}"
            if sx is not None and sy is not None:
                detail = f"({sx}, {sy})"
                marker = {
                    "seq": seq,
                    "ts_ms": ts,
                    "ttl_ms": 650,
                    "kind": "click",
                    "label": direction,
                    "x": sx,
                    "y": sy,
                    "ok": bool(ok),
                }
        elif act == "mouse_move_relative":
            kind = "move_relative"
            ddx, ddy = _finite_int(dx) or 0, _finite_int(dy) or 0
            label = f"{prefix}视角移动 ({ddx:+d}, {ddy:+d})"
        elif act == "mouse_move":
            kind = "click"
            label = f"{prefix}移动指针 ({sx}, {sy})" if sx is not None and sy is not None else f"{prefix}移动指针"
            if sx is not None and sy is not None:
                marker = {
                    "seq": seq,
                    "ts_ms": ts,
                    "ttl_ms": 500,
                    "kind": "click",
                    "label": "移动",
                    "x": sx,
                    "y": sy,
                    "ok": bool(ok),
                }
        elif act in {"key_press", "key_down", "key_up"}:
            kind = "key"
            k = format_key_label(key) or "?"
            if act == "key_down":
                label = f"{prefix}按住 [{k}]"
                badge = f"{k} ↓"
            elif act == "key_up":
                label = f"{prefix}松开 [{k}]"
                badge = f"{k} ↑"
            elif hold_ms and int(hold_ms) >= 120:
                label = f"{prefix}长按 [{k}] {int(hold_ms)}ms"
                badge = f"{k} · {int(hold_ms)}ms"
            else:
                label = f"{prefix}按键 [{k}]"
                badge = k
            marker = {
                "seq": seq,
                "ts_ms": ts,
                "ttl_ms": 950,
                "kind": "key",
                "label": badge,
                "ok": bool(ok),
            }
        elif act in {"hotkey", "key_sequence"}:
            kind = "hotkey"
            parts = [format_key_label(item) for item in keys if str(item or "").strip()]
            sep = " + " if act == "hotkey" else " → "
            combo = sep.join(parts) or format_key_label(key) or "?"
            if hold_ms and int(hold_ms) >= 120:
                label = f"{prefix}组合 [{combo}] {int(hold_ms)}ms"
            else:
                label = f"{prefix}组合 [{combo}]" if act == "hotkey" else f"{prefix}连按 [{combo}]"
            marker = {
                "seq": seq,
                "ts_ms": ts,
                "ttl_ms": 1000,
                "kind": "key",
                "label": combo,
                "ok": bool(ok),
            }
        elif act == "type_text":
            kind = "text"
            snippet = str(text or "").replace("\n", " ").strip()
            if len(snippet) > 16:
                snippet = snippet[:15] + "…"
            label = f"{prefix}输入「{snippet}」" if snippet else f"{prefix}输入文本"
            marker = {
                "seq": seq,
                "ts_ms": ts,
                "ttl_ms": 1000,
                "kind": "key",
                "label": f"文本: {snippet}" if snippet else "输入文本",
                "ok": bool(ok),
            }
        else:
            return

        if not ok:
            label = f"失败 · {label}"
        _STATE.recent.append(
            {
                "seq": seq,
                "ts_ms": ts,
                "kind": kind,
                "label": label,
                "detail": detail,
                "node": clean_node_label(node_id),
                "ok": bool(ok),
            }
        )
        if marker is not None:
            _STATE.markers.append(marker)
        _flush_locked(target_path)


def record_hud_recognition_hit(
    *,
    node_id: str,
    label: str = "",
    score: float = 0.0,
    screen_box: tuple[int, int, int, int] | None = None,
) -> None:
    target_path = resolve_hud_activity_path()
    with _STATE.lock:
        if not _hud_active_locked(target_path):
            return
        ts = _now_ms()
        key = str(node_id or label or "match")
        last_ts = _STATE.last_match_ts_by_node.get(key, 0)
        if ts - last_ts < _MATCH_DEDUP_MS:
            return
        _STATE.last_match_ts_by_node[key] = ts
        _STATE.seq += 1
        seq = _STATE.seq
        name = str(label or "").strip() or clean_node_label(node_id) or "目标"
        score_text = f"{float(score):.2f}" if isinstance(score, (int, float)) and score > 0 else ""
        display = f"识别「{name}」 {score_text}".strip()
        _STATE.recent.append(
            {
                "seq": seq,
                "ts_ms": ts,
                "kind": "match",
                "label": display,
                "detail": "",
                "node": clean_node_label(node_id),
                "ok": True,
            }
        )
        if screen_box is not None:
            bx, by, bw, bh = screen_box
            if bw > 0 and bh > 0:
                _STATE.markers.append(
                    {
                        "seq": seq,
                        "ts_ms": ts,
                        "ttl_ms": 900,
                        "kind": "box",
                        "label": f"{name} {score_text}".strip(),
                        "score": float(score or 0.0),
                        "x": int(bx),
                        "y": int(by),
                        "width": int(bw),
                        "height": int(bh),
                        "ok": True,
                    }
                )
        _flush_locked(target_path)


def read_hud_live_activity(state_dir: str | Path | None = None) -> dict[str, Any]:
    _drain_hud_writer()
    path = resolve_hud_activity_path(state_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, Mapping) and data.get("schema") == HUD_LIVE_ACTIVITY_SCHEMA:
            return dict(data)
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {}


__all__ = [
    "HUD_ACTIVITY_FILENAME",
    "HUD_ACTIVITY_PATH_ENV",
    "HUD_LIVE_ACTIVITY_SCHEMA",
    "clean_blueprint_title",
    "clean_node_label",
    "format_key_label",
    "is_hud_live_activity_active",
    "read_hud_live_activity",
    "record_hud_input_action",
    "record_hud_recognition_hit",
    "record_hud_run_state",
    "reset_hud_live_activity_cache",
    "resolve_hud_activity_path",
]
