from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.services.opencv_image_io import (
    OPENCV_UNICODE_IMAGE_IO_CONTRACT,
    decode_cv_image_file,
)

from .capture_contract import FrameSnapshot
from .headless_multi_template_action_target import _match_multi
from .headless_template_probe import match_template_on_headless_frame
from .models import RuntimeNode

UNICODE_TEMPLATE_PATH_SCHEMA = "unicode_template_path_compatibility_v0_1"
UNICODE_TEMPLATE_PATH_CONTRACT = "unicode_template_resource_path_compatibility_v0_1"
UNICODE_TEMPLATE_PATH_JSON = "unicode_template_path_compatibility.json"
UNICODE_TEMPLATE_PATH_TXT = "unicode_template_path_compatibility.txt"
UNICODE_TEMPLATE_FILENAME = "中文模板图_黑暗赛车界.png"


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


def build_unicode_template_path_compatibility(*, output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        return {
            "schema_version": UNICODE_TEMPLATE_PATH_SCHEMA,
            "contract": UNICODE_TEMPLATE_PATH_CONTRACT,
            "opencv_io_contract": OPENCV_UNICODE_IMAGE_IO_CONTRACT,
            "ok": False,
            "error": f"opencv/numpy unavailable: {exc}",
            "real_input": False,
        }

    root = Path(output_dir)
    assets_dir = root / "unicode_template_assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    template_path = assets_dir / UNICODE_TEMPLATE_FILENAME

    width, height = 96, 72
    local_left, local_top = 37, 29
    tw, th = 17, 13
    region_x, region_y = 320, 180

    bgr = np.zeros((height, width, 3), dtype=np.uint8)
    bgr[:, :] = (19, 26, 38)
    bgr[local_top : local_top + th, local_left : local_left + tw] = (45, 170, 235)
    bgr[local_top, local_left : local_left + tw] = (230, 55, 25)
    bgr[local_top : local_top + th, local_left] = (35, 245, 70)
    bgr[local_top + th - 1, local_left : local_left + tw] = (145, 25, 240)
    bgr[local_top : local_top + th, local_left + tw - 1] = (245, 225, 30)
    template = bgr[local_top : local_top + th, local_left : local_left + tw].copy()

    encoded_ok, encoded = cv2.imencode(".png", template)
    if not encoded_ok:
        return {
            "schema_version": UNICODE_TEMPLATE_PATH_SCHEMA,
            "contract": UNICODE_TEMPLATE_PATH_CONTRACT,
            "opencv_io_contract": OPENCV_UNICODE_IMAGE_IO_CONTRACT,
            "ok": False,
            "error": "cv2.imencode failed",
            "template_path": str(template_path),
            "real_input": False,
        }
    # Deliberately write through Python's Unicode-aware file API. The runtime
    # loader must be able to read this path without passing it to cv2.imread.
    template_path.write_bytes(bytes(encoded.tobytes()))
    template_path = template_path.resolve()

    decoded = decode_cv_image_file(
        template_path,
        flags=cv2.IMREAD_COLOR,
        cv2_module=cv2,
        np_module=np,
    )

    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=width * 4,
        frame_id=1,
        source="synthetic_unicode_template_path",
        provider_id="screen_mss_headless",
        coordinate_space="screen",
        region=(region_x, region_y, width, height),
        metadata={"unicode_template_path": True, "real_input": False},
    )
    expected = {
        "x": region_x + local_left + tw // 2,
        "y": region_y + local_top + th // 2,
    }

    single = match_template_on_headless_frame(
        frame=frame,
        template_path=template_path,
        threshold=0.99,
        node_id="unicode_template_match",
        source="unicode_template_path_compatibility",
    )

    multi_node = RuntimeNode(
        id="unicode_multi_template_match",
        op="multi_template_match",
        params={
            "selection_mode": "priority_then_score",
            "templates": [
                {
                    "name": "中文模板候选",
                    "path": str(template_path),
                    "enabled": True,
                    "priority": 100,
                    "threshold": 0.99,
                }
            ],
            "coordinate_space": "screen",
        },
    )
    multi = _match_multi(frame, multi_node, project_root=root)
    multi_recognition = dict(multi.recognition_result or {})

    single_center = dict(single.recognition_result.get("center", {}) or {})
    multi_center = dict(multi_recognition.get("center", {}) or {})
    checks = {
        "path_has_non_ascii": any(ord(ch) > 127 for ch in str(template_path)),
        "file_exists": template_path.is_file(),
        "direct_decode_ok": decoded is not None,
        "single_template_match_ok": bool(single.ok and single.matched),
        "single_center_ok": single_center == expected,
        "multi_template_match_ok": bool(multi.ok and multi.matched),
        "multi_center_ok": multi_center == expected,
        "multi_selected_name_ok": multi_recognition.get("matched_template") == "中文模板候选",
        "real_input_disabled": True,
    }
    ok = all(bool(value) for value in checks.values())
    return _jsonable(
        {
            "schema_version": UNICODE_TEMPLATE_PATH_SCHEMA,
            "contract": UNICODE_TEMPLATE_PATH_CONTRACT,
            "opencv_io_contract": OPENCV_UNICODE_IMAGE_IO_CONTRACT,
            "ok": ok,
            "template_path": str(template_path),
            "template_filename": template_path.name,
            "expected_center": expected,
            "single_center": single_center,
            "multi_center": multi_center,
            "single_score": single.score,
            "multi_score": multi_recognition.get("score", 0.0),
            "multi_selected_name": multi_recognition.get("matched_template", ""),
            "checks": checks,
            "cv2_imread_bypassed": True,
            "real_capture": False,
            "real_input": False,
        }
    )


def check_unicode_template_path_compatibility(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != UNICODE_TEMPLATE_PATH_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != UNICODE_TEMPLATE_PATH_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("opencv_io_contract") != OPENCV_UNICODE_IMAGE_IO_CONTRACT:
        errors.append("opencv I/O contract mismatch")
    checks = payload.get("checks") if isinstance(payload.get("checks"), dict) else {}
    for name in (
        "path_has_non_ascii",
        "file_exists",
        "direct_decode_ok",
        "single_template_match_ok",
        "single_center_ok",
        "multi_template_match_ok",
        "multi_center_ok",
        "multi_selected_name_ok",
        "real_input_disabled",
    ):
        if checks.get(name) is not True:
            errors.append(f"check failed: {name}")
    if payload.get("cv2_imread_bypassed") is not True:
        errors.append("cv2.imread bypass marker missing")
    if payload.get("real_input") is not False:
        errors.append("real_input must remain false")
    if payload.get("ok") is not True:
        errors.append("payload ok=false")
    return errors


def render_unicode_template_path_compatibility(payload: dict[str, Any]) -> str:
    checks = payload.get("checks") if isinstance(payload.get("checks"), dict) else {}
    lines = [
        "Automation Studio Unicode Template Path Compatibility v0.1",
        "=" * 58,
        f"Schema: {payload.get('schema_version', '-')}",
        f"Contract: {payload.get('contract', '-')}",
        f"OpenCV I/O: {payload.get('opencv_io_contract', '-')}",
        f"OK: {payload.get('ok', False)}",
        f"Template: {payload.get('template_path', '-')}",
        f"Expected center: {payload.get('expected_center', {})}",
        f"Single center: {payload.get('single_center', {})} score={payload.get('single_score', 0.0)}",
        f"Multi center: {payload.get('multi_center', {})} score={payload.get('multi_score', 0.0)}",
        f"Selected: {payload.get('multi_selected_name', '-')}",
        f"cv2.imread bypassed: {payload.get('cv2_imread_bypassed', False)}",
        f"real_capture={payload.get('real_capture', False)} real_input={payload.get('real_input', False)}",
        "Checks:",
    ]
    for name, value in checks.items():
        lines.append(f"  - {name}: {value}")
    return "\n".join(lines) + "\n"


def write_unicode_template_path_compatibility(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / UNICODE_TEMPLATE_PATH_JSON
    txt_path = out / UNICODE_TEMPLATE_PATH_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_unicode_template_path_compatibility(payload), encoding="utf-8")
    return json_path, txt_path
