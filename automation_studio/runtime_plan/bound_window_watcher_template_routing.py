from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .bound_window_coordinate_parity import (
    BOUND_WINDOW_COORDINATE_PARITY_GUARD,
    BOUND_WINDOW_DPI_METADATA_CONTRACT,
    BOUND_WINDOW_SNAPSHOT_FRESHNESS_CONTRACT,
    build_bound_window_coordinate_frame_parity_guard,
    check_bound_window_coordinate_frame_parity_guard,
)
from .bound_window_headless_preflight import (
    BOUND_WINDOW_COORDINATE_CONTRACT,
    BOUND_WINDOW_HEADLESS_CAPTURE_CONTRACT,
    BOUND_WINDOW_SAFETY_GATE_CONTRACT,
    build_bound_window_headless_capture_preflight,
    check_bound_window_headless_capture_preflight,
)
from .capture_contract import FrameSnapshot
from .headless_template_adapter import build_headless_template_probe_request
from .headless_template_probe import match_template_on_headless_frame
from .models import RuntimeNode, RuntimePlan, explicit_float_value
from .runner import RuntimeProbeResult, RuntimeRunResult, run_minimal_runtime_plan

BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_SCHEMA = "bound_window_watcher_template_headless_routing_report_v0_1"
BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT = "bound_window_watcher_template_headless_runtime_routing_prototype_v0_1"
BOUND_WINDOW_WATCHER_TEMPLATE_TRANSFORM_CONTRACT = "bound_window_frame_local_window_client_screen_transform_v0_1"
BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_JSON = "bound_window_watcher_template_headless_routing.json"
BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_TXT = "bound_window_watcher_template_headless_routing.txt"
BOUND_MSS_HEADLESS_PROVIDER_ID = "bound_mss_headless"

_TEMPLATE_NAME = "bound_window_watcher_template_headless_action_target_template.png"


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


def _point(x: int, y: int) -> dict[str, int]:
    return {"x": int(x), "y": int(y)}


def _region_dict(region: tuple[int, int, int, int]) -> dict[str, int | str]:
    x, y, width, height = region
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height), "space": "window_client"}


def prepare_bound_window_watcher_template_assets(project_root: str | Path, *, mismatch: bool = False) -> dict[str, Any]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc

    root = Path(project_root).resolve()
    assets_dir = root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    frame_width, frame_height = 200, 140
    region = (32, 24, frame_width, frame_height)
    client_rect = {"x": 312, "y": 198, "width": 856, "height": 630}
    local_center = _point(26, 50)
    window_client_center = _point(region[0] + local_center["x"], region[1] + local_center["y"])
    screen_center = _point(client_rect["x"] + window_client_center["x"], client_rect["y"] + window_client_center["y"])

    rng = np.random.default_rng(4282)
    bgr = rng.integers(0, 65, size=(frame_height, frame_width, 3), dtype=np.uint8)
    bgr[:, :, 1] = (bgr[:, :, 1].astype(np.uint16) + np.arange(frame_width, dtype=np.uint16)[None, :]) % 255
    template_width, template_height = 17, 13
    left = local_center["x"] - template_width // 2
    top = local_center["y"] - template_height // 2
    patch = np.zeros((template_height, template_width, 3), dtype=np.uint8)
    patch[:, :] = (28, 165, 236)
    patch[1:-1, 1:-1] = (214, 70, 42)
    patch[3:-3, 3:-3] = (46, 228, 116)
    patch[template_height // 2, :] = (252, 246, 74)
    patch[:, template_width // 2] = (186, 62, 244)
    bgr[top : top + template_height, left : left + template_width] = patch

    template_path = assets_dir / _TEMPLATE_NAME
    template_patch = patch
    if mismatch:
        mismatch_rng = np.random.default_rng(4283001)
        template_patch = mismatch_rng.integers(150, 256, size=(template_height, template_width, 3), dtype=np.uint8)
        template_patch[::2, ::2] = (8, 12, 18)
    if not cv2.imwrite(str(template_path), template_patch):
        raise RuntimeError(f"failed to write template asset: {template_path}")
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)

    bound_window = {
        "hwnd": 0x1234,
        "window_generation": 42,
        "valid": True,
        "minimized": False,
        "client_rect_screen": dict(client_rect),
    }
    dpi_metadata = {
        "dpi_x": 144,
        "dpi_y": 144,
        "scale_x": 1.5,
        "scale_y": 1.5,
        "coordinate_unit": "physical_pixel",
        "dpi_virtualized": False,
        "dpi_transform_applied_to_capture_coordinates": False,
    }
    frame = FrameSnapshot(
        width=frame_width,
        height=frame_height,
        pixel_format="bgra8",
        data=bgra.tobytes(),
        bytes_per_line=frame_width * 4,
        frame_id=4282,
        timestamp="2026-06-12T00:00:00+00:00",
        source="bound_mss",
        provider_id=BOUND_MSS_HEADLESS_PROVIDER_ID,
        coordinate_space="window_client",
        region=region,
        metadata={
            "bound_window": bound_window,
            "live_bound_window": dict(bound_window),
            "frame_region_window_client": _region_dict(region),
            "dpi_metadata": dpi_metadata,
            "synthetic_bound_window_frame": True,
            "real_capture": False,
        },
    )
    return {
        "project_root": root,
        "assets_dir": assets_dir,
        "template_path": template_path,
        "frame": frame,
        "bound_window": bound_window,
        "dpi_metadata": dpi_metadata,
        "expected": {
            "frame_local": local_center,
            "window_client": window_client_center,
            "screen": screen_center,
            "region_window_client": _region_dict(region),
            "template_size": {"width": template_width, "height": template_height},
        },
    }


def _validate_bound_frame(frame: FrameSnapshot) -> list[str]:
    errors: list[str] = []
    if frame.provider_id != BOUND_MSS_HEADLESS_PROVIDER_ID:
        errors.append(f"provider mismatch: {frame.provider_id or '-'}")
    if frame.coordinate_space != "window_client":
        errors.append(f"frame coordinate_space mismatch: {frame.coordinate_space or '-'}")
    if frame.region is None:
        errors.append("frame region missing")
    else:
        if int(frame.region[2]) != int(frame.width) or int(frame.region[3]) != int(frame.height):
            errors.append("frame region size mismatch")
    metadata = frame.metadata if isinstance(frame.metadata, dict) else {}
    snapshot = metadata.get("bound_window") if isinstance(metadata.get("bound_window"), dict) else {}
    live = metadata.get("live_bound_window") if isinstance(metadata.get("live_bound_window"), dict) else {}
    if not snapshot or not live:
        errors.append("bound window snapshot/live metadata missing")
    else:
        if not bool(snapshot.get("valid", False)):
            errors.append("bound window invalid")
        if bool(snapshot.get("minimized", False)):
            errors.append("bound window minimized")
        if int(snapshot.get("hwnd", 0) or 0) != int(live.get("hwnd", 0) or 0):
            errors.append("bound window snapshot handle mismatch")
        if int(snapshot.get("window_generation", -1) or -1) != int(live.get("window_generation", -2) or -2):
            errors.append("bound window snapshot stale")
        if snapshot.get("client_rect_screen") != live.get("client_rect_screen"):
            errors.append("bound window snapshot client rect conflict")
    dpi = metadata.get("dpi_metadata") if isinstance(metadata.get("dpi_metadata"), dict) else {}
    if str(dpi.get("coordinate_unit", "") or "") != "physical_pixel":
        errors.append("bound window dpi coordinate unit mismatch")
    return errors




def _bound_frame_rejection_reason(errors: list[str]) -> str:
    joined = "; ".join(str(item) for item in errors)
    mapping = (
        ("provider mismatch", "bound_headless_provider_mismatch"),
        ("snapshot handle mismatch", "bound_window_snapshot_handle_mismatch"),
        ("snapshot stale", "bound_window_snapshot_stale"),
        ("snapshot client rect conflict", "bound_window_snapshot_client_rect_conflict"),
        ("window minimized", "bound_window_minimized"),
        ("window invalid", "bound_window_invalid"),
        ("frame region size mismatch", "bound_frame_region_size_mismatch"),
        ("frame region missing", "bound_frame_region_missing"),
        ("coordinate_space mismatch", "bound_frame_coordinate_space_mismatch"),
        ("dpi coordinate unit mismatch", "bound_window_dpi_metadata_invalid"),
        ("snapshot/live metadata missing", "bound_window_snapshot_metadata_missing"),
    )
    for needle, reason in mapping:
        if needle in joined:
            return reason
    return "bound_window_frame_rejected"


def _make_bound_frame_rejection_recognition(node: RuntimeNode, frame: FrameSnapshot, errors: list[str]) -> dict[str, Any]:
    reason = _bound_frame_rejection_reason(errors)
    metadata = frame.metadata if isinstance(frame.metadata, dict) else {}
    return {
        "schema_version": "recognition_result_v1",
        "result_type": "watcher_template_match",
        "op": "watcher_template_match",
        "ok": True,
        "matched": False,
        "hit": False,
        "score": 0.0,
        "point": {},
        "center": {},
        "box": {},
        "coordinate_space": "screen",
        "source_node": str(getattr(node, "id", "watch_template") or "watch_template"),
        "source_port": "result",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "watcher_v2": True,
        "watcher_name": str((getattr(node, "params", {}) or {}).get("watcher_name", getattr(node, "id", "watch_template")) or "watch_template"),
        "watcher_outcome": "capture_rejected",
        "watcher_attempts": 0,
        "watcher_elapsed_ms": 0,
        "stable_hits_required": 1,
        "stable_hits_current": 0,
        "observed_present": False,
        "headless_runtime_route": True,
        "headless_runtime_provider": str(frame.provider_id or ""),
        "coordinate_contract": BOUND_WINDOW_COORDINATE_CONTRACT,
        "safety_rejection_reason": reason,
        "provider_gate_rejection_reason": reason,
        "capture_source": {
            "schema_version": "capture_source_ref_v1",
            "source": str(frame.source or ""),
            "provider_id": str(frame.provider_id or ""),
            "coordinate_space": str(frame.coordinate_space or ""),
            "region": list(frame.region) if frame.region is not None else None,
        },
        "metadata": {
            "bound_window_watcher_template_routing": BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT,
            "bound_window_safety_gate_contract": BOUND_WINDOW_SAFETY_GATE_CONTRACT,
            "bound_window_frame_rejected": True,
            "bound_window_frame_errors": list(errors),
            "safety_rejection_reason": reason,
            "bound_window": dict(metadata.get("bound_window", {})) if isinstance(metadata.get("bound_window"), dict) else {},
            "live_bound_window": dict(metadata.get("live_bound_window", {})) if isinstance(metadata.get("live_bound_window"), dict) else {},
            "frame_manifest": frame.to_manifest(include_data=False),
            "real_capture": False,
        },
    }

def _screen_transform(recognition: dict[str, Any], frame: FrameSnapshot) -> dict[str, Any]:
    output = dict(recognition)
    metadata = output.get("metadata") if isinstance(output.get("metadata"), dict) else {}
    metadata = dict(metadata)
    frame_meta = frame.metadata if isinstance(frame.metadata, dict) else {}
    bound_window = frame_meta.get("bound_window") if isinstance(frame_meta.get("bound_window"), dict) else {}
    client_rect = bound_window.get("client_rect_screen") if isinstance(bound_window.get("client_rect_screen"), dict) else {}
    region = frame.region or (0, 0, frame.width, frame.height)
    region_x, region_y = int(region[0]), int(region[1])
    client_x, client_y = int(client_rect.get("x", 0) or 0), int(client_rect.get("y", 0) or 0)

    local_center_raw = output.get("center") if isinstance(output.get("center"), dict) else {}
    local_center = _point(int(local_center_raw.get("x", 0) or 0), int(local_center_raw.get("y", 0) or 0))
    window_client_center = _point(region_x + local_center["x"], region_y + local_center["y"])
    screen_center = _point(client_x + window_client_center["x"], client_y + window_client_center["y"])

    box = output.get("box") if isinstance(output.get("box"), dict) else {}
    local_left = int(box.get("left", box.get("x", 0)) or 0)
    local_top = int(box.get("top", box.get("y", 0)) or 0)
    width = int(box.get("width", 0) or 0)
    height = int(box.get("height", 0) or 0)
    client_left = region_x + local_left
    client_top = region_y + local_top
    screen_left = client_x + client_left
    screen_top = client_y + client_top
    screen_box = {
        "x": screen_left,
        "y": screen_top,
        "width": width,
        "height": height,
        "left": screen_left,
        "top": screen_top,
        "right": screen_left + width,
        "bottom": screen_top + height,
        "center_x": screen_center["x"],
        "center_y": screen_center["y"],
        "local_x": local_left,
        "local_y": local_top,
        "local_center_x": local_center["x"],
        "local_center_y": local_center["y"],
        "window_client_x": client_left,
        "window_client_y": client_top,
        "window_client_center_x": window_client_center["x"],
        "window_client_center_y": window_client_center["y"],
        "frame_offset_x": region_x,
        "frame_offset_y": region_y,
    }
    transform = {
        "schema_version": BOUND_WINDOW_WATCHER_TEMPLATE_TRANSFORM_CONTRACT,
        "frame_local": local_center,
        "region_origin_window_client": _point(region_x, region_y),
        "window_client": window_client_center,
        "client_origin_screen": _point(client_x, client_y),
        "screen": screen_center,
        "coordinate_unit": "physical_pixel",
        "dpi_scale_applied": False,
    }
    capture_source = {
        "schema_version": "capture_source_ref_v1",
        "source": "bound_mss",
        "provider_id": BOUND_MSS_HEADLESS_PROVIDER_ID,
        "coordinate_space": "window_client",
        "region": list(region),
        "bound_window": dict(bound_window),
    }

    output.update(
        {
            "point": screen_center,
            "center": screen_center,
            "box": screen_box,
            "headless_center": screen_center,
            "headless_box": screen_box,
            "headless_local_center": local_center,
            "frame_local_center": local_center,
            "window_client_center": window_client_center,
            "screen_center": screen_center,
            "region_offset": _point(region_x, region_y),
            "coordinate_space": "screen",
            "headless_runtime_provider": BOUND_MSS_HEADLESS_PROVIDER_ID,
            "capture_source": capture_source,
            "source_region": _region_dict(region),
            "bound_window_transform": transform,
            "coordinate_contract": BOUND_WINDOW_COORDINATE_CONTRACT,
        }
    )
    metadata.update(
        {
            "bound_window_watcher_template_routing": BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT,
            "bound_window_transform_contract": BOUND_WINDOW_WATCHER_TEMPLATE_TRANSFORM_CONTRACT,
            "bound_window_transform": transform,
            "bound_window": dict(bound_window),
            "live_bound_window": dict(frame_meta.get("live_bound_window", {})),
            "dpi_metadata": dict(frame_meta.get("dpi_metadata", {})),
            "capture_source": capture_source,
            "frame_manifest": frame.to_manifest(include_data=False),
            "frame_local_center": local_center,
            "window_client_center": window_client_center,
            "screen_center": screen_center,
            "real_capture": False,
        }
    )
    output["metadata"] = metadata
    return output


class BoundWindowWatcherTemplateProbeExecutor:
    def __init__(
        self,
        plan: RuntimePlan,
        *,
        project_root: str | Path,
        frame: FrameSnapshot,
        recognition_overrides: dict[str, Any] | None = None,
    ) -> None:
        self.plan = plan
        self.project_root = Path(project_root).resolve()
        self.frame = frame
        self.recognition_overrides = dict(recognition_overrides or {})

    def __call__(self, node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        if str(getattr(node, "op", "") or "") != "watcher_template_match":
            return RuntimeProbeResult(False, False, f"bound-window watcher prototype only supports watcher_template_match, got {getattr(node, 'op', '')}")
        frame_errors = _validate_bound_frame(self.frame)
        if frame_errors:
            recognition = _make_bound_frame_rejection_recognition(node, self.frame, frame_errors)
            return RuntimeProbeResult(True, False, "; ".join(frame_errors), recognition)
        candidate = build_headless_template_probe_request(plan, node, project_root=self.project_root)
        request = candidate.get("request") if isinstance(candidate.get("request"), dict) else {}
        if str(request.get("proposed_headless_provider", "") or "") != BOUND_MSS_HEADLESS_PROVIDER_ID:
            reason = "bound_headless_provider_mismatch"
            recognition = _make_bound_frame_rejection_recognition(node, self.frame, [f"provider mismatch: {request.get('proposed_headless_provider') or '-'}"])
            recognition["safety_rejection_reason"] = reason
            recognition["provider_gate_rejection_reason"] = reason
            return RuntimeProbeResult(True, False, f"bound headless provider not ready: {request.get('proposed_headless_provider') or '-'}", recognition)
        template_path = str(request.get("template_path", "") or "")
        if not template_path:
            return RuntimeProbeResult(False, False, "template path missing")
        result = match_template_on_headless_frame(
            frame=self.frame,
            template_path=template_path,
            threshold=explicit_float_value(request.get("threshold"), 0.85),
            node_id=str(getattr(node, "id", "watch_template") or "watch_template"),
            source="bound_window_watcher_template_headless_runtime",
            metadata={
                "bound_window_watcher_template_routing": BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT,
                "bound_window_headless_capture_contract": BOUND_WINDOW_HEADLESS_CAPTURE_CONTRACT,
                "bound_window_safety_gate_contract": BOUND_WINDOW_SAFETY_GATE_CONTRACT,
                "bound_window_coordinate_parity_guard": BOUND_WINDOW_COORDINATE_PARITY_GUARD,
                "bound_window_snapshot_freshness_contract": BOUND_WINDOW_SNAPSHOT_FRESHNESS_CONTRACT,
                "bound_window_dpi_metadata_contract": BOUND_WINDOW_DPI_METADATA_CONTRACT,
                "headless_template_candidate": candidate,
            },
        )
        recognition = _screen_transform(dict(result.recognition_result or {}), self.frame)
        matched = bool(result.ok and result.matched and recognition.get("matched", False))
        watcher_name = str((getattr(node, "params", {}) or {}).get("watcher_name", getattr(node, "id", "watch_template")) or "watch_template")
        metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        metadata.update(
            {
                "watcher_v2": True,
                "watcher_name": watcher_name,
                "monitor_v2_ready": True,
                "headless_runtime_route": True,
                "headless_runtime_provider": BOUND_MSS_HEADLESS_PROVIDER_ID,
            }
        )
        recognition.update(
            {
                "result_type": "watcher_template_match",
                "op": "watcher_template_match",
                "source_node": str(getattr(node, "id", "watch_template") or "watch_template"),
                "source_port": "result",
                "matched": matched,
                "hit": matched,
                "watcher_v2": True,
                "watcher_name": watcher_name,
                "watcher_outcome": "found" if matched else "timeout",
                "watcher_attempts": 1,
                "watcher_elapsed_ms": 0,
                "stable_hits_required": 1,
                "stable_hits_current": 1 if matched else 0,
                "observed_present": matched,
                "headless_runtime_route": True,
                "headless_runtime_provider": BOUND_MSS_HEADLESS_PROVIDER_ID,
                "coordinate_contract": BOUND_WINDOW_COORDINATE_CONTRACT,
                "metadata": metadata,
            }
        )
        for key, value in self.recognition_overrides.items():
            if key == "metadata" and isinstance(value, dict):
                override_meta = recognition.setdefault("metadata", {})
                if isinstance(override_meta, dict):
                    override_meta.update(value)
                continue
            recognition[key] = value
        detail = (
            f"bound-window watcher_template route matched={matched} {result.detail} "
            f"frame_local=({recognition.get('frame_local_center', {}).get('x')},{recognition.get('frame_local_center', {}).get('y')}) "
            f"window_client=({recognition.get('window_client_center', {}).get('x')},{recognition.get('window_client_center', {}).get('y')}) "
            f"screen=({recognition.get('center', {}).get('x')},{recognition.get('center', {}).get('y')})"
        )
        return RuntimeProbeResult(ok=bool(result.ok), matched=matched, detail=detail, recognition_result=recognition)


def _focus(result: RuntimeRunResult) -> dict[str, Any]:
    watcher = dict(result.recognition_results.get("watch_template", {}))
    monitor = dict(result.data_outputs.get("monitor_poll", {}))
    target = dict(result.action_targets.get("target_from_watcher", {}))
    input_result = dict(result.input_results.get("click_target", {}))
    requested = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    if not isinstance(requested, dict):
        requested = {}
    return _jsonable(
        {
            "watcher_matched": bool(watcher.get("matched", False)),
            "watcher_outcome": str(watcher.get("watcher_outcome", "") or ""),
            "frame_local_center": dict(watcher.get("frame_local_center", {})) if isinstance(watcher.get("frame_local_center"), dict) else {},
            "window_client_center": dict(watcher.get("window_client_center", {})) if isinstance(watcher.get("window_client_center"), dict) else {},
            "screen_center": dict(watcher.get("center", {})) if isinstance(watcher.get("center"), dict) else {},
            "monitor_event_found": bool(monitor.get("event_found", False)),
            "action_target_exists": bool(target),
            "action_target_xy": {"x": target.get("x"), "y": target.get("y")} if target else {},
            "action_target_space": str(target.get("coordinate_space", "") or ""),
            "input_executed": bool(input_result),
            "input_xy": dict(requested),
            "input_backend": str(input_result.get("backend", "") or ""),
            "input_dry_run": bool(input_result.get("dry_run", True)) if input_result else True,
            "real_input_enabled": bool(input_result.get("real_input_enabled", False)) if input_result else False,
            "provider": str(watcher.get("headless_runtime_provider", "") or ""),
            "coordinate_contract": str(watcher.get("coordinate_contract", "") or ""),
            "capture_source": dict(watcher.get("capture_source", {})) if isinstance(watcher.get("capture_source"), dict) else {},
            "bound_window_transform": dict(watcher.get("bound_window_transform", {})) if isinstance(watcher.get("bound_window_transform"), dict) else {},
        }
    )


def build_bound_window_watcher_template_headless_routing(
    *,
    plan: RuntimePlan,
    project_root: str | Path,
    project_path: str | Path = "",
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    root = Path(project_root).resolve()
    errors: list[str] = []
    try:
        assets = prepare_bound_window_watcher_template_assets(root)
        preflight = build_bound_window_headless_capture_preflight()
        parity = build_bound_window_coordinate_frame_parity_guard()
        errors.extend(f"preflight: {item}" for item in check_bound_window_headless_capture_preflight(preflight))
        errors.extend(f"parity: {item}" for item in check_bound_window_coordinate_frame_parity_guard(parity))
        executor = BoundWindowWatcherTemplateProbeExecutor(plan, project_root=root, frame=assets["frame"])
        result = run_minimal_runtime_plan(plan, watcher_probe_executor=executor)
        focus = _focus(result)
        expected = assets["expected"]
        if not result.ok:
            errors.append(f"runtime result not ok: {result.error or '-'}")
        if not bool(focus.get("watcher_matched")):
            errors.append("bound-window watcher did not match")
        if not bool(focus.get("monitor_event_found")):
            errors.append("monitor did not consume bound-window watcher event")
        if not bool(focus.get("action_target_exists")):
            errors.append("ActionTarget not created")
        if not bool(focus.get("input_executed")):
            errors.append("input dry-run not executed")
        for key in ("frame_local_center", "window_client_center", "screen_center"):
            expected_key = {"frame_local_center": "frame_local", "window_client_center": "window_client", "screen_center": "screen"}[key]
            if focus.get(key) != expected.get(expected_key):
                errors.append(f"{key} mismatch: {focus.get(key)} expected={expected.get(expected_key)}")
        if focus.get("action_target_xy") != expected.get("screen"):
            errors.append(f"ActionTarget screen xy mismatch: {focus.get('action_target_xy')} expected={expected.get('screen')}")
        if focus.get("input_xy") != expected.get("screen"):
            errors.append(f"input screen xy mismatch: {focus.get('input_xy')} expected={expected.get('screen')}")
        if focus.get("action_target_space") != "screen":
            errors.append("ActionTarget coordinate_space must be screen")
        if focus.get("provider") != BOUND_MSS_HEADLESS_PROVIDER_ID:
            errors.append("bound headless provider mismatch")
        if focus.get("coordinate_contract") != BOUND_WINDOW_COORDINATE_CONTRACT:
            errors.append("bound coordinate contract mismatch")
        if focus.get("input_backend") != "dry_run" or not bool(focus.get("input_dry_run", False)):
            errors.append("input backend is not dry_run")
        if bool(focus.get("real_input_enabled", True)):
            errors.append("real input must be disabled")
        payload = {
            "schema_version": BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_SCHEMA,
            "contract": BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT,
            "transform_contract": BOUND_WINDOW_WATCHER_TEMPLATE_TRANSFORM_CONTRACT,
            "coordinate_contract": BOUND_WINDOW_COORDINATE_CONTRACT,
            "provider": BOUND_MSS_HEADLESS_PROVIDER_ID,
            "ok": bool(result.ok and not errors),
            "project_path": str(project_path or ""),
            "project_name": project_name or getattr(plan, "project_name", ""),
            "project_root": str(root),
            "template_asset": str(assets["template_path"]),
            "expected": expected,
            "focus": focus,
            "visited": list(result.visited),
            "watcher_result": dict(result.recognition_results.get("watch_template", {})),
            "monitor_result": dict(result.recognition_results.get("monitor_poll", {})),
            "action_target": dict(result.action_targets.get("target_from_watcher", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "frame_manifest": assets["frame"].to_manifest(include_data=False),
            "bound_window": assets["bound_window"],
            "dpi_metadata": assets["dpi_metadata"],
            "preflight_ok": bool(preflight.get("ok", False)),
            "coordinate_parity_ok": bool(parity.get("ok", False)),
            "runtime_routing_enabled": True,
            "synthetic_bound_frame": True,
            "real_capture": False,
            "real_input": False,
            "errors": errors,
            "boundary": [
                "V4.28.2 routes only watcher.template_match through a synthetic pure-data bound-window FrameSnapshot.",
                "Frame-local coordinates are transformed to window_client and then physical-pixel screen coordinates before Monitor/ActionTarget/input dry-run consumption.",
                "No real MSS/PrintWindow capture, no real click/input, no multi-template/color/multi-color bound routing, and no DetectionBus migration is enabled.",
            ],
        }
    except Exception as exc:
        payload = {
            "schema_version": BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_SCHEMA,
            "contract": BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT,
            "transform_contract": BOUND_WINDOW_WATCHER_TEMPLATE_TRANSFORM_CONTRACT,
            "ok": False,
            "project_path": str(project_path or ""),
            "runtime_routing_enabled": False,
            "synthetic_bound_frame": True,
            "real_capture": False,
            "real_input": False,
            "errors": [str(exc)],
        }
    return _jsonable(payload)


def check_bound_window_watcher_template_headless_routing(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("transform_contract") != BOUND_WINDOW_WATCHER_TEMPLATE_TRANSFORM_CONTRACT:
        errors.append("transform contract mismatch")
    if not bool(payload.get("runtime_routing_enabled", False)):
        errors.append("runtime routing must be enabled")
    if not bool(payload.get("synthetic_bound_frame", False)):
        errors.append("synthetic bound frame marker missing")
    if bool(payload.get("real_capture", True)):
        errors.append("real capture must remain disabled")
    if bool(payload.get("real_input", True)):
        errors.append("real input must remain disabled")
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if not bool(focus.get("watcher_matched", False)):
        errors.append("watcher did not match")
    if not bool(focus.get("monitor_event_found", False)):
        errors.append("monitor event missing")
    if not bool(focus.get("action_target_exists", False)):
        errors.append("ActionTarget missing")
    if not bool(focus.get("input_executed", False)):
        errors.append("dry-run input missing")
    if focus.get("input_backend") != "dry_run":
        errors.append("input backend must be dry_run")
    if bool(focus.get("real_input_enabled", True)):
        errors.append("real input enabled")
    expected = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    if focus.get("screen_center") != expected.get("screen"):
        errors.append("screen center mismatch")
    if focus.get("action_target_xy") != expected.get("screen"):
        errors.append("ActionTarget xy mismatch")
    if focus.get("input_xy") != expected.get("screen"):
        errors.append("input xy mismatch")
    errors.extend(str(item) for item in payload.get("errors", []) or [])
    return errors


def render_bound_window_watcher_template_headless_routing(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    expected = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    lines = [
        "Automation Studio Bound-window Watcher Template Headless Routing v0.1",
        "====================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"Transform contract: {payload.get('transform_contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        f"Synthetic bound frame: {payload.get('synthetic_bound_frame')}",
        f"Real capture: {payload.get('real_capture')}",
        f"Real input: {payload.get('real_input')}",
        f"Provider: {payload.get('provider', '')}",
        f"Visited: {' -> '.join(payload.get('visited', []) or [])}",
        f"Expected frame-local: {expected.get('frame_local')}",
        f"Expected window_client: {expected.get('window_client')}",
        f"Expected screen: {expected.get('screen')}",
        f"Watcher matched: {focus.get('watcher_matched')} outcome={focus.get('watcher_outcome')}",
        f"Frame-local center: {focus.get('frame_local_center')}",
        f"Window-client center: {focus.get('window_client_center')}",
        f"Screen center: {focus.get('screen_center')}",
        f"Monitor event found: {focus.get('monitor_event_found')}",
        f"ActionTarget: {focus.get('action_target_xy')} space={focus.get('action_target_space')}",
        f"Input dry-run: {focus.get('input_xy')} backend={focus.get('input_backend')} executed={focus.get('input_executed')}",
        f"Preflight OK: {payload.get('preflight_ok')}",
        f"Coordinate parity OK: {payload.get('coordinate_parity_ok')}",
        "",
        "Errors:",
    ]
    errors = payload.get("errors", []) or []
    lines.extend([f"  - {item}" for item in errors] or ["  - none"])
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []) or [])
    return "\n".join(lines) + "\n"


def write_bound_window_watcher_template_headless_routing(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_JSON
    txt_path = out / BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_bound_window_watcher_template_headless_routing(payload), encoding="utf-8")
    return json_path, txt_path
