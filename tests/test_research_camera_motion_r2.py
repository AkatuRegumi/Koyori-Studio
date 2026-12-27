"""R2 offline camera-motion research: no product Observer, input, or tracking."""
import importlib.util
from pathlib import Path

import cv2
import numpy as np

SOURCE = Path(__file__).resolve().parents[1] / "tools" / "research_camera_motion_offline.py"
spec = importlib.util.spec_from_file_location("research_camera_motion_offline_r2", SOURCE)
research = importlib.util.module_from_spec(spec)
spec.loader.exec_module(research)


def _background():
    rng = np.random.default_rng(51)
    return rng.integers(0, 256, (220, 320, 3), dtype=np.uint8)


def test_false_large_shift_is_reported_but_never_applied():
    before = _background()
    after = before.copy()
    cv2.rectangle(after, (60, 75), (110, 140), (220, 30, 40), -1)
    result, preview = research.changed_regions(before, after, [-56, 0],
                                               include_preview=True, min_area=20)
    assert result["compensation_applied"] is False
    assert result["compensation_decision"] == "RAW_RESIDUAL_NOT_WORSE"
    assert result["effective_change_ratio"] == result["raw_change_ratio"]
    assert result["compensated_change_ratio"] > result["raw_change_ratio"]
    assert result["applied_shift_px"] == [0, 0]
    assert all(key in result["timing_ms"] for key in
               ("warp_ms", "difference_ms", "morphology_ms", "components_ms"))
    np.testing.assert_array_equal(preview[0], preview[1])


def test_true_background_translation_reduces_residual_without_creating_identity():
    before = _background()
    after = cv2.warpAffine(before, np.float32([[1, 0, 18], [0, 1, 0]]),
                           (320, 220), flags=cv2.INTER_NEAREST)
    result, preview = research.changed_regions(before, after, [18, 0],
                                               include_preview=True)
    assert result["compensation_applied"] is True
    assert result["compensated_change_ratio"] < result["raw_change_ratio"]
    assert result["effective_change_ratio"] == result["compensated_change_ratio"]
    assert result["applied_shift_px"] == [18, 0]
    np.testing.assert_array_equal(preview[0], preview[2])


def test_preview_only_written_on_request_does_not_mutate_source(tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    before = _background()
    after = before.copy()
    cv2.rectangle(after, (60, 75), (110, 140), (220, 30, 40), -1)
    cv2.imwrite(str(frames / "0000.png"), before)
    cv2.imwrite(str(frames / "0001.png"), after)
    original = (frames / "0001.png").read_bytes()
    preview_dir = tmp_path / "previews"
    result = research.analyze(frames, preview_pairs=[("0000.png", "0001.png")],
                              preview_dir=preview_dir)
    pair = result["pairs"][0]
    assert pair["preview_path"] == str(preview_dir / "pair_0000.png_0001.png.png")
    assert cv2.imread(pair["preview_path"]) is not None
    assert (frames / "0001.png").read_bytes() == original
    assert result["candidate_quality"] == "UNVERIFIED_WITHOUT_OBJECT_GROUND_TRUTH"
    assert result["cumulative_drift_px"] is None


def test_compensated_candidate_bbox_and_centroid_are_in_current_frame():
    before = _background()
    dx = 18
    after = cv2.warpAffine(before, np.float32([[1, 0, dx], [0, 1, 0]]),
                           (320, 220), flags=cv2.INTER_NEAREST)
    # A newly appeared foreground mark has a known position in CURRENT pixels.
    cv2.rectangle(after, (210, 100), (239, 139), (255, 255, 255), -1)
    result, masks = research.changed_regions(before, after, [dx, 0],
                                              min_area=50, include_preview=True)
    assert result["compensation_applied"] is True
    assert result["candidate_coordinate_frame"] == "current_frame"
    assert any(x <= 225 <= x + w and y <= 120 <= y + h
               for item in result["candidates"]
               for x, y, w, h in [item["bbox"]])
    # The aligned mask is still in prior-frame space, unlike reported candidates.
    aligned_x = np.flatnonzero(masks[0].any(axis=0))
    assert aligned_x.size > 0
    assert max(item["centroid"][0] for item in result["candidates"]) > 210


def test_rejected_compensation_keeps_candidate_coordinates_unchanged():
    before = _background()
    after = before.copy()
    cv2.rectangle(after, (210, 100), (239, 139), (255, 255, 255), -1)
    result, _ = research.changed_regions(before, after, [-56, 0], min_area=50)
    assert result["compensation_applied"] is False
    assert result["candidate_coordinate_frame"] == "current_frame"
    assert any(x <= 225 <= x + w and y <= 120 <= y + h
               for item in result["candidates"]
               for x, y, w, h in [item["bbox"]])
