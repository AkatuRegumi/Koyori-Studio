from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .capture_contract import FrameSnapshot, HEADLESS_FRAME_SCHEMA
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_probe import (
    HEADLESS_TEMPLATE_PROBE_SCHEMA,
    TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
    HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
    match_template_on_headless_frame,
)

HEADLESS_TEMPLATE_PARITY_SCHEMA = "headless_template_coordinate_parity_guard_v0_1"
HEADLESS_TEMPLATE_PARITY_JSON = "headless_template_parity.json"
HEADLESS_TEMPLATE_PARITY_TXT = "headless_template_parity.txt"
COORDINATE_CONTRACT = "screen_center_from_frame_region_offset_v0_1"


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        if isinstance(value, bytes):
            return {"bytes": len(value)}
        return str(value)


def _imports() -> tuple[Any | None, Any | None, str]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
        return cv2, np, ""
    except Exception as exc:  # pragma: no cover - optional deps
        return None, None, str(exc)


def _make_patterned_frame_and_template(output_dir: Path) -> tuple[FrameSnapshot, Path, dict[str, Any]]:
    cv2, np, import_error = _imports()
    if cv2 is None or np is None:
        raise RuntimeError(f"opencv/numpy unavailable: {import_error}")

    frame_w, frame_h = 96, 72
    region_x, region_y = 320, 180
    left, top, tw, th = 31, 22, 17, 13

    bgr = np.zeros((frame_h, frame_w, 3), dtype=np.uint8)
    bgr[:, :] = (18, 24, 31)
    # Non-uniform patch avoids constant-template ambiguity in TM_CCOEFF_NORMED.
    for yy in range(th):
        for xx in range(tw):
            bgr[top + yy, left + xx] = (
                40 + (xx * 7 + yy * 3) % 180,
                70 + (xx * 5 + yy * 11) % 160,
                90 + (xx * 13 + yy * 2) % 140,
            )
    template = bgr[top : top + th, left : left + tw].copy()
    template_path = output_dir / "headless_template_parity_template.png"
    cv2.imwrite(str(template_path), template)

    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=frame_w,
        height=frame_h,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=frame_w * 4,
        frame_id=1,
        source="synthetic_headless_template_parity",
        provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
        coordinate_space="screen",
        region=(region_x, region_y, frame_w, frame_h),
        metadata={
            "no_qpixmap": True,
            "no_qimage": True,
            "no_qobject": True,
            "no_qt_capture_service": True,
            "parity_synthetic_frame": True,
        },
    )
    expected = {
        "local_left": left,
        "local_top": top,
        "template_width": tw,
        "template_height": th,
        "frame_offset_x": region_x,
        "frame_offset_y": region_y,
        "local_center": {"x": left + tw // 2, "y": top + th // 2},
        "screen_center": {"x": region_x + left + tw // 2, "y": region_y + top + th // 2},
        "screen_box": {
            "left": region_x + left,
            "top": region_y + top,
            "right": region_x + left + tw,
            "bottom": region_y + top + th,
            "width": tw,
            "height": th,
        },
    }
    return frame, template_path, expected


def build_headless_template_parity_guard(*, output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        frame, template_path, expected = _make_patterned_frame_and_template(out)
        result = match_template_on_headless_frame(
            frame=frame,
            template_path=template_path,
            threshold=0.90,
            node_id="template_match",
            source="headless_template_coordinate_parity_guard",
            metadata={
                "headless_template_coordinate_parity_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
                "coordinate_contract": COORDINATE_CONTRACT,
            },
        )
        recognition = result.recognition_result or {}
        box = recognition.get("box") if isinstance(recognition.get("box"), dict) else {}
        center = recognition.get("center") if isinstance(recognition.get("center"), dict) else {}
        metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        errors: list[str] = []
        if not bool(result.ok and result.matched):
            errors.append(result.error or "headless template parity match failed")
        if center != expected["screen_center"]:
            errors.append(f"screen center mismatch: got={center} expected={expected['screen_center']}")
        for key, expected_value in expected["screen_box"].items():
            if box.get(key) != expected_value:
                errors.append(f"box.{key} mismatch: got={box.get(key)} expected={expected_value}")
        if box.get("local_center_x") != expected["local_center"]["x"] or box.get("local_center_y") != expected["local_center"]["y"]:
            errors.append("local center mismatch")
        if box.get("frame_offset_x") != expected["frame_offset_x"] or box.get("frame_offset_y") != expected["frame_offset_y"]:
            errors.append("frame offset mismatch")
        if metadata.get("coordinate_contract") != COORDINATE_CONTRACT:
            errors.append("coordinate_contract metadata missing")
        if recognition.get("coordinate_space") != "screen":
            errors.append("recognition coordinate_space must be screen")
        payload = {
            "schema_version": HEADLESS_TEMPLATE_PARITY_SCHEMA,
            "guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": COORDINATE_CONTRACT,
            "headless_template_probe_schema": HEADLESS_TEMPLATE_PROBE_SCHEMA,
            "headless_template_probe_prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
            "headless_frame_schema": HEADLESS_FRAME_SCHEMA,
            "ok": not errors,
            "matched": bool(result.matched),
            "score": result.score,
            "provider": frame.provider_id,
            "frame_size": {"width": frame.width, "height": frame.height},
            "frame_region": list(frame.region or []),
            "template_size": {"width": expected["template_width"], "height": expected["template_height"]},
            "expected": expected,
            "recognition": recognition,
            "errors": errors,
            "boundary": [
                "V4.20.6 validates headless template_match coordinate parity before ActionTarget routing is expanded.",
                "The guard checks local match coordinates, frame region offset, screen center, bbox and coordinate_space=screen.",
                "It uses FrameSnapshot bytes + OpenCV only; no QPixmap/QImage/QObject or Qt CaptureService is used.",
                "The guard does not migrate color/multi-template, watcher, bound-window capture, YOLO/OCR or real input.",
            ],
        }
    except Exception as exc:
        payload = {
            "schema_version": HEADLESS_TEMPLATE_PARITY_SCHEMA,
            "guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": COORDINATE_CONTRACT,
            "ok": False,
            "matched": False,
            "score": 0.0,
            "error": str(exc),
            "errors": [str(exc)],
            "boundary": [],
        }
    write_headless_template_parity_report(payload, output_dir=out)
    return _jsonable(payload)


def render_headless_template_parity_text(payload: dict[str, Any]) -> str:
    expected = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    recognition = payload.get("recognition") if isinstance(payload.get("recognition"), dict) else {}
    center = recognition.get("center") if isinstance(recognition.get("center"), dict) else {}
    box = recognition.get("box") if isinstance(recognition.get("box"), dict) else {}
    lines = [
        "Automation Studio Headless Template Coordinate / Parity Guard v0.1",
        "===================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Guard: {payload.get('guard', '')}",
        f"Coordinate contract: {payload.get('coordinate_contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Matched: {payload.get('matched')}",
        f"Score: {payload.get('score')}",
        f"Provider: {payload.get('provider', '-')}",
        f"Frame: {(payload.get('frame_size') or {}).get('width', '-')}x{(payload.get('frame_size') or {}).get('height', '-')} region={payload.get('frame_region', '-')}",
        f"Template: {(payload.get('template_size') or {}).get('width', '-')}x{(payload.get('template_size') or {}).get('height', '-')}",
        f"Expected center: {expected.get('screen_center', '-')}",
        f"Actual center: {center or '-'}",
        f"Actual box: left={box.get('left', '-')} top={box.get('top', '-')} right={box.get('right', '-')} bottom={box.get('bottom', '-')} local=({box.get('local_center_x', '-')},{box.get('local_center_y', '-')}) offset=({box.get('frame_offset_x', '-')},{box.get('frame_offset_y', '-')})",
        f"Errors: {', '.join(str(x) for x in payload.get('errors', []) or []) or '-'}",
        "",
        "Boundary:",
    ]
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_headless_template_parity_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / HEADLESS_TEMPLATE_PARITY_JSON
    txt_path = out / HEADLESS_TEMPLATE_PARITY_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_headless_template_parity_text(payload), encoding="utf-8")
    return {HEADLESS_TEMPLATE_PARITY_JSON: json_path, HEADLESS_TEMPLATE_PARITY_TXT: txt_path}


def check_headless_template_parity_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_TEMPLATE_PARITY_SCHEMA:
        errors.append(f"schema_version must be {HEADLESS_TEMPLATE_PARITY_SCHEMA}")
    if payload.get("guard") != HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD:
        errors.append(f"guard must be {HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD}")
    if payload.get("coordinate_contract") != COORDINATE_CONTRACT:
        errors.append(f"coordinate_contract must be {COORDINATE_CONTRACT}")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + ";".join(str(x) for x in payload.get("errors", []) or [payload.get("error", "-")]))
    recognition = payload.get("recognition") if isinstance(payload.get("recognition"), dict) else {}
    metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    for key in ("headless_template_coordinate_guard", "coordinate_contract", "region_offset", "template_size", "frame_size"):
        if key not in metadata:
            errors.append(f"recognition.metadata missing {key}")
    if not isinstance(recognition.get("center"), dict):
        errors.append("recognition.center must be an object")
    if not isinstance(recognition.get("box"), dict):
        errors.append("recognition.box must be an object")
    return errors
