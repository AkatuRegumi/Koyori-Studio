"""Perspective arena. Only RGB observations enter the compiled plan."""
from __future__ import annotations

from copy import deepcopy
import math

import numpy as np
import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_live_patch import preview_new_blueprint
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.koyori_companion_service import (
    _materialize_companion_draft_project, introspect_companion_tools_and_skills,
)
from automation_studio.semantic_navigation_target import evaluate_camera_navigation_step
from tools import arena_3d_perspective_demo as arena


def scene():
    return {
        "fresh": True, "frame_id": "42", "observed_at_ms": 1000,
        "coordinate_space": "normalized",
        "viewport": dict(x=0, y=0, width=1000, height=500),
        "player": {"position": dict(x=.5, y=.8)},
        "entities": [dict(role="boss", visible=True, last_seen_frame_id="42",
                          bbox=dict(x=.47, y=.48, width=.06, height=.04))],
    }


def step(state, **kwargs):
    before = deepcopy(state)
    result = evaluate_camera_navigation_step(state, now_ms=1030, **kwargs)
    assert state == before
    assert not result["input_authority"] and not result["execution_authority"]
    return result


def test_camera_step_units_deadzone_and_distance_band():
    state = scene()
    target = state["entities"][0]
    assert step(state)["move_key"] == "w"
    target["bbox"] = dict(x=.45, y=.45, width=.1, height=.1)
    assert step(state)["move_key"] == "s"
    target["bbox"] = dict(x=.47, y=.465, width=.08, height=.07)
    aimed = step(state)
    assert aimed["safe_to_attack"] and aimed["aligned"] and aimed["dx"] == aimed["dy"] == 0
    target["bbox"] = dict(x=.85, y=.1, width=.08, height=.07)
    correction = step(state, max_step_px=70)
    assert correction["decision"] == "turn" and correction["dx"] > 0 > correction["dy"]
    assert math.hypot(correction["dx"], correction["dy"]) <= 70
    state["coordinate_space"] = "screen"
    state["viewport"].update(x=-1200, y=60)
    state["player"]["position"] = dict(x=-700, y=460)
    target["bbox"] = dict(x=-350, y=110, width=80, height=35)
    reversed_step = step(state, max_step_px=70, invert_x=True, invert_y=True)
    assert reversed_step["dx"] == -correction["dx"] and reversed_step["dy"] == -correction["dy"]


def test_evasion_preempts_aim_and_blocks_reentry_until_clear():
    state = scene()
    hazard = dict(role="hazard", visible=True, bbox=dict(x=.45, y=.6, width=.3, height=.4))
    state["entities"].append(hazard)
    assert step(state)["move_key"] == "a"
    hazard["bbox"]["x"] = .25
    assert step(state)["move_key"] == "d"
    hazard["bbox"] = dict(x=.3, y=.6, width=.4, height=.23)
    assert step(state)["move_key"] == "s"
    hazard["bbox"]["height"] = .16
    assert step(state)["reason"] == "MOVEMENT_PATH_HAZARDOUS"
    state["facts"] = {"boss": {"jump_telegraph": True}}
    assert step(state)["move_key"] == "space"
    state["facts"].clear()
    state["entities"].pop()
    assert step(state)["move_key"] == "w"


@pytest.mark.parametrize("invalid", ["player", "expired", "ambiguous", "unseen", "box", "old_target", "hazard"])
def test_no_authority_or_motion_from_unusable_evidence(invalid):
    state = scene()
    target = state["entities"][0]
    if invalid == "player":
        state["player"]["last_seen_frame_id"] = "41"
    elif invalid == "expired":
        state["expires_at_ms"] = 1020
    elif invalid == "ambiguous":
        state["entities"].append(dict(target))
    elif invalid == "unseen":
        state["entities"].clear()
    elif invalid == "box":
        target["bbox"]["x"] = .99
    elif invalid == "old_target":
        target["frame_id"] = "41"
    else:
        state["entities"].append(dict(role="hazard", visible=True))
    stopped = step(state)
    assert not stopped["ok"] and not stopped["safe_to_attack"]
    assert stopped["move_key"] == "" and stopped["dx"] == stopped["dy"] == 0


def test_public_example_compiles_and_is_available_for_review_only(tmp_path):
    assert guard_blueprint_file(arena.EXAMPLE).ok
    saved = load_blueprint_v2(arena.EXAMPLE)
    assert saved.settings["real_input"] is False and saved.settings["dry_run"] is True
    catalog = {item["spec"] for item in introspect_companion_tools_and_skills()["tools"]}
    assert {"control.camera_navigation_step", "input.mouse_move_relative"} <= catalog
    draft, policy = _materialize_companion_draft_project(saved.to_dict(), instruction="视角与避险演练")
    assert policy == "SEND_INPUT" and not draft["settings"]["real_input"]
    path = tmp_path / "draft.blueprint_v2.json"
    preview = preview_new_blueprint(draft, source_path=path)
    assert preview["ok"], preview["issues"]
    assert not path.exists()
    turn = next(n for n in draft["nodes"] if n["spec"] == "control.camera_navigation_step")
    turn["params"]["gain_x"] = 0
    assert not preview_new_blueprint(draft, source_path=path)["ok"]


@pytest.mark.parametrize("mask", ["black", "no_bearing", "expired", "stale"])
def test_missing_rgb_evidence_stops_runner_before_any_input(monkeypatch, mask):
    extract = arena.observe_rgb

    def obstruct(rgb, frame_id, observed_at_ms):
        if mask == "black":
            rgb = np.zeros_like(rgb)
        if mask == "no_bearing":
            rgb[np.all(rgb == arena.ARROW, axis=2)] = 0
        state = extract(rgb, frame_id, observed_at_ms)
        if mask == "expired":
            state["observed_at_ms"] -= 6000
        if mask == "stale":
            state["fresh"] = False
        return state

    monkeypatch.setattr(arena, "observe_rgb", obstruct)
    result = arena.run_demo(4)
    assert not result["runner_ok"] and not result["ok"]
    assert result["actions"] == {} and result["terminal_input_release_confirmed"]


@pytest.mark.parametrize("seed", [0, 4, 7, 61, 999, 20261226])
def test_pixel_turn_move_evade_jump_and_attack_in_one_compiled_plan(seed):
    result = arena.run_demo(seed)
    assert result["ok"], result
    assert result["first_bearing_frame"] == 1 < result["first_target_frame"]
    assert result["terminal_input_release_confirmed"]
    keys = result["actions"]
    assert all(keys[key] > 0 for key in ("mouse_move_relative", "w", "space", "j"))
    assert any(keys.get(key) for key in ("a", "s", "d"))
    score = result["scorecard"]
    assert score["hits_taken"] == 0 and score["strikes"] > 0
    assert score["red_circles_dodged"] >= 2 and score["shockwaves_jumped"] >= 2
    assert not score["held_keys_at_end"]
