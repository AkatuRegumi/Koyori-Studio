from __future__ import annotations

import json
import math
from pathlib import Path
from types import SimpleNamespace

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.blueprint_runtime_product import compile_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.koyori_companion_service import (
    KoyoriCompanionService,
    introspect_companion_tools_and_skills,
)
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.semantic_navigation_target import (
    BOSS_MECHANIC_EVASION_SCHEMA,
    build_boss_mechanic_avoidance_blueprint,
    evaluate_boss_mechanic_evasion,
)
from tools.boss_mechanic_arena_demo import PLAY_RECT, run_canonical_boss_arena_demo


REGRESSION_META = {
    "tiers": ("focused",),
    "area": "boss_mechanic_evasion",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _scene(
    *,
    fresh: bool = True,
    player_xy: tuple[float, float] | None = (320.0, 320.0),
    hazards: list[tuple[float, float, float]] = (),
    boss_xy: tuple[float, float] | None = (680.0, 320.0),
    jump_fact: bool = False,
    jump_entity: bool = False,
    frame_id: str = "42",
) -> dict:
    entities = []
    if player_xy is not None:
        entities.append({
            "entity_id": "player_0",
            "role": "player",
            "position": {"x": player_xy[0], "y": player_xy[1]},
            "visible": True,
            "missing_frames": 0,
            "fresh": fresh,
            "frame_id": frame_id,
            "last_seen_frame_id": frame_id,
        })
    for idx, (hx, hy, hr) in enumerate(hazards, 1):
        entities.append({
            "entity_id": f"hazard_{idx}",
            "role": "hazard",
            "position": {"x": hx, "y": hy},
            "radius": hr,
            "visible": True,
            "missing_frames": 0,
            "fresh": fresh,
            "frame_id": frame_id,
            "last_seen_frame_id": frame_id,
        })
    if jump_entity:
        entities.append({
            "entity_id": "wave_0",
            "role": "telegraph",
            "position": {"x": 480.0, "y": 30.0},
            "visible": True,
            "missing_frames": 0,
            "fresh": fresh,
            "frame_id": frame_id,
            "last_seen_frame_id": frame_id,
        })
    if boss_xy is not None:
        entities.append({
            "entity_id": "boss_0",
            "role": "boss",
            "position": {"x": boss_xy[0], "y": boss_xy[1]},
            "visible": True,
            "missing_frames": 0,
            "fresh": fresh,
            "frame_id": frame_id,
            "last_seen_frame_id": frame_id,
        })
    return {
        "schema": "scene_state_v1",
        "frame_id": frame_id,
        "observed_at_ms": 10000,
        "coordinate_space": "window_client",
        "fresh": fresh,
        "player": {"position": {"x": player_xy[0], "y": player_xy[1]}} if player_xy is not None else {},
        "facts": {"boss": {"jump_telegraph": jump_fact}},
        "entities": entities,
    }


def test_boss_evasion_fails_closed_on_stale_scene_and_missing_player() -> None:
    stale = evaluate_boss_mechanic_evasion(_scene(fresh=False), bounds=PLAY_RECT)
    assert stale["schema"] == BOSS_MECHANIC_EVASION_SCHEMA
    assert stale["ok"] is False
    assert stale["decision"] == "SCENE_NOT_FRESH"
    assert stale["execution_authority"] is False
    assert stale["input_authority"] is False

    no_player = evaluate_boss_mechanic_evasion(_scene(player_xy=None), bounds=PLAY_RECT)
    assert no_player["ok"] is False
    assert no_player["decision"] == "PLAYER_POSITION_MISSING"


def test_boss_evasion_escapes_single_and_overlapping_double_red_circles() -> None:
    # Single red circle right under player
    single = evaluate_boss_mechanic_evasion(
        _scene(player_xy=(350.0, 320.0), hazards=[(350.0, 320.0, 74.0)]),
        safety_margin_px=28.0,
        escape_step_px=135.0,
        bounds=PLAY_RECT,
    )
    assert single["ok"] is True
    assert single["decision"] == "EVADE_HAZARD"
    assert single["in_hazard"] is True
    assert single["safe_to_attack"] is False
    assert single["escape_key"] in {"w", "a", "s", "d"}
    pt = single["evasion_point"]
    assert math.hypot(pt["x"] - 350.0, pt["y"] - 320.0) >= 74.0 + 28.0 - 0.5

    # Overlapping double red circles: circle 2 blocks walking right, so exit MUST clear BOTH!
    hazards = [(350.0, 320.0, 72.0), (445.0, 320.0, 72.0)]
    double = evaluate_boss_mechanic_evasion(
        _scene(player_xy=(355.0, 320.0), hazards=hazards),
        safety_margin_px=28.0,
        escape_step_px=145.0,
        bounds=PLAY_RECT,
    )
    assert double["ok"] is True
    assert double["decision"] == "EVADE_HAZARD"
    assert double["hazard_count"] == 2
    pt2 = double["evasion_point"]
    for hx, hy, hr in hazards:
        assert math.hypot(pt2["x"] - hx, pt2["y"] - hy) >= hr + 28.0 - 0.5


def test_boss_evasion_respects_arena_bounds_when_corner_pinned() -> None:
    res = evaluate_boss_mechanic_evasion(
        _scene(player_xy=(68.0, 96.0), hazards=[(72.0, 100.0, 74.0)]),
        safety_margin_px=28.0,
        escape_step_px=145.0,
        bounds=PLAY_RECT,
    )
    assert res["ok"] is True
    assert res["decision"] == "EVADE_HAZARD"
    assert res["escape_key"] in {"s", "d"}
    pt = res["evasion_point"]
    assert PLAY_RECT["x"] <= pt["x"] <= PLAY_RECT["x"] + PLAY_RECT["width"]
    assert PLAY_RECT["y"] <= pt["y"] <= PLAY_RECT["y"] + PLAY_RECT["height"]


def test_boss_evasion_prioritizes_jump_telegraph_and_opens_safe_window() -> None:
    # Jump telegraph wins even when player is inside a red circle
    via_fact = evaluate_boss_mechanic_evasion(
        _scene(player_xy=(350.0, 320.0), hazards=[(350.0, 320.0, 74.0)], jump_fact=True),
        bounds=PLAY_RECT,
    )
    assert via_fact["ok"] is True
    assert via_fact["decision"] == "JUMP_TELEGRAPH"
    assert via_fact["jump_required"] is True
    assert via_fact["safe_to_attack"] is False

    via_entity = evaluate_boss_mechanic_evasion(
        _scene(player_xy=(350.0, 320.0), jump_entity=True),
        bounds=PLAY_RECT,
    )
    assert via_entity["ok"] is True
    assert via_entity["decision"] == "JUMP_TELEGRAPH"

    safe = evaluate_boss_mechanic_evasion(
        _scene(player_xy=(300.0, 320.0), boss_xy=(690.0, 320.0)),
        bounds=PLAY_RECT,
    )
    assert safe["ok"] is True
    assert safe["decision"] == "SAFE_WINDOW"
    assert safe["safe_to_attack"] is True
    assert safe["boss_target"] is not None
    assert safe["boss_target"]["x"] == 690
    assert safe["boss_target"]["y"] == 320


def test_boss_blueprint_example_compiles_and_routes_all_four_runner_branches() -> None:
    example_path = Path("examples/boss_mechanic_avoidance_demo.blueprint_v2.json")
    assert example_path.is_file()
    loaded = load_blueprint_v2(example_path)
    assert loaded.settings.get("real_input") is False

    proj = build_boss_mechanic_avoidance_blueprint(bounds=PLAY_RECT, max_cycles=4, cycle_wait_s=0.0)
    compiled = compile_blueprint_product(proj, source_path=example_path)
    scenes = iter([
        _scene(player_xy=(350.0, 320.0), jump_fact=True, frame_id="1"),
        _scene(player_xy=(350.0, 320.0), hazards=[(350.0, 320.0, 74.0)], frame_id="2"),
        _scene(player_xy=(300.0, 320.0), boss_xy=(690.0, 320.0), frame_id="3"),
        _scene(fresh=False, frame_id="4"),
    ])
    res = run_minimal_runtime_plan(
        compiled.plan,
        max_steps=200,
        scene_state_provider=lambda *_a, **_k: next(scenes),
        decision_clock_ms=lambda: 10_000,
    )
    assert res.ok is True
    evade_outcomes = [ev.outcome for ev in res.trace if ev.node_id == "evade"]
    assert evade_outcomes == ["jump_telegraph", "evade_hazard", "safe_window", "failure"]
    assert "do_jump" in res.visited
    assert "do_attack" in res.visited
    assert any(n in res.visited for n in ("mv_up", "mv_down", "mv_left", "mv_right"))


def test_pure_pixel_boss_mechanic_arena_demo_clears_zero_hits_via_unique_runner() -> None:
    summary = run_canonical_boss_arena_demo(duration_s=15.0, seed=20261226, headless=True)
    assert summary["ok"] is True
    assert summary["unique_runner_used"] is True
    assert summary["pure_pixel_observation_only"] is True
    assert summary["terminal_input_release_confirmed"] is True
    sc = summary["scorecard"]
    assert sc["hits_taken"] == 0
    assert sc["red_circles_dodged"] >= 5
    assert sc["shockwaves_jumped"] >= 2
    assert sc["boss_damage_dealt"] > 0
    assert sc["held_keys_at_end"] == []
    assert summary["dispatched_key_count"] >= 80


def test_companion_tool_introspection_and_boss_mechanic_blueprint_drafting(tmp_path: Path) -> None:
    catalog = introspect_companion_tools_and_skills()
    spec_ids = {item["spec"] for item in catalog["tools"]}
    assert "target.hazard_evasion_from_scene_state" in spec_ids
    assert "orchestrator.scene_state_source" in spec_ids
    assert "orchestrator.bounded_cycle_gate" in spec_ids

    boss_blueprint = build_boss_mechanic_avoidance_blueprint(bounds=PLAY_RECT).to_dict()

    class BossDraftHost:
        def resolve(self, *_args):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=())

        def invoke(self, *_args, **_kwargs):
            draft_bp = {
                **boss_blueprint,
                "file_slug": "boss_red_circle_shockwave_avoidance",
                "triggers": ["躲红圈", "震波跳跃", "boss机制"],
            }
            return SimpleNamespace(
                response=SimpleNamespace(
                    intent=SimpleNamespace(
                        intent_kind="RESPOND",
                        summary="已生成 Boss 机制躲避蓝图：红圈走位 + 震波跳跃 + 安全窗口输出",
                        capability_handle="",
                        arguments={"blueprint": draft_bp},
                    ),
                ),
                error_code="",
            )

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="brain_provider", chat_provider_id="provider.deepseek.api", chat_model_id="deepseek-chat"),
        base_dir=tmp_path / "companion",
        provider_host=BossDraftHost(),
    )
    proposals = BlueprintPatchProposalStore(tmp_path / "proposals")
    try:
        draft = service.draft_blueprint_proposal(
            "帮我编一个躲红圈并跳全屏震波的 Boss 机制蓝图",
            target_dir=tmp_path / "blueprints",
            proposal_store=proposals,
            cloud_consent=True,
        )
        assert draft.ok, draft.error
        assert draft.mode == "drafted_proposal"
        assert draft.proposal is not None
        assert draft.proposal["status"] == "pending"
        target_path = Path(draft.proposal["blueprint_path"])
        assert target_path.name == "boss_red_circle_shockwave_avoidance.blueprint_v2.json"
        assert not target_path.exists()
    finally:
        service.close()


def test_stale_player_cannot_grant_safe_window_or_bypass_freshness():
    for invalid in ({"fresh": False}, {"visible": False}, {"missing_frames": 1},
                    {"frame_id": "41"}, {"last_seen_frame_id": "41"}):
        scene = _scene()
        scene["player"].update(invalid)
        result = evaluate_boss_mechanic_evasion(scene, require_fresh=False)
        assert not result["ok"] and not result["safe_to_attack"]
    assert not evaluate_boss_mechanic_evasion(_scene(fresh=False), require_fresh=False)["ok"]


def test_unreleased_simulated_key_is_visible_and_saved_example_stays_dry(monkeypatch, tmp_path):
    from tools.boss_mechanic_arena_demo import BossArenaState

    path = tmp_path / "trial.blueprint_v2.json"
    monkeypatch.setattr(BossArenaState, "press_key_up", lambda self, key: None)
    result = run_canonical_boss_arena_demo(duration_s=1.0, headless=True, save_blueprint_path=path)
    assert not result["ok"] and result["dispatched_key_count"] > 0
    assert not result["terminal_input_release_confirmed"] and result["scorecard"]["held_keys_at_end"]
    assert load_blueprint_v2(path).settings["real_input"] is False
