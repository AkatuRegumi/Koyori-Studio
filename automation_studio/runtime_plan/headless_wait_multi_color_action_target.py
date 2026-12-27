from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .capture_contract import FrameSnapshot
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
from .headless_multi_color_action_target import (
    HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
    _TARGET_POINTS,
    _MISS_POINTS,
    _display_xy,
    _hex_to_rgb,
    _jsonable,
    _match_multi_color,
)
from .models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from .runner import RuntimeProbeResult, RuntimeRunResult, run_minimal_runtime_plan

HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_POLLING = "headless_wait_multi_color_action_target_polling_v0_1"
HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_SAFETY = "headless_wait_multi_color_action_target_timeout_safety_v0_1"
HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_REPORT_SCHEMA = "headless_wait_multi_color_action_target_polling_report_v0_1"
HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA = "headless_wait_multi_color_action_target_timeout_safety_report_v0_1"
HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_JSON = "headless_wait_multi_color_action_target_polling.json"
HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TXT = "headless_wait_multi_color_action_target_polling.txt"
HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_JSON = "headless_wait_multi_color_action_target_timeout_safety.json"
HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_TXT = "headless_wait_multi_color_action_target_timeout_safety.txt"


def _make_wait_multi_color_assets(output_dir: Path, *, success_attempt: int = 3, total_attempts: int = 3) -> dict[str, Any]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    width, height = 128, 96
    region_x, region_y = 320, 180

    def make_bgr(*, hit: bool):
        bgr = np.zeros((height, width, 3), dtype=np.uint8)
        bgr[:, :] = (15, 21, 34)
        draw_points = _TARGET_POINTS if hit else _MISS_POINTS
        for point in draw_points:
            local_x = int(point["x"]) - region_x
            local_y = int(point["y"]) - region_y
            rgb = _hex_to_rgb(point["color"])
            bgr[max(0, local_y - 1): local_y + 2, max(0, local_x - 1): local_x + 2] = (rgb[2], rgb[1], rgb[0])
        return bgr

    def to_frame(bgr: Any, frame_id: int) -> FrameSnapshot:
        bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
        return FrameSnapshot(
            width=width,
            height=height,
            pixel_format="bgra8",
            data=bytes(bgra.tobytes()),
            bytes_per_line=width * 4,
            frame_id=frame_id,
            source="synthetic_headless_wait_multi_color_action_target",
            provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
            coordinate_space="screen",
            region=(region_x, region_y, width, height),
            metadata={"no_qpixmap": True, "no_qimage": True, "no_qobject": True, "no_qt_capture_service": True},
        )

    total = max(1, int(total_attempts or 1))
    hit_at = max(1, int(success_attempt or 1))
    frames: list[FrameSnapshot] = []
    for i in range(1, total + 1):
        frames.append(to_frame(make_bgr(hit=(i == hit_at)), i))

    anchor = dict(_TARGET_POINTS[0])
    expected = {
        "x": int(anchor["x"]),
        "y": int(anchor["y"]),
        "anchor_name": str(anchor.get("name", "anchor")),
        "color": str(anchor.get("color", "")),
        "point_count": len(_TARGET_POINTS),
        "offset_x": region_x,
        "offset_y": region_y,
        "frame_width": width,
        "frame_height": height,
        "success_attempt": hit_at,
        "total_attempts": total,
    }
    return {"frames": frames, "expected": expected, "assets_dir": output_dir}


def prepare_headless_wait_multi_color_action_target_assets(project_root: str | Path, *, timeout: bool = False) -> dict[str, Any]:
    root = Path(project_root).resolve()
    assets = _make_wait_multi_color_assets(root / "assets", success_attempt=999 if timeout else 3, total_attempts=3)
    assets["project_root"] = root
    return assets


def _make_plan(*, expected: dict[str, Any], project_name: str) -> RuntimePlan:
    edges = [
        RuntimeEdge(id="e_start_wait_multi_color", kind="exec", src_node="start", src_port="success", dst_node="wait_multi_color_match", dst_port="in"),
        RuntimeEdge(id="e_wait_multi_color_success_target", kind="exec", src_node="wait_multi_color_match", src_port="success", dst_node="target_from_wait_multi_color", dst_port="in"),
        RuntimeEdge(id="e_wait_multi_color_failure_target", kind="exec", src_node="wait_multi_color_match", src_port="failure", dst_node="target_from_wait_multi_color", dst_port="in"),
        RuntimeEdge(id="e_target_click", kind="exec", src_node="target_from_wait_multi_color", src_port="success", dst_node="click_target", dst_port="in"),
        RuntimeEdge(id="e_target_safe", kind="exec", src_node="target_from_wait_multi_color", src_port="failure", dst_node="log_safe", dst_port="in"),
        RuntimeEdge(id="e_click_done", kind="exec", src_node="click_target", src_port="success", dst_node="log_done", dst_port="in"),
    ]
    return RuntimePlan(
        project_name=project_name,
        entry_node="start",
        settings={"input_backend_default": "dry_run"},
        nodes=[
            RuntimeNode(id="start", op="noop"),
            RuntimeNode(id="wait_multi_color_match", op="wait_multi_color_match", params={"points": _TARGET_POINTS, "tolerance": 4, "threshold": 0.99, "match_mode": "all", "anchor": "first", "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            RuntimeNode(
                id="target_from_wait_multi_color",
                op="target_from_recognition",
                params={"anchor": "center", "coordinate_space": "source", "require_match": True, "offset_x": 0, "offset_y": 0},
                input_bindings={"recognition": RuntimeInputBinding(port="recognition", source_node="wait_multi_color_match", source_port="result", source_type="recognition_result", edge_id="e_wait_multi_color_result_target")},
            ),
            RuntimeNode(id="click_target", op="mouse_click", params={"target_mode": "connected_action_target", "button": "left"}, input_bindings={"target": RuntimeInputBinding(port="target", source_node="target_from_wait_multi_color", source_port="target", source_type="action_target", edge_id="e_target_data_click")}),
            RuntimeNode(id="log_done", op="log", params={"message": "headless wait_multi_color_match action target dry-run ok"}),
            RuntimeNode(id="log_safe", op="log", params={"message": "headless wait_multi_color_match timeout safety: no input executed"}),
        ],
        edges=edges,
    )


class _Executor:
    def __init__(self, frames: list[FrameSnapshot]) -> None:
        self.frames = list(frames)

    def __call__(self, node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        if str(node.op) != "wait_multi_color_match":
            return RuntimeProbeResult(False, False, f"headless wait-multi-color executor does not support op={node.op}")
        timeout_s = max(0.0, float(getattr(node, "params", {}).get("timeout", 0.0) or 0.0))
        interval_s = max(0.0, float(getattr(node, "params", {}).get("interval", 0.0) or 0.0))
        max_attempts = max(1, int(timeout_s / interval_s) + 1) if timeout_s > 0 and interval_s > 0 else 1
        last: RuntimeProbeResult | None = None
        attempt_summaries: list[dict[str, Any]] = []
        matched_at = 0
        for attempt in range(1, max_attempts + 1):
            frame = self.frames[min(attempt - 1, len(self.frames) - 1)]
            try:
                result = _match_multi_color(frame, node, plan)
            except Exception as exc:
                return RuntimeProbeResult(False, False, str(exc))
            last = result
            rec = dict(result.recognition_result or {})
            center = rec.get("center") if isinstance(rec.get("center"), dict) else {}
            attempt_summaries.append({
                "attempt": attempt,
                "matched": bool(result.matched),
                "score": rec.get("score"),
                "center": dict(center),
                "point_count": rec.get("point_count", 0),
                "matched_count": rec.get("matched_count", 0),
                "failed_count": rec.get("failed_count", 0),
                "frame_id": frame.frame_id,
            })
            if bool(result.ok and result.matched):
                matched_at = attempt
                break
        if last is None:
            return RuntimeProbeResult(False, False, "headless wait_multi_color produced no attempts")
        recognition = dict(last.recognition_result or {})
        metadata = recognition.setdefault("metadata", {})
        if isinstance(metadata, dict):
            metadata.update({
                "headless_wait_multi_color_action_target_v0_1": True,
                "headless_wait_multi_color_polling_v0_1": True,
                "headless_runtime_route": True,
                "wait_attempts": len(attempt_summaries),
                "wait_attempt_summaries": attempt_summaries,
                "wait_matched_at": matched_at,
                "wait_timeout": bool(not matched_at),
                "wait_timeout_s": timeout_s,
                "wait_interval_s": interval_s,
                "wait_outcome": "found" if matched_at else "timeout",
                "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
                "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            })
        recognition.update({
            "headless_wait_multi_color_polling_v0_1": True,
            "headless_runtime_route": True,
            "wait_attempts": len(attempt_summaries),
            "wait_attempt_summaries": attempt_summaries,
            "wait_matched_at": matched_at,
            "wait_timeout": bool(not matched_at),
            "wait_outcome": "found" if matched_at else "timeout",
            "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
        })
        detail = f"headless_wait_multi_color matched={bool(last.matched)} attempts={len(attempt_summaries)} matched_at={matched_at or '-'}"
        return RuntimeProbeResult(ok=bool(last.ok), matched=bool(last.matched), detail=detail, recognition_result=_jsonable(recognition))


def _run_plan(plan: RuntimePlan, frames: list[FrameSnapshot]) -> RuntimeRunResult:
    result = run_minimal_runtime_plan(plan, probe_executor=_Executor(frames))
    result.metadata = {"headless_wait_multi_color_action_target_polling": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_POLLING}
    return result


def _focus(result: RuntimeRunResult, *, integration: str) -> dict[str, Any]:
    recognition = dict(result.recognition_results.get("wait_multi_color_match", {}))
    target = dict(result.action_targets.get("target_from_wait_multi_color", {}))
    input_result = dict(result.input_results.get("click_target", {}))
    input_meta = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    target_meta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
    rec_meta = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    raw_input_xy = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    input_xy = dict(raw_input_xy) if isinstance(raw_input_xy, dict) else {}
    target_xy = {"x": target.get("x"), "y": target.get("y")} if target else {}
    return _jsonable({
        "schema_version": "headless_wait_multi_color_action_target_focus_v0_1",
        "integration": integration,
        "recognition_node": "wait_multi_color_match",
        "target_node": "target_from_wait_multi_color",
        "input_node": "click_target",
        "matched": bool(recognition.get("matched", False)),
        "score": recognition.get("score"),
        "recognition_center": recognition.get("center", {}),
        "anchor_point": recognition.get("anchor_point", recognition.get("point", {})),
        "anchor_name": recognition.get("anchor_name", ""),
        "anchor_index": recognition.get("anchor_index", 0),
        "match_mode": recognition.get("match_mode", ""),
        "point_count": recognition.get("point_count", 0),
        "matched_count": recognition.get("matched_count", 0),
        "failed_count": recognition.get("failed_count", 0),
        "wait_attempts": recognition.get("wait_attempts", rec_meta.get("wait_attempts", 0)),
        "wait_matched_at": recognition.get("wait_matched_at", rec_meta.get("wait_matched_at", 0)),
        "wait_timeout": bool(recognition.get("wait_timeout", rec_meta.get("wait_timeout", False))),
        "wait_outcome": recognition.get("wait_outcome", rec_meta.get("wait_outcome", "")),
        "wait_attempt_summaries": recognition.get("wait_attempt_summaries", rec_meta.get("wait_attempt_summaries", [])),
        "target_xy": target_xy,
        "input_xy": input_xy,
        "target_exists": bool(target),
        "input_executed": bool(input_result),
        "target_coordinate_space": target.get("coordinate_space", ""),
        "input_backend": input_result.get("backend", ""),
        "input_dry_run": bool(input_result.get("dry_run", True)) if input_result else True,
        "real_input_enabled": bool(input_result.get("real_input_enabled", False)) if input_result else False,
        "provider": recognition.get("headless_runtime_provider", target_meta.get("headless_runtime_provider", "")),
        "coordinate_contract": recognition.get("coordinate_contract", target_meta.get("coordinate_contract", "")),
        "headless_runtime_route": bool(recognition.get("headless_runtime_route", False)),
        "target_source_kind": target.get("source_kind", ""),
        "input_target_source_kind": input_meta.get("source_kind", ""),
    })


def _success_errors(result: RuntimeRunResult, focus: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for label in ("recognition_center", "anchor_point", "target_xy", "input_xy"):
        point = focus.get(label) if isinstance(focus.get(label), dict) else {}
        if int(point.get("x", -9999) or -9999) != int(expected["x"]) or int(point.get("y", -9999) or -9999) != int(expected["y"]):
            errors.append(f"{label} mismatch expected=({expected['x']},{expected['y']}) got=({point.get('x')},{point.get('y')})")
    if not bool(focus.get("matched", False)):
        errors.append("wait_multi_color_match focus must be matched")
    if int(focus.get("wait_attempts", 0) or 0) < 2:
        errors.append("wait_attempts must be >=2")
    if int(focus.get("wait_matched_at", 0) or 0) <= 1:
        errors.append("wait_matched_at must be >1")
    if int(focus.get("matched_count", 0) or 0) != int(expected.get("point_count", 0) or 0):
        errors.append("all configured color points must match in success path")
    if not bool(focus.get("target_exists")) or not bool(focus.get("input_executed")):
        errors.append("success path must create ActionTarget and input dry-run")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)):
        errors.append("input must stay dry_run with real_input_enabled=False")
    if focus.get("coordinate_contract") != HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT:
        errors.append("coordinate contract mismatch")
    return errors


def _timeout_errors(result: RuntimeRunResult, focus: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if bool(focus.get("matched", True)):
        errors.append("timeout path must not be matched")
    if not bool(focus.get("wait_timeout", False)):
        errors.append("wait_timeout must be true")
    if int(focus.get("wait_attempts", 0) or 0) < 2:
        errors.append("timeout wait_attempts must be >=2")
    if bool(focus.get("target_exists", False)):
        errors.append("timeout path must not create ActionTarget")
    if bool(focus.get("input_executed", False)):
        errors.append("timeout path must not execute input dry-run")
    if bool(result.input_results.get("click_target")):
        errors.append("click_target input result must be absent on timeout path")
    if bool(result.action_targets.get("target_from_wait_multi_color")):
        errors.append("target_from_wait_multi_color ActionTarget must be absent on timeout path")
    return errors


def build_headless_wait_multi_color_action_target(*, output_dir: str | Path = "runs/latest", plan: RuntimePlan | None = None, project_root: str | Path = ".", project_path: str | Path | None = None, project_name: str = "") -> dict[str, Any]:
    try:
        assets = prepare_headless_wait_multi_color_action_target_assets(project_root, timeout=False)
        expected = dict(assets["expected"])
        runtime_plan = plan if plan is not None else _make_plan(expected=expected, project_name=project_name or "headless_wait_multi_color_action_target")
        result = _run_plan(runtime_plan, list(assets["frames"]))
        focus = _focus(result, integration=HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_POLLING)
        errors = _success_errors(result, focus, expected)
        payload = {
            "schema_version": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_REPORT_SCHEMA,
            "integration": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_POLLING,
            "ok": bool(result.ok and not errors),
            "project_path": str(project_path or ""),
            "project_name": project_name or runtime_plan.project_name,
            "expected": expected,
            "focus": focus,
            "visited": list(result.visited),
            "run_control": dict(result.run_control),
            "recognition": dict(result.recognition_results.get("wait_multi_color_match", {})),
            "action_target": dict(result.action_targets.get("target_from_wait_multi_color", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "errors": errors,
            "boundary": [
                "V4.23.3 validates wait_multi_color_match headless polling -> ActionTarget -> input.mouse_click dry-run only.",
                "Early polling attempts may miss one or more color points; only a matched all-points result may create ActionTarget xy and input dry-run xy.",
                "The first configured color point remains the anchor ActionTarget xy; input backend remains dry_run and real_input_enabled=False.",
                "Watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred.",
            ],
        }
    except Exception as exc:
        payload = {"schema_version": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_REPORT_SCHEMA, "integration": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_POLLING, "ok": False, "project_path": str(project_path or ""), "error": str(exc), "errors": [str(exc)], "boundary": ["V4.23.3 wait_multi_color_match polling failed before dry-run validation completed."]}
    return _jsonable(payload)


def build_headless_wait_multi_color_action_target_timeout(*, output_dir: str | Path = "runs/latest", plan: RuntimePlan | None = None, project_root: str | Path = ".", project_path: str | Path | None = None, project_name: str = "") -> dict[str, Any]:
    try:
        assets = prepare_headless_wait_multi_color_action_target_assets(project_root, timeout=True)
        expected = dict(assets["expected"])
        runtime_plan = plan if plan is not None else _make_plan(expected=expected, project_name=project_name or "headless_wait_multi_color_action_target_timeout")
        result = _run_plan(runtime_plan, list(assets["frames"]))
        focus = _focus(result, integration=HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_SAFETY)
        errors = _timeout_errors(result, focus)
        payload = {
            "schema_version": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA,
            "integration": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_SAFETY,
            "ok": bool(result.ok and not errors),
            "project_path": str(project_path or ""),
            "project_name": project_name or runtime_plan.project_name,
            "expected": expected,
            "focus": focus,
            "safe_no_input": bool(not focus.get("target_exists") and not focus.get("input_executed")),
            "stale_target_reused": bool(focus.get("target_exists") or focus.get("input_executed")),
            "reason": "wait_multi_color_match_timeout_no_action_target",
            "visited": list(result.visited),
            "run_control": dict(result.run_control),
            "recognition": dict(result.recognition_results.get("wait_multi_color_match", {})),
            "action_target": dict(result.action_targets.get("target_from_wait_multi_color", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "errors": errors,
            "boundary": [
                "V4.23.3 validates wait_multi_color_match timeout safety for the headless polling -> ActionTarget -> input dry-run chain.",
                "The timeout path must not create ActionTarget xy, must not execute input dry-run xy, and must not reuse stale coordinates.",
                "The target_from_recognition node receives the timeout RecognitionResult and routes to failure with require_match=True.",
                "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
                "Watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred.",
            ],
        }
    except Exception as exc:
        payload = {"schema_version": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA, "integration": HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_SAFETY, "ok": False, "project_path": str(project_path or ""), "error": str(exc), "errors": [str(exc)], "boundary": ["V4.23.3 wait_multi_color_match timeout safety failed before no-input validation completed."]}
    return _jsonable(payload)


def check_headless_wait_multi_color_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_POLLING:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("integration") != HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_POLLING:
        errors.append("focus integration marker missing")
    if not bool(focus.get("matched", False)):
        errors.append("wait_multi_color focus must be matched")
    if int(focus.get("wait_attempts", 0) or 0) < 2:
        errors.append("wait_attempts must be >=2")
    if int(focus.get("wait_matched_at", 0) or 0) <= 1:
        errors.append("wait_matched_at must be >1")
    if not bool(focus.get("target_exists", False)):
        errors.append("success focus must include an ActionTarget")
    if not bool(focus.get("input_executed", False)):
        errors.append("success focus must include input dry-run")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)):
        errors.append("input focus must be dry_run and real_input_enabled=False")
    return errors


def check_headless_wait_multi_color_action_target_timeout_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_SAFETY:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("integration") != HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_SAFETY:
        errors.append("focus integration marker missing")
    if bool(focus.get("matched", True)):
        errors.append("timeout focus must not be matched")
    if not bool(focus.get("wait_timeout", False)):
        errors.append("wait_timeout must be true")
    if bool(focus.get("target_exists", False)):
        errors.append("timeout focus must not include an ActionTarget")
    if bool(focus.get("input_executed", False)):
        errors.append("timeout focus must not include input dry-run")
    if not bool(payload.get("safe_no_input", False)):
        errors.append("safe_no_input must be true")
    if bool(payload.get("stale_target_reused", True)):
        errors.append("stale_target_reused must be false")
    return errors


def render_headless_wait_multi_color_action_target_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    exp = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    anchor = focus.get("anchor_point") if isinstance(focus.get("anchor_point"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = [
        "Automation Studio Headless WaitMultiColorMatch ActionTarget Polling v0.1",
        "=========================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path') or '-'}",
        f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}",
        f"Expected anchor: {_display_xy(exp)} name={exp.get('anchor_name') or '-'} color={exp.get('color') or '-'}",
        f"Wait attempts: {focus.get('wait_attempts')} matched_at={focus.get('wait_matched_at')} timeout={focus.get('wait_timeout')}",
        f"MultiColor hit: {focus.get('matched')} point_count={focus.get('point_count')} matched_count={focus.get('matched_count')} failed_count={focus.get('failed_count')} mode={focus.get('match_mode')}",
        f"Recognition anchor: {_display_xy(anchor)} center={_display_xy(rec)} score={focus.get('score')} anchor_name={focus.get('anchor_name')}",
        f"ActionTarget xy: {_display_xy(tgt)} source={focus.get('target_source_kind') or '-'} space={focus.get('target_coordinate_space') or '-'}",
        f"Input dry-run xy: {_display_xy(inp)} backend={focus.get('input_backend') or '-'} dry_run={focus.get('input_dry_run')} real_input={focus.get('real_input_enabled')}",
        f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}",
        "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"),
        "",
        "Boundary:",
    ]
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def render_headless_wait_multi_color_action_target_timeout_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    anchor = focus.get("anchor_point") if isinstance(focus.get("anchor_point"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = [
        "Automation Studio Headless WaitMultiColorMatch Timeout Safety v0.1",
        "==================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path') or '-'}",
        f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}",
        f"WaitMultiColor hit: {focus.get('matched')} point_count={focus.get('point_count')}",
        f"Wait attempts: {focus.get('wait_attempts')} matched_at={focus.get('wait_matched_at')} timeout={focus.get('wait_timeout')}",
        f"Recognition anchor: {_display_xy(anchor)} center={_display_xy(rec)} score={focus.get('score')} matched={focus.get('matched_count')} failed={focus.get('failed_count')}",
        f"ActionTarget xy: {_display_xy(tgt)} exists={focus.get('target_exists')}",
        f"Input dry-run xy: {_display_xy(inp)} executed={focus.get('input_executed')} backend={focus.get('input_backend') or '-'} real_input={focus.get('real_input_enabled')}",
        f"safe_no_input={payload.get('safe_no_input')} stale_target_reused={payload.get('stale_target_reused')} reason={payload.get('reason') or '-'}",
        f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}",
        "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"),
        "",
        "Boundary:",
    ]
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def _write_report(payload: dict[str, Any], *, output_dir: str | Path, json_name: str, txt_name: str, text: str) -> dict[str, Path]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    json_path = out / json_name
    txt_path = out / txt_name
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(text, encoding="utf-8")
    return {json_name: json_path, txt_name: txt_path}


def write_headless_wait_multi_color_action_target_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_JSON, txt_name=HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TXT, text=render_headless_wait_multi_color_action_target_text(payload))


def write_headless_wait_multi_color_action_target_timeout_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_JSON, txt_name=HEADLESS_WAIT_MULTI_COLOR_ACTION_TARGET_TIMEOUT_TXT, text=render_headless_wait_multi_color_action_target_timeout_text(payload))
