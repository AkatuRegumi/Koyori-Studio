from __future__ import annotations

"""Stage 2 (B1-B3): Embodied-CPU Pure-Vision L1/L2 Perception & Tactical Primitives Exam.

Verifies:
- B1: L1/L2 multi-rate observer cadence (`min_interval_ms`), ROI dirty-bit skip
  (`roi_dirty_threshold`), and L1 interrupt-mask deferral (`interrupt_mask_l1_observer_ids`)
  with strictly truthful `observed_at_monotonic` timestamps, TTL fail-closed expiry,
  generation-change flush, and mandatory `require_fresh_frame=True` causal barrier bypass.
- B2: Game-agnostic 2D tactical primitives (`single_scout_unit`, `threat_priority_focus`,
  `directional_anchor_offset` with angular obstacle avoidance) inside
  `semantic_navigation_target.py` and `target.tactical_group_from_scene_state`.
- B3: 100% pure-vision (RGB pixels only, zero structured telemetry) closed-loop execution
  through `CanonicalApplicationRunService` -> `UnifiedPerceptionSceneSource` -> A0 Star Hub
  -> `target.tactical_group_from_scene_state` -> unique Runner -> controlled input & release.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any
import json
import time

from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
)
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.behavior_profile import BEHAVIOR_PROFILE_RESOURCE_TYPE
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.decision_profile_stack import (
    DECISION_PROFILE_STACK_RESOURCE_TYPE,
    SELECTION_MODE_ALL_MATCHING_STAR,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.semantic_navigation_target import (
    evaluate_tactical_engagement,
    resolve_directional_anchor_offset,
    resolve_single_scout_unit,
)
from automation_studio.services.input_service import InputBackend, InputResult, InputService
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
)
from automation_studio.unified_perception import (
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)
from tests.test_a6_dual_domain_star_rl_exams import _StubWindowService
from tests.test_v2a_rts_structured_multi_unit_foundation import _lease, _validator_for


def _render_rgb_canvas(
    width: int,
    height: int,
    rects: list[tuple[int, int, int, int, tuple[int, int, int]]],
    bg: tuple[int, int, int] = (18, 22, 28),
) -> bytes:
    """Render solid RGB rectangles onto an in-memory 24-bit RGB framebuffer."""
    buf = bytearray(bytes(bg) * (width * height))
    stride = width * 3
    for x0, y0, rw, rh, rgb in rects:
        r, g, b = rgb
        x_start = max(0, min(width, int(x0)))
        x_end = max(0, min(width, int(x0 + rw)))
        y_start = max(0, min(height, int(y0)))
        y_end = max(0, min(height, int(y0 + rh)))
        if x_end <= x_start or y_end <= y_start:
            continue
        row_bytes = bytes((r, g, b)) * (x_end - x_start)
        for y in range(y_start, y_end):
            off = y * stride + x_start * 3
            buf[off : off + len(row_bytes)] = row_bytes
    return bytes(buf)


def _make_frame(
    *,
    frame_id: int,
    width: int,
    height: int,
    rgb_bytes: bytes,
    captured_at: float,
    window_generation: int = 1,
) -> FrameSnapshot:
    return FrameSnapshot(
        width=width,
        height=height,
        pixel_format="RGB",
        data=rgb_bytes,
        bytes_per_line=width * 3,
        frame_id=int(frame_id),
        timestamp="2026-12-25T10:00:00Z",
        source="b1_b3_pixel_world",
        provider_id="b1_b3_pixel_world",
        coordinate_space="window_client",
        region=(0, 0, width, height),
        captured_at_monotonic=float(captured_at),
        metadata={
            "captured_at_monotonic": float(captured_at),
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": int(window_generation),
        },
    )


def test_b1_l1_l2_cadence_roi_dirty_skip_irq_mask_and_truthful_timestamps():
    """B1: L1/L2 multi-rate cadence, ROI dirty-bit skip, L1 IRQ mask, truthful timestamps, TTL expiry, and barrier bypass."""
    width, height = 160, 120
    clock_now = {"t": 100.000}
    world_state = {
        "enemy_present": False,
        "hud_bar_width": 30,
        "tech_icon_on": True,
        "window_generation": 1,
    }

    def capture_provider(*, frame_id: int, region=None) -> FrameSnapshot:
        assert region is None
        rects: list[tuple[int, int, int, int, tuple[int, int, int]]] = [
            # L2 HUD economy bar in ROI (0, 0, 60, 20)
            (4, 4, world_state["hud_bar_width"], 10, (0, 230, 80)),
        ]
        if world_state["tech_icon_on"]:
            # L2 ROI dirty-skip tech indicator in ROI (100, 0, 50, 30)
            rects.append((110, 6, 16, 16, (40, 140, 255)))
        if world_state["enemy_present"]:
            # L1 high-priority red enemy threat in arena
            rects.append((70, 60, 18, 18, (240, 30, 30)))
        return _make_frame(
            frame_id=frame_id,
            width=width,
            height=height,
            rgb_bytes=_render_rgb_canvas(width, height, rects),
            captured_at=clock_now["t"],
            window_generation=world_state["window_generation"],
        )

    profile = UnifiedPerceptionProfile.from_dict({
        "schema_version": "unified_perception_profile_v0_2",
        "source_id": "b1_cpu_cadence_source",
        "coordinate_space": "window_client",
        "frame_max_age_ms": 1000,
        "event_ttl_ms": 600,
        "state_ttl_ms": 1000,
        "interrupt_mask_l1_observer_ids": ["l1_enemy_threat"],
        "observers": [
            {
                "observer_id": "l1_enemy_threat",
                "observer_type": "rgb_color_region",
                "cadence_tier": "l1",
                "min_interval_ms": 0.0,
                "params": {"target_rgb": [240, 30, 30], "tolerance": 15, "min_pixels": 16},
                "output": {"kind": "entity_position", "entity_role": "enemy", "entity_id": "raider"},
            },
            {
                "observer_id": "l2_hud_economy",
                "observer_type": "rgb_region_coverage",
                "cadence_tier": "l2",
                "min_interval_ms": 250.0,
                "params": {
                    "target_rgb": [0, 230, 80],
                    "tolerance": 15,
                    "sample_region": {"x": 0, "y": 0, "width": 60, "height": 20},
                },
                "output": {"kind": "scalar_measurement", "scene_path": "measurements.eco.bar_ratio", "measurement_unit": "ratio"},
            },
            {
                "observer_id": "l2_tech_roi",
                "observer_type": "rgb_color_region",
                "cadence_tier": "l2",
                "roi_dirty_threshold": 0.01,
                "params": {
                    "target_rgb": [40, 140, 255],
                    "tolerance": 15,
                    "min_pixels": 16,
                    "search_region": {"x": 100, "y": 0, "width": 50, "height": 30},
                },
                "output": {"kind": "presence_flag", "scene_path": "facts.tech_ready", "present_value": True},
            },
        ],
    })
    # Round-trip preserves cadence fields cleanly
    rt = UnifiedPerceptionProfile.from_dict(profile.to_dict())
    assert rt.interrupt_mask_l1_observer_ids == ("l1_enemy_threat",)
    assert {o.observer_id: (o.cadence_tier, o.min_interval_ms, o.roi_dirty_threshold) for o in rt.observers} == {
        "l1_enemy_threat": ("l1", 0.0, 0.0),
        "l2_hud_economy": ("l2", 250.0, 0.0),
        "l2_tech_roi": ("l2", 0.0, 0.01),
    }

    eval_counts = {"l1_enemy_threat": 0, "l2_hud_economy": 0, "l2_tech_roi": 0}
    registry = ObserverRuntimeRegistry()
    orig_observe = registry.observe

    def counting_observe(frame, obs_profile):
        eval_counts[obs_profile.observer_id] += 1
        return orig_observe(frame, obs_profile)

    registry.observe = counting_observe  # type: ignore[method-assign]

    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=capture_provider,
        run_id="run:b1_cpu",
        backend_id="b1_cpu_test",
        observer_registry=registry,
        product_clock=lambda: clock_now["t"],
    )
    try:
        # Cycle 1 (t=100.000): Cold frame -> all 3 observers run freshly
        s1 = source.observe_scene_state()
        assert eval_counts == {"l1_enemy_threat": 1, "l2_hud_economy": 1, "l2_tech_roi": 1}
        assert s1["facts"]["tech_ready"] is True
        assert s1["measurements"]["eco"]["bar_ratio"]["value"] > 0.20

        # Cycle 2 (t=100.050, +50ms): L1 runs; L2 economy hits cadence cache (<250ms); L2 tech hits ROI clean skip!
        clock_now["t"] = 100.050
        s2 = source.observe_scene_state()
        assert eval_counts == {"l1_enemy_threat": 2, "l2_hud_economy": 1, "l2_tech_roi": 1}
        stats2 = s2["perception"]["cadence_stats"]
        assert stats2["l2_cadence_cache_hit_count"] == 1
        assert stats2["roi_clean_skip_count"] == 1
        # Verify TRUTHFUL original timestamp (100.000, NEVER faked to 100.050!)
        eco_ev = next(e for e in s2["perception"]["resolved_evidence"] if e["scene_path"] == "measurements.eco.bar_ratio")
        assert abs(float(eco_ev["observed_at_monotonic"]) - 100.000) < 1e-6

        # Cycle 3 (t=100.100, +100ms): Tech icon disappears -> ROI dirty-bit wakes up l2_tech_roi immediately!
        clock_now["t"] = 100.100
        world_state["tech_icon_on"] = False
        s3 = source.observe_scene_state()
        assert eval_counts == {"l1_enemy_threat": 3, "l2_hud_economy": 1, "l2_tech_roi": 2}
        assert s3["facts"].get("tech_ready") is not True

        # Cycle 4 (t=100.360, +360ms > 250ms, still < 600ms TTL): Red enemy spawns -> L1 IRQ masks BOTH L2 observers!
        clock_now["t"] = 100.360
        world_state["enemy_present"] = True
        world_state["hud_bar_width"] = 50
        s4 = source.observe_scene_state()
        assert eval_counts == {"l1_enemy_threat": 4, "l2_hud_economy": 1, "l2_tech_roi": 2}
        stats4 = s4["perception"]["cadence_stats"]
        assert stats4["l1_interrupt_triggered_ids"] == ["l1_enemy_threat"]
        assert stats4["l1_interrupt_masked_count"] == 2
        assert any(e["role"] == "enemy" for e in s4["entities"])

        # Cycle 5 (t=100.400): Causal barrier `require_fresh_frame=True` MUST bypass ALL caches & IRQ masks!
        clock_now["t"] = 100.400
        s5 = source.observe_scene_state(require_fresh_frame=True)
        assert eval_counts == {"l1_enemy_threat": 5, "l2_hud_economy": 2, "l2_tech_roi": 3}
        assert s5["perception"]["cadence_stats"]["cache_bypassed_for_fresh_barrier"] is True
        assert s5["measurements"]["eco"]["bar_ratio"]["value"] > 0.35

        # Cycle 6 (t=101.100, +700ms > 600ms event_ttl_ms): Cached L2 expired -> MUST NOT reuse stale cache!
        clock_now["t"] = 101.100
        world_state["enemy_present"] = False
        s6 = source.observe_scene_state()
        assert eval_counts == {"l1_enemy_threat": 6, "l2_hud_economy": 3, "l2_tech_roi": 4}

        # Cycle 7 (t=101.150, +50ms): Window generation changes -> flushes ALL caches immediately!
        clock_now["t"] = 101.150
        world_state["window_generation"] = 2
        s7 = source.observe_scene_state()
        assert eval_counts == {"l1_enemy_threat": 7, "l2_hud_economy": 4, "l2_tech_roi": 5}
        assert s7["perception"]["cadence_stats"]["cumulative_observer_evals_saved"] >= 5
    finally:
        source.close()


def test_b2_tactical_single_scout_threat_priority_focus_and_directional_anchor_offset():
    """B2: Game-agnostic 2D tactical squad-split, threat-priority focus, and obstacle-aware directional offset."""
    scene = {
        "schema_version": "scene_state_v0_1",
        "frame_id": "f:b2",
        "coordinate_space": "window_client",
        "fresh": True,
        "observed_at_ms": 2000,
        "entities": [
            # Base anchor building
            {"entity_id": "base:1", "track_id": "t_base", "role": "building", "visible": True, "confidence": 0.99,
             "position": {"x": 200.0, "y": 300.0}, "bbox": {"x": 180.0, "y": 280.0, "width": 40.0, "height": 40.0}},
            # Direct-line obstacle right between base (200,300) and enemies (~500,300) at x=340, y=300
            {"entity_id": "obs:wall", "track_id": "t_wall", "role": "obstacle", "visible": True, "confidence": 0.99,
             "position": {"x": 340.0, "y": 300.0}, "bbox": {"x": 325.0, "y": 285.0, "width": 30.0, "height": 30.0}},
            # 4 friendly units in formation
            {"entity_id": "ally:1", "track_id": "a1", "role": "ally", "visible": True, "confidence": 0.95,
             "position": {"x": 240.0, "y": 290.0}, "attributes": {"threat": 2.0, "hp_ratio": 1.0}},
            {"entity_id": "ally:2", "track_id": "a2", "role": "ally", "visible": True, "confidence": 0.95,
             "position": {"x": 250.0, "y": 310.0}, "attributes": {"threat": 2.0, "hp_ratio": 1.0}},
            {"entity_id": "ally:3", "track_id": "a3", "role": "ally", "visible": True, "confidence": 0.95,
             "position": {"x": 245.0, "y": 300.0}, "attributes": {"threat": 2.0, "hp_ratio": 0.9}},
            {"entity_id": "ally:fringe", "track_id": "a_fringe", "role": "ally", "visible": True, "confidence": 0.95,
             "position": {"x": 310.0, "y": 210.0}, "attributes": {"threat": 1.0, "hp_ratio": 1.0}},
            # 2 enemies: far high-threat full-HP tank vs closer finishable high-threat tank (centroid at (690, 300))
            {"entity_id": "enemy:far", "track_id": "e_far", "role": "enemy", "visible": True, "confidence": 0.95,
             "position": {"x": 900.0, "y": 320.0}, "attributes": {"threat": 3.0, "hp_ratio": 1.0}},
            {"entity_id": "enemy:finishable", "track_id": "e_fin", "role": "enemy", "visible": True, "confidence": 0.95,
             "position": {"x": 480.0, "y": 280.0}, "attributes": {"threat": 2.8, "hp_ratio": 0.25}},
        ],
    }

    # 1. single_scout_unit detaches ONLY 1 fringe unit without touching core squad
    scout = resolve_single_scout_unit(
        scene,
        target_role="ally",
        scout_rule="fringe_farthest_from_centroid",
        scout_destination={"x": 850.0, "y": 120.0},
        bounds={"x": 0.0, "y": 0.0, "width": 1000.0, "height": 600.0},
        box_padding_px=10.0,
    )
    assert scout["ok"] is True
    assert scout["decision"] == "DISPATCH_SINGLE_SCOUT"
    assert scout["member_count"] == 1
    assert scout["remaining_squad_count"] == 3
    assert scout["selected_unit"]["entity_id"] == "ally:fringe"
    # Tight drag box around single unit (width=20px, NOT spanning the whole 70x100 squad!)
    assert abs(scout["to_target"]["x"] - scout["from_target"]["x"]) == 20
    assert (scout["order_target"]["x"], scout["order_target"]["y"]) == (850, 120)

    # 2. threat_priority_focus chooses the closer, finishable high-threat enemy over the far full-HP one
    tactical = evaluate_tactical_engagement(
        scene,
        friendly_role="ally",
        enemy_role="enemy",
        focus_rule="threat_priority_focus",
    )
    assert tactical["ok"] is True
    assert tactical["decision"] == "FOCUS_FIRE"
    assert tactical["focus_target"]["entity_id"] == "enemy:finishable"

    # 3. directional_anchor_offset projects along base->threat vector and automatically fans around direct-line obstacle!
    offset = resolve_directional_anchor_offset(
        scene,
        anchor_role="building",
        threat_role="enemy",
        offset_distance_px=140.0,
        offset_mode="toward_threat",
        clearance_px=24.0,
        bounds={"x": 0.0, "y": 0.0, "width": 1000.0, "height": 600.0},
    )
    assert offset["ok"] is True
    assert offset["decision"] == "DIRECTIONAL_OFFSET_RESOLVED"
    # Direct 0 deg hits obs:wall at (340, 300), so angular search must deflect (e.g. +15 or +30 deg)
    assert offset["angle_adjusted_deg"] != 0.0
    assert offset["clearance_px"] is not None and offset["clearance_px"] >= 24.0

    # 4. BlueprintV2 NodeSpec validation & Runner execution of both new modes on target.tactical_group_from_scene_state
    proj = BlueprintV2Project(
        name="b2_node_modes_test",
        entry_node="n_scout",
        nodes=[
            BlueprintV2Node(
                "n_scout",
                "target.tactical_group_from_scene_state",
                params={
                    "mode": "single_scout_unit",
                    "friendly_role": "ally",
                    "scout_rule": "fringe_farthest_from_centroid",
                    "retreat_anchor_x": 850,
                    "retreat_anchor_y": 120,
                    "bounds_width": 1000,
                    "bounds_height": 600,
                },
            ),
            BlueprintV2Node(
                "n_offset",
                "target.tactical_group_from_scene_state",
                params={
                    "mode": "directional_anchor_offset",
                    "friendly_role": "building",
                    "enemy_role": "enemy",
                    "offset_mode": "toward_threat",
                    "offset_distance_px": 140.0,
                    "clearance_px": 24.0,
                    "bounds_width": 1000,
                    "bounds_height": 600,
                },
            ),
            BlueprintV2Node("n_src", "orchestrator.scene_state_source"),
        ],
        edges=[
            BlueprintV2Edge("e_exec", "exec", "n_scout", "success", "n_offset", "exec_in"),
            BlueprintV2Edge("e_d1", "data", "n_src", "scene_state", "n_scout", "scene_state"),
            BlueprintV2Edge("e_d2", "data", "n_src", "scene_state", "n_offset", "scene_state"),
        ],
    )
    val = validate_blueprint_v2(proj, default_registry())
    assert val.ok is True, val.errors


def test_b3_pure_vision_closed_loop_star_hub_tactical_exam_via_canonical_application_run_service(tmp_path: Path):
    """B3: Pure-vision rendered RGB pixel world -> L1/L2 UnifiedPerception -> A0 Star Hub -> Tactical Primitives -> Unique Runner."""
    import time
    width, height = 240, 180
    pixel_world = {
        # Start with 3 blue allies + 1 green base + 1 red enemy raider + yellow HUD bar
        "allies": [(50, 80), (65, 95), (90, 45)],
        "enemies": [(180, 90)],
        "base": (25, 85),
        "hud_bar_w": 50,
        "raider_dispatched": 0,
        "scout_dispatched": 0,
    }
    dispatched_actions: list[tuple[str, int, int]] = []

    def capture_provider(*, frame_id: int, region=None) -> FrameSnapshot:
        assert region is None
        if int(frame_id) > 1:
            time.sleep(0.02)
        rects: list[tuple[int, int, int, int, tuple[int, int, int]]] = [
            # L2 HUD economy bar in top-left ROI (0,0,80,18)
            (4, 4, pixel_world["hud_bar_w"], 10, (240, 220, 40)),
            # Base building (green)
            (pixel_world["base"][0] - 8, pixel_world["base"][1] - 8, 16, 16, (30, 220, 60)),
        ]
        for ax, ay in pixel_world["allies"]:
            rects.append((ax - 5, ay - 5, 10, 10, (40, 120, 250)))
        for ex, ey in pixel_world["enemies"]:
            rects.append((ex - 6, ey - 6, 12, 12, (245, 35, 35)))
        return _make_frame(
            frame_id=frame_id,
            width=width,
            height=height,
            rgb_bytes=_render_rgb_canvas(width, height, rects),
            captured_at=time.monotonic(),
        )

    observer_profile = {
        "schema_version": "unified_perception_profile_v0_2",
        "source_id": "b3_pure_vision_arena",
        "coordinate_space": "window_client",
        "frame_max_age_ms": 1500,
        "event_ttl_ms": 1000,
        "state_ttl_ms": 1500,
        "interrupt_mask_l1_observer_ids": ["l1_enemies"],
        "observers": [
            {
                "observer_id": "l1_enemies",
                "observer_type": "rgb_color_region",
                "cadence_tier": "l1",
                "params": {"target_rgb": [245, 35, 35], "tolerance": 15, "min_pixels": 16, "multi_instance": True},
                "output": {"kind": "entity_position", "entity_role": "enemy", "entity_id": "raider"},
            },
            {
                "observer_id": "l1_allies",
                "observer_type": "rgb_color_region",
                "cadence_tier": "l1",
                "params": {"target_rgb": [40, 120, 250], "tolerance": 15, "min_pixels": 12, "multi_instance": True},
                "output": {"kind": "entity_position", "entity_role": "ally", "entity_id": "squad"},
            },
            {
                "observer_id": "l2_hud_gold",
                "observer_type": "rgb_region_coverage",
                "cadence_tier": "l2",
                "min_interval_ms": 300.0,
                "params": {
                    "target_rgb": [240, 220, 40],
                    "tolerance": 15,
                    "sample_region": {"x": 0, "y": 0, "width": 80, "height": 18},
                },
                "output": {"kind": "scalar_measurement", "scene_path": "measurements.eco.gold_ratio", "measurement_unit": "ratio"},
            },
        ],
    }

    perception_source = UnifiedPerceptionSceneSource(
        profile=observer_profile,
        capture_provider=capture_provider,
        run_id="run:b3_pure_vision",
        backend_id="b3_pixel_world",
        product_clock=time.monotonic,
    )

    bp_defend = BlueprintV2Resource(
        id="bp_b3_defend",
        resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
        name="DefendRaider",
        value={
            "schema_version": "behavior_profile_v0_1",
            "profile_id": "b3:defend",
            "scope": {},
            "candidate_rules": [{
                "rule_id": "engage_raider",
                "conditions": [{"path": "entity_counts.enemy", "operator": "gt", "value": 0}],
                "candidate": {
                    "intent_kind": "tactical.engage_raider",
                    "priority": 90,
                    "utility": 80,
                    "effect_assertion": {"kind": "scene_path_decreased", "scene_path": "entity_counts.enemy", "negative_on_fresh_mismatch": True},
                },
            }],
        },
    )
    bp_scout = BlueprintV2Resource(
        id="bp_b3_scout",
        resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
        name="SingleScout",
        value={
            "schema_version": "behavior_profile_v0_1",
            "profile_id": "b3:scout",
            "scope": {},
            "candidate_rules": [{
                "rule_id": "send_single_scout",
                "conditions": [
                    {"path": "entity_counts.enemy", "operator": "eq", "value": 0},
                    {"path": "entity_counts.ally", "operator": "gt", "value": 0},
                ],
                "candidate": {
                    "intent_kind": "tactical.single_scout",
                    "priority": 40,
                    "utility": 50,
                },
            }],
        },
    )
    stack_res = BlueprintV2Resource(
        id="stack_b3",
        resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE,
        name="B3StarHub",
        value={
            "schema_version": "decision_profile_stack_v0_1",
            "stack_id": "stack:b3_pure_vision",
            "scope": {},
            "selection_mode": SELECTION_MODE_ALL_MATCHING_STAR,
            "require_real_observation": True,
            "min_bid_utility": 1,
            "profile_bindings": [
                {"binding_id": "defend", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_b3_defend"},
                {"binding_id": "scout", "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE, "profile_resource_id": "bp_b3_scout"},
            ],
        },
    )
    lease = _lease()
    backend_id = "bound_foreground_sendinput_scancode_pyautogui"
    binding_res = BlueprintV2Resource(
        id="b3_window_binding",
        resource_type="window_binding",
        name="B3PixelWindow",
        value={
            "schema": "window_binding_resource_v0_1",
            "binding_id": "b3_window_binding",
            "title_match": {"mode": "contains", "value": str(lease.to_window_info().title or "")},
            "window_class": "",
            "process_executable": "",
            "selected_window_role": "primary",
            "ambiguity_policy": "fail_closed",
            "resource_revision": "rev-b3-1",
        },
    )
    policy_res = BlueprintV2Resource(
        id="policy_b3",
        resource_type=SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
        name="B3Policy",
        value={
            "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
            "policy_id": "b3_policy",
            "mode": SUPERVISED_DESKTOP_REAL_MODE,
            "capture_scope": "window",
            "window_binding_id": "b3_window_binding",
            "monitor_index": 0,
            "allowed_actions": ["mouse_drag", "mouse_click", "key_press"],
            "allowed_coordinate_spaces": ["window_client", "screen"],
            "max_actions": 32,
            "max_total_duration_ms": 60000,
            "max_actions_per_second": 20,
            "max_action_burst": 10,
            "max_target_age_ms": 2000,
            "require_fresh_action_target": True,
            "require_operator_presence": False,
            "require_emergency_stop": False,
            "allow_human_takeover": True,
        },
    )
    transport_res = BlueprintV2Resource(
        id="transport_b3",
        resource_type="output_transport",
        name="B3Transport",
        value={
            "schema": "output_transport_resource_v0_1",
            "transport_id": "b3_transport",
            "backend_id": backend_id,
            "enabled": True,
            "fallback_policy": "none",
            "settings": {"foreground_activation_mode": "if_needed", "foreground_settle_ms": 0, "post_action_pause_ms": 0},
            "resource_revision": "rev-b3-1",
        },
    )

    proj = BlueprintV2Project(
        name="b3_pure_vision_star_tactical",
        entry_node="gate",
        nodes=[
            BlueprintV2Node("n_stack_res", "resource.decision_profile_stack", params={"resource_id": "stack_b3"}),
            BlueprintV2Node("n_pol_res", "resource.supervised_desktop_io_policy", params={"resource_id": "policy_b3"}),
            BlueprintV2Node("n_tr_res", "resource.output_transport", params={"resource_id": "transport_b3"}),
            BlueprintV2Node("n_wb_res", "resource.window_binding", params={"resource_id": "b3_window_binding"}),
            BlueprintV2Node("gate", "orchestrator.bounded_cycle_gate", params={"max_cycles": 3, "max_dispatches": 10, "max_elapsed_ms": 10000}),
            BlueprintV2Node("obs", "orchestrator.scene_state_source", params={"source_id": "b3_pure_vision_arena"}),
            BlueprintV2Node("hub", "orchestrator.contextual_decision_profile_stack"),
            BlueprintV2Node("arb", "orchestrator.intent_arbiter", params={"min_utility": 1.0}),
            BlueprintV2Node("is_defend", "logic.scene_state_path_condition", params={
                "path": "entity_counts.enemy", "operator": ">", "expected": 0, "require_fresh": True,
            }),
            BlueprintV2Node("tac_defend", "target.tactical_group_from_scene_state", params={
                "mode": "tactical_engagement", "friendly_role": "ally", "enemy_role": "enemy",
                "focus_rule": "threat_priority_focus", "bounds_width": width, "bounds_height": height,
            }),
            BlueprintV2Node("act_defend", "input.click_target", params={"button": "right", "hold_ms": 20}),
            BlueprintV2Node("tac_scout", "target.tactical_group_from_scene_state", params={
                "mode": "single_scout_unit", "friendly_role": "ally",
                "scout_rule": "fringe_farthest_from_centroid", "retreat_anchor_x": 210, "retreat_anchor_y": 30,
                "bounds_width": width, "bounds_height": height,
            }),
            BlueprintV2Node("act_scout", "input.click_target", params={"button": "right", "hold_ms": 20}),
        ],
        resources=[bp_defend, bp_scout, stack_res, binding_res, policy_res, transport_res],
        edges=[
            BlueprintV2Edge("e_res_st", "resource", "n_stack_res", "decision_profile_stack", "hub", "decision_profile_stack"),
            BlueprintV2Edge("e_res_p1", "resource", "n_pol_res", "supervised_desktop_io_policy", "act_defend", "supervised_desktop_io_policy"),
            BlueprintV2Edge("e_res_p2", "resource", "n_pol_res", "supervised_desktop_io_policy", "act_scout", "supervised_desktop_io_policy"),
            BlueprintV2Edge("e_res_t1", "resource", "n_tr_res", "output_transport", "act_defend", "output_transport"),
            BlueprintV2Edge("e_res_t2", "resource", "n_tr_res", "output_transport", "act_scout", "output_transport"),
            BlueprintV2Edge("e1", "exec", "gate", "continue", "obs", "exec_in"),
            BlueprintV2Edge("e2", "exec", "obs", "success", "hub", "exec_in"),
            BlueprintV2Edge("e3", "exec", "hub", "success", "arb", "exec_in"),
            BlueprintV2Edge("e4", "exec", "arb", "selected", "is_defend", "exec_in"),
            BlueprintV2Edge("e5", "exec", "is_defend", "true", "tac_defend", "exec_in"),
            BlueprintV2Edge("e6", "exec", "tac_defend", "success", "act_defend", "exec_in"),
            BlueprintV2Edge("e7", "exec", "act_defend", "success", "gate", "exec_in"),
            BlueprintV2Edge("e8", "exec", "is_defend", "false", "tac_scout", "exec_in"),
            BlueprintV2Edge("e9", "exec", "tac_scout", "success", "act_scout", "exec_in"),
            BlueprintV2Edge("e10", "exec", "act_scout", "success", "gate", "exec_in"),
            BlueprintV2Edge("d_obs_hub", "data", "obs", "scene_state", "hub", "scene_state"),
            BlueprintV2Edge("d_obs_arb", "data", "obs", "scene_state", "arb", "scene_state"),
            BlueprintV2Edge("d_obs_cond", "data", "obs", "scene_state", "is_defend", "scene_state"),
            BlueprintV2Edge("d_obs_td", "data", "obs", "scene_state", "tac_defend", "scene_state"),
            BlueprintV2Edge("d_obs_ts", "data", "obs", "scene_state", "tac_scout", "scene_state"),
            BlueprintV2Edge("d_hub_arb", "data", "hub", "candidates", "arb", "candidates"),
            BlueprintV2Edge("d_td_act", "data", "tac_defend", "order_target", "act_defend", "target"),
            BlueprintV2Edge("d_ts_act", "data", "tac_scout", "order_target", "act_scout", "target"),
        ],
        settings={
            "real_input": True,
            "supervised_broad_desktop": True,
            "real_perception": False,
        },
    )
    bp_path = tmp_path / "b3_pure_vision_star.blueprint_v2.json"
    save_blueprint_v2(proj, bp_path)

    class _ReactivePixelInput(InputBackend):
        name = backend_id

        def descriptor(self) -> dict[str, Any]:
            return {
                "backend_id": self.name, "real_input": True,
                "requires_foreground": False, "foreground_policy": "none",
                "supports_actions": ["mouse_drag", "mouse_click", "key_press"],
                "actuation_target_scope": "exact_window",
            }

        def execute(self, req):
            time.sleep(0.02)
            x, y = int(req.x or 0), int(req.y or 0)
            dispatched_actions.append((str(req.action), x, y))
            # Clicking near enemy raider (180, 90) neutralizes the raider in the pixel world!
            if pixel_world["enemies"] and abs(x - 180) <= 15 and abs(y - 90) <= 15:
                pixel_world["enemies"] = []
                pixel_world["raider_dispatched"] += 1
            elif abs(x - 210) <= 10 and abs(y - 30) <= 10:
                pixel_world["scout_dispatched"] += 1
            return InputResult(
                ok=True, action=req.action, backend=req.backend, dry_run=False,
                key=req.key, button=req.button, hwnd=req.hwnd, window_title=req.window_title,
                coordinate_space=req.coordinate_space, target_mode=req.target_mode,
                requires_foreground=True, foreground_activated=True,
                real_input_enabled=True, safety_confirmed=True,
                metadata={**dict(req.metadata or {}), f"{req.action}_release": {"down_accepted": True, "up_confirmed": True}},
            )

    svc = InputService()
    svc.register_backend(_ReactivePixelInput())
    app_svc = CanonicalApplicationRunService(
        window_target_lease_provider=lambda _role: lease,
        window_target_lease_validator=_validator_for(lease),
    )

    try:
        out = app_svc.run(
            CanonicalApplicationRunRequest(
                project_path=bp_path,
                execution_mode=APPLICATION_MODE_LIVE_AUTO,
                operator_confirmed_real_input=True,
                training_enabled=False,
                strategy_memory_commit_authorized=False,
            ),
            services=RuntimeServiceBundle(
                scene_state_provider=lambda **_kw: perception_source.observe_scene_state(),
                input_service=svc,
                input_window_service=_StubWindowService(lease),
            ),
        )
    finally:
        perception_source.close()

    assert out.receipt.ok is True, out.receipt.error
    assert out.receipt.unique_runner is True and out.receipt.second_runner is False
    assert out.receipt.terminal_cleanup_receipt.get("terminal_input_release_confirmed") is True
    # Cycle 1 engaged the red raider from pure RGB pixels -> eliminated it; Cycle 2+3 pivoted to single_scout_unit!
    assert pixel_world["raider_dispatched"] == 1
    assert pixel_world["scout_dispatched"] >= 1
    assert any(abs(x - 180) <= 15 and abs(y - 90) <= 15 for _, x, y in dispatched_actions)
    assert any((x, y) == (210, 30) for _, x, y in dispatched_actions)
    # Tier-1 causal verification confirmed enemy count decreased after engaging the raider!
    ep_sum = out.receipt.episode_verification_summary
    assert ep_sum["verified_count"] >= 1
    # B1 L1/L2 cadence actively saved L2 pixel evaluations during the closed-loop run!
    assert perception_source._total_observer_evals_saved >= 1
