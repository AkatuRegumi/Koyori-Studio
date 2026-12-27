from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_multi_template_action_target import _match_multi
from automation_studio.runtime_plan.headless_template_probe import match_template_on_headless_frame
from automation_studio.runtime_plan.models import RuntimeNode
from automation_studio.runtime_plan.unicode_template_path import (
    build_unicode_template_path_compatibility,
    check_unicode_template_path_compatibility,
)
from automation_studio.services.opencv_image_io import decode_cv_image_file, encode_cv_image_file


cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


def _frame_and_template(tmp_path: Path) -> tuple[FrameSnapshot, Path, dict[str, int]]:
    width, height = 80, 60
    left, top = 29, 21
    tw, th = 15, 11
    region_x, region_y = 120, 240
    bgr = np.zeros((height, width, 3), dtype=np.uint8)
    bgr[:, :] = (18, 24, 37)
    bgr[top : top + th, left : left + tw] = (55, 175, 230)
    bgr[top, left : left + tw] = (230, 45, 25)
    bgr[top : top + th, left] = (25, 245, 65)
    bgr[top + th - 1, left : left + tw] = (135, 25, 245)
    bgr[top : top + th, left + tw - 1] = (245, 225, 20)
    template = bgr[top : top + th, left : left + tw].copy()
    path = tmp_path / "资源模板图_中文路径_黑暗赛车界.png"
    assert encode_cv_image_file(path, template, cv2_module=cv2)
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=width * 4,
        frame_id=1,
        source="unicode_path_test",
        provider_id="screen_mss_headless",
        coordinate_space="screen",
        region=(region_x, region_y, width, height),
    )
    expected = {"x": region_x + left + tw // 2, "y": region_y + top + th // 2}
    return frame, path, expected


def test_unicode_image_io_roundtrip(tmp_path: Path) -> None:
    image = np.zeros((7, 9, 3), dtype=np.uint8)
    image[:, :] = (12, 34, 56)
    path = tmp_path / "中文模板图_读写测试.png"
    assert encode_cv_image_file(path, image, cv2_module=cv2)
    decoded = decode_cv_image_file(path, flags=cv2.IMREAD_COLOR, cv2_module=cv2, np_module=np)
    assert decoded is not None
    assert decoded.shape == image.shape
    assert np.array_equal(decoded, image)


def test_single_template_match_reads_unicode_path(tmp_path: Path) -> None:
    frame, path, expected = _frame_and_template(tmp_path)
    result = match_template_on_headless_frame(frame=frame, template_path=path, threshold=0.99)
    assert result.ok is True
    assert result.matched is True
    assert result.recognition_result["center"] == expected


def test_multi_template_match_reads_unicode_path(tmp_path: Path) -> None:
    frame, path, expected = _frame_and_template(tmp_path)
    node = RuntimeNode(
        id="multi",
        op="multi_template_match",
        params={
            "templates": [
                {
                    "name": "中文模板候选",
                    "path": str(path),
                    "enabled": True,
                    "priority": 10,
                    "threshold": 0.99,
                }
            ],
            "selection_mode": "priority_then_score",
        },
    )
    result = _match_multi(frame, node, project_root=tmp_path)
    assert result.ok is True
    assert result.matched is True
    assert result.recognition_result["center"] == expected
    assert result.recognition_result["matched_template"] == "中文模板候选"


def test_unicode_template_path_contract(tmp_path: Path) -> None:
    payload = build_unicode_template_path_compatibility(output_dir=tmp_path)
    assert check_unicode_template_path_compatibility(payload) == []


def test_runtime_template_loaders_do_not_call_cv2_imread_directly() -> None:
    root = Path(__file__).resolve().parents[1] / "automation_studio"
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        if path.name == "opencv_image_io.py":
            continue
        text = path.read_text(encoding="utf-8")
        if "cv2.imread(" in text or ".imread(" in text:
            offenders.append(str(path.relative_to(root.parent)))
    assert offenders == []
