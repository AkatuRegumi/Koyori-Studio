from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .capture_contract import FrameSnapshot
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_CONTRACT, HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
from .models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan, explicit_float_value
from .runner import RuntimeProbeResult, RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.services.opencv_image_io import decode_cv_image_file, encode_cv_image_file

HEADLESS_MULTI_TEMPLATE_ACTION_TARGET = "headless_multi_template_action_target_dry_run_v0_1"
HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS = "headless_multi_template_action_target_miss_safety_v0_1"
HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA = "headless_multi_template_action_target_dry_run_report_v0_1"
HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS_REPORT_SCHEMA = "headless_multi_template_action_target_miss_safety_report_v0_1"
HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_JSON = "headless_multi_template_action_target_dry_run.json"
HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_TXT = "headless_multi_template_action_target_dry_run.txt"
HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS_JSON = "headless_multi_template_action_target_miss_safety.json"
HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS_TXT = "headless_multi_template_action_target_miss_safety.txt"

_TARGET_TEMPLATE = "headless_multi_template_target.png"
_MISS_A_TEMPLATE = "headless_multi_template_miss_a.png"
_MISS_B_TEMPLATE = "headless_multi_template_miss_b.png"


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


def _display_xy(value: dict[str, Any]) -> str:
    if not isinstance(value, dict) or value.get("x") is None or value.get("y") is None:
        return "-"
    return f"({value.get('x')},{value.get('y')})"


def _make_assets(output_dir: Path) -> tuple[FrameSnapshot, dict[str, Path], dict[str, int]]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    width, height = 128, 96
    region_x, region_y = 320, 180
    local_left, local_top = 41, 26
    tw, th = 19, 15

    bgr = np.zeros((height, width, 3), dtype=np.uint8)
    bgr[:, :] = (16, 22, 35)
    bgr[local_top : local_top + th, local_left : local_left + tw] = (60, 180, 230)
    bgr[local_top, local_left : local_left + tw] = (240, 50, 20)
    bgr[local_top : local_top + th, local_left] = (20, 250, 60)
    bgr[local_top + th - 1, local_left : local_left + tw] = (120, 20, 250)
    bgr[local_top : local_top + th, local_left + tw - 1] = (250, 230, 20)

    target = bgr[local_top : local_top + th, local_left : local_left + tw].copy()
    yy, xx = np.indices((th, tw))
    miss_a = np.zeros((th, tw, 3), dtype=np.uint8)
    miss_a[:, :, 0] = ((xx * 17 + yy * 5 + 91) % 251).astype(np.uint8)
    miss_a[:, :, 1] = ((xx * 3 + yy * 29 + 43) % 251).astype(np.uint8)
    miss_a[:, :, 2] = ((xx * 11 + yy * 13 + 177) % 251).astype(np.uint8)
    miss_b = np.zeros((th, tw, 3), dtype=np.uint8)
    miss_b[:, :, 0] = ((xx * 7 + yy * 19 + 33) % 251).astype(np.uint8)
    miss_b[:, :, 1] = ((xx * 23 + yy * 2 + 157) % 251).astype(np.uint8)
    miss_b[:, :, 2] = ((xx * 5 + yy * 31 + 71) % 251).astype(np.uint8)

    paths = {
        "target": output_dir / _TARGET_TEMPLATE,
        "miss_a": output_dir / _MISS_A_TEMPLATE,
        "miss_b": output_dir / _MISS_B_TEMPLATE,
    }
    if not encode_cv_image_file(paths["target"], target, cv2_module=cv2):
        raise RuntimeError(f"failed to encode template: {paths['target']}")
    if not encode_cv_image_file(paths["miss_a"], miss_a, cv2_module=cv2):
        raise RuntimeError(f"failed to encode template: {paths['miss_a']}")
    if not encode_cv_image_file(paths["miss_b"], miss_b, cv2_module=cv2):
        raise RuntimeError(f"failed to encode template: {paths['miss_b']}")

    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=width * 4,
        frame_id=1,
        source="synthetic_headless_multi_template_action_target",
        provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
        coordinate_space="screen",
        region=(region_x, region_y, width, height),
        metadata={"no_qpixmap": True, "no_qimage": True, "no_qobject": True, "no_qt_capture_service": True},
    )
    expected = {
        "x": region_x + local_left + tw // 2,
        "y": region_y + local_top + th // 2,
        "local_x": local_left + tw // 2,
        "local_y": local_top + th // 2,
        "offset_x": region_x,
        "offset_y": region_y,
        "template_width": tw,
        "template_height": th,
        "frame_width": width,
        "frame_height": height,
    }
    return frame, paths, expected


def prepare_headless_multi_template_action_target_assets(project_root: str | Path) -> dict[str, Any]:
    root = Path(project_root).resolve()
    assets_dir = root / "assets"
    frame, paths, expected = _make_assets(assets_dir)
    return {"frame": frame, "paths": paths, "expected": expected, "assets_dir": assets_dir, "project_root": root}


def _candidates(paths: dict[str, Path], *, miss: bool = False) -> list[dict[str, Any]]:
    if miss:
        return [
            {"name": "missing_a", "path": str(paths["miss_a"]), "enabled": True, "priority": 10, "threshold": 0.99},
            {"name": "missing_b", "path": str(paths["miss_b"]), "enabled": True, "priority": 20, "threshold": 0.99},
        ]
    return [
        {"name": "missing_a", "path": str(paths["miss_a"]), "enabled": True, "priority": 10, "threshold": 0.90},
        {"name": "target_button", "path": str(paths["target"]), "enabled": True, "priority": 50, "threshold": 0.90},
        {"name": "disabled_target", "path": str(paths["target"]), "enabled": False, "priority": 99, "threshold": 0.90},
    ]


def _make_plan(*, paths: dict[str, Path], project_name: str, miss: bool = False) -> RuntimePlan:
    edges = [
        RuntimeEdge(id="e_start_multi", kind="exec", src_node="start", src_port="success", dst_node="multi_template_match", dst_port="in"),
        RuntimeEdge(id="e_multi_success_target", kind="exec", src_node="multi_template_match", src_port="success", dst_node="target_from_multi", dst_port="in"),
        RuntimeEdge(id="e_multi_failure_target", kind="exec", src_node="multi_template_match", src_port="failure", dst_node="target_from_multi", dst_port="in"),
        RuntimeEdge(id="e_target_click", kind="exec", src_node="target_from_multi", src_port="success", dst_node="click_target", dst_port="in"),
        RuntimeEdge(id="e_target_safe", kind="exec", src_node="target_from_multi", src_port="failure", dst_node="log_safe", dst_port="in"),
        RuntimeEdge(id="e_click_done", kind="exec", src_node="click_target", src_port="success", dst_node="log_done", dst_port="in"),
    ]
    return RuntimePlan(
        project_name=project_name,
        entry_node="start",
        settings={"input_backend_default": "dry_run"},
        nodes=[
            RuntimeNode(id="start", op="noop"),
            RuntimeNode(id="multi_template_match", op="multi_template_match", params={"selection_mode": "priority_then_score", "templates": _candidates(paths, miss=miss), "coordinate_space": "screen"}),
            RuntimeNode(
                id="target_from_multi",
                op="target_from_recognition",
                params={"anchor": "center", "coordinate_space": "source", "require_match": True, "offset_x": 0, "offset_y": 0},
                input_bindings={"recognition": RuntimeInputBinding(port="recognition", source_node="multi_template_match", source_port="result", source_type="recognition_result", edge_id="e_multi_result_target")},
            ),
            RuntimeNode(id="click_target", op="mouse_click", params={"target_mode": "connected_action_target", "button": "left"}, input_bindings={"target": RuntimeInputBinding(port="target", source_node="target_from_multi", source_port="target", source_type="action_target", edge_id="e_target_data_click")}),
            RuntimeNode(id="log_done", op="log", params={"message": "headless multi_template_match action target dry-run ok"}),
            RuntimeNode(id="log_safe", op="log", params={"message": "headless multi_template_match miss safety: no input executed"}),
        ],
        edges=edges,
    )


def _frame_to_bgr(frame: FrameSnapshot):
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc
    channels = {"bgra8": 4, "rgba8": 4, "bgr8": 3, "rgb8": 3, "gray8": 1}.get(str(frame.pixel_format or "bgra8").lower())
    if channels is None:
        raise RuntimeError(f"unsupported pixel_format={frame.pixel_format}")
    arr = np.frombuffer(frame.data[: frame.width * frame.height * channels], dtype=np.uint8)
    arr = arr.reshape((frame.height, frame.width, channels)) if channels > 1 else arr.reshape((frame.height, frame.width))
    fmt = str(frame.pixel_format or "bgra8").lower()
    if fmt == "bgra8":
        return cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR), cv2
    if fmt == "rgba8":
        return cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR), cv2
    if fmt == "rgb8":
        return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR), cv2
    if fmt == "gray8":
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR), cv2
    return arr, cv2


def _resolve_candidate_path(path_text: Any, project_root: str | Path | None) -> str:
    raw = str(path_text or "").strip()
    if not raw:
        return ""
    path = Path(raw)
    if not path.is_absolute() and project_root:
        path = Path(project_root) / path
    return str(path.resolve())


def _match_multi(frame: FrameSnapshot, node: RuntimeNode, *, project_root: str | Path | None = None) -> RuntimeProbeResult:
    capture_bgr, cv2 = _frame_to_bgr(frame)
    fh, fw = capture_bgr.shape[:2]
    offset_x = int(frame.region[0]) if frame.region is not None and str(frame.coordinate_space or "screen") == "screen" else 0
    offset_y = int(frame.region[1]) if frame.region is not None and str(frame.coordinate_space or "screen") == "screen" else 0
    params = dict(getattr(node, "params", {}) or {})
    selection_mode = str(params.get("selection_mode", "priority_then_score") or "priority_then_score")
    raw_candidates = [c for c in params.get("templates", []) if isinstance(c, dict)]
    summaries: list[dict[str, Any]] = []
    node_threshold = explicit_float_value(params.get("threshold"), 0.85)
    for index, raw in enumerate(raw_candidates):
        enabled = bool(raw.get("enabled", True))
        threshold = explicit_float_value(raw.get("threshold"), node_threshold)
        name = str(raw.get("name", f"template_{index}") or f"template_{index}")
        priority = int(raw.get("priority", 0) or 0)
        path = _resolve_candidate_path(raw.get("path", raw.get("template_path", "")), project_root)
        summary: dict[str, Any] = {"index": index, "name": name, "path": path, "enabled": enabled, "threshold": threshold, "priority": priority, "matched": False, "score": 0.0, "center": {}, "box": {}}
        if not enabled or not path or not Path(path).exists():
            summary["error"] = "disabled" if not enabled else "template_file_missing"
            summaries.append(summary)
            continue
        template_bgr = decode_cv_image_file(path, flags=cv2.IMREAD_COLOR, cv2_module=cv2)
        if template_bgr is None:
            summary["error"] = "template_decode_failed"
            summaries.append(summary)
            continue
        th, tw = template_bgr.shape[:2]
        if fw < tw or fh < th:
            summary["error"] = "template_larger_than_frame"
            summaries.append(summary)
            continue
        match_map = cv2.matchTemplate(capture_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
        _min_val, max_val, _min_loc, max_loc = cv2.minMaxLoc(match_map)
        score = float(max_val)
        local_left, local_top = int(max_loc[0]), int(max_loc[1])
        left = local_left + offset_x
        top = local_top + offset_y
        center = {"x": left + tw // 2, "y": top + th // 2}
        box = {"x": left, "y": top, "width": int(tw), "height": int(th), "left": left, "top": top, "right": left + int(tw), "bottom": top + int(th), "center_x": center["x"], "center_y": center["y"], "local_x": local_left, "local_y": local_top, "frame_offset_x": offset_x, "frame_offset_y": offset_y}
        summary.update({"matched": bool(score >= threshold), "score": score, "center": center, "box": box, "template_size": {"width": int(tw), "height": int(th)}})
        summaries.append(summary)

    hits = [c for c in summaries if bool(c.get("enabled", True)) and bool(c.get("matched", False))]
    if selection_mode == "first_hit":
        selected = hits[0] if hits else None
    elif selection_mode == "best_score":
        selected = max(hits, key=lambda c: (float(c.get("score", 0.0) or 0.0), int(c.get("priority", 0) or 0), -int(c.get("index", 0) or 0))) if hits else None
    else:
        selected = max(hits, key=lambda c: (int(c.get("priority", 0) or 0), float(c.get("score", 0.0) or 0.0), -int(c.get("index", 0) or 0))) if hits else None
    debug_candidate = selected or (max(summaries, key=lambda c: float(c.get("score", 0.0) or 0.0)) if summaries else None)
    matched = selected is not None
    center = dict((debug_candidate or {}).get("center", {}) or {})
    box = dict((debug_candidate or {}).get("box", {}) or {})
    score = float((debug_candidate or {}).get("score", 0.0) or 0.0)
    threshold = explicit_float_value((debug_candidate or {}).get("threshold"), node_threshold)
    matched_template = str((selected or {}).get("name", "") or "")
    matched_index = int((selected or {}).get("index", -1) if selected is not None else -1)
    recognition = {
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",
        "result_type": "multi_template_match",
        "ok": True,
        "matched": matched,
        "hit": matched,
        "score": score,
        "threshold": threshold,
        "point": center,
        "center": center,
        "box": box,
        "coordinate_space": frame.coordinate_space or "screen",
        "source_node": node.id,
        "source_port": "result",
        "op": "multi_template_match",
        "matched_template": matched_template,
        "matched_index": matched_index,
        "selection_mode": selection_mode,
        "candidates": summaries,
        "all_candidates_summary": summaries,
        "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
        "headless_runtime_provider": frame.provider_id,
        "headless_runtime_route": True,
        "metadata": {
            "headless_multi_template_action_target_v0_1": True,
            "headless_runtime_route": True,
            "candidate_count": len(summaries),
            "matched_template": matched_template,
            "matched_index": matched_index,
            "selection_mode": selection_mode,
            "candidates": summaries,
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "provider_id": frame.provider_id,
        },
    }
    detail = f"headless_multi_template matched={matched} score={score:.4f} selected={matched_template or '-'} candidates={len(summaries)}"
    return RuntimeProbeResult(ok=True, matched=matched, detail=detail, recognition_result=_jsonable(recognition))


@dataclass
class _Executor:
    frame: FrameSnapshot
    project_root: str | Path | None = None

    def __call__(self, node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        if str(node.op) != "multi_template_match":
            return RuntimeProbeResult(False, False, f"headless multi-template executor does not support op={node.op}")
        try:
            return _match_multi(self.frame, node, project_root=self.project_root)
        except Exception as exc:
            return RuntimeProbeResult(False, False, str(exc))


def _run_plan(plan: RuntimePlan, frame: FrameSnapshot, *, project_root: Path) -> RuntimeRunResult:
    return run_minimal_runtime_plan(plan, probe_executor=_Executor(frame=frame, project_root=project_root))


def _focus(result: RuntimeRunResult, *, integration: str) -> dict[str, Any]:
    recognition = dict(result.recognition_results.get("multi_template_match", {}))
    target = dict(result.action_targets.get("target_from_multi", {}))
    input_result = dict(result.input_results.get("click_target", {}))
    input_meta = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    target_meta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
    raw_input_xy = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    input_xy = dict(raw_input_xy) if isinstance(raw_input_xy, dict) else {}
    target_xy = {"x": target.get("x"), "y": target.get("y")} if target else {}
    candidates = recognition.get("candidates") if isinstance(recognition.get("candidates"), list) else []
    return _jsonable({
        "schema_version": "headless_multi_template_action_target_focus_v0_1",
        "integration": integration,
        "recognition_node": "multi_template_match",
        "target_node": "target_from_multi",
        "input_node": "click_target",
        "matched": bool(recognition.get("matched", False)),
        "score": recognition.get("score"),
        "recognition_center": recognition.get("center", {}),
        "matched_template": recognition.get("matched_template", ""),
        "matched_index": recognition.get("matched_index", -1),
        "selection_mode": recognition.get("selection_mode", ""),
        "candidate_count": len(candidates),
        "candidates": candidates,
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


def _success_errors(result: RuntimeRunResult, focus: dict[str, Any], expected: dict[str, int]) -> list[str]:
    errors: list[str] = []
    for label in ("recognition_center", "target_xy", "input_xy"):
        point = focus.get(label) if isinstance(focus.get(label), dict) else {}
        if int(point.get("x", -9999) or -9999) != int(expected["x"]) or int(point.get("y", -9999) or -9999) != int(expected["y"]):
            errors.append(f"{label} mismatch expected=({expected['x']},{expected['y']}) got=({point.get('x')},{point.get('y')})")
    if focus.get("matched_template") != "target_button":
        errors.append("selected template must be target_button")
    if not bool(focus.get("target_exists")) or not bool(focus.get("input_executed")):
        errors.append("success path must create ActionTarget and input dry-run")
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
        errors.append("multi_template_match unexpectedly matched")
    if bool(focus.get("target_exists", False)):
        errors.append("ActionTarget was created on multi-template miss")
    if bool(focus.get("input_executed", False)):
        errors.append("input dry-run was executed on multi-template miss")
    if "click_target" in list(getattr(result, "visited", []) or []):
        errors.append("click_target was visited on multi-template miss")
    if isinstance(focus.get("target_xy"), dict) and focus.get("target_xy"):
        errors.append(f"target_xy must be empty on miss, got={focus.get('target_xy')}")
    if isinstance(focus.get("input_xy"), dict) and focus.get("input_xy"):
        errors.append(f"input_xy must be empty on miss, got={focus.get('input_xy')}")
    return errors


def build_headless_multi_template_action_target(*, plan: RuntimePlan | None = None, project_root: str | Path | None = None, project_path: str | Path | None = None, project_name: str = "", output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            root = Path(project_root).resolve(); assets = prepare_headless_multi_template_action_target_assets(root); project_path_text = str(project_path or "")
        else:
            assets = prepare_headless_multi_template_action_target_assets(out); root = out; plan = _make_plan(paths=assets["paths"], project_name="headless_multi_template_action_target_smoke", miss=False); project_path_text = ""; project_name = plan.project_name
        result = _run_plan(plan, assets["frame"], project_root=root)
        focus = _focus(result, integration=HEADLESS_MULTI_TEMPLATE_ACTION_TARGET)
        errors = _success_errors(result, focus, assets["expected"])
        payload = {"schema_version": HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA, "integration": HEADLESS_MULTI_TEMPLATE_ACTION_TARGET, "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD, "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT, "ok": bool(result.ok and not errors), "project_path": project_path_text, "project_name": project_name or getattr(plan, "project_name", ""), "expected": dict(assets["expected"]), "focus": focus, "visited": list(result.visited), "run_control": dict(result.run_control), "recognition": dict(result.recognition_results.get("multi_template_match", {})), "action_target": dict(result.action_targets.get("target_from_multi", {})), "input_result": dict(result.input_results.get("click_target", {})), "errors": errors, "boundary": ["V4.22.0 validates multi_template_match headless -> ActionTarget -> input.mouse_click dry-run only.", "The selected matched template may create ActionTarget xy and input dry-run xy; disabled and missed candidates stay diagnostic-only.", "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.", "Wait-multi-template, color/multi-color, watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred."]}
    except Exception as exc:
        payload = {"schema_version": HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA, "integration": HEADLESS_MULTI_TEMPLATE_ACTION_TARGET, "ok": False, "project_path": str(project_path or ""), "error": str(exc), "errors": [str(exc)], "boundary": ["V4.22.0 multi_template_match dry-run failed before ActionTarget validation completed."]}
    return _jsonable(payload)


def build_headless_multi_template_action_target_miss(*, plan: RuntimePlan | None = None, project_root: str | Path | None = None, project_path: str | Path | None = None, project_name: str = "", output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            root = Path(project_root).resolve(); assets = prepare_headless_multi_template_action_target_assets(root); project_path_text = str(project_path or "")
        else:
            assets = prepare_headless_multi_template_action_target_assets(out); root = out; plan = _make_plan(paths=assets["paths"], project_name="headless_multi_template_action_target_miss_smoke", miss=True); project_path_text = ""; project_name = plan.project_name
        result = _run_plan(plan, assets["frame"], project_root=root)
        focus = _focus(result, integration=HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS)
        errors = _miss_errors(result, focus)
        safe = bool(not focus.get("target_exists") and not focus.get("input_executed") and "click_target" not in list(result.visited))
        payload = {"schema_version": HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS_REPORT_SCHEMA, "integration": HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS, "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD, "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT, "ok": bool(result.ok and not errors), "project_path": project_path_text, "project_name": project_name or getattr(plan, "project_name", ""), "expected_success_target": dict(assets["expected"]), "focus": focus, "safe_no_input": safe, "stale_target_reused": bool(focus.get("target_exists") or focus.get("input_executed")), "reason": "multi_template_no_match_no_action_target", "visited": list(result.visited), "run_control": dict(result.run_control), "recognition": dict(result.recognition_results.get("multi_template_match", {})), "action_target": dict(result.action_targets.get("target_from_multi", {})), "input_result": dict(result.input_results.get("click_target", {})), "errors": errors, "boundary": ["V4.22.0 validates multi_template_match miss safety for the headless -> ActionTarget -> input dry-run chain.", "The miss path may keep the best low-score candidate for debugging, but must not create ActionTarget xy or input dry-run xy.", "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.", "Wait-multi-template, color/multi-color, watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred."]}
    except Exception as exc:
        payload = {"schema_version": HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS_REPORT_SCHEMA, "integration": HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS, "ok": False, "project_path": str(project_path or ""), "error": str(exc), "errors": [str(exc)], "boundary": ["V4.22.0 multi_template_match miss safety failed before no-input validation completed."]}
    return _jsonable(payload)


def check_headless_multi_template_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA: errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_MULTI_TEMPLATE_ACTION_TARGET: errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)): errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if not bool(focus.get("matched", False)): errors.append("multi-template focus must be matched")
    if focus.get("matched_template") != "target_button": errors.append("matched_template must be target_button")
    if not bool(focus.get("target_exists", False)): errors.append("success focus must include ActionTarget")
    if not bool(focus.get("input_executed", False)): errors.append("success focus must include input dry-run")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)): errors.append("input focus must be dry_run and real_input_enabled=False")
    return errors


def check_headless_multi_template_action_target_miss_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS_REPORT_SCHEMA: errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS: errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)): errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if bool(focus.get("matched", True)): errors.append("miss focus must not be matched")
    if bool(focus.get("target_exists", False)): errors.append("miss focus must not include ActionTarget")
    if bool(focus.get("input_executed", False)): errors.append("miss focus must not include input dry-run")
    if not bool(payload.get("safe_no_input", False)): errors.append("safe_no_input must be true")
    if bool(payload.get("stale_target_reused", True)): errors.append("stale_target_reused must be false")
    return errors


def render_headless_multi_template_action_target_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    exp = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = ["Automation Studio Headless MultiTemplate ActionTarget Dry-run v0.1", "===================================================================", f"Schema: {payload.get('schema_version', '')}", f"Integration: {payload.get('integration', '')}", f"OK: {payload.get('ok')}", f"Project: {payload.get('project_path') or '-'}", f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}", f"Expected target: {_display_xy(exp)}", f"Selected template: {focus.get('matched_template') or '-'} index={focus.get('matched_index')} candidates={focus.get('candidate_count')}", f"Recognition center: {_display_xy(rec)} score={focus.get('score')}", f"ActionTarget xy: {_display_xy(tgt)} source={focus.get('target_source_kind') or '-'} space={focus.get('target_coordinate_space') or '-'}", f"Input dry-run xy: {_display_xy(inp)} backend={focus.get('input_backend') or '-'} dry_run={focus.get('input_dry_run')} real_input={focus.get('real_input_enabled')}", f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}", "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"), "", "Boundary:"]
    for item in payload.get("boundary", []) or []: lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def render_headless_multi_template_action_target_miss_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = ["Automation Studio Headless MultiTemplate Miss Safety v0.1", "==========================================================", f"Schema: {payload.get('schema_version', '')}", f"Integration: {payload.get('integration', '')}", f"OK: {payload.get('ok')}", f"Project: {payload.get('project_path') or '-'}", f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}", f"MultiTemplate hit: {focus.get('matched')} candidates={focus.get('candidate_count')}", f"Recognition center: {_display_xy(rec)} score={focus.get('score')}", f"ActionTarget xy: {_display_xy(tgt)} exists={focus.get('target_exists')}", f"Input dry-run xy: {_display_xy(inp)} executed={focus.get('input_executed')} backend={focus.get('input_backend') or '-'} real_input={focus.get('real_input_enabled')}", f"safe_no_input={payload.get('safe_no_input')} stale_target_reused={payload.get('stale_target_reused')} reason={payload.get('reason') or '-'}", f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}", "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"), "", "Boundary:"]
    for item in payload.get("boundary", []) or []: lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def _write_report(payload: dict[str, Any], *, output_dir: str | Path, json_name: str, txt_name: str, text: str) -> dict[str, Path]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    json_path = out / json_name; txt_path = out / txt_name
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(text, encoding="utf-8")
    return {json_name: json_path, txt_name: txt_path}


def write_headless_multi_template_action_target_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_JSON, txt_name=HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_TXT, text=render_headless_multi_template_action_target_text(payload))


def write_headless_multi_template_action_target_miss_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS_JSON, txt_name=HEADLESS_MULTI_TEMPLATE_ACTION_TARGET_MISS_TXT, text=render_headless_multi_template_action_target_miss_text(payload))
