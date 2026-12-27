"""R4 offline geometry association: authority boundaries and failure modes."""
import importlib.util
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "tools" / "research_camera_motion_r4.py"
spec = importlib.util.spec_from_file_location("research_camera_motion_r4_test", SOURCE)
r4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r4)


def env(bbox):
    return {"bbox": list(bbox), "changed_pixels": bbox[2] * bbox[3],
            "semantic_role": "UNKNOWN_MOTION_ENVELOPE"}


def report(*per_frame, camera_shifts=None):
    rows = []
    for i, boxes in enumerate(per_frame):
        rows.append({"frame": str(i), "index": i, "status": "ANALYZED",
                     "envelopes": [env(b) for b in boxes],
                     "truncated_envelopes": False,
                     "estimated_shift_px": ([0, 0] if camera_shifts is None
                                            else list(camera_shifts[i])),
                     "compensation_applied": camera_shifts is not None})
    return {"contract": "OFFLINE_R3_RESEARCH_ONLY_NOT_IDENTITY_OR_PRODUCT_AUTHORITY",
            "frames": rows}


def test_manual_seed_not_an_identity_authority():
    data = report([[100, 50, 40, 80], [210, 50, 35, 60]],
                  [[110, 50, 40, 80], [200, 50, 35, 60]],
                  [[120, 50, 40, 80], [190, 50, 35, 60]])
    result = r4.evaluate_r4(data, seed_frame=0, seed_candidate=0)
    assert [f["status"] for f in result["frames"]] == [
        "MANUALLY_NOMINATED_UNVERIFIED",
        "ASSOCIATED_UNVERIFIED", "ASSOCIATED_UNVERIFIED"]
    assert result["frames"][2]["selected_bbox"] == [120, 50, 40, 80]
    assert result["selected_actor_identity_proven"] is False
    assert result["input_consistency_tested"] is False
    assert result["independent_truth_assessment"] is None


def test_near_identical_competing_candidates_abstain_and_do_not_choose_top1():
    data = report([[100, 50, 40, 80]],
                  [[101, 50, 40, 80], [102, 50, 40, 80]])
    result = r4.evaluate_r4(data, seed_frame=0, seed_candidate=0)
    decision = result["frames"][1]
    assert decision["status"] == "ASSOCIATION_AMBIGUOUS"
    assert decision["selected_bbox"] is None
    assert len(decision["ranking"]) == 2


def test_missing_motion_is_not_authoritative_entity_absence():
    data = report([[100, 50, 40, 80]], [], [], [],
                  [[100, 50, 40, 80]])
    result = r4.evaluate_r4(data, seed_frame=0, seed_candidate=0, max_gaps=2)
    assert [f["status"] for f in result["frames"][1:]] == [
        "ASSOCIATION_LOST", "ASSOCIATION_LOST",
        "ASSOCIATION_LOST", "RESEED_REQUIRED"]
    assert all(f["selected_bbox"] is None for f in result["frames"][1:])


def test_translation_prior_can_help_but_does_not_prove_control():
    frames = report([[100, 50, 40, 80], [280, 50, 40, 80]],
                    [[180, 50, 40, 80], [290, 50, 40, 80]],
                    camera_shifts=[(0, 0), (80, 0)])
    result = r4.evaluate_r4(frames, seed_frame=0, seed_candidate=0)
    assert result["frames"][1]["status"] == "ASSOCIATED_UNVERIFIED"
    assert result["frames"][1]["selected_bbox"] == [180, 50, 40, 80]
    assert result["frames"][1]["input_consistency_verified"] is False


def test_large_distant_background_does_not_override_seed():
    data = report([[100, 50, 40, 80]],
                  [[110, 50, 40, 80], [400, 0, 120, 180]])
    result = r4.evaluate_r4(data, seed_frame=0, seed_candidate=0)
    assert result["frames"][1]["selected_candidate_index"] == 0


def test_optional_independent_ground_truth_calculates_both_precision_and_coverage():
    data = report([[100, 50, 40, 80]],
                  [[110, 50, 40, 80]],
                  [[130, 50, 40, 80]])
    truth = {1: [110, 50, 40, 80], 2: [500, 200, 50, 60]}
    result = r4.evaluate_r4(data, seed_frame=0, seed_candidate=0, truth=truth)
    assessment = result["independent_truth_assessment"]
    assert assessment["truth_frame_count"] == 2
    assert assessment["matched_truth_count_iou_0_3"] == 1
    assert assessment["selection_precision_iou_0_3"] == .5
    assert assessment["truth_coverage_iou_0_3"] == .5
    assert result["selected_actor_identity_proven"] is False


def test_never_start_without_explicit_valid_nomination():
    data = report([], [[100, 50, 40, 80]])
    with pytest.raises(ValueError):
        r4.evaluate_r4(data, seed_frame=0, seed_candidate=0)
    with pytest.raises(ValueError):
        r4.evaluate_r4(data, seed_frame=1, seed_candidate=3)


def test_source_or_truncated_candidates_halt_association():
    data = report([[100, 50, 40, 80]], [[110, 50, 40, 80]],
                  [[120, 50, 40, 80]])
    data["frames"][1]["truncated_envelopes"] = True
    result = r4.evaluate_r4(data, seed_frame=0, seed_candidate=0)
    assert result["frames"][1]["status"] == "SOURCE_OR_CANDIDATE_GAP"
    assert result["frames"][2]["status"] == "RESEED_REQUIRED"
