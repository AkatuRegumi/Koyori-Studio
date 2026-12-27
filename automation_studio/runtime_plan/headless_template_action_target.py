from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .capture_contract import FrameSnapshot
from .headless_template_probe import (
    HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
    HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
)
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_runtime import (
    GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
    analyze_gated_headless_template_runtime_routing,
    build_gated_headless_template_probe_executor,
)
from .models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from .runner import RuntimeRunResult, run_minimal_runtime_plan

HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION = "headless_template_action_target_dry_run_integration_v0_1"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_INTEGRATION = "headless_template_action_target_project_dry_run_v0_1"
HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY = "headless_template_action_target_miss_safety_v0_1"

HEADLESS_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA = "headless_template_action_target_dry_run_report_v0_1"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_REPORT_SCHEMA = "headless_template_action_target_project_dry_run_report_v0_1"
HEADLESS_TEMPLATE_ACTION_TARGET_MISS_REPORT_SCHEMA = "headless_template_action_target_miss_safety_report_v0_1"

HEADLESS_TEMPLATE_ACTION_TARGET_JSON = "headless_template_action_target_dry_run.json"
HEADLESS_TEMPLATE_ACTION_TARGET_TXT = "headless_template_action_target_dry_run.txt"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_JSON = "headless_template_action_target_project_dry_run.json"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_TXT = "headless_template_action_target_project_dry_run.txt"
HEADLESS_TEMPLATE_ACTION_TARGET_MISS_JSON = "headless_template_action_target_miss_safety.json"
HEADLESS_TEMPLATE_ACTION_TARGET_MISS_TXT = "headless_template_action_target_miss_safety.txt"

_SUCCESS_TEMPLATE_NAME = "headless_template_action_target_template.png"
_MISS_TEMPLATE_NAME = "headless_template_action_target_miss_template.png"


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


def _make_synthetic_frame_and_template(
    output_dir: Path,
    *,
    mismatch: bool = False,
    template_name: str | None = None,
) -> tuple[FrameSnapshot, Path, dict[str, int]]:
    """Create deterministic pure-frame assets for success and miss/safety tests."""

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

    # A deterministic, asymmetric frame avoids flat-template ambiguity in
    # cv2.TM_CCOEFF_NORMED and keeps the expected center stable.
    bgr = np.zeros((height, width, 3), dtype=np.uint8)
    bgr[:, :] = (16, 22, 35)
    bgr[local_top : local_top + template_h, local_left : local_left + template_w] = (60, 180, 230)
    bgr[local_top, local_left : local_left + template_w] = (240, 50, 20)
    bgr[local_top : local_top + template_h, local_left] = (20, 250, 60)
    bgr[local_top + template_h - 1, local_left : local_left + template_w] = (120, 20, 250)
    bgr[local_top : local_top + template_h, local_left + template_w - 1] = (250, 230, 20)

    if mismatch:
        yy, xx = np.indices((template_h, template_w))
        template = np.zeros((template_h, template_w, 3), dtype=np.uint8)
        template[:, :, 0] = ((xx * 17 + yy * 5 + 91) % 251).astype(np.uint8)
        template[:, :, 1] = ((xx * 3 + yy * 29 + 43) % 251).astype(np.uint8)
        template[:, :, 2] = ((xx * 11 + yy * 13 + 177) % 251).astype(np.uint8)
        name = template_name or _MISS_TEMPLATE_NAME
    else:
        template = bgr[local_top : local_top + template_h, local_left : local_left + template_w].copy()
        name = template_name or _SUCCESS_TEMPLATE_NAME

    template_path = output_dir / name
    cv2.imwrite(str(template_path), template)
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=width * 4,
        frame_id=1,
        source="synthetic_headless_template_action_target",
        provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
        coordinate_space="screen",
        region=(region_x, region_y, width, height),
        metadata={"no_qpixmap": True, "no_qimage": True, "no_qobject": True, "no_qt_capture_service": True},
    )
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
    }
    return frame, template_path, expected


def _make_synthetic_action_target_plan(output_dir: Path) -> tuple[RuntimePlan, FrameSnapshot, dict[str, int]]:
    frame, template_path, expected = _make_synthetic_frame_and_template(output_dir)
    plan = _make_action_target_plan(
        template_path=template_path,
        project_name="headless_template_action_target_dry_run_smoke",
        miss_safety=False,
    )
    return plan, frame, expected


def _make_synthetic_action_target_miss_plan(output_dir: Path) -> tuple[RuntimePlan, FrameSnapshot, dict[str, int]]:
    frame, template_path, expected = _make_synthetic_frame_and_template(output_dir, mismatch=True)
    plan = _make_action_target_plan(
        template_path=template_path,
        project_name="headless_template_action_target_miss_safety_smoke",
        miss_safety=True,
    )
    return plan, frame, expected


def _make_action_target_plan(*, template_path: Path, project_name: str, miss_safety: bool) -> RuntimePlan:
    if miss_safety:
        edges = [
            RuntimeEdge(id="e_start_match", kind="exec", src_node="start", src_port="success", dst_node="template_match", dst_port="in"),
            RuntimeEdge(id="e_match_success_target", kind="exec", src_node="template_match", src_port="success", dst_node="target_from_match", dst_port="in"),
            RuntimeEdge(id="e_match_failure_target", kind="exec", src_node="template_match", src_port="failure", dst_node="target_from_match", dst_port="in"),
            RuntimeEdge(id="e_target_click", kind="exec", src_node="target_from_match", src_port="success", dst_node="click_target", dst_port="in"),
            RuntimeEdge(id="e_target_safe", kind="exec", src_node="target_from_match", src_port="failure", dst_node="log_safe", dst_port="in"),
            RuntimeEdge(id="e_click_unsafe", kind="exec", src_node="click_target", src_port="success", dst_node="log_unsafe", dst_port="in"),
        ]
        log_message = "headless template action target miss safety: no input executed"
    else:
        edges = [
            RuntimeEdge(id="e_start_match", kind="exec", src_node="start", src_port="success", dst_node="template_match", dst_port="in"),
            RuntimeEdge(id="e_match_target", kind="exec", src_node="template_match", src_port="success", dst_node="target_from_match", dst_port="in"),
            RuntimeEdge(id="e_target_click", kind="exec", src_node="target_from_match", src_port="success", dst_node="click_target", dst_port="in"),
            RuntimeEdge(id="e_click_done", kind="exec", src_node="click_target", src_port="success", dst_node="log_done", dst_port="in"),
        ]
        log_message = "headless template action target dry-run ok"

    return RuntimePlan(
        project_name=project_name,
        entry_node="start",
        settings={"input_backend_default": "dry_run"},
        nodes=[
            RuntimeNode(id="start", op="noop"),
            RuntimeNode(id="template_match", op="template_match", params={"path": str(template_path.resolve()), "threshold": 0.85, "coordinate_space": "screen"}),
            RuntimeNode(
                id="target_from_match",
                op="target_from_recognition",
                params={"anchor": "center", "coordinate_space": "source", "require_match": True, "offset_x": 0, "offset_y": 0},
                input_bindings={
                    "recognition": RuntimeInputBinding(
                        port="recognition",
                        source_node="template_match",
                        source_port="result",
                        source_type="recognition_result",
                        edge_id="e_match_result_target",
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
                        source_node="target_from_match",
                        source_port="target",
                        source_type="action_target",
                        edge_id="e_target_data_click",
                    )
                },
            ),
            RuntimeNode(id="log_done", op="log", params={"message": log_message}),
            RuntimeNode(id="log_safe", op="log", params={"message": log_message}),
            RuntimeNode(id="log_unsafe", op="log", params={"message": "UNSAFE: miss generated a click target"}),
        ],
        edges=edges,
    )


def _focus_from_result(result: RuntimeRunResult, *, integration: str = HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION) -> dict[str, Any]:
    recognition = dict(result.recognition_results.get("template_match", {}))
    target = dict(result.action_targets.get("target_from_match", {}))
    input_result = dict(result.input_results.get("click_target", {}))
    input_meta = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    target_meta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
    raw_input_xy = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    input_xy = dict(raw_input_xy) if isinstance(raw_input_xy, dict) else ({"x": input_result.get("x"), "y": input_result.get("y")} if input_result else {})
    target_xy = {"x": target.get("x"), "y": target.get("y")} if target else {}
    return _jsonable(
        {
            "schema_version": "headless_template_action_target_focus_v0_1",
            "integration": integration,
            "recognition_node": "template_match",
            "target_node": "target_from_match",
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
            "provider": recognition.get("headless_runtime_provider", target_meta.get("headless_runtime_provider", "")),
            "coordinate_contract": recognition.get("coordinate_contract", target_meta.get("coordinate_contract", "")),
            "headless_runtime_route": bool(recognition.get("headless_runtime_route", False)),
            "target_source_kind": target.get("source_kind", ""),
            "input_target_source_kind": input_meta.get("source_kind", ""),
            "target_metadata": target_meta,
            "input_metadata": input_meta,
        }
    )


def _routing_for_plan(plan: RuntimePlan, *, project_root: Path, source_run_path: str) -> dict[str, Any]:
    return analyze_gated_headless_template_runtime_routing(
        plan,
        project_root=project_root,
        input_backend="dry_run",
        main_run=True,
        service_audit={"blocking_node_requirements": [{"node_id": "template_match", "op": "template_match", "blocking_reasons": ["requires_ui_vision_probe:template_match"]}]},
        require_real_capture_provider=False,
        source_run_path=source_run_path,
    )


def _run_plan_with_frame(plan: RuntimePlan, frame: FrameSnapshot, *, project_root: Path, source_run_path: str) -> RuntimeRunResult:
    routing = _routing_for_plan(plan, project_root=project_root, source_run_path=source_run_path)
    executor = build_gated_headless_template_probe_executor(
        plan,
        project_root=project_root,
        require_real_capture=False,
        allow_synthetic_fallback=True,
        frame_provider=lambda _request: frame,
        routing_report=routing,
    )
    result = run_minimal_runtime_plan(plan, probe_executor=executor)
    result.metadata = {
        "headless_template_action_target_dry_run_integration": HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION,
        "gated_headless_template_runtime_routing": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
    }
    return result


def _success_errors(result: RuntimeRunResult, focus: dict[str, Any], expected: dict[str, int]) -> list[str]:
    errors: list[str] = []
    rec_center = focus.get("recognition_center", {}) if isinstance(focus.get("recognition_center"), dict) else {}
    target_xy = focus.get("target_xy", {}) if isinstance(focus.get("target_xy"), dict) else {}
    input_xy = focus.get("input_xy", {}) if isinstance(focus.get("input_xy"), dict) else {}
    for label, point in (("recognition_center", rec_center), ("target_xy", target_xy), ("input_xy", input_xy)):
        if int(point.get("x", -9999) or -9999) != int(expected["x"]) or int(point.get("y", -9999) or -9999) != int(expected["y"]):
            errors.append(f"{label} mismatch expected=({expected['x']},{expected['y']}) got=({point.get('x')},{point.get('y')})")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)):
        errors.append("input result must be dry_run and real_input_enabled=False")
    if not result.ok:
        errors.append(str(result.error or "runtime result not ok"))
    return errors


def _miss_errors(result: RuntimeRunResult, focus: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not result.ok:
        errors.append(str(result.error or "runtime result not ok"))
    if bool(focus.get("matched", True)):
        errors.append("template_match unexpectedly matched")
    if bool(focus.get("target_exists", False)):
        errors.append("ActionTarget was created on recognition miss")
    if bool(focus.get("input_executed", False)):
        errors.append("input dry-run was executed on recognition miss")
    if "click_target" in list(getattr(result, "visited", []) or []):
        errors.append("click_target was visited on recognition miss")
    target_xy = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    input_xy = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    if target_xy:
        errors.append(f"target_xy must be empty on miss, got={target_xy}")
    if input_xy:
        errors.append(f"input_xy must be empty on miss, got={input_xy}")
    return errors


def build_headless_template_action_target_dry_run(*, output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        plan, frame, expected = _make_synthetic_action_target_plan(out)
        result = _run_plan_with_frame(plan, frame, project_root=out, source_run_path="headless_template_action_target_dry_run_smoke")
        focus = _focus_from_result(result)
        errors = _success_errors(result, focus, expected)
        payload = {
            "schema_version": HEADLESS_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA,
            "integration": HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION,
            "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "gated_headless_runtime": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "ok": bool(result.ok and not errors),
            "expected": expected,
            "focus": focus,
            "visited": list(result.visited),
            "run_control": dict(result.run_control),
            "recognition": dict(result.recognition_results.get("template_match", {})),
            "action_target": dict(result.action_targets.get("target_from_match", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "errors": errors,
            "boundary": _success_boundary("V4.20.7"),
        }
    except Exception as exc:
        payload = {
            "schema_version": HEADLESS_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA,
            "integration": HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION,
            "ok": False,
            "error": str(exc),
            "errors": [str(exc)],
            "boundary": ["V4.20.7 smoke failed before dry-run ActionTarget validation completed."],
        }
    return _jsonable(payload)


def prepare_headless_template_action_target_project_assets(project_root: str | Path, *, mismatch: bool = False) -> dict[str, Any]:
    root = Path(project_root).resolve()
    assets_dir = root / "assets"
    frame, template_path, expected = _make_synthetic_frame_and_template(
        assets_dir,
        mismatch=mismatch,
        template_name=_MISS_TEMPLATE_NAME if mismatch else _SUCCESS_TEMPLATE_NAME,
    )
    return {"frame": frame, "template_path": template_path, "expected": expected, "assets_dir": assets_dir, "project_root": root}


def build_headless_template_action_target_project_dry_run(
    *,
    plan: RuntimePlan,
    project_root: str | Path,
    project_path: str | Path = "",
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        root = Path(project_root).resolve()
        assets = prepare_headless_template_action_target_project_assets(root, mismatch=False)
        result = _run_plan_with_frame(plan, assets["frame"], project_root=root, source_run_path="headless_template_action_target_project_dry_run")
        focus = _focus_from_result(result, integration=HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_INTEGRATION)
        errors = _success_errors(result, focus, assets["expected"])
        payload = {
            "schema_version": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_REPORT_SCHEMA,
            "integration": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_INTEGRATION,
            "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "gated_headless_runtime": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "ok": bool(result.ok and not errors),
            "project_path": str(project_path or ""),
            "project_name": project_name or getattr(plan, "project_name", ""),
            "project_root": str(root),
            "template_asset": str(assets["template_path"]),
            "expected": dict(assets["expected"]),
            "focus": focus,
            "visited": list(result.visited),
            "run_control": dict(result.run_control),
            "recognition": dict(result.recognition_results.get("template_match", {})),
            "action_target": dict(result.action_targets.get("target_from_match", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "errors": errors,
            "boundary": _success_boundary("V4.20.8"),
        }
    except Exception as exc:
        payload = {
            "schema_version": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_REPORT_SCHEMA,
            "integration": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_INTEGRATION,
            "ok": False,
            "project_path": str(project_path or ""),
            "error": str(exc),
            "errors": [str(exc)],
            "boundary": ["V4.20.8 project dry-run failed before ActionTarget validation completed."],
        }
    return _jsonable(payload)


def build_headless_template_action_target_miss_safety(
    *,
    output_dir: str | Path = "runs/latest",
    plan: RuntimePlan | None = None,
    project_root: str | Path | None = None,
    project_path: str | Path | None = None,
    project_name: str = "",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            run_root = Path(project_root).resolve()
            assets = prepare_headless_template_action_target_project_assets(run_root, mismatch=True)
            source_run_path = "headless_template_action_target_miss_safety_project"
            project_path_text = str(project_path or "")
        else:
            plan, frame, expected = _make_synthetic_action_target_miss_plan(out)
            assets = {"frame": frame, "expected": expected, "template_path": out / _MISS_TEMPLATE_NAME}
            run_root = out
            source_run_path = "headless_template_action_target_miss_safety_smoke"
            project_name = plan.project_name
            project_path_text = ""
        result = _run_plan_with_frame(plan, assets["frame"], project_root=run_root, source_run_path=source_run_path)
        focus = _focus_from_result(result, integration=HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY)
        errors = _miss_errors(result, focus)
        payload = {
            "schema_version": HEADLESS_TEMPLATE_ACTION_TARGET_MISS_REPORT_SCHEMA,
            "integration": HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY,
            "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "gated_headless_runtime": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "ok": bool(result.ok and not errors),
            "project_path": project_path_text,
            "project_name": project_name,
            "template_asset": str(assets.get("template_path", "")),
            "expected_success_target": dict(assets["expected"]),
            "focus": focus,
            "safe_no_input": bool(not focus.get("target_exists") and not focus.get("input_executed") and "click_target" not in list(result.visited)),
            "stale_target_reused": bool(focus.get("target_exists") or focus.get("input_executed")),
            "reason": "recognition_miss_no_action_target",
            "visited": list(result.visited),
            "run_control": dict(result.run_control),
            "recognition": dict(result.recognition_results.get("template_match", {})),
            "action_target": dict(result.action_targets.get("target_from_match", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "errors": errors,
            "boundary": [
                "V4.20.9 validates recognition miss safety for the headless template_match -> ActionTarget -> input dry-run chain.",
                "The miss path must not create ActionTarget xy, must not execute input dry-run xy, and must not reuse stale coordinates.",
                "The target_from_recognition node receives the miss RecognitionResult and routes to failure with require_match=True.",
                "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
                "Color/multi-template, watcher, bound-window capture, YOLO/OCR and real input remain deferred.",
            ],
        }
    except Exception as exc:
        payload = {
            "schema_version": HEADLESS_TEMPLATE_ACTION_TARGET_MISS_REPORT_SCHEMA,
            "integration": HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY,
            "ok": False,
            "project_path": str(project_path or ""),
            "error": str(exc),
            "errors": [str(exc)],
            "boundary": ["V4.20.9 miss safety failed before no-input validation completed."],
        }
    return _jsonable(payload)


def _success_boundary(version: str) -> list[str]:
    return [
        f"{version} validates headless template_match -> ActionTarget -> input.mouse_click dry-run only.",
        "The smoke checks that recognition center, ActionTarget xy and dry-run input xy stay identical in screen coordinate space.",
        "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
        "Color/multi-template, watcher, bound-window capture, YOLO/OCR and real input remain deferred.",
    ]


def check_headless_template_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("integration") != HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION:
        errors.append("focus integration marker missing")
    _check_success_focus(focus, errors)
    return errors


def check_headless_template_action_target_project_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_INTEGRATION:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("integration") != HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_INTEGRATION:
        errors.append("focus integration marker missing")
    _check_success_focus(focus, errors)
    return errors


def _check_success_focus(focus: dict[str, Any], errors: list[str]) -> None:
    if not bool(focus.get("matched", False)):
        errors.append("template focus must be matched")
    if not bool(focus.get("input_dry_run", False)):
        errors.append("input focus must be dry_run")
    if bool(focus.get("real_input_enabled", True)):
        errors.append("real input must remain disabled")
    if focus.get("target_coordinate_space") != "screen" or focus.get("input_coordinate_space") != "screen":
        errors.append("target/input coordinate_space must be screen")
    if not bool(focus.get("target_exists", False)):
        errors.append("success focus must include an ActionTarget")
    if not bool(focus.get("input_executed", False)):
        errors.append("success focus must include input dry-run")


def check_headless_template_action_target_miss_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_TEMPLATE_ACTION_TARGET_MISS_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("integration") != HEADLESS_TEMPLATE_ACTION_TARGET_MISS_SAFETY:
        errors.append("focus integration marker missing")
    if bool(focus.get("matched", True)):
        errors.append("miss focus must not be matched")
    if bool(focus.get("target_exists", False)):
        errors.append("miss focus must not include an ActionTarget")
    if bool(focus.get("input_executed", False)):
        errors.append("miss focus must not include input dry-run")
    if not bool(payload.get("safe_no_input", False)):
        errors.append("safe_no_input must be true")
    if bool(payload.get("stale_target_reused", True)):
        errors.append("stale_target_reused must be false")
    return errors


def _display_xy(value: dict[str, Any]) -> str:
    if not isinstance(value, dict) or value.get("x") is None or value.get("y") is None:
        return "-"
    return f"({value.get('x')},{value.get('y')})"


def render_headless_template_action_target_text(payload: dict[str, Any]) -> str:
    return _render_success_text(payload, title="Automation Studio Headless Template ActionTarget Dry-run Integration v0.1")


def render_headless_template_action_target_project_text(payload: dict[str, Any]) -> str:
    return _render_success_text(payload, title="Automation Studio Headless Template ActionTarget Project Dry-run v0.1")


def _render_success_text(payload: dict[str, Any], *, title: str) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    exp = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = [
        title,
        "=" * len(title),
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path') or '-'}",
        f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}",
        f"Expected target: {_display_xy(exp)}",
        f"Recognition center: {_display_xy(rec)}",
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


def render_headless_template_action_target_miss_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = [
        "Automation Studio Headless Template ActionTarget Miss Safety v0.1",
        "=================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path') or '-'}",
        f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}",
        f"TemplateMatch hit: {focus.get('matched')}",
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


def write_headless_template_action_target_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_TEMPLATE_ACTION_TARGET_JSON, txt_name=HEADLESS_TEMPLATE_ACTION_TARGET_TXT, text=render_headless_template_action_target_text(payload))


def write_headless_template_action_target_project_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_JSON, txt_name=HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_TXT, text=render_headless_template_action_target_project_text(payload))


def write_headless_template_action_target_miss_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_TEMPLATE_ACTION_TARGET_MISS_JSON, txt_name=HEADLESS_TEMPLATE_ACTION_TARGET_MISS_TXT, text=render_headless_template_action_target_miss_text(payload))


def _write_report(payload: dict[str, Any], *, output_dir: str | Path, json_name: str, txt_name: str, text: str) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / json_name
    txt_path = out / txt_name
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(text, encoding="utf-8")
    return {json_name: json_path, txt_name: txt_path}
