from __future__ import annotations

import json
from pathlib import Path
from typing import Any

BOUND_WINDOW_HEADLESS_PREFLIGHT_SCHEMA = "bound_window_headless_capture_preflight_report_v0_1"
BOUND_WINDOW_HEADLESS_CAPTURE_CONTRACT = "bound_window_headless_capture_preflight_v0_1"
BOUND_WINDOW_COORDINATE_CONTRACT = "window_client_frame_region_screen_coordinate_contract_v0_1"
BOUND_WINDOW_SAFETY_GATE_CONTRACT = "bound_window_capture_safety_gate_v0_1"
BOUND_WINDOW_HEADLESS_PREFLIGHT_JSON = "bound_window_headless_capture_preflight.json"
BOUND_WINDOW_HEADLESS_PREFLIGHT_TXT = "bound_window_headless_capture_preflight.txt"

_READY_PROVIDERS = {"bound_mss_headless", "bound_printwindow_headless"}


def _rect(left: int, top: int, right: int, bottom: int) -> dict[str, int]:
    return {
        "left": int(left),
        "top": int(top),
        "right": int(right),
        "bottom": int(bottom),
        "width": max(0, int(right) - int(left)),
        "height": max(0, int(bottom) - int(top)),
    }


def _xywh(x: int, y: int, width: int, height: int) -> dict[str, int]:
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}


def _provider_matrix() -> list[dict[str, Any]]:
    return [
        {
            "source": "bound_mss",
            "proposed_headless_provider": "bound_mss_headless",
            "preflight_ready": True,
            "frame_surface": "FrameSnapshot(bgra8)",
            "coordinate_space": "window_client",
            "capture_basis": "visible_screen_client_rect_crop",
            "occlusion_risk": "visible_screen_occlusion",
            "reason": "pure BGRA bytes can be retained before any Qt preview conversion",
        },
        {
            "source": "bound_printwindow",
            "proposed_headless_provider": "bound_printwindow_headless",
            "preflight_ready": True,
            "frame_surface": "FrameSnapshot(bgra8)",
            "coordinate_space": "window_client",
            "capture_basis": "win32_printwindow_client_bytes",
            "occlusion_risk": "low_when_supported",
            "reason": "native client bytes can be retained before QImage/QPixmap conversion",
        },
        {
            "source": "bound_auto",
            "proposed_headless_provider": "bound_auto_headless_deferred",
            "preflight_ready": False,
            "frame_surface": "policy_result_deferred",
            "coordinate_space": "window_client",
            "capture_basis": "provider_policy",
            "occlusion_risk": "policy_dependent",
            "reason": "policy routing must wait until concrete bound providers share one headless result contract",
        },
        {
            "source": "bound_client_crop",
            "proposed_headless_provider": "",
            "preflight_ready": False,
            "frame_surface": "QPixmap(screen crop)",
            "coordinate_space": "window_client",
            "capture_basis": "qt_screen_grab_crop",
            "occlusion_risk": "visible_screen_occlusion",
            "reason": "current implementation is a Qt/QPixmap UI-thread path",
        },
    ]


def _case(
    *,
    name: str,
    provider_id: str,
    bound: bool = True,
    hwnd: int = 0x1234,
    is_window: bool = True,
    is_minimized: bool = False,
    window_rect: dict[str, int] | None = None,
    client_rect: dict[str, int] | None = None,
    region: dict[str, int] | None = None,
    frame_size: tuple[int, int] | None = None,
    frame_local_point: tuple[int, int] = (58, 74),
    expected_accept: bool,
    expected_reason: str = "",
) -> dict[str, Any]:
    window_rect = dict(window_rect or _rect(300, 160, 1180, 840))
    client_rect = dict(client_rect or _rect(312, 198, 1168, 828))
    client_width = int(client_rect.get("width", 0) or 0)
    client_height = int(client_rect.get("height", 0) or 0)
    effective_region = dict(region or _xywh(0, 0, client_width, client_height))
    region_x = int(effective_region.get("x", 0) or 0)
    region_y = int(effective_region.get("y", 0) or 0)
    region_width = int(effective_region.get("width", 0) or 0)
    region_height = int(effective_region.get("height", 0) or 0)
    frame_width, frame_height = frame_size or (region_width, region_height)
    local_x, local_y = (int(frame_local_point[0]), int(frame_local_point[1]))

    reason = ""
    if not bound:
        reason = "bound_window_missing"
    elif int(hwnd or 0) <= 0 or not bool(is_window):
        reason = "bound_window_invalid"
    elif bool(is_minimized):
        reason = "bound_window_minimized"
    elif client_width <= 0 or client_height <= 0:
        reason = "bound_window_client_rect_invalid"
    elif provider_id not in _READY_PROVIDERS:
        reason = "bound_headless_provider_not_ready"
    elif region_width <= 0 or region_height <= 0:
        reason = "bound_capture_region_invalid"
    elif region_x < 0 or region_y < 0 or region_x + region_width > client_width or region_y + region_height > client_height:
        reason = "bound_capture_region_out_of_client_bounds"
    elif int(frame_width) != region_width or int(frame_height) != region_height:
        reason = "bound_frame_region_size_mismatch"
    elif local_x < 0 or local_y < 0 or local_x >= int(frame_width) or local_y >= int(frame_height):
        reason = "bound_frame_local_point_out_of_bounds"

    accepted = not reason
    window_client_point: dict[str, int] | None = None
    screen_point: dict[str, int] | None = None
    screen_region: dict[str, int] | None = None
    coordinate_roundtrip_ok = False
    if accepted:
        wc_x = region_x + local_x
        wc_y = region_y + local_y
        screen_x = int(client_rect.get("left", 0) or 0) + wc_x
        screen_y = int(client_rect.get("top", 0) or 0) + wc_y
        window_client_point = {"x": wc_x, "y": wc_y}
        screen_point = {"x": screen_x, "y": screen_y}
        screen_region = _xywh(
            int(client_rect.get("left", 0) or 0) + region_x,
            int(client_rect.get("top", 0) or 0) + region_y,
            region_width,
            region_height,
        )
        back_wc_x = screen_x - int(client_rect.get("left", 0) or 0)
        back_wc_y = screen_y - int(client_rect.get("top", 0) or 0)
        back_local_x = back_wc_x - region_x
        back_local_y = back_wc_y - region_y
        coordinate_roundtrip_ok = (back_local_x, back_local_y) == (local_x, local_y)

    passed = bool(accepted == expected_accept and reason == expected_reason)
    if accepted:
        passed = bool(passed and coordinate_roundtrip_ok and window_client_point is not None and screen_point is not None)

    return {
        "schema_version": "bound_window_headless_capture_preflight_case_v0_1",
        "case": name,
        "ok": passed,
        "expected_accept": bool(expected_accept),
        "accepted": accepted,
        "expected_rejection_reason": expected_reason,
        "rejection_reason": reason,
        "provider_id": provider_id,
        "bound_window": {
            "bound": bool(bound),
            "hwnd": int(hwnd or 0),
            "is_window": bool(is_window),
            "is_minimized": bool(is_minimized),
            "window_rect_screen": window_rect,
            "client_rect_screen": client_rect,
        },
        "capture_region_window_client": effective_region,
        "capture_region_screen": screen_region,
        "frame": {
            "schema_version": "headless_frame_snapshot_v0_1",
            "provider_id": provider_id,
            "width": int(frame_width),
            "height": int(frame_height),
            "coordinate_space": "window_client",
            "region_space": "window_client",
            "region": effective_region,
            "real_pixels_captured": False,
        },
        "frame_local_point": {"x": local_x, "y": local_y},
        "window_client_point": window_client_point,
        "screen_point": screen_point,
        "coordinate_roundtrip_ok": coordinate_roundtrip_ok,
        "action_target_created": False,
        "input_executed": False,
        "real_input": False,
    }


def build_bound_window_headless_capture_preflight() -> dict[str, Any]:
    base_window = _rect(300, 160, 1180, 840)
    base_client = _rect(312, 198, 1168, 828)
    crop = _xywh(32, 24, 200, 140)
    crop_point = (26, 50)
    moved_window = _rect(500, 280, 1380, 960)
    moved_client = _rect(512, 318, 1368, 948)
    negative_window = _rect(-640, 100, 240, 780)
    negative_client = _rect(-628, 138, 228, 768)

    cases = [
        _case(
            name="bound_mss_full_client_ready",
            provider_id="bound_mss_headless",
            window_rect=base_window,
            client_rect=base_client,
            frame_local_point=(58, 74),
            expected_accept=True,
        ),
        _case(
            name="bound_printwindow_region_ready",
            provider_id="bound_printwindow_headless",
            window_rect=base_window,
            client_rect=base_client,
            region=crop,
            frame_size=(200, 140),
            frame_local_point=crop_point,
            expected_accept=True,
        ),
        _case(
            name="window_moved_coordinate_stability",
            provider_id="bound_printwindow_headless",
            window_rect=moved_window,
            client_rect=moved_client,
            region=crop,
            frame_size=(200, 140),
            frame_local_point=crop_point,
            expected_accept=True,
        ),
        _case(
            name="negative_virtual_desktop_coordinate_ready",
            provider_id="bound_mss_headless",
            window_rect=negative_window,
            client_rect=negative_client,
            region=crop,
            frame_size=(200, 140),
            frame_local_point=crop_point,
            expected_accept=True,
        ),
        _case(
            name="missing_binding_rejected",
            provider_id="bound_mss_headless",
            bound=False,
            expected_accept=False,
            expected_reason="bound_window_missing",
        ),
        _case(
            name="invalid_window_rejected",
            provider_id="bound_mss_headless",
            hwnd=0,
            is_window=False,
            expected_accept=False,
            expected_reason="bound_window_invalid",
        ),
        _case(
            name="minimized_window_rejected",
            provider_id="bound_printwindow_headless",
            is_minimized=True,
            expected_accept=False,
            expected_reason="bound_window_minimized",
        ),
        _case(
            name="invalid_client_rect_rejected",
            provider_id="bound_mss_headless",
            client_rect=_rect(312, 198, 312, 828),
            expected_accept=False,
            expected_reason="bound_window_client_rect_invalid",
        ),
        _case(
            name="region_out_of_bounds_rejected",
            provider_id="bound_mss_headless",
            region=_xywh(800, 600, 100, 80),
            frame_size=(100, 80),
            frame_local_point=(20, 20),
            expected_accept=False,
            expected_reason="bound_capture_region_out_of_client_bounds",
        ),
        _case(
            name="frame_size_mismatch_rejected",
            provider_id="bound_printwindow_headless",
            region=crop,
            frame_size=(199, 140),
            frame_local_point=crop_point,
            expected_accept=False,
            expected_reason="bound_frame_region_size_mismatch",
        ),
        _case(
            name="policy_provider_deferred_rejected",
            provider_id="bound_auto_headless_deferred",
            region=crop,
            frame_size=(200, 140),
            frame_local_point=crop_point,
            expected_accept=False,
            expected_reason="bound_headless_provider_not_ready",
        ),
    ]

    by_name = {str(item.get("case")): item for item in cases}
    before = by_name["bound_printwindow_region_ready"]
    moved = by_name["window_moved_coordinate_stability"]
    before_screen = before.get("screen_point") or {}
    moved_screen = moved.get("screen_point") or {}
    movement_probe = {
        "schema_version": "bound_window_move_coordinate_stability_v0_1",
        "ok": bool(
            before.get("accepted")
            and moved.get("accepted")
            and before.get("frame_local_point") == moved.get("frame_local_point")
            and before.get("window_client_point") == moved.get("window_client_point")
            and int(moved_screen.get("x", 0)) - int(before_screen.get("x", 0)) == 200
            and int(moved_screen.get("y", 0)) - int(before_screen.get("y", 0)) == 120
        ),
        "frame_local_stable": before.get("frame_local_point") == moved.get("frame_local_point"),
        "window_client_stable": before.get("window_client_point") == moved.get("window_client_point"),
        "screen_before": before.get("screen_point"),
        "screen_after": moved.get("screen_point"),
        "screen_delta": {
            "x": int(moved_screen.get("x", 0)) - int(before_screen.get("x", 0)),
            "y": int(moved_screen.get("y", 0)) - int(before_screen.get("y", 0)),
        },
    }

    provider_matrix = _provider_matrix()
    errors = [f"case mismatch: {item.get('case')}" for item in cases if not bool(item.get("ok"))]
    if not movement_probe["ok"]:
        errors.append("window movement coordinate stability mismatch")

    accepted_count = sum(1 for item in cases if bool(item.get("accepted")))
    rejected_count = len(cases) - accepted_count
    return {
        "schema_version": BOUND_WINDOW_HEADLESS_PREFLIGHT_SCHEMA,
        "contract": BOUND_WINDOW_HEADLESS_CAPTURE_CONTRACT,
        "coordinate_contract": BOUND_WINDOW_COORDINATE_CONTRACT,
        "safety_gate_contract": BOUND_WINDOW_SAFETY_GATE_CONTRACT,
        "ok": not errors,
        "runtime_routing_enabled": False,
        "real_capture": False,
        "real_input": False,
        "action_target_enabled": False,
        "case_count": len(cases),
        "accepted_count": accepted_count,
        "rejected_count": rejected_count,
        "safe_rejection_count": sum(
            1
            for item in cases
            if not bool(item.get("accepted"))
            and not bool(item.get("action_target_created"))
            and not bool(item.get("input_executed"))
        ),
        "preflight_ready_provider_count": sum(1 for item in provider_matrix if bool(item.get("preflight_ready"))),
        "provider_matrix": provider_matrix,
        "movement_probe": movement_probe,
        "cases": cases,
        "errors": errors,
        "boundary": [
            "V4.28.0 is a deterministic bound-window headless capture preflight only.",
            "No Win32/MSS/PrintWindow pixels are captured and no RuntimePlan routing is enabled.",
            "Concrete bound_mss_headless and bound_printwindow_headless providers are contract candidates only.",
            "Missing, invalid, minimized, zero-sized, out-of-bounds or frame-size-mismatched states are rejected before recognition.",
            "Frame-local -> window_client -> screen transforms are explicit and remain stable when the bound window moves.",
            "No ActionTarget, real click, real input, DetectionBus, YOLO, OCR, or LLM migration is included.",
        ],
    }


def check_bound_window_headless_capture_preflight(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != BOUND_WINDOW_HEADLESS_PREFLIGHT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != BOUND_WINDOW_HEADLESS_CAPTURE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("coordinate_contract") != BOUND_WINDOW_COORDINATE_CONTRACT:
        errors.append("coordinate_contract mismatch")
    if payload.get("safety_gate_contract") != BOUND_WINDOW_SAFETY_GATE_CONTRACT:
        errors.append("safety_gate_contract mismatch")
    if bool(payload.get("runtime_routing_enabled", True)):
        errors.append("runtime_routing_enabled must remain False")
    if bool(payload.get("real_capture", True)):
        errors.append("real_capture must remain False")
    if bool(payload.get("real_input", True)):
        errors.append("real_input must remain False")
    if bool(payload.get("action_target_enabled", True)):
        errors.append("action_target_enabled must remain False")
    if int(payload.get("case_count", 0) or 0) != 11:
        errors.append("expected 11 preflight cases")
    if int(payload.get("accepted_count", 0) or 0) != 4:
        errors.append("expected 4 accepted cases")
    if int(payload.get("rejected_count", 0) or 0) != 7:
        errors.append("expected 7 rejected cases")
    if int(payload.get("safe_rejection_count", 0) or 0) != 7:
        errors.append("every rejected case must be safe")
    if int(payload.get("preflight_ready_provider_count", 0) or 0) != 2:
        errors.append("expected exactly two concrete preflight-ready providers")
    if not bool((payload.get("movement_probe") or {}).get("ok", False)):
        errors.append("window movement coordinate stability failed")

    cases = payload.get("cases") if isinstance(payload.get("cases"), list) else []
    by_name = {str(item.get("case")): item for item in cases if isinstance(item, dict)}
    required_rejections = {
        "missing_binding_rejected": "bound_window_missing",
        "invalid_window_rejected": "bound_window_invalid",
        "minimized_window_rejected": "bound_window_minimized",
        "invalid_client_rect_rejected": "bound_window_client_rect_invalid",
        "region_out_of_bounds_rejected": "bound_capture_region_out_of_client_bounds",
        "frame_size_mismatch_rejected": "bound_frame_region_size_mismatch",
        "policy_provider_deferred_rejected": "bound_headless_provider_not_ready",
    }
    for name, reason in required_rejections.items():
        item = by_name.get(name)
        if not item:
            errors.append(f"missing case: {name}")
            continue
        if bool(item.get("accepted")) or str(item.get("rejection_reason", "")) != reason:
            errors.append(f"rejection mismatch: {name}")
        if bool(item.get("action_target_created")) or bool(item.get("input_executed")) or bool(item.get("real_input")):
            errors.append(f"rejected case created target/input: {name}")

    for name in (
        "bound_mss_full_client_ready",
        "bound_printwindow_region_ready",
        "window_moved_coordinate_stability",
        "negative_virtual_desktop_coordinate_ready",
    ):
        item = by_name.get(name)
        if not item or not bool(item.get("accepted")) or not bool(item.get("coordinate_roundtrip_ok")):
            errors.append(f"accepted coordinate case failed: {name}")

    negative = by_name.get("negative_virtual_desktop_coordinate_ready") or {}
    negative_screen = negative.get("screen_point") if isinstance(negative.get("screen_point"), dict) else {}
    if int(negative_screen.get("x", 0) or 0) >= 0:
        errors.append("negative virtual desktop coordinate was not preserved")

    errors.extend(str(item) for item in payload.get("errors", []) or [])
    return errors


def render_bound_window_headless_capture_preflight(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Bound-window Headless Capture Preflight v0.1",
        "==============================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"Coordinate contract: {payload.get('coordinate_contract', '')}",
        f"Safety gate: {payload.get('safety_gate_contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        f"Real capture: {payload.get('real_capture')} real input: {payload.get('real_input')}",
        f"Cases: {payload.get('case_count')} accepted={payload.get('accepted_count')} rejected={payload.get('rejected_count')} safe_rejections={payload.get('safe_rejection_count')}",
        f"Preflight-ready concrete providers: {payload.get('preflight_ready_provider_count')}",
        "",
        "Provider matrix:",
    ]
    for item in payload.get("provider_matrix", []) or []:
        if not isinstance(item, dict):
            continue
        lines.append(
            "  - "
            f"source={item.get('source')} provider={item.get('proposed_headless_provider') or '-'} "
            f"ready={item.get('preflight_ready')} space={item.get('coordinate_space')} "
            f"basis={item.get('capture_basis')} risk={item.get('occlusion_risk')}"
        )
    lines.extend(["", "Preflight cases:"])
    for item in payload.get("cases", []) or []:
        if not isinstance(item, dict):
            continue
        lines.append(
            "  - "
            f"case={item.get('case')} provider={item.get('provider_id')} accepted={item.get('accepted')} "
            f"reason={item.get('rejection_reason') or '-'} "
            f"frame_local={item.get('frame_local_point')} window_client={item.get('window_client_point')} "
            f"screen={item.get('screen_point')} roundtrip={item.get('coordinate_roundtrip_ok')}"
        )
    movement = payload.get("movement_probe") if isinstance(payload.get("movement_probe"), dict) else {}
    lines.extend(
        [
            "",
            "Window move stability:",
            f"  - ok={movement.get('ok')} frame_local_stable={movement.get('frame_local_stable')} window_client_stable={movement.get('window_client_stable')} screen_delta={movement.get('screen_delta')}",
            "",
            "Boundary:",
        ]
    )
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        for item in payload.get("errors", []) or []:
            lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_bound_window_headless_capture_preflight(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / BOUND_WINDOW_HEADLESS_PREFLIGHT_JSON
    txt_path = out / BOUND_WINDOW_HEADLESS_PREFLIGHT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_bound_window_headless_capture_preflight(payload), encoding="utf-8")
    return {
        BOUND_WINDOW_HEADLESS_PREFLIGHT_JSON: json_path,
        BOUND_WINDOW_HEADLESS_PREFLIGHT_TXT: txt_path,
    }
