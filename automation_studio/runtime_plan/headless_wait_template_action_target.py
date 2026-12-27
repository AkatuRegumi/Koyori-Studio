from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .capture_contract import FrameSnapshot
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_CONTRACT, HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
from .headless_template_runtime import GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING, analyze_gated_headless_template_runtime_routing, build_gated_headless_template_probe_executor
from .models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from .runner import RuntimeRunResult, run_minimal_runtime_plan

HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING = "headless_wait_template_action_target_polling_v0_1"
HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY = "headless_wait_template_action_target_timeout_safety_v0_1"

HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA = "headless_wait_template_action_target_polling_report_v0_1"
HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA = "headless_wait_template_action_target_timeout_safety_report_v0_1"

HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_JSON = "headless_wait_template_action_target_polling.json"
HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TXT = "headless_wait_template_action_target_polling.txt"
HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_JSON = "headless_wait_template_action_target_timeout_safety.json"
HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_TXT = "headless_wait_template_action_target_timeout_safety.txt"

_WAIT_TEMPLATE_NAME = "headless_wait_template_action_target_template.png"


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, bytes):
            return {"bytes": len(value)}
        return str(value)


def _make_wait_template_assets(output_dir: Path, *, success_attempt: int = 3, total_attempts: int = 3) -> tuple[list[FrameSnapshot], Path, dict[str, int]]:
    """Create deterministic frames: early frames miss, a later frame hits."""

    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    width, height = 128, 96
    region_x, region_y = 320, 180
    local_left, local_top = 41, 26
    template_w, template_h = 19, 15

    def base_frame() -> Any:
        bgr = np.zeros((height, width, 3), dtype=np.uint8)
        bgr[:, :] = (16, 22, 35)
        return bgr

    success_bgr = base_frame()
    success_bgr[local_top : local_top + template_h, local_left : local_left + template_w] = (60, 180, 230)
    success_bgr[local_top, local_left : local_left + template_w] = (240, 50, 20)
    success_bgr[local_top : local_top + template_h, local_left] = (20, 250, 60)
    success_bgr[local_top + template_h - 1, local_left : local_left + template_w] = (120, 20, 250)
    success_bgr[local_top : local_top + template_h, local_left + template_w - 1] = (250, 230, 20)
    template = success_bgr[local_top : local_top + template_h, local_left : local_left + template_w].copy()
    template_path = output_dir / _WAIT_TEMPLATE_NAME
    cv2.imwrite(str(template_path), template)

    miss_bgr = base_frame()
    yy, xx = np.indices((height, width))
    miss_bgr[:, :, 0] = ((xx * 3 + yy * 5 + 11) % 97 + 10).astype(np.uint8)
    miss_bgr[:, :, 1] = ((xx * 7 + yy * 2 + 19) % 83 + 15).astype(np.uint8)
    miss_bgr[:, :, 2] = ((xx * 5 + yy * 11 + 23) % 71 + 20).astype(np.uint8)

    def to_frame(bgr: Any, frame_id: int) -> FrameSnapshot:
        bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
        return FrameSnapshot(
            width=width,
            height=height,
            pixel_format="bgra8",
            data=bytes(bgra.tobytes()),
            bytes_per_line=width * 4,
            frame_id=frame_id,
            source="synthetic_headless_wait_template_action_target",
            provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
            coordinate_space="screen",
            region=(region_x, region_y, width, height),
            metadata={"no_qpixmap": True, "no_qimage": True, "no_qobject": True, "no_qt_capture_service": True},
        )

    frames: list[FrameSnapshot] = []
    total = max(1, int(total_attempts or 1))
    hit_at = max(1, int(success_attempt or 1))
    for i in range(1, total + 1):
        frames.append(to_frame(success_bgr if i == hit_at else miss_bgr, i))

    expected = {
        "x": region_x + local_left + template_w // 2,
        "y": region_y + local_top + template_h // 2,
        "local_x": local_left + template_w // 2,
        "local_y": local_top + template_h // 2,
        "offset_x": region_x,
        "offset_y": region_y,
        "template_width": template_w,
        "template_height": template_h,
        "frame_width": width,
        "frame_height": height,
        "success_attempt": hit_at,
        "total_attempts": total,
    }
    return frames, template_path, expected


def prepare_headless_wait_template_action_target_assets(project_root: str | Path, *, timeout: bool = False) -> dict[str, Any]:
    root = Path(project_root).resolve()
    assets_dir = root / "assets"
    # Timeout mode forces all attempts to be miss frames by asking for a hit outside the frame list.
    frames, template_path, expected = _make_wait_template_assets(
        assets_dir,
        success_attempt=999 if timeout else 3,
        total_attempts=3,
    )
    return {"frames": frames, "template_path": template_path, "expected": expected, "assets_dir": assets_dir, "project_root": root}


def _make_wait_action_target_plan(*, template_path: Path, project_name: str, timeout: bool = False) -> RuntimePlan:
    edges = [
        RuntimeEdge(id="e_start_wait", kind="exec", src_node="start", src_port="success", dst_node="wait_template_match", dst_port="in"),
        RuntimeEdge(id="e_wait_success_target", kind="exec", src_node="wait_template_match", src_port="success", dst_node="target_from_wait", dst_port="in"),
        RuntimeEdge(id="e_wait_failure_target", kind="exec", src_node="wait_template_match", src_port="failure", dst_node="target_from_wait", dst_port="in"),
        RuntimeEdge(id="e_target_click", kind="exec", src_node="target_from_wait", src_port="success", dst_node="click_target", dst_port="in"),
        RuntimeEdge(id="e_target_safe", kind="exec", src_node="target_from_wait", src_port="failure", dst_node="log_safe", dst_port="in"),
        RuntimeEdge(id="e_click_done", kind="exec", src_node="click_target", src_port="success", dst_node="log_done", dst_port="in"),
    ]
    return RuntimePlan(
        project_name=project_name,
        entry_node="start",
        settings={"input_backend_default": "dry_run"},
        nodes=[
            RuntimeNode(id="start", op="noop"),
            RuntimeNode(id="wait_template_match", op="wait_template_match", params={"path": str(template_path.resolve()), "threshold": 0.85, "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            RuntimeNode(
                id="target_from_wait",
                op="target_from_recognition",
                params={"anchor": "center", "coordinate_space": "source", "require_match": True, "offset_x": 0, "offset_y": 0},
                input_bindings={
                    "recognition": RuntimeInputBinding(
                        port="recognition",
                        source_node="wait_template_match",
                        source_port="result",
                        source_type="recognition_result",
                        edge_id="e_wait_result_target",
                    )
                },
            ),
            RuntimeNode(
                id="click_target",
                op="mouse_click",
                params={"target_mode": "connected_action_target", "button": "left"},
                input_bindings={
                    "target": RuntimeInputBinding(
                        port="target",
                        source_node="target_from_wait",
                        source_port="target",
                        source_type="action_target",
                        edge_id="e_target_data_click",
                    )
                },
            ),
            RuntimeNode(id="log_done", op="log", params={"message": "headless wait_template_match action target dry-run ok"}),
            RuntimeNode(id="log_safe", op="log", params={"message": "headless wait_template_match timeout safety: no input executed"}),
        ],
        edges=edges,
    )


def _routing_for_wait_plan(plan: RuntimePlan, *, project_root: Path, source_run_path: str) -> dict[str, Any]:
    return analyze_gated_headless_template_runtime_routing(
        plan,
        project_root=project_root,
        input_backend="dry_run",
        main_run=True,
        service_audit={"blocking_node_requirements": [{"node_id": "wait_template_match", "op": "wait_template_match", "blocking_reasons": ["requires_ui_vision_probe:wait_template_match"]}]},
        require_real_capture_provider=False,
        source_run_path=source_run_path,
    )


def _run_wait_plan_with_frames(plan: RuntimePlan, frames: list[FrameSnapshot], *, project_root: Path, source_run_path: str) -> RuntimeRunResult:
    routing = _routing_for_wait_plan(plan, project_root=project_root, source_run_path=source_run_path)

    def frame_provider(request: dict[str, Any]) -> FrameSnapshot:
        index = max(1, int(request.get("attempt_index", 1) or 1)) - 1
        return frames[min(index, len(frames) - 1)]

    executor = build_gated_headless_template_probe_executor(
        plan,
        project_root=project_root,
        require_real_capture=False,
        allow_synthetic_fallback=True,
        frame_provider=frame_provider,
        routing_report=routing,
    )
    result = run_minimal_runtime_plan(plan, probe_executor=executor)
    result.metadata = {
        "headless_wait_template_action_target_polling": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING,
        "gated_headless_template_runtime_routing": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
    }
    return result


def _focus_from_result(result: RuntimeRunResult, *, integration: str) -> dict[str, Any]:
    recognition = dict(result.recognition_results.get("wait_template_match", {}))
    target = dict(result.action_targets.get("target_from_wait", {}))
    input_result = dict(result.input_results.get("click_target", {}))
    input_meta = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    target_meta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
    raw_input_xy = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    input_xy = dict(raw_input_xy) if isinstance(raw_input_xy, dict) else ({"x": input_result.get("x"), "y": input_result.get("y")} if input_result else {})
    target_xy = {"x": target.get("x"), "y": target.get("y")} if target else {}
    rec_meta = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    return _jsonable({
        "schema_version": "headless_wait_template_action_target_focus_v0_1",
        "integration": integration,
        "recognition_node": "wait_template_match",
        "target_node": "target_from_wait",
        "input_node": "click_target",
        "matched": bool(recognition.get("matched", False)),
        "score": recognition.get("score"),
        "recognition_center": recognition.get("center", {}),
        "target_xy": target_xy,
        "input_xy": input_xy,
        "target_exists": bool(target),
        "input_executed": bool(input_result),
        "target_coordinate_space": target.get("coordinate_space", ""),
        "input_coordinate_space": input_result.get("coordinate_space", ""),
        "input_backend": input_result.get("backend", ""),
        "input_dry_run": bool(input_result.get("dry_run", True)) if input_result else True,
        "real_input_enabled": bool(input_result.get("real_input_enabled", False)) if input_result else False,
        "provider": recognition.get("headless_runtime_provider", target_meta.get("headless_runtime_provider", rec_meta.get("provider_id", ""))),
        "coordinate_contract": recognition.get("coordinate_contract", target_meta.get("coordinate_contract", rec_meta.get("coordinate_contract", ""))),
        "headless_runtime_route": bool(recognition.get("headless_runtime_route", rec_meta.get("headless_runtime_route", False))),
        "wait_attempts": int(recognition.get("wait_attempts", rec_meta.get("wait_attempts", 0)) or 0),
        "wait_matched_at": int(recognition.get("wait_matched_at", rec_meta.get("wait_matched_at", 0)) or 0),
        "wait_timeout": bool(recognition.get("wait_timeout", rec_meta.get("wait_timeout", False))),
        "wait_outcome": str(recognition.get("wait_outcome", "found" if recognition.get("matched") else "timeout") or ""),
        "wait_attempt_summaries": list(recognition.get("wait_attempt_summaries", rec_meta.get("wait_attempt_summaries", [])) or []),
        "target_source_kind": target.get("source_kind", ""),
        "input_target_source_kind": input_meta.get("source_kind", ""),
        "target_metadata": target_meta,
        "input_metadata": input_meta,
    })


def _display_xy(value: dict[str, Any]) -> str:
    if not isinstance(value, dict) or value.get("x") is None or value.get("y") is None:
        return "-"
    return f"({value.get('x')},{value.get('y')})"


def _success_errors(result: RuntimeRunResult, focus: dict[str, Any], expected: dict[str, int]) -> list[str]:
    errors: list[str] = []
    rec_center = focus.get("recognition_center", {}) if isinstance(focus.get("recognition_center"), dict) else {}
    target_xy = focus.get("target_xy", {}) if isinstance(focus.get("target_xy"), dict) else {}
    input_xy = focus.get("input_xy", {}) if isinstance(focus.get("input_xy"), dict) else {}
    for label, point in (("recognition_center", rec_center), ("target_xy", target_xy), ("input_xy", input_xy)):
        if int(point.get("x", -9999) or -9999) != int(expected["x"]) or int(point.get("y", -9999) or -9999) != int(expected["y"]):
            errors.append(f"{label} mismatch expected=({expected['x']},{expected['y']}) got=({point.get('x')},{point.get('y')})")
    if int(focus.get("wait_attempts", 0) or 0) < 2:
        errors.append("wait_template_match must record multiple attempts")
    if int(focus.get("wait_matched_at", 0) or 0) <= 1:
        errors.append("wait_template_match must match after at least one miss attempt")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)):
        errors.append("input result must be dry_run and real_input_enabled=False")
    if not result.ok:
        errors.append(str(result.error or "runtime result not ok"))
    return errors


def _timeout_errors(result: RuntimeRunResult, focus: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not result.ok:
        errors.append(str(result.error or "runtime result not ok"))
    if bool(focus.get("matched", True)):
        errors.append("wait_template_match unexpectedly matched")
    if not bool(focus.get("wait_timeout", False)):
        errors.append("wait_timeout must be true on timeout safety path")
    if bool(focus.get("target_exists", False)):
        errors.append("ActionTarget was created on wait_template_match timeout")
    if bool(focus.get("input_executed", False)):
        errors.append("input dry-run was executed on wait_template_match timeout")
    if "click_target" in list(getattr(result, "visited", []) or []):
        errors.append("click_target was visited on wait_template_match timeout")
    target_xy = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    input_xy = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    if target_xy:
        errors.append(f"target_xy must be empty on timeout, got={target_xy}")
    if input_xy:
        errors.append(f"input_xy must be empty on timeout, got={input_xy}")
    return errors


def _success_boundary() -> list[str]:
    return [
        "V4.21.0 validates wait_template_match headless polling -> ActionTarget -> input.mouse_click dry-run only.",
        "Early polling attempts may miss; only the final matched RecognitionResult may create ActionTarget xy and input dry-run xy.",
        "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
        "Multi-template, color/multi-color, watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred.",
    ]


def build_headless_wait_template_action_target_polling(
    *,
    plan: RuntimePlan | None = None,
    project_root: str | Path | None = None,
    project_path: str | Path | None = None,
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            run_root = Path(project_root).resolve()
            assets = prepare_headless_wait_template_action_target_assets(run_root, timeout=False)
            source_run_path = "headless_wait_template_action_target_project_polling"
            project_path_text = str(project_path or "")
        else:
            frames, template_path, expected = _make_wait_template_assets(out, success_attempt=3, total_attempts=3)
            plan = _make_wait_action_target_plan(template_path=template_path, project_name="headless_wait_template_action_target_polling_smoke")
            assets = {"frames": frames, "template_path": template_path, "expected": expected}
            run_root = out
            source_run_path = "headless_wait_template_action_target_polling_smoke"
            project_name = plan.project_name
            project_path_text = ""
        result = _run_wait_plan_with_frames(plan, assets["frames"], project_root=run_root, source_run_path=source_run_path)
        focus = _focus_from_result(result, integration=HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING)
        errors = _success_errors(result, focus, assets["expected"])
        payload = {
            "schema_version": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA,
            "integration": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING,
            "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "gated_headless_runtime": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "ok": bool(result.ok and not errors),
            "project_path": project_path_text,
            "project_name": project_name or getattr(plan, "project_name", ""),
            "template_asset": str(assets.get("template_path", "")),
            "expected": dict(assets["expected"]),
            "focus": focus,
            "visited": list(result.visited),
            "run_control": dict(result.run_control),
            "recognition": dict(result.recognition_results.get("wait_template_match", {})),
            "action_target": dict(result.action_targets.get("target_from_wait", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "errors": errors,
            "boundary": _success_boundary(),
        }
    except Exception as exc:
        payload = {
            "schema_version": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA,
            "integration": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING,
            "ok": False,
            "project_path": str(project_path or ""),
            "error": str(exc),
            "errors": [str(exc)],
            "boundary": ["V4.21.0 wait_template_match polling failed before ActionTarget dry-run validation completed."],
        }
    return _jsonable(payload)


def build_headless_wait_template_action_target_timeout_safety(
    *,
    plan: RuntimePlan | None = None,
    project_root: str | Path | None = None,
    project_path: str | Path | None = None,
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            run_root = Path(project_root).resolve()
            assets = prepare_headless_wait_template_action_target_assets(run_root, timeout=True)
            source_run_path = "headless_wait_template_action_target_timeout_project"
            project_path_text = str(project_path or "")
        else:
            frames, template_path, expected = _make_wait_template_assets(out, success_attempt=999, total_attempts=3)
            plan = _make_wait_action_target_plan(template_path=template_path, project_name="headless_wait_template_action_target_timeout_safety_smoke", timeout=True)
            assets = {"frames": frames, "template_path": template_path, "expected": expected}
            run_root = out
            source_run_path = "headless_wait_template_action_target_timeout_safety_smoke"
            project_name = plan.project_name
            project_path_text = ""
        result = _run_wait_plan_with_frames(plan, assets["frames"], project_root=run_root, source_run_path=source_run_path)
        focus = _focus_from_result(result, integration=HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY)
        errors = _timeout_errors(result, focus)
        payload = {
            "schema_version": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA,
            "integration": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY,
            "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "gated_headless_runtime": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "ok": bool(result.ok and not errors),
            "project_path": project_path_text,
            "project_name": project_name or getattr(plan, "project_name", ""),
            "template_asset": str(assets.get("template_path", "")),
            "expected_success_target": dict(assets["expected"]),
            "focus": focus,
            "safe_no_input": bool(not focus.get("target_exists") and not focus.get("input_executed") and "click_target" not in list(result.visited)),
            "stale_target_reused": bool(focus.get("target_exists") or focus.get("input_executed")),
            "reason": "wait_template_match_timeout_no_action_target",
            "visited": list(result.visited),
            "run_control": dict(result.run_control),
            "recognition": dict(result.recognition_results.get("wait_template_match", {})),
            "action_target": dict(result.action_targets.get("target_from_wait", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "errors": errors,
            "boundary": [
                "V4.21.0 validates wait_template_match timeout safety for the headless polling -> ActionTarget -> input dry-run chain.",
                "The timeout path must not create ActionTarget xy, must not execute input dry-run xy, and must not reuse stale coordinates.",
                "The target_from_recognition node receives the timeout RecognitionResult and routes to failure with require_match=True.",
                "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
                "Multi-template, color/multi-color, watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred.",
            ],
        }
    except Exception as exc:
        payload = {
            "schema_version": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA,
            "integration": HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY,
            "ok": False,
            "project_path": str(project_path or ""),
            "error": str(exc),
            "errors": [str(exc)],
            "boundary": ["V4.21.0 wait_template_match timeout safety failed before no-input validation completed."],
        }
    return _jsonable(payload)


def check_headless_wait_template_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("integration") != HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_POLLING:
        errors.append("focus integration marker missing")
    if not bool(focus.get("matched", False)):
        errors.append("wait focus must be matched")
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


def check_headless_wait_template_action_target_timeout_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("integration") != HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY:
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


def render_headless_wait_template_action_target_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    exp = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = [
        "Automation Studio Headless WaitTemplateMatch ActionTarget Polling v0.1",
        "======================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path') or '-'}",
        f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}",
        f"Expected target: {_display_xy(exp)}",
        f"Wait attempts: {focus.get('wait_attempts')} matched_at={focus.get('wait_matched_at')} timeout={focus.get('wait_timeout')}",
        f"Recognition center: {_display_xy(rec)} score={focus.get('score')}",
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


def render_headless_wait_template_action_target_timeout_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = [
        "Automation Studio Headless WaitTemplateMatch Timeout Safety v0.1",
        "===============================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path') or '-'}",
        f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}",
        f"WaitTemplateMatch hit: {focus.get('matched')}",
        f"Wait attempts: {focus.get('wait_attempts')} matched_at={focus.get('wait_matched_at')} timeout={focus.get('wait_timeout')}",
        f"Recognition center: {_display_xy(rec)} score={focus.get('score')}",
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
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / json_name
    txt_path = out / txt_name
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(text, encoding="utf-8")
    return {json_name: json_path, txt_name: txt_path}


def write_headless_wait_template_action_target_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_JSON, txt_name=HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TXT, text=render_headless_wait_template_action_target_text(payload))


def write_headless_wait_template_action_target_timeout_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_JSON, txt_name=HEADLESS_WAIT_TEMPLATE_ACTION_TARGET_TIMEOUT_TXT, text=render_headless_wait_template_action_target_timeout_text(payload))
