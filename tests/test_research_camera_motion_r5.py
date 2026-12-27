"""R5 geometry/appearance comparison is offline and cannot authorize identity."""
import importlib.util
from pathlib import Path

import numpy as np
import pytest

SOURCE = Path(__file__).resolve().parents[1] / "tools" / "research_camera_motion_r5.py"
spec = importlib.util.spec_from_file_location("research_camera_motion_r5_test", SOURCE)
r5 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r5)


def _env(bbox):
    return {"bbox": list(bbox), "changed_pixels": bbox[2] * bbox[3],
            "semantic_role": "UNKNOWN_MOTION_ENVELOPE"}


def _report(*envelopes):
    return {
        "contract": "OFFLINE_R3_RESEARCH_ONLY_NOT_IDENTITY_OR_PRODUCT_AUTHORITY",
        "frames": [
            {"frame": str(index), "index": index, "status": "ANALYZED",
             "envelopes": [_env(box) for box in boxes],
             "truncated_envelopes": False,
             "estimated_shift_px": [0, 0], "compensation_applied": False}
            for index, boxes in enumerate(envelopes)
        ],
    }


def _frames(sprite_positions, *, pet_positions=None, same_pet=False):
    rng = np.random.default_rng(311)
    sprite = rng.integers(0, 255, (48, 32, 3), dtype=np.uint8)
    pet = sprite if same_pet else rng.integers(0, 255, (48, 32, 3), dtype=np.uint8)
    for i, (x, y) in enumerate(sprite_positions):
        image = np.zeros((180, 280, 3), np.uint8)
        image[y:y+48, x:x+32] = sprite
        if pet_positions:
            px, py = pet_positions[i]
            image[py:py+48, px:px+32] = pet
        yield str(i), image


def test_static_actor_kept_as_unverified_appearance_while_r4_reseed_required():
    report = _report([[60, 60, 32, 48]], [], [], [], [], [])
    frames = _frames([(60, 60)] * 6)
    outcome = r5.analyze(report, frames, seed_frame=0, seed_candidate=0)
    assert outcome["r4_baseline_status_counts"]["RESEED_REQUIRED"] > 0
    assert outcome["status_counts"]["APPEARANCE_ONLY_UNVERIFIED"] == 5
    assert outcome["controlled_actor_proven"] is False
    assert outcome["source_video_provenance"] == "UNVERIFIED_VIDEO_TO_R3_PIXEL_PROVENANCE"


def test_motion_and_appearance_agreement_is_still_unverified():
    report = _report([[60, 60, 32, 48]], [[65, 60, 32, 48]])
    result = r5.analyze(report, _frames([(60, 60), (65, 60)]),
                        seed_frame=0, seed_candidate=0)
    assert result["frames"][1]["status"] == "CONCORDANT_UNVERIFIED"
    assert result["frames"][1]["r4_status"] == "ASSOCIATED_UNVERIFIED"
    assert result["controlled_actor_proven"] is False


def test_lookalike_pet_produces_ambiguous_appearance_not_pet_promoted():
    report = _report([[30, 60, 32, 48]], [[160, 60, 32, 48]])
    rows = _frames([(30, 60), (30, 60)],
                   pet_positions=[(160, 60), (160, 60)], same_pet=True)
    result = r5.analyze(report, rows, seed_frame=0, seed_candidate=0,
                        search_radius=180)
    assert result["frames"][1]["status"] == "APPEARANCE_AMBIGUOUS"
    assert result["frames"][1]["r4_status"] == "ASSOCIATION_LOST"


def test_motion_pet_conflict_abstains_without_promoting_either():
    report = _report([[30, 60, 32, 48]], [[50, 60, 32, 48]])
    result = r5.analyze(report, _frames([(30, 60), (30, 60)]),
                        seed_frame=0, seed_candidate=0)
    assert result["frames"][1]["r4_status"] == "ASSOCIATED_UNVERIFIED"
    assert result["frames"][1]["status"] == "EVIDENCE_CONFLICT_ABSTAIN"
    assert result["frames"][1]["selected_actor_identity_proven"] is False


def test_user_roi_may_be_smaller_than_motion_envelope():
    report = _report([[50, 42, 100, 100]], [])
    rows = _frames([(65, 60), (65, 60)])
    result = r5.analyze(report, rows, seed_frame=0, seed_candidate=0,
                        seed_roi=(65, 60, 32, 48))
    assert result["seed_roi"] == [65, 60, 32, 48]
    assert result["seed_roi_is_derived_from_envelope"] is False
    assert result["frames"][1]["status"] == "APPEARANCE_ONLY_UNVERIFIED"


def test_video_frame_count_disagreement_does_not_claim_long_term_tracking():
    report = _report([[60, 60, 32, 48]], [])
    with pytest.raises(ValueError, match="Video frames"):
        r5.analyze(report, _frames([(60, 60)]),
                   seed_frame=0, seed_candidate=0)
    with pytest.raises(ValueError, match="Frame name mismatch"):
        r5.analyze(report, [("other", next(_frames([(60, 60)]))[1]),
                            ("1", next(_frames([(60, 60)]))[1])],
                   seed_frame=0, seed_candidate=0)


def test_seed_is_explicit_and_cannot_be_deduced_from_motion_only():
    report = _report([[60, 60, 32, 48]], [])
    with pytest.raises(ValueError):
        r5.analyze(report, _frames([(60, 60), (60, 60)]),
                   seed_frame=0, seed_candidate=1)
