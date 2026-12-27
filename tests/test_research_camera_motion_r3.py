"""R3 scoped offline motion-envelope and appearance-candidate tests."""
import importlib.util
from pathlib import Path

import numpy as np
import pytest

SOURCE = Path(__file__).resolve().parents[1] / "tools" / "research_camera_motion_r3.py"
spec = importlib.util.spec_from_file_location("research_camera_motion_r3_test", SOURCE)
r3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r3)


def _candidate(x, y, w, h):
    return {"bbox": [x, y, w, h], "changed_pixels": w * h}


def _scene(actor_at=(30, 60), pet_at=(175, 60), actor_patch=None, pet_patch=None):
    frame = np.zeros((180, 280, 3), np.uint8)
    if actor_patch is not None:
        x, y = actor_at
        frame[y:y+30, x:x+24] = actor_patch
    if pet_patch is not None:
        x, y = pet_at
        frame[y:y+30, x:x+24] = pet_patch
    return frame


def _patch(seed):
    return np.random.default_rng(seed).integers(0, 256, (30, 24, 3), dtype=np.uint8)


def test_nearby_ghost_fragments_merge_without_creating_role():
    items = [_candidate(20, 40, 15, 25), _candidate(39, 41, 14, 24),
             _candidate(180, 35, 20, 35)]
    envelopes = r3.union_motion_envelopes(items, 280, 180, gap=8)
    assert len(envelopes) == 2
    assert envelopes[0]["fragment_count"] == 2
    assert envelopes[0]["bbox"] == [20, 40, 33, 25]
    assert all(x["semantic_role"] == "UNKNOWN_MOTION_ENVELOPE" for x in envelopes)


def test_distant_pet_remains_separate():
    items = [_candidate(20, 40, 24, 30), _candidate(160, 40, 24, 30)]
    assert len(r3.union_motion_envelopes(items, 280, 180)) == 2


def test_nomination_matches_distinct_appearance_but_not_identity():
    actor, pet = _patch(1), _patch(2)
    model = r3.OneTimeAppearanceCandidate(_scene(actor_patch=actor, pet_patch=pet),
                                          (30, 60, 24, 30), radius=90)
    current = _scene(actor_at=(48, 60), pet_at=(130, 60),
                     actor_patch=actor, pet_patch=pet)
    result = model.evaluate(current)
    assert result["status"] == "APPEARANCE_MATCHED_UNVERIFIED"
    assert result["bbox"] == [48, 60, 24, 30]
    assert result["identity_proven"] is False


def test_identical_humanoid_pet_produces_ambiguity_without_updating_track():
    patch = _patch(3)
    model = r3.OneTimeAppearanceCandidate(
        _scene(actor_at=(30, 60), pet_at=(90, 60),
               actor_patch=patch, pet_patch=patch), (30, 60, 24, 30), radius=115)
    result = model.evaluate(_scene(actor_at=(45, 60), pet_at=(105, 60),
                                   actor_patch=patch, pet_patch=patch))
    assert result["status"] == "APPEARANCE_AMBIGUOUS"
    assert model.last_bbox == [30, 60, 24, 30]


def test_actor_appearance_change_returns_lost_not_assumed_location():
    actor = _patch(4)
    model = r3.OneTimeAppearanceCandidate(_scene(actor_patch=actor), (30, 60, 24, 30))
    result = model.evaluate(_scene(actor_patch=_patch(55)))
    assert result["status"] == "APPEARANCE_LOST"
    assert model.last_bbox == [30, 60, 24, 30]


def test_invalid_nomination_is_rejected():
    with pytest.raises(ValueError):
        r3.OneTimeAppearanceCandidate(_scene(), (270, 60, 24, 30))


def test_r3_reads_all_fragments_not_just_first_64():
    before = np.zeros((460, 460, 3), dtype=np.uint8)
    after = before.copy()
    for row in range(10):
        for col in range(10):
            x, y = col * 40 + 5, row * 40 + 5
            after[y:y+15, x:x+15] = (240, 200, 180)
    limited, _ = r3.r2.changed_regions(before, after, [0, 0])
    complete, _ = r3.r2.changed_regions(before, after, [0, 0], candidate_limit=None)
    assert limited["candidate_count"] == 100
    assert limited["truncated_candidates"] is True
    assert len(limited["candidates"]) == 64
    assert complete["candidate_count"] == len(complete["candidates"]) == 100
    assert complete["truncated_candidates"] is False


def test_near_fragments_do_not_merge_into_unbounded_entire_scene():
    candidates = [_candidate(0, 40, 20, 30),
                  _candidate(25, 40, 20, 30),
                  _candidate(50, 40, 20, 30),
                  _candidate(75, 40, 20, 30)]
    envelopes = r3.union_motion_envelopes(
        candidates, 160, 100, gap=5, max_box_fraction=.12)
    assert len(envelopes) > 1
    assert all(w*h <= 160*100*.12 for e in envelopes
               for x,y,w,h in [e["bbox"]])
