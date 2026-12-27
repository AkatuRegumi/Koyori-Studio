from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .bound_window_headless_preflight import BOUND_WINDOW_COORDINATE_CONTRACT

BOUND_WINDOW_COORDINATE_PARITY_SCHEMA = "bound_window_coordinate_frame_parity_guard_report_v0_1"
BOUND_WINDOW_COORDINATE_PARITY_GUARD = "bound_window_coordinate_frame_parity_guard_v0_1"
BOUND_WINDOW_DPI_METADATA_CONTRACT = "bound_window_physical_pixel_dpi_metadata_contract_v0_1"
BOUND_WINDOW_SNAPSHOT_FRESHNESS_CONTRACT = "bound_window_snapshot_generation_freshness_guard_v0_1"
BOUND_WINDOW_COORDINATE_PARITY_JSON = "bound_window_coordinate_frame_parity_guard.json"
BOUND_WINDOW_COORDINATE_PARITY_TXT = "bound_window_coordinate_frame_parity_guard.txt"


def _point(x: int, y: int) -> dict[str, int]:
    return {"x": int(x), "y": int(y)}


def _region(x: int, y: int, width: int, height: int) -> dict[str, int]:
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}


def _size(width: int, height: int) -> dict[str, int]:
    return {"width": int(width), "height": int(height)}


def _client_rect(left: int, top: int, width: int = 856, height: int = 630) -> dict[str, int]:
    return {
        "left": int(left),
        "top": int(top),
        "right": int(left + width),
        "bottom": int(top + height),
        "width": int(width),
        "height": int(height),
    }


def _frame_to_window_client(frame_point: dict[str, int], frame_region: dict[str, int]) -> dict[str, int]:
    return _point(
        int(frame_region["x"]) + int(frame_point["x"]),
        int(frame_region["y"]) + int(frame_point["y"]),
    )


def _window_client_to_screen(window_client_point: dict[str, int], client_rect: dict[str, int]) -> dict[str, int]:
    return _point(
        int(client_rect["left"]) + int(window_client_point["x"]),
        int(client_rect["top"]) + int(window_client_point["y"]),
    )


def _screen_to_window_client(screen_point: dict[str, int], client_rect: dict[str, int]) -> dict[str, int]:
    return _point(
        int(screen_point["x"]) - int(client_rect["left"]),
        int(screen_point["y"]) - int(client_rect["top"]),
    )


def _base_case(name: str, *, accepted: bool, reason: str = "") -> dict[str, Any]:
    return {
        "schema_version": "bound_window_coordinate_frame_parity_case_v0_1",
        "case": name,
        "ok": True,
        "accepted": bool(accepted),
        "rejection_reason": str(reason),
        "action_target_created": False,
        "input_executed": False,
        "real_input": False,
    }


def _full_region_equivalence_case() -> dict[str, Any]:
    client = _client_rect(312, 198)
    full_region = _region(0, 0, 856, 630)
    crop_region = _region(32, 24, 200, 140)
    full_local = _point(58, 74)
    crop_local = _point(26, 50)
    full_wc = _frame_to_window_client(full_local, full_region)
    crop_wc = _frame_to_window_client(crop_local, crop_region)
    full_screen = _window_client_to_screen(full_wc, client)
    crop_screen = _window_client_to_screen(crop_wc, client)
    equivalent = full_wc == crop_wc == _point(58, 74) and full_screen == crop_screen == _point(370, 272)
    item = _base_case("full_client_region_coordinate_equivalence", accepted=equivalent)
    item.update(
        {
            "full_client_frame": {"region": full_region, "frame_size": _size(856, 630), "frame_local_point": full_local},
            "cropped_frame": {"region": crop_region, "frame_size": _size(200, 140), "frame_local_point": crop_local},
            "client_rect_screen": client,
            "full_window_client_point": full_wc,
            "crop_window_client_point": crop_wc,
            "full_screen_point": full_screen,
            "crop_screen_point": crop_screen,
            "equivalent": equivalent,
        }
    )
    item["ok"] = equivalent
    return item


def _window_move_case() -> dict[str, Any]:
    before_client = _client_rect(312, 198)
    after_client = _client_rect(512, 318)
    wc = _point(58, 74)
    before_screen = _window_client_to_screen(wc, before_client)
    after_screen = _window_client_to_screen(wc, after_client)
    before_roundtrip = _screen_to_window_client(before_screen, before_client)
    after_roundtrip = _screen_to_window_client(after_screen, after_client)
    delta = _point(after_screen["x"] - before_screen["x"], after_screen["y"] - before_screen["y"])
    ok = before_roundtrip == wc and after_roundtrip == wc and delta == _point(200, 120)
    item = _base_case("window_move_screen_delta_parity", accepted=ok)
    item.update(
        {
            "window_client_point": wc,
            "before_client_rect_screen": before_client,
            "after_client_rect_screen": after_client,
            "screen_before": before_screen,
            "screen_after": after_screen,
            "screen_delta": delta,
            "before_roundtrip": before_roundtrip,
            "after_roundtrip": after_roundtrip,
            "window_client_stable": before_roundtrip == after_roundtrip == wc,
        }
    )
    item["ok"] = ok
    return item


def _negative_desktop_case() -> dict[str, Any]:
    client = _client_rect(-628, 138)
    wc = _point(58, 74)
    screen = _window_client_to_screen(wc, client)
    roundtrip = _screen_to_window_client(screen, client)
    ok = screen == _point(-570, 212) and roundtrip == wc
    item = _base_case("negative_virtual_desktop_roundtrip", accepted=ok)
    item.update(
        {
            "client_rect_screen": client,
            "window_client_point": wc,
            "screen_point": screen,
            "roundtrip_window_client_point": roundtrip,
            "negative_screen_coordinate_preserved": screen["x"] < 0,
        }
    )
    item["ok"] = ok
    return item


def _dpi_case(name: str, *, dpi: int, scale: float) -> dict[str, Any]:
    client = _client_rect(312, 198)
    wc = _point(58, 74)
    screen = _window_client_to_screen(wc, client)
    metadata_valid = int(dpi) > 0 and float(scale) > 0.0
    expected_scale = float(dpi) / 96.0 if metadata_valid else 0.0
    scale_consistent = metadata_valid and abs(expected_scale - float(scale)) < 1e-9
    no_double_scale = screen == _point(370, 272)
    accepted = metadata_valid and scale_consistent and no_double_scale
    reason = "" if accepted else "bound_window_dpi_metadata_invalid"
    item = _base_case(name, accepted=accepted, reason=reason)
    item.update(
        {
            "dpi_metadata": {
                "dpi_x": int(dpi),
                "dpi_y": int(dpi),
                "scale_x": float(scale),
                "scale_y": float(scale),
                "coordinate_unit": "physical_pixel",
                "dpi_virtualized": False,
                "dpi_transform_applied_to_capture_coordinates": False,
            },
            "window_client_point": wc,
            "screen_point": screen,
            "expected_scale": expected_scale,
            "scale_consistent": scale_consistent,
            "double_scale_applied": False,
            "physical_pixel_coordinate_stable": no_double_scale,
        }
    )
    item["ok"] = accepted if accepted else reason == "bound_window_dpi_metadata_invalid"
    return item


def _snapshot_case(
    name: str,
    *,
    snapshot_hwnd: int,
    live_hwnd: int,
    snapshot_generation: int,
    live_generation: int,
    snapshot_client: dict[str, int],
    live_client: dict[str, int],
    expected_reason: str,
) -> dict[str, Any]:
    if snapshot_hwnd != live_hwnd:
        reason = "bound_window_snapshot_handle_mismatch"
    elif snapshot_generation != live_generation:
        reason = "bound_window_snapshot_stale"
    elif snapshot_client != live_client:
        reason = "bound_window_snapshot_client_rect_conflict"
    else:
        reason = ""
    accepted = not reason
    item = _base_case(name, accepted=accepted, reason=reason)
    item.update(
        {
            "snapshot": {
                "hwnd": int(snapshot_hwnd),
                "window_generation": int(snapshot_generation),
                "client_rect_screen": snapshot_client,
            },
            "live_window": {
                "hwnd": int(live_hwnd),
                "window_generation": int(live_generation),
                "client_rect_screen": live_client,
            },
            "expected_rejection_reason": expected_reason,
            "snapshot_fresh": accepted,
        }
    )
    item["ok"] = (not accepted) and reason == expected_reason
    return item


def _region_origin_mismatch_case() -> dict[str, Any]:
    requested = _region(32, 24, 200, 140)
    frame_metadata = _region(31, 24, 200, 140)
    reason = "bound_frame_region_origin_mismatch" if requested != frame_metadata else ""
    item = _base_case("frame_region_origin_mismatch_rejected", accepted=not reason, reason=reason)
    item.update(
        {
            "requested_region_window_client": requested,
            "frame_region_window_client": frame_metadata,
            "expected_rejection_reason": "bound_frame_region_origin_mismatch",
            "region_origin_parity": requested == frame_metadata,
        }
    )
    item["ok"] = reason == "bound_frame_region_origin_mismatch"
    return item


def build_bound_window_coordinate_frame_parity_guard() -> dict[str, Any]:
    base_client = _client_rect(312, 198)
    moved_client = _client_rect(512, 318)
    cases = [
        _full_region_equivalence_case(),
        _window_move_case(),
        _negative_desktop_case(),
        _dpi_case("dpi_96_physical_pixel_parity", dpi=96, scale=1.0),
        _dpi_case("dpi_144_physical_pixel_no_double_scale", dpi=144, scale=1.5),
        _snapshot_case(
            "snapshot_generation_stale_rejected",
            snapshot_hwnd=0x1234,
            live_hwnd=0x1234,
            snapshot_generation=41,
            live_generation=42,
            snapshot_client=base_client,
            live_client=moved_client,
            expected_reason="bound_window_snapshot_stale",
        ),
        _snapshot_case(
            "snapshot_handle_mismatch_rejected",
            snapshot_hwnd=0x1234,
            live_hwnd=0x5678,
            snapshot_generation=42,
            live_generation=42,
            snapshot_client=base_client,
            live_client=base_client,
            expected_reason="bound_window_snapshot_handle_mismatch",
        ),
        _snapshot_case(
            "snapshot_client_rect_conflict_rejected",
            snapshot_hwnd=0x1234,
            live_hwnd=0x1234,
            snapshot_generation=42,
            live_generation=42,
            snapshot_client=base_client,
            live_client=moved_client,
            expected_reason="bound_window_snapshot_client_rect_conflict",
        ),
        _region_origin_mismatch_case(),
        _dpi_case("dpi_metadata_invalid_rejected", dpi=0, scale=0.0),
    ]

    errors = [f"case mismatch: {item.get('case')}" for item in cases if not bool(item.get("ok"))]
    accepted_count = sum(1 for item in cases if bool(item.get("accepted")))
    rejected_count = len(cases) - accepted_count
    safe_rejection_count = sum(
        1
        for item in cases
        if not bool(item.get("accepted"))
        and not bool(item.get("action_target_created"))
        and not bool(item.get("input_executed"))
        and not bool(item.get("real_input"))
    )
    by_name = {str(item.get("case")): item for item in cases}
    equivalence = by_name["full_client_region_coordinate_equivalence"]
    movement = by_name["window_move_screen_delta_parity"]

    return {
        "schema_version": BOUND_WINDOW_COORDINATE_PARITY_SCHEMA,
        "guard": BOUND_WINDOW_COORDINATE_PARITY_GUARD,
        "coordinate_contract": BOUND_WINDOW_COORDINATE_CONTRACT,
        "dpi_metadata_contract": BOUND_WINDOW_DPI_METADATA_CONTRACT,
        "snapshot_freshness_contract": BOUND_WINDOW_SNAPSHOT_FRESHNESS_CONTRACT,
        "ok": not errors,
        "runtime_routing_enabled": False,
        "real_capture": False,
        "real_input": False,
        "action_target_enabled": False,
        "case_count": len(cases),
        "accepted_count": accepted_count,
        "rejected_count": rejected_count,
        "safe_rejection_count": safe_rejection_count,
        "full_region_equivalent": bool(equivalence.get("equivalent")),
        "window_move_parity_ok": bool(movement.get("ok")),
        "dpi_physical_pixel_cases_ok": all(
            bool(by_name[name].get("ok"))
            for name in ("dpi_96_physical_pixel_parity", "dpi_144_physical_pixel_no_double_scale")
        ),
        "snapshot_conflicts_rejected": all(
            not bool(by_name[name].get("accepted"))
            for name in (
                "snapshot_generation_stale_rejected",
                "snapshot_handle_mismatch_rejected",
                "snapshot_client_rect_conflict_rejected",
            )
        ),
        "cases": cases,
        "errors": errors,
        "boundary": [
            "V4.28.1 is a deterministic coordinate/frame parity guard only.",
            "Full-client and cropped-region frames must resolve the same window_client and screen point.",
            "Capture coordinates are physical pixels; DPI metadata is descriptive and must not be applied twice.",
            "A stale generation, HWND mismatch, live client-rect conflict, or frame-region origin mismatch is rejected before recognition.",
            "No real MSS/PrintWindow capture, Watcher bound routing, ActionTarget creation, real input, DetectionBus, YOLO, OCR, or LLM migration is included.",
        ],
    }


def check_bound_window_coordinate_frame_parity_guard(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != BOUND_WINDOW_COORDINATE_PARITY_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("guard") != BOUND_WINDOW_COORDINATE_PARITY_GUARD:
        errors.append("guard mismatch")
    if payload.get("coordinate_contract") != BOUND_WINDOW_COORDINATE_CONTRACT:
        errors.append("coordinate_contract mismatch")
    if payload.get("dpi_metadata_contract") != BOUND_WINDOW_DPI_METADATA_CONTRACT:
        errors.append("dpi_metadata_contract mismatch")
    if payload.get("snapshot_freshness_contract") != BOUND_WINDOW_SNAPSHOT_FRESHNESS_CONTRACT:
        errors.append("snapshot_freshness_contract mismatch")
    for key in ("runtime_routing_enabled", "real_capture", "real_input", "action_target_enabled"):
        if bool(payload.get(key, True)):
            errors.append(f"{key} must remain False")
    if int(payload.get("case_count", 0) or 0) != 10:
        errors.append("expected 10 parity cases")
    if int(payload.get("accepted_count", 0) or 0) != 5:
        errors.append("expected 5 accepted cases")
    if int(payload.get("rejected_count", 0) or 0) != 5:
        errors.append("expected 5 rejected cases")
    if int(payload.get("safe_rejection_count", 0) or 0) != 5:
        errors.append("every rejected case must be safe")
    for key in ("full_region_equivalent", "window_move_parity_ok", "dpi_physical_pixel_cases_ok", "snapshot_conflicts_rejected"):
        if not bool(payload.get(key, False)):
            errors.append(f"{key} must be True")

    cases = payload.get("cases") if isinstance(payload.get("cases"), list) else []
    by_name = {str(item.get("case")): item for item in cases if isinstance(item, dict)}
    required_rejections = {
        "snapshot_generation_stale_rejected": "bound_window_snapshot_stale",
        "snapshot_handle_mismatch_rejected": "bound_window_snapshot_handle_mismatch",
        "snapshot_client_rect_conflict_rejected": "bound_window_snapshot_client_rect_conflict",
        "frame_region_origin_mismatch_rejected": "bound_frame_region_origin_mismatch",
        "dpi_metadata_invalid_rejected": "bound_window_dpi_metadata_invalid",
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

    equivalence = by_name.get("full_client_region_coordinate_equivalence") or {}
    if equivalence.get("full_window_client_point") != equivalence.get("crop_window_client_point"):
        errors.append("full/crop window_client parity mismatch")
    if equivalence.get("full_screen_point") != equivalence.get("crop_screen_point"):
        errors.append("full/crop screen parity mismatch")

    movement = by_name.get("window_move_screen_delta_parity") or {}
    if movement.get("screen_delta") != _point(200, 120):
        errors.append("window movement screen delta mismatch")
    if not bool(movement.get("window_client_stable", False)):
        errors.append("window_client point changed when window moved")

    negative = by_name.get("negative_virtual_desktop_roundtrip") or {}
    screen = negative.get("screen_point") if isinstance(negative.get("screen_point"), dict) else {}
    if int(screen.get("x", 0) or 0) >= 0:
        errors.append("negative virtual desktop coordinate was not preserved")

    errors.extend(str(item) for item in payload.get("errors", []) or [])
    return errors


def render_bound_window_coordinate_frame_parity_guard(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Bound-window Coordinate / Frame Parity Guard v0.1",
        "====================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Guard: {payload.get('guard', '')}",
        f"Coordinate contract: {payload.get('coordinate_contract', '')}",
        f"DPI metadata contract: {payload.get('dpi_metadata_contract', '')}",
        f"Snapshot freshness contract: {payload.get('snapshot_freshness_contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        f"Real capture: {payload.get('real_capture')} real input: {payload.get('real_input')}",
        f"Cases: {payload.get('case_count')} accepted={payload.get('accepted_count')} rejected={payload.get('rejected_count')} safe_rejections={payload.get('safe_rejection_count')}",
        f"Full/region equivalent: {payload.get('full_region_equivalent')}",
        f"Window move parity: {payload.get('window_move_parity_ok')}",
        f"DPI physical-pixel parity: {payload.get('dpi_physical_pixel_cases_ok')}",
        f"Snapshot conflicts rejected: {payload.get('snapshot_conflicts_rejected')}",
        "",
        "Parity cases:",
    ]
    for item in payload.get("cases", []) or []:
        if not isinstance(item, dict):
            continue
        lines.append(
            "  - "
            f"case={item.get('case')} accepted={item.get('accepted')} "
            f"reason={item.get('rejection_reason') or '-'} ok={item.get('ok')}"
        )
        if item.get("case") == "full_client_region_coordinate_equivalence":
            lines.append(
                "    "
                f"window_client full={item.get('full_window_client_point')} crop={item.get('crop_window_client_point')} "
                f"screen full={item.get('full_screen_point')} crop={item.get('crop_screen_point')}"
            )
        elif item.get("case") == "window_move_screen_delta_parity":
            lines.append(
                "    "
                f"window_client={item.get('window_client_point')} screen_before={item.get('screen_before')} "
                f"screen_after={item.get('screen_after')} delta={item.get('screen_delta')}"
            )
        elif isinstance(item.get("dpi_metadata"), dict):
            lines.append(
                "    "
                f"dpi={item['dpi_metadata'].get('dpi_x')} scale={item['dpi_metadata'].get('scale_x')} "
                f"unit={item['dpi_metadata'].get('coordinate_unit')} double_scale={item.get('double_scale_applied')}"
            )
    lines.extend(["", "Boundary:"])
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        for item in payload.get("errors", []) or []:
            lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_bound_window_coordinate_frame_parity_guard(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / BOUND_WINDOW_COORDINATE_PARITY_JSON
    txt_path = out / BOUND_WINDOW_COORDINATE_PARITY_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_bound_window_coordinate_frame_parity_guard(payload), encoding="utf-8")
    return {
        BOUND_WINDOW_COORDINATE_PARITY_JSON: json_path,
        BOUND_WINDOW_COORDINATE_PARITY_TXT: txt_path,
    }
