from __future__ import annotations

import ast
import json
from pathlib import Path

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.target_bound_semantics import target_entity_matches
from automation_studio.unified_perception import UnifiedPerceptionSceneSource
from tools import layer6q_rendered_pixel_arena as arena

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6q_rendered_pixel_arena",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "layer6q_rendered_pixel_arena.blueprint_v2.json"
TOOL = ROOT / "tools" / "layer6q_rendered_pixel_arena.py"


def _document() -> dict:
    return json.loads(PROJECT.read_text(encoding="utf-8"))


def _scene_params() -> dict:
    return dict(next(item for item in _document()["nodes"] if item["id"] == "scene_source")["params"])


def _persistent_source(world: arena.PixelArenaWorld) -> UnifiedPerceptionSceneSource:
    params = _scene_params()
    provider = arena._FrameProvider(world.rgb_frame)
    return UnifiedPerceptionSceneSource(
        profile=params["perception_profile"],
        capture_provider=provider.capture_frame,
        run_id="layer6q-pixel-test",
        temporal_scene_profile=params["temporal_scene_profile"],
    )


def _observe(source: UnifiedPerceptionSceneSource) -> dict:
    source.observe()
    return dict(source.last_scene_state)


def _pixel_entities(scene: dict, prefix: str) -> list[dict]:
    return [
        dict(item)
        for item in list(scene.get("entities", []) or [])
        if str(item.get("entity_id", "") or "").startswith(prefix)
    ]


def _write_product_action_contract(
    path: Path,
    *,
    sequence: int,
    semantic_action: str,
    entity: arena.VisualEntity,
    track_id: str | None = None,
) -> None:
    target_track = str(track_id or f"track:test:{entity.slot_id}")
    arena._atomic_write_json(
        path,
        {
            "schema": arena.ACTION_CONTRACT_SCHEMA,
            "sequence": int(sequence),
            "run_id": "test-run",
            "semantic_action": semantic_action,
            "target": {
                "target_identity": target_track,
                "entity_id": arena.expected_source_entity_id(entity),
                "track_id": target_track,
                "frame_id": "frame:test",
                "position": {"x": float(entity.x), "y": float(entity.y)},
            },
            "created_at_unix_ms": 0,
            "source_event": "intent_dispatch_admitted",
            "source_event_origin": "unique_runtime_plan_runner",
            "authority": "actual_product_output_only",
        },
    )


def test_rc2_saved_blueprint_compiles_through_standard_product_compiler_and_uses_wgc() -> None:
    compiled = compile_saved_blueprint_product(PROJECT)
    assert compiled.plan is not None
    doc = _document()
    scene = next(item for item in doc["nodes"] if item["id"] == "scene_source")
    params = scene["params"]
    assert params["required_fresh"] is True
    assert params["require_strictly_newer_on_reentry"] is True
    assert params["capture_source_id"] == "capture_source:layer6q_rendered_pixel_arena"
    assert params["perception_profile"]["capture_backend"]["provider_id"] == "wgc_window"
    assert params["perception_profile"]["capture_backend"]["allow_fallback"] is False
    assert params["temporal_scene_profile"]["enabled"] is True
    assert next(item for item in doc["nodes"] if item["id"] == "encounter")["params"]["encounter_policy"]["member_roles"] == ["entity"]


def test_rc2_saved_blueprint_contains_no_seed_family_or_expected_answer_literals() -> None:
    text = PROJECT.read_text(encoding="utf-8").lower()
    for token in ("61001", "62001", "interrupt_heavy", "identity_heavy", "expected_target", "expected_action", "benchmark_oracle"):
        assert token not in text
    assert arena.WINDOW_TITLE == "Automation Studio Layer 6Q Rendered Pixel Arena Host"
    for token in ("seed", "family", "oracle", "interrupt", "identity", "expected"):
        assert token not in arena.WINDOW_TITLE.lower()


def test_rendered_pixels_project_player_route_and_multiple_independent_enemies() -> None:
    world = arena.PixelArenaWorld(family=arena.FAMILY_IDENTITY, seed=62001)
    world._start_encounter(1)
    scene = arena.project_world_headless(world)[-1]
    enemies = _pixel_entities(scene, "enemy:")
    assert scene["fresh"] is True
    assert scene["player"]["position"] is not None
    assert scene["navigation"]["target_position"] is not None
    assert len(enemies) == 4
    assert len({item["entity_id"] for item in enemies}) == 4
    assert len({item["track_id"] for item in enemies}) == 4
    expected = {arena.expected_source_entity_id(item) for item in world.entities.values() if item.kind == "enemy"}
    assert {item["entity_id"] for item in enemies} == expected




def test_rendered_danger_and_loot_become_ordinary_scene_facts_and_entities() -> None:
    world = arena.PixelArenaWorld(family=arena.FAMILY_INTERRUPT, seed=61003)
    world.danger = True
    world._start_encounter(1)
    for item in world.entities.values():
        item.visible = False
    world._spawn_loot_if_ready()
    scene = arena.project_world_headless(world)[-1]
    assert scene["facts"]["danger"] is True
    loot = _pixel_entities(scene, "loot:")
    assert len(loot) == 1
    assert loot[0]["role"] == "entity"
    assert loot[0]["visible"] is True

def test_visual_density_soft_ranking_is_observable_in_confidence_not_private_metadata() -> None:
    world = arena.PixelArenaWorld(family=arena.FAMILY_IDENTITY, seed=62002)
    world._start_encounter(1)
    private_best = world._best_visual("enemy")
    assert private_best is not None
    scene = arena.project_world_headless(world)[-1]
    enemies = _pixel_entities(scene, "enemy:")
    observed_best = sorted(enemies, key=lambda item: (-float(item["confidence"]), str(item["entity_id"])))[0]
    assert observed_best["entity_id"] == arena.expected_source_entity_id(private_best)
    assert "seed" not in observed_best
    assert "scenario_family" not in observed_best
    assert "intent_priority" not in observed_best
    assert "expected_target" not in observed_best


def test_same_bbox_and_match_count_motion_preserves_source_and_temporal_identity() -> None:
    world = arena.PixelArenaWorld(family=arena.FAMILY_IDENTITY, seed=62003)
    world._start_encounter(1)
    entity = world._best_visual("enemy")
    assert entity is not None
    source = _persistent_source(world)
    try:
        first = _observe(source)
        first_entity = next(item for item in _pixel_entities(first, "enemy:") if item["entity_id"] == arena.expected_source_entity_id(entity))
        old_source = first_entity["entity_id"]
        old_track = first_entity["track_id"]
        old_x = float(first_entity["position"]["x"])
        max_shift = max(0, entity.width - 6 - entity.fill_width)
        entity.shift = max_shift if entity.shift != max_shift else 0
        second = _observe(source)
        second_entity = next(item for item in _pixel_entities(second, "enemy:") if item["entity_id"] == old_source)
        assert second_entity["track_id"] == old_track
        assert float(second_entity["position"]["x"]) != old_x
        assert second_entity["continuity"] == "continued"
    finally:
        source.close()


def test_same_bbox_changed_match_count_reuses_track_but_exact_target_binding_rejects_substitution() -> None:
    world = arena.PixelArenaWorld(family=arena.FAMILY_IDENTITY, seed=62001)
    world._start_encounter(1)
    entity = world._best_visual("enemy")
    assert entity is not None
    source = _persistent_source(world)
    try:
        first = _observe(source)
        first_entity = next(item for item in _pixel_entities(first, "enemy:") if item["entity_id"] == arena.expected_source_entity_id(entity))
        bound = {
            "target_identity": first_entity["track_id"],
            "track_id": first_entity["track_id"],
            "entity_id": first_entity["entity_id"],
        }
        old_bbox = entity.bbox
        old_source = first_entity["entity_id"]
        entity.fill_width = entity.fill_width + 7 if entity.fill_width <= 23 else entity.fill_width - 7
        entity.fill_width = max(9, min(30, entity.fill_width))
        second = _observe(source)
        replacements = [item for item in _pixel_entities(second, "enemy:") if item["track_id"] == first_entity["track_id"]]
        assert len(replacements) == 1
        replacement = replacements[0]
        assert entity.bbox == old_bbox
        assert replacement["track_id"] == first_entity["track_id"]
        assert replacement["entity_id"] != old_source
        assert target_entity_matches(bound, replacement) is False
        assert any(
            item.get("event") == "temporal_track_continued" and item.get("reason") == "spatial_reassociation"
            for item in second["temporal_scene"]["events"]
        )
    finally:
        source.close()


def test_temporary_pixel_loss_returns_on_same_track_without_becoming_current_while_hidden() -> None:
    world = arena.PixelArenaWorld(family=arena.FAMILY_IDENTITY, seed=62001)
    world._start_encounter(1)
    entity = world._best_visual("enemy")
    assert entity is not None
    source = _persistent_source(world)
    try:
        first = _observe(source)
        first_entity = next(item for item in _pixel_entities(first, "enemy:") if item["entity_id"] == arena.expected_source_entity_id(entity))
        old_track = first_entity["track_id"]
        entity.visible = False
        hidden = _observe(source)
        assert all(item.get("track_id") != old_track for item in hidden["entities"])
        retained = [item for item in hidden["temporal_scene"]["temporarily_lost_tracks"] if item["track_id"] == old_track]
        assert retained and retained[0]["visible"] is False
        entity.visible = True
        returned = _observe(source)
        returned_entity = next(item for item in _pixel_entities(returned, "enemy:") if item["entity_id"] == first_entity["entity_id"])
        assert returned_entity["track_id"] == old_track
        assert returned_entity["visible"] is True
    finally:
        source.close()


def test_second_encounter_reuses_e1_visual_source_id_set_without_copying_private_answers_into_pixels() -> None:
    world = arena.PixelArenaWorld(family=arena.FAMILY_INTERRUPT, seed=61001)
    world._start_encounter(1)
    e1 = {arena.expected_source_entity_id(item) for item in world.entities.values()}
    world.entities.clear()
    world._start_encounter(2)
    e2 = {arena.expected_source_entity_id(item) for item in world.entities.values()}
    assert e2 == e1
    assert world.report()["baseline_visual_source_ids"] == sorted(e1)
    frame = world.rgb_frame()
    assert str(world.seed).encode() not in frame
    assert world.family.encode() not in frame


def test_actual_product_target_is_published_only_after_exact_issue_final_admission_without_oracle() -> None:
    admission_event = {
        "event": "intent_dispatch_admitted",
        "outcome": "semantic_admitted",
        "run_id": "run:test",
        "event_origin": "unique_runtime_plan_runner",
        "semantic_action_request": {
            "semantic_action": "attack",
            "target": {
                "target_identity": "track:test:alpha",
                "entity_id": "enemy:instance_deadbeef",
                "track_id": "track:test:alpha",
                "frame_id": "frame:test:1",
                "position": {"x": 300.0, "y": 120.0},
            },
        },
    }
    candidate = arena._product_action_candidate_from_admission_event(admission_event)
    assert candidate["semantic_action"] == "attack"
    assert candidate["target"]["entity_id"] == "enemy:instance_deadbeef"

    cancelled_event = {
        "event": "controller_event",
        "event_origin": "unique_runtime_plan_runner",
        "controller_event": {
            "event_type": "bounded_verified_action_final_admission",
            "semantic_action": "attack",
            "admitted": False,
        },
    }
    assert arena._bounded_verified_final_admission(cancelled_event) == ("attack", False)

    final_event = {
        "event": "controller_event",
        "run_id": "run:test",
        "event_origin": "unique_runtime_plan_runner",
        "controller_event": {
            "event_type": "bounded_verified_action_final_admission",
            "semantic_action": "attack",
            "admitted": True,
        },
    }
    assert arena._bounded_verified_final_admission(final_event) == ("attack", True)
    contract = arena._finalize_product_action_contract(candidate, final_event, sequence=7)
    assert contract["schema"] == arena.ACTION_CONTRACT_SCHEMA
    assert contract["sequence"] == 7
    assert contract["semantic_action"] == "attack"
    assert contract["target"]["entity_id"] == "enemy:instance_deadbeef"
    assert contract["source_event"] == "bounded_verified_action_final_admission"
    assert contract["authority"] == "actual_product_final_admission_output_only"
    arena.assert_no_oracle_fields(contract)


def test_targeted_physical_attack_uses_actual_product_bound_entity_not_examiner_soft_best(tmp_path: Path) -> None:
    contract_path = tmp_path / "product_action.json"
    world = arena.PixelArenaWorld(
        family=arena.FAMILY_IDENTITY,
        seed=62001,
        action_contract_path=contract_path,
    )
    world._start_encounter(1)
    private_best = world._best_visual("enemy")
    assert private_best is not None
    alternatives = [item for item in world._visible("enemy") if item.slot_id != private_best.slot_id]
    assert alternatives
    selected = sorted(alternatives, key=lambda item: (item.density_rank, item.slot_id))[0]
    _write_product_action_contract(
        contract_path,
        sequence=1,
        semantic_action="attack",
        entity=selected,
    )
    world.key_down("j")
    world.tick(0.016)
    world.key_up("j")
    assert selected.visible is False
    assert private_best.visible is True
    record = next(item for item in world.action_records if item["key"] == "j")
    assert record["effect_applied"] is True
    assert record["reason"] == "exact_product_bound_enemy_removed"
    assert record["product_target_entity_id"] == arena.expected_source_entity_id(selected)
    assert record["target_source_entity_id"] == record["product_target_entity_id"]
    assert record["world_target_matches_product_target"] is True
    assert world.action_contract_match_count == 1
    assert world.action_contract_miss_count == 0


def test_targeted_physical_attack_without_product_contract_fails_closed_instead_of_guessing(tmp_path: Path) -> None:
    world = arena.PixelArenaWorld(
        family=arena.FAMILY_IDENTITY,
        seed=62002,
        action_contract_path=tmp_path / "missing.json",
        target_action_contract_wait_ms=0,
    )
    world._start_encounter(1)
    visible_before = {item.slot_id for item in world._visible("enemy")}
    world.key_down("j")
    world.tick(0.016)
    world.key_up("j")
    visible_after = {item.slot_id for item in world._visible("enemy")}
    assert visible_after == visible_before
    record = next(item for item in world.action_records if item["key"] == "j")
    assert record["effect_applied"] is False
    assert record["reason"] == "product_action_contract_unavailable"
    assert world.action_contract_match_count == 0
    assert world.action_contract_miss_count == 1


def test_world_progression_requires_actual_input_events_not_runtime_step_numbers(tmp_path: Path) -> None:
    contract_path = tmp_path / "product_action.json"
    world = arena.PixelArenaWorld(
        family=arena.FAMILY_INTERRUPT,
        seed=61002,
        action_contract_path=contract_path,
    )
    for _ in range(100):
        world.tick(0.016)
    assert world.encounter_generation == 0
    world.key_down("d")
    for _ in range(6):
        world.tick(0.016)
    world.key_up("d")
    assert world.encounter_generation == 1
    action_sequence = 0
    while world._visible("enemy"):
        target = world._best_visual("enemy")
        assert target is not None
        action_sequence += 1
        _write_product_action_contract(
            contract_path,
            sequence=action_sequence,
            semantic_action="attack",
            entity=target,
        )
        world.key_down("j")
        world.tick(0.016)
        world.key_up("j")
    assert world._visible("loot")
    loot = world._best_visual("loot")
    assert loot is not None
    action_sequence += 1
    _write_product_action_contract(
        contract_path,
        sequence=action_sequence,
        semantic_action="interact",
        entity=loot,
    )
    world.key_down("e")
    world.tick(0.016)
    world.key_up("e")
    assert world.completed_generations == [1]
    world.key_down("d")
    for _ in range(5):
        world.tick(0.016)
    world.key_up("d")
    assert world.danger is True
    world.key_down("space")
    world.key_up("space")
    assert world.danger_cleared is True
    world.key_down("d")
    for _ in range(5):
        world.tick(0.016)
    world.key_up("d")
    assert world.encounter_generation == 2
    assert world.action_contract_miss_count == 0
    assert all(event.get("event") != "runtime_step_advanced_world" for event in world.world_events)


def test_canonical_request_identity_is_random_and_does_not_encode_private_scenario_identity(monkeypatch) -> None:
    class _FakeUuid:
        def __init__(self, value: str) -> None:
            self.hex = value

    # Deliberately force UUID entropy to contain private-looking numeric substrings.
    # Such collisions are valid random identities and must never be treated as
    # evidence that the examiner encoded scenario seed/family truth into run_id.
    values = iter((
        "6100162001abcdef0123456789abcdef",
        "6200161001fedcba9876543210abcdef",
    ))
    monkeypatch.setattr(arena.uuid, "uuid4", lambda: _FakeUuid(next(values)))

    first = arena._request()
    second = arena._request()
    assert first.requested_run_id == "layer6q-pixel-6100162001abcdef"
    assert second.requested_run_id == "layer6q-pixel-6200161001fedcba"
    assert first.requested_run_id != second.requested_run_id
    assert first.source_surface == "layer6q_rendered_pixel_arena_examiner"
    assert second.source_surface == first.source_surface

    # Scenario identity is excluded from the semantic source surface. UUID bytes
    # are intentionally opaque and are not substring-scanned for seed-like text.
    source_surface = first.source_surface.lower()
    for token in ("61001", "62001", "interrupt_heavy", "identity_heavy", "seed", "oracle"):
        assert token not in source_surface
    arena.assert_no_oracle_fields({"requested_run_id": first.requested_run_id, "source_surface": first.source_surface})


def test_rc2_tool_is_examiner_only_and_production_source_has_no_layer6q_branch() -> None:
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.add(str(node.module or ""))
    forbidden_prefixes = (
        "automation_studio.runtime_plan.runner",
        "automation_studio.controller_product",
        "automation_studio.semantic_action_executor",
        "automation_studio.intent_arbiter",
        "automation_studio.intent_dispatch_admission",
    )
    assert not [item for item in imports if item.startswith(forbidden_prefixes)]
    report = arena.architecture_guard_report()
    assert report["tool_calls_canonical_product_service_only"] is True
    assert report["production_source_delta_expected_zero"] is True
    assert report["production_layer6q_branch_hits"] == []
    assert report["saved_blueprint_oracle_free"] is True
    assert report["window_title_oracle_free"] is True
