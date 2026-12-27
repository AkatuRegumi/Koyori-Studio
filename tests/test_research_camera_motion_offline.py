"""Offline camera-motion research only; no Koyori runtime or OS input."""
import csv
import importlib.util
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

SOURCE = Path(__file__).resolve().parents[1] / "tools" / "research_camera_motion_offline.py"
spec = importlib.util.spec_from_file_location("research_camera_motion_offline", SOURCE)
research = importlib.util.module_from_spec(spec)
spec.loader.exec_module(research)


def _sequence(tmp_path, *, seed=515, shifts=((0, 0), (3, 0), (8, 0), (8, 0), (10, 1))):
    rng = np.random.default_rng(seed)
    background = rng.integers(50, 205, (240, 360, 3), dtype=np.uint8)
    frames = tmp_path / "frames"
    frames.mkdir()
    metadata = frames / "manifest.jsonl"
    with metadata.open("w", encoding="utf-8") as output:
        for index, (dx, dy) in enumerate(shifts):
            image = cv2.warpAffine(background, np.float32([[1, 0, dx], [0, 1, dy]]),
                                   (360, 240), flags=cv2.INTER_NEAREST)
            # Independent moving foreground to distinguish camera shift from motion.
            cv2.rectangle(image, (60 + index * 8, 90), (84 + index * 8, 125),
                          (240, 30, 10), -1)
            name = f"{index:04d}.png"
            assert cv2.imwrite(str(frames / name), image)
            output.write(json.dumps(dict(file=name, frame_id=index,
                captured_at_monotonic=index / 30 + .001,
                materialization_id="synthetic-source", source_generation=1,
                backend_generation=1, device_generation=1, window_generation=1,
                backend_id="synthetic", coordinate_space="window_client",
                content_size=[360, 240], pixel_format="RGB")) + "\n")
    truth = tmp_path / "truth.csv"
    with truth.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["from", "to", "dx", "dy"])
        for i in range(1, len(shifts)):
            writer.writerow([f"{i-1:04d}.png", f"{i:04d}.png",
                             shifts[i][0] - shifts[i-1][0], shifts[i][1] - shifts[i-1][1]])
    return frames, metadata, truth


@pytest.mark.parametrize("seed", [515, 941])
def test_known_shift_and_static_camera_with_independent_truth(tmp_path, seed):
    frames, metadata, truth = _sequence(tmp_path, seed=seed)
    result = research.analyze(frames, manifest=metadata, truth_csv=truth,
                              phase_width=360, min_area=10)
    assert result["measured_pair_count"] == 4
    assert result["qualification"] == "INDEPENDENT_BACKGROUND_TRUTH"
    assert result["cumulative_drift_px"] < .5
    assert np.linalg.norm(result["cumulative_estimated_background_shift_px"] - np.array([10, 1])) < .5
    assert result["pairs"][2]["independent_truth_px"] == [0., 0.]
    assert any(pair["candidate_count"] > 0 for pair in result["pairs"])
    assert result["candidate_quality"] == "UNVERIFIED_WITHOUT_OBJECT_GROUND_TRUTH"


def test_no_ground_truth_never_fabricates_cumulative_drift(tmp_path):
    frames, metadata, truth = _sequence(tmp_path)
    result = research.analyze(frames)
    assert result["qualification"] == "UNQUALIFIED_EXPORTED_PIXELS"
    assert result["cumulative_drift_px"] is None


def test_source_generation_changed_invalidates_full_sequence_drift(tmp_path):
    frames, metadata, truth = _sequence(tmp_path)
    lines = [json.loads(s) for s in metadata.read_text(encoding="utf-8").splitlines()]
    lines[2]["source_generation"] = 2
    metadata.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    result = research.analyze(frames, manifest=metadata, truth_csv=truth)
    assert result["pairs"][1]["status"] == "SOURCE_MISMATCH_OR_INCOMPLETE:source_generation"
    assert result["pairs"][2]["status"] == "SOURCE_MISMATCH_OR_INCOMPLETE:source_generation"
    assert result["qualification"] == "SOURCE_MANIFEST_PARTIAL_OR_INVALID"
    assert result["cumulative_drift_px"] is None


def test_changed_geometry_stays_explicitly_unmeasured(tmp_path):
    frames, _, _ = _sequence(tmp_path)
    assert cv2.imwrite(str(frames / "0002.png"), np.zeros((220, 360, 3), np.uint8))
    result = research.analyze(frames)
    assert result["pairs"][1]["status"] == "GEOMETRY_CHANGED"
    assert result["pairs"][2]["status"] == "GEOMETRY_CHANGED"
    assert result["cumulative_drift_px"] is None
