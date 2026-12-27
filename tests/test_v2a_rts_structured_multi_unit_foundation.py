"""V2-A Foundation Tests: Batch Structured RTS Perception, Multi-Unit Targeting/Drag-Box, and Release-Safe Drag/Right-Click."""
from __future__ import annotations

import json
from pathlib import Path
import time

import pytest

import automation_studio.services.input_service as input_module
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
)
from automation_studio.semantic_navigation_target import (
    SemanticNavigationTargetQuery,
    evaluate_tactical_engagement,
    resolve_entity_group_selection,
    resolve_semantic_navigation_target,
)
from automation_studio.services.input_service import (
    InputRequest,
    InputService,
    TargetedWin32MessageInputBackend,
)
from automation_studio.structured_state_provider import OBSERVER_TYPE, SNAPSHOT_SCHEMA
from automation_studio.unified_perception import (
    DeclarativeObserverProfile,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)
from tests.test_s6_1a_input_release_truth_reproduction import TARGETED_BACKEND, _WindowService, _lease, _validator_for


def _write_snapshot(path: Path, *, sequence: int, allies: list[dict], enemies: list[dict], cash: float, power_output: float, power_drain: float, under_attack: bool, low_power: bool, hwnd: int = 4242, size: tuple[int, int] = (1280, 720)) -> None:
    payload = {
        "schema": SNAPSHOT_SCHEMA,
        "provider_id": "rts.structured.fixture",
        "provider_version": "1.0",
        "generation": 1,
        "sequence": sequence,
        "produced_at_unix_ms": time.time() * 1000.0,
        "valid_for_ms": 2000,
        "coordinate_space": "window_client",
        "window_hwnd": hwnd,
        "capture_region": [0, 0, size[0], size[1]],
        "content_size": [size[0], size[1]],
        "units": {
            "friendly": allies,
            "enemy": enemies,
        },
        "economy": {
            "cash": cash,
            "power_output": power_output,
            "power_drain": power_drain,
        },
        "alerts": {
            "under_attack": under_attack,
            "low_power": low_power,
        },
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _rts_profile(state_path: Path, *, authoritative_absence: bool = True) -> UnifiedPerceptionProfile:
    base = {
        "path": str(state_path),
        "provider_id": "rts.structured.fixture",
        "provider_version": "1.0",
        "coordinate_space": "window_client",
        "max_age_ms": 2000,
    }
    entity_common = {
        **base,
        "x_path": "x",
        "y_path": "y",
        "id_path": "id",
        "confidence_path": "confidence",
        "width_path": "w",
        "height_path": "h",
        "class_label_path": "unit_type",
        "attributes_paths": {
            "hp_ratio": "hp_ratio",
            "threat": "threat",
            "unit_type": "unit_type",
            "selected": "selected",
        },
        "max_entities": 128,
        "authoritative_absence_when_empty": authoritative_absence,
    }
    observers = [
        DeclarativeObserverProfile.from_dict({
            "observer_id": "rts_friendly_units",
            "observer_type": OBSERVER_TYPE,
            "params": {**entity_common, "entities_path": "units.friendly"},
            "output": {"kind": "entity_position", "entity_role": "ally", "entity_id": "ally"},
        }),
        DeclarativeObserverProfile.from_dict({
            "observer_id": "rts_enemy_units",
            "observer_type": OBSERVER_TYPE,
            "params": {**entity_common, "entities_path": "units.enemy"},
            "output": {"kind": "entity_position", "entity_role": "enemy", "entity_id": "enemy"},
        }),
        DeclarativeObserverProfile.from_dict({
            "observer_id": "rts_cash",
            "observer_type": OBSERVER_TYPE,
            "params": {**base, "value_path": "economy.cash"},
            "output": {"kind": "scalar_measurement", "scene_path": "measurements.economy.cash", "measurement_unit": "credits"},
        }),
        DeclarativeObserverProfile.from_dict({
            "observer_id": "rts_power_output",
            "observer_type": OBSERVER_TYPE,
            "params": {**base, "value_path": "economy.power_output"},
            "output": {"kind": "scalar_measurement", "scene_path": "measurements.economy.power_output", "measurement_unit": "mw"},
        }),
        DeclarativeObserverProfile.from_dict({
            "observer_id": "rts_power_drain",
            "observer_type": OBSERVER_TYPE,
            "params": {**base, "value_path": "economy.power_drain"},
            "output": {"kind": "scalar_measurement", "scene_path": "measurements.economy.power_drain", "measurement_unit": "mw"},
        }),
        DeclarativeObserverProfile.from_dict({
            "observer_id": "rts_under_attack",
            "observer_type": OBSERVER_TYPE,
            "params": {**base, "value_path": "alerts.under_attack"},
            "output": {"kind": "presence_flag", "scene_path": "facts.under_attack"},
        }),
        DeclarativeObserverProfile.from_dict({
            "observer_id": "rts_low_power",
            "observer_type": OBSERVER_TYPE,
            "params": {**base, "value_path": "alerts.low_power"},
            "output": {"kind": "presence_flag", "scene_path": "facts.low_power"},
        }),
    ]
    return UnifiedPerceptionProfile.from_dict({
        "profile_id": "v2a_rts_structured_profile",
        "source_id": "v2a_rts_source",
        "coordinate_space": "window_client",
        "event_ttl_ms": 2000,
        "observers": [
            {
                "observer_id": obs.observer_id,
                "observer_type": obs.observer_type,
                "params": dict(obs.params),
                "output": obs.output.to_dict(),
            }
            for obs in observers
        ],
    })


def test_v2a_batch_structured_entities_metrics_flags_and_stable_track_continuity(tmp_path, monkeypatch):
    """One structured snapshot projects batch friendly/enemy units + metrics + flags into SceneState with zero capture."""
    import automation_studio.unified_perception as perception
    monkeypatch.setattr(perception, "CaptureBackendV2Session", lambda *a, **k: pytest.fail("Capture should not be constructed"))

    state_path = tmp_path / "rts_state.json"
    allies_1 = [
        {"id": f"a{i}", "x": 200 + i * 24, "y": 300 + (i % 3) * 20, "w": 22, "h": 22, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.9, "threat": 4.0, "selected": False}
        for i in range(6)
    ]
    enemies_1 = [
        {"id": "e_rifle", "x": 540, "y": 310, "w": 14, "h": 14, "confidence": 1.0, "unit_type": "rifle", "hp_ratio": 1.0, "threat": 1.0, "selected": False},
        {"id": "e_arty", "x": 580, "y": 295, "w": 26, "h": 26, "confidence": 1.0, "unit_type": "artillery", "hp_ratio": 0.85, "threat": 9.5, "selected": False},
        {"id": "e_tank_low", "x": 600, "y": 340, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.2, "threat": 5.0, "selected": False},
    ]
    _write_snapshot(state_path, sequence=1, allies=allies_1, enemies=enemies_1, cash=2450.0, power_output=200.0, power_drain=140.0, under_attack=True, low_power=False)

    session = UnifiedPerceptionSceneSource(
        profile=_rts_profile(state_path),
        run_id="v2a-batch-run",
        capture_provider=None,
        temporal_scene_profile={"enabled": True, "loss_tolerance_frames": 2},
    )
    try:
        scene1 = session.observe_scene_state()
        assert scene1["fresh"] is True
        assert scene1["frame_id"] == ""
        assert scene1["measurements"]["economy"]["cash"]["value"] == 2450.0
        assert scene1["measurements"]["economy"]["power_output"]["value"] == 200.0
        assert scene1["measurements"]["economy"]["power_drain"]["value"] == 140.0
        assert scene1["facts"]["under_attack"] is True
        assert scene1["facts"]["low_power"] is False

        ally_entities_1 = [e for e in scene1["entities"] if e["role"] == "ally"]
        enemy_entities_1 = [e for e in scene1["entities"] if e["role"] == "enemy"]
        assert len(ally_entities_1) == 6
        assert len(enemy_entities_1) == 3

        arty1 = next(e for e in enemy_entities_1 if e["entity_id"] == "enemy:e_arty")
        assert arty1["class_label"] == "artillery"
        assert arty1["attributes"]["threat"] == 9.5
        assert arty1["attributes"]["hp_ratio"] == 0.85
        assert arty1["bbox"]["width"] == 26

        # Cycle 2: two crossing enemies swap positions within association radius; stable actor IDs preserve track_id!
        # Also flip under_attack -> False and clear enemies to [] on Cycle 3 to verify authoritative_absence.
        enemies_2 = [
            {**enemies_1[0], "x": 580, "y": 295},
            {**enemies_1[1], "x": 540, "y": 310, "hp_ratio": 0.55},
            {**enemies_1[2], "x": 610, "y": 345, "hp_ratio": 0.15},
        ]
        _write_snapshot(state_path, sequence=2, allies=allies_1, enemies=enemies_2, cash=2100.0, power_output=200.0, power_drain=220.0, under_attack=False, low_power=True)
        scene2 = session.observe_scene_state()
        assert scene2["measurements"]["economy"]["cash"]["value"] == 2100.0
        assert scene2["facts"]["under_attack"] is False
        assert scene2["facts"]["low_power"] is True

        arty2 = next(e for e in scene2["entities"] if e["entity_id"] == "enemy:e_arty")
        rifle2 = next(e for e in scene2["entities"] if e["entity_id"] == "enemy:e_rifle")
        rifle1 = next(e for e in enemy_entities_1 if e["entity_id"] == "enemy:e_rifle")
        assert arty2["track_id"] == arty1["track_id"]
        assert rifle2["track_id"] == rifle1["track_id"]
        assert arty2["attributes"]["hp_ratio"] == 0.55

        # Cycle 3: all enemies eliminated -> authoritative absence observed.
        _write_snapshot(state_path, sequence=3, allies=allies_1, enemies=[], cash=2600.0, power_output=200.0, power_drain=140.0, under_attack=False, low_power=False)
        scene3 = session.observe_scene_state()
        assert [e for e in scene3["entities"] if e["role"] == "enemy"] == []
        assert scene3["observations"]["rts_enemy_units"]["authoritative_absence"] is True
        assert scene3["entity_counts"]["ally"] == len(allies_1)
        assert scene3["entity_counts"]["enemy"] == 0
    finally:
        session.close()


def test_v2a_batch_structured_fail_closed_guards(tmp_path):
    """Duplicate entity IDs, oversized lists, and non-bool presence flags must fail closed."""
    state_path = tmp_path / "bad_rts_state.json"
    dup_enemies = [
        {"id": "dup_1", "x": 100, "y": 100, "confidence": 1.0, "unit_type": "tank", "hp_ratio": 1.0, "threat": 2.0},
        {"id": "dup_1", "x": 150, "y": 150, "confidence": 1.0, "unit_type": "tank", "hp_ratio": 1.0, "threat": 2.0},
    ]
    _write_snapshot(state_path, sequence=1, allies=[], enemies=dup_enemies, cash=500.0, power_output=100.0, power_drain=50.0, under_attack="yes", low_power=False)  # type: ignore[arg-type]

    session = UnifiedPerceptionSceneSource(profile=_rts_profile(state_path), run_id="v2a-bad-run", capture_provider=None)
    try:
        scene = session.observe_scene_state()
        assert [e for e in scene["entities"] if e["role"] == "enemy"] == []
        assert "duplicate_entity_id" in scene["observations"]["rts_enemy_units"]["reason"]
        assert "presence_flag_must_be_boolean" in scene["observations"]["rts_under_attack"]["reason"]
        assert "under_attack" not in scene["facts"]
        assert scene["measurements"]["economy"]["cash"]["value"] == 500.0
    finally:
        session.close()


def test_v2a_multi_unit_threat_lowest_hp_cluster_drag_box_and_tactical_engagement(tmp_path):
    """Verify highest_threat, lowest_hp, clustered drag-box selection, wounded retreat, squad retreat, and focus fire."""
    state_path = tmp_path / "tactics_state.json"
    bounds = {"x": 0.0, "y": 0.0, "width": 1280.0, "height": 720.0}

    # Main friendly squad near (240, 320) + 1 faraway stray scout at (1100, 620).
    allies = [
        {"id": "t1", "x": 220, "y": 300, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.95, "threat": 4.0},
        {"id": "t2", "x": 250, "y": 310, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.90, "threat": 4.0},
        {"id": "t3", "x": 235, "y": 340, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.85, "threat": 4.0},
        {"id": "t4", "x": 265, "y": 335, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.88, "threat": 4.0},
        {"id": "scout_far", "x": 1100, "y": 620, "w": 16, "h": 16, "confidence": 1.0, "unit_type": "scout", "hp_ratio": 1.0, "threat": 1.0},
    ]
    enemies = [
        {"id": "e_rifle", "x": 450, "y": 320, "w": 14, "h": 14, "confidence": 1.0, "unit_type": "rifle", "hp_ratio": 1.0, "threat": 1.0},
        {"id": "e_arty", "x": 700, "y": 280, "w": 28, "h": 28, "confidence": 1.0, "unit_type": "artillery", "hp_ratio": 0.70, "threat": 9.5},
        {"id": "e_tank_low", "x": 580, "y": 350, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.18, "threat": 5.0},
    ]
    _write_snapshot(state_path, sequence=1, allies=allies, enemies=enemies, cash=1800.0, power_output=200.0, power_drain=120.0, under_attack=True, low_power=False)

    session = UnifiedPerceptionSceneSource(
        profile=_rts_profile(state_path),
        run_id="v2a-tactics",
        capture_provider=None,
        temporal_scene_profile={"enabled": True, "loss_tolerance_frames": 2},
    )
    try:
        scene = session.observe_scene_state()

        # 1. highest_threat works WITHOUT single player.position and picks artillery over nearer rifleman.
        res_threat = resolve_semantic_navigation_target(
            scene,
            SemanticNavigationTargetQuery(target_role="enemy", selection_rule="highest_threat"),
        )
        assert res_threat.ok is True
        assert res_threat.selected["entity_id"] == "enemy:e_arty"
        assert res_threat.selected["threat"] == 9.5

        # 2. lowest_hp picks wounded heavy_tank (0.18).
        res_hp = resolve_semantic_navigation_target(
            scene,
            SemanticNavigationTargetQuery(target_role="enemy", selection_rule="lowest_hp"),
        )
        assert res_hp.ok is True
        assert res_hp.selected["entity_id"] == "enemy:e_tank_low"
        assert res_hp.selected["hp_ratio"] == pytest.approx(0.18)

        # 3. entity_selector matches class_label / unit_type cleanly.
        res_sel = resolve_semantic_navigation_target(
            scene,
            SemanticNavigationTargetQuery(target_role="ally", entity_selector="scout", selection_rule="unique"),
        )
        assert res_sel.ok is True
        assert res_sel.selected["entity_id"] == "ally:scout_far"

        # 4. Clustered drag-box selects ONLY the 4-tank cluster and excludes the faraway scout!
        group = resolve_entity_group_selection(
            scene,
            target_role="ally",
            max_cluster_radius_px=120.0,
            bounds=bounds,
            box_padding_px=12.0,
        )
        assert group["ok"] is True
        assert group["member_count"] == 4
        assert group["execution_authority"] is False
        assert group["input_authority"] is False
        assert group["from_target"]["x"] < 220 and group["to_target"]["x"] > 265 and group["to_target"]["x"] < 400

        # 5. Healthy engagement -> FOCUS_FIRE on artillery via clustered drag-box + right-click.
        plan_focus = evaluate_tactical_engagement(
            scene,
            friendly_role="ally",
            enemy_role="enemy",
            focus_rule="highest_threat",
            max_cluster_radius_px=120.0,
            bounds=bounds,
        )
        assert plan_focus["ok"] is True
        assert plan_focus["decision"] == "FOCUS_FIRE"
        assert plan_focus["selection_group"]["member_count"] == 4
        assert plan_focus["focus_target"]["entity_id"] == "enemy:e_arty"
        assert plan_focus["order_button"] == "right"
        assert plan_focus["order_target"]["x"] == 700 and plan_focus["order_target"]["y"] == 280

        # 6. Critically wounded tank triggers RETREAT_WOUNDED selecting ONLY the damaged tank!
        allies_wounded = [dict(a) for a in allies]
        allies_wounded[0]["hp_ratio"] = 0.20
        _write_snapshot(state_path, sequence=2, allies=allies_wounded, enemies=enemies, cash=1800.0, power_output=200.0, power_drain=120.0, under_attack=True, low_power=False)
        scene_wounded = session.observe_scene_state()
        plan_kite = evaluate_tactical_engagement(
            scene_wounded,
            retreat_anchor={"x": 80.0, "y": 320.0},
            retreat_hp_ratio=0.35,
            max_cluster_radius_px=120.0,
            bounds=bounds,
        )
        assert plan_kite["ok"] is True
        assert plan_kite["decision"] == "RETREAT_WOUNDED"
        assert plan_kite["selection_group"]["member_count"] == 1
        assert plan_kite["selection_group"]["members"][0]["entity_id"] == "ally:t1"
        assert plan_kite["order_target"]["x"] == 80 and plan_kite["order_target"]["y"] == 320

        # 7. Outnumbered squad triggers RETREAT_SQUAD pulling the whole squad back!
        overwhelming_enemies = [
            {"id": f"heavy_{i}", "x": 650 + i * 20, "y": 300, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "mammoth", "hp_ratio": 1.0, "threat": 10.0}
            for i in range(6)
        ]
        _write_snapshot(state_path, sequence=3, allies=allies[:2], enemies=overwhelming_enemies, cash=1800.0, power_output=200.0, power_drain=120.0, under_attack=True, low_power=False)
        scene_outnumbered = session.observe_scene_state()
        plan_retreat = evaluate_tactical_engagement(
            scene_outnumbered,
            retreat_power_ratio=0.65,
            retreat_distance_px=150.0,
            bounds=bounds,
        )
        assert plan_retreat["ok"] is True
        assert plan_retreat["decision"] == "RETREAT_SQUAD"
        assert plan_retreat["selection_group"]["member_count"] == 2
        assert plan_retreat["order_target"]["x"] < plan_retreat["selection_group"]["centroid"]["x"]
    finally:
        session.close()


def test_v2a_unique_runner_executes_drag_box_then_right_click_with_confirmed_release_truth(tmp_path, monkeypatch):
    """Canonical Saved Blueprint -> Compiler -> Unique Runner executes drag_target + right-click with release truth."""
    sent_messages: list[tuple[int, int, int]] = []
    backend = TargetedWin32MessageInputBackend(user32=object(), sleep_fn=lambda _s: None)
    monkeypatch.setattr(backend, "_is_window", lambda _u, _h: True)
    monkeypatch.setattr(backend, "_foreground_hwnd", lambda _u: 4242)
    monkeypatch.setattr(backend, "_cursor_position", lambda _u: (0, 0))
    monkeypatch.setattr(backend, "_mouse_target", lambda _u, hwnd, x, y: (int(hwnd), int(x), int(y)))

    def _record_send(_u, *, hwnd, message, wparam, lparam, timeout_ms, trace):
        del hwnd, wparam, timeout_ms
        x = lparam & 0xFFFF
        y = (lparam >> 16) & 0xFFFF
        sent_messages.append((int(message), int(x), int(y)))
        trace.append({"message": int(message), "delivery_acknowledged": True})

    monkeypatch.setattr(backend, "_send", _record_send)
    input_service = InputService()
    input_service.register_backend(backend)

    lease = _lease()
    from dataclasses import replace as dc_replace
    lease = dc_replace(
        lease,
        client_rect={"left": 0, "top": 0, "right": 1280, "bottom": 720},
        window_rect={"left": 0, "top": 0, "right": 1280, "bottom": 720},
    )

    # Build a canonical Saved Blueprint executing target.point -> drag_target (left box-select) -> click_target (right focus-fire)
    bp = BlueprintV2Project(
        name="v2a_rts_box_select_and_focus_fire",
        entry_node="pt_from",
        settings={"real_input": True, "dry_run": False},
        nodes=[
            BlueprintV2Node(
                id="pt_from",
                spec="target.point",
                title="Drag start",
                params={"x": 196, "y": 276, "coordinate_space": "window_client", "source_label": "drag_from"},
            ),
            BlueprintV2Node(
                id="pt_to",
                spec="target.point",
                title="Drag end",
                params={"x": 289, "y": 364, "coordinate_space": "window_client", "source_label": "drag_to"},
            ),
            BlueprintV2Node(
                id="pt_enemy",
                spec="target.point",
                title="Priority enemy",
                params={"x": 700, "y": 280, "coordinate_space": "window_client", "source_label": "enemy_arty"},
            ),
            BlueprintV2Node(
                id="drag_select",
                spec="input.drag_target",
                title="Box select squad",
                params={"button": "left", "duration_ms": 20},
            ),
            BlueprintV2Node(
                id="focus_fire",
                spec="input.click_target",
                title="Right-click priority enemy",
                params={"button": "right", "duration": 0.0, "hold_ms": 0},
            ),
            BlueprintV2Node(
                id="out_transport",
                spec="resource.output_transport",
                title="Transport",
                params={"resource_id": "v2a_transport"},
            ),
            BlueprintV2Node(
                id="input_policy",
                spec="resource.supervised_desktop_io_policy",
                title="Supervised IO Policy",
                params={"resource_id": "v2a_input_policy"},
            ),
            BlueprintV2Node(
                id="wb_node",
                spec="resource.window_binding",
                title="Window Binding",
                params={"resource_id": "v2a_window_binding"},
            ),
        ],
        edges=[
            BlueprintV2Edge(id="e1", kind="exec", src_node="pt_from", src_port="success", dst_node="pt_to", dst_port="exec_in"),
            BlueprintV2Edge(id="e2", kind="exec", src_node="pt_to", src_port="success", dst_node="pt_enemy", dst_port="exec_in"),
            BlueprintV2Edge(id="e3", kind="exec", src_node="pt_enemy", src_port="success", dst_node="drag_select", dst_port="exec_in"),
            BlueprintV2Edge(id="e4", kind="exec", src_node="drag_select", src_port="success", dst_node="focus_fire", dst_port="exec_in"),
            BlueprintV2Edge(id="d_from", kind="data", src_node="pt_from", src_port="target", dst_node="drag_select", dst_port="from_target"),
            BlueprintV2Edge(id="d_to", kind="data", src_node="pt_to", src_port="target", dst_node="drag_select", dst_port="to_target"),
            BlueprintV2Edge(id="d_enemy", kind="data", src_node="pt_enemy", src_port="target", dst_node="focus_fire", dst_port="target"),
            BlueprintV2Edge(id="r_t1", kind="resource", src_node="out_transport", src_port="output_transport", dst_node="drag_select", dst_port="output_transport"),
            BlueprintV2Edge(id="r_t2", kind="resource", src_node="out_transport", src_port="output_transport", dst_node="focus_fire", dst_port="output_transport"),
            BlueprintV2Edge(id="r_p1", kind="resource", src_node="input_policy", src_port="supervised_desktop_io_policy", dst_node="drag_select", dst_port="supervised_desktop_io_policy"),
            BlueprintV2Edge(id="r_p2", kind="resource", src_node="input_policy", src_port="supervised_desktop_io_policy", dst_node="focus_fire", dst_port="supervised_desktop_io_policy"),
        ],
        resources=[
            BlueprintV2Resource(
                id="v2a_transport",
                resource_type="output_transport",
                name="Targeted Transport",
                value={
                    "schema": "output_transport_resource_v0_1",
                    "transport_id": "transport:v2a:targeted",
                    "backend_id": TARGETED_BACKEND,
                    "enabled": True,
                    "fallback_policy": "none",
                    "settings": {"message_timeout_ms": 250},
                    "resource_revision": "rev-v2a-1",
                },
            ),
            BlueprintV2Resource(
                id="v2a_window_binding",
                resource_type="window_binding",
                name="V2-A Window Binding",
                value={
                    "schema": "window_binding_resource_v0_1",
                    "binding_id": "v2a_window_binding",
                    "title_match": {"mode": "contains", "value": "S6.1a"},
                    "window_class": "",
                    "process_executable": "s6_1a.exe",
                    "selected_window_role": "primary",
                    "ambiguity_policy": "fail_closed",
                    "resource_revision": "rev-v2a-wb-1",
                },
            ),
            BlueprintV2Resource(
                id="v2a_input_policy",
                resource_type=SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
                name="Bounded RTS micro policy",
                value={
                    "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
                    "policy_id": "policy:v2a:rts_micro",
                    "mode": SUPERVISED_DESKTOP_REAL_MODE,
                    "capture_scope": "window",
                    "window_binding_id": "v2a_window_binding",
                    "monitor_index": 0,
                    "allowed_actions": ["mouse_drag", "mouse_click"],
                    "allowed_coordinate_spaces": ["window_client"],
                    "max_actions": 4,
                    "max_total_duration_ms": 5000,
                    "max_actions_per_second": 20,
                    "max_action_burst": 4,
                    "max_target_age_ms": 5000,
                    "require_fresh_action_target": False,
                    "require_operator_presence": False,
                    "require_emergency_stop": False,
                    "allow_human_takeover": True,
                },
            ),
        ],
    )
    bp_path = tmp_path / "v2a_rts_micro.blueprint_v2.json"
    save_blueprint_v2(bp, bp_path)

    compiled = compile_saved_blueprint_product(bp_path)
    assert any(n.op == "drag_target" for n in compiled.plan.nodes)
    assert any(n.op == "click_target" for n in compiled.plan.nodes)

    app_service = CanonicalApplicationRunService(
        window_target_lease_provider=lambda role: lease if role in {"primary", lease.profile_id} else None,
        window_target_lease_validator=_validator_for(lease),
    )
    class _V2AWindowService(_WindowService):
        def list_windows(self, **_kwargs):
            return [lease.to_window_info()]

        def get_window(self, hwnd: int):
            return lease.to_window_info() if int(hwnd) == int(lease.resolved_hwnd) else None

    outcome = app_service.run(
        CanonicalApplicationRunRequest(
            project_path=bp_path,
            execution_mode=APPLICATION_MODE_LIVE_AUTO,
            operator_confirmed_real_input=True,
        ),
        services=RuntimeServiceBundle(
            input_service=input_service,
            input_window_service=_V2AWindowService(),
        ),
    )
    assert outcome.unique_runner is True and outcome.second_runner is False
    assert outcome.receipt.ok is True, outcome.receipt.error
    assert outcome.result is not None and outcome.result.ok is True

    # Verify exact drag-select -> right-click focus-fire Win32 sequence and confirmed release evidence!
    assert [m[0] for m in sent_messages] == [
        input_module._WM_LBUTTONDOWN,
        input_module._WM_MOUSEMOVE,
        input_module._WM_LBUTTONUP,
        input_module._WM_RBUTTONDOWN,
        input_module._WM_RBUTTONUP,
    ]
    assert sent_messages[0][1:] == (196, 276)
    assert sent_messages[2][1:] == (289, 364)
    assert sent_messages[3][1:] == (700, 280)
    assert outcome.result.input_results["drag_select"]["metadata"]["mouse_drag_release"] == {
        "down_accepted": True,
        "up_confirmed": True,
    }
    assert outcome.result.input_results["focus_fire"]["metadata"]["mouse_click_release"] == {
        "down_accepted": True,
        "up_confirmed": True,
    }


def test_v2a_mouse_drag_guarantees_button_up_release_on_mid_drag_fault_and_interrupt(monkeypatch):
    """If mouse move fails or preemption interrupts mid-drag, TargetedWin32MessageInputBackend MUST still release mouse up."""
    messages: list[int] = []
    backend = TargetedWin32MessageInputBackend(user32=object(), sleep_fn=lambda _s: None)
    monkeypatch.setattr(backend, "_is_window", lambda _u, _h: True)
    monkeypatch.setattr(backend, "_foreground_hwnd", lambda _u: 4242)
    monkeypatch.setattr(backend, "_cursor_position", lambda _u: (0, 0))
    monkeypatch.setattr(backend, "_mouse_target", lambda _u, hwnd, x, y: (int(hwnd), int(x), int(y)))

    def _fault_on_move(_u, *, hwnd, message, wparam, lparam, timeout_ms, trace):
        del hwnd, wparam, lparam, timeout_ms
        messages.append(int(message))
        trace.append({"message": int(message), "delivery_acknowledged": message != input_module._WM_MOUSEMOVE})
        if message == input_module._WM_MOUSEMOVE:
            raise TimeoutError("V2A_SYNTHETIC_MOVE_FAULT")

    monkeypatch.setattr(backend, "_send", _fault_on_move)
    res = backend.execute(
        InputRequest(
            action="mouse_drag",
            backend=TARGETED_BACKEND,
            button="left",
            x=100,
            y=100,
            hwnd=4242,
            target_mode="v2a_isolated",
            coordinate_space="window_client",
            metadata={
                "to_xy": {"x": 300, "y": 300, "coordinate_space": "window_client"},
                "duration_ms": 50,
                "window_info": {"hwnd": 4242, "client_rect": {"left": 0, "top": 0, "right": 1280, "bottom": 720}},
            },
            safety_confirmed=True,
            real_input_enabled=True,
            requires_foreground=False,
        )
    )
    assert res.ok is False
    assert messages == [input_module._WM_LBUTTONDOWN, input_module._WM_MOUSEMOVE, input_module._WM_LBUTTONUP]
    assert res.metadata["mouse_drag_release"] == {"down_accepted": True, "up_confirmed": True}


def test_v2a_50_entity_rts_hotpath_latency_benchmark(tmp_path):
    """Benchmark 30 cycles of 50-entity batch structured observation + temporal tracking + tactical engagement."""
    state_path = tmp_path / "bench_50.json"
    allies = [
        {"id": f"ally_{i}", "x": 180 + (i % 5) * 28, "y": 220 + (i // 5) * 28, "w": 22, "h": 22, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.9, "threat": 4.0}
        for i in range(25)
    ]
    enemies = [
        {"id": f"enemy_{i}", "x": 760 + (i % 5) * 28, "y": 220 + (i // 5) * 28, "w": 22, "h": 22, "confidence": 1.0, "unit_type": "artillery" if i == 0 else "tank", "hp_ratio": 0.85, "threat": 9.0 if i == 0 else 3.5}
        for i in range(25)
    ]
    session = UnifiedPerceptionSceneSource(
        profile=_rts_profile(state_path),
        run_id="v2a-bench-50",
        capture_provider=None,
        temporal_scene_profile={"enabled": True, "loss_tolerance_frames": 2},
    )
    tactical_ms: list[float] = []
    full_cycle_ms: list[float] = []
    try:
        for seq in range(1, 31):
            for a in allies:
                a["x"] += 1
            for e in enemies:
                e["x"] -= 1
            _write_snapshot(state_path, sequence=seq, allies=allies, enemies=enemies, cash=2000.0 + seq * 10, power_output=300.0, power_drain=200.0, under_attack=True, low_power=False)
            t0 = time.perf_counter()
            scene = session.observe_scene_state()
            t1 = time.perf_counter()
            plan = evaluate_tactical_engagement(
                scene,
                friendly_role="ally",
                enemy_role="enemy",
                focus_rule="highest_threat",
                bounds={"x": 0.0, "y": 0.0, "width": 1280.0, "height": 720.0},
            )
            t2 = time.perf_counter()
            assert len(scene["entities"]) == 50
            assert plan["ok"] is True and plan["decision"] == "FOCUS_FIRE"
            assert plan["focus_target"]["entity_id"] == "enemy:enemy_0"
            tactical_ms.append((t2 - t1) * 1000.0)
            full_cycle_ms.append((t2 - t0) * 1000.0)
    finally:
        session.close()

    tactical_sorted = sorted(tactical_ms)
    full_sorted = sorted(full_cycle_ms)
    p50_tactical = tactical_sorted[len(tactical_sorted) // 2]
    p95_tactical = tactical_sorted[int(len(tactical_sorted) * 0.95)]
    p50_full = full_sorted[len(full_sorted) // 2]
    p95_full = full_sorted[int(len(full_sorted) * 0.95)]
    print(f"[V2-A 50-entity benchmark] tactical_p50={p50_tactical:.3f}ms tactical_p95={p95_tactical:.3f}ms full_cycle_p50={p50_full:.3f}ms full_cycle_p95={p95_full:.3f}ms")
    assert p95_tactical < 50.0, f"tactical decision too slow: p95={p95_tactical:.3f}ms"


def test_v2a_zero_hardcoded_coord_blueprint_scene_to_tactical_drag_and_right_click(tmp_path, monkeypatch):
    """End-to-end Blueprint v2 with ZERO hardcoded coordinates:
    orchestrator.scene_state_source (structured_state_file)
      -> target.tactical_group_from_scene_state
      -> input.drag_target (left)
      -> input.click_target (right)
    through Compiler + Unique Runner + require_fresh_action_target=True!
    """
    state_path = tmp_path / "live_rts_state.json"
    allies = [
        {"id": "t1", "x": 220, "y": 300, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.95, "threat": 4.0},
        {"id": "t2", "x": 250, "y": 310, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.90, "threat": 4.0},
        {"id": "t3", "x": 235, "y": 340, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.85, "threat": 4.0},
        {"id": "t4", "x": 265, "y": 335, "w": 24, "h": 24, "confidence": 1.0, "unit_type": "heavy_tank", "hp_ratio": 0.88, "threat": 4.0},
        {"id": "scout_far", "x": 1100, "y": 620, "w": 16, "h": 16, "confidence": 1.0, "unit_type": "scout", "hp_ratio": 1.0, "threat": 1.0},
    ]
    enemies = [
        {"id": "e_rifle", "x": 450, "y": 320, "w": 14, "h": 14, "confidence": 1.0, "unit_type": "rifle", "hp_ratio": 1.0, "threat": 1.0},
        {"id": "e_arty", "x": 700, "y": 280, "w": 28, "h": 28, "confidence": 1.0, "unit_type": "artillery", "hp_ratio": 0.70, "threat": 9.5},
    ]
    _write_snapshot(
        state_path, sequence=1, allies=allies, enemies=enemies,
        cash=2400.0, power_output=200.0, power_drain=120.0, under_attack=True, low_power=False,
    )

    sent_messages: list[tuple[int, int, int]] = []
    backend = TargetedWin32MessageInputBackend(user32=object(), sleep_fn=lambda _s: None)
    monkeypatch.setattr(backend, "_is_window", lambda _u, _h: True)
    monkeypatch.setattr(backend, "_foreground_hwnd", lambda _u: 4242)
    monkeypatch.setattr(backend, "_cursor_position", lambda _u: (0, 0))
    monkeypatch.setattr(backend, "_mouse_target", lambda _u, hwnd, x, y: (int(hwnd), int(x), int(y)))

    def _record_send(_u, *, hwnd, message, wparam, lparam, timeout_ms, trace):
        del hwnd, wparam, timeout_ms
        sent_messages.append((int(message), int(lparam & 0xFFFF), int((lparam >> 16) & 0xFFFF)))
        trace.append({"message": int(message), "delivery_acknowledged": True})

    monkeypatch.setattr(backend, "_send", _record_send)
    input_service = InputService()
    input_service.register_backend(backend)

    from dataclasses import replace as dc_replace
    lease = dc_replace(
        _lease(),
        client_rect={"left": 0, "top": 0, "right": 1280, "bottom": 720},
        window_rect={"left": 0, "top": 0, "right": 1280, "bottom": 720},
    )

    class _V2AWindowService(_WindowService):
        def list_windows(self, **_kwargs):
            return [lease.to_window_info()]

        def get_window(self, hwnd: int):
            return lease.to_window_info() if int(hwnd) == int(lease.resolved_hwnd) else None

    rts_profile = _rts_profile(state_path).to_dict()
    bp = BlueprintV2Project(
        name="v2a_autonomous_tactical_rts_blueprint",
        entry_node="observe_rts",
        settings={"real_input": True, "dry_run": False},
        nodes=[
            BlueprintV2Node(
                id="observe_rts",
                spec="orchestrator.scene_state_source",
                title="Observe structured RTS state",
                params={
                    "source_id": "v2a_rts_source",
                    "required_fresh": True,
                    "perception_profile": rts_profile,
                    "evidence_resolution_profile": {
                        "profile_id": "v2a_er",
                        "required_coordinate_space": "window_client",
                        "max_evidence_age_ms": 2000,
                    },
                    "temporal_scene_profile": {"enabled": True, "loss_tolerance_frames": 2},
                },
            ),
            BlueprintV2Node(
                id="tactical_targets",
                spec="target.tactical_group_from_scene_state",
                title="Resolve clustered squad drag-box + highest-threat focus target",
                params={
                    "mode": "tactical_engagement",
                    "friendly_role": "ally",
                    "enemy_role": "enemy",
                    "focus_rule": "highest_threat",
                    "max_cluster_radius_px": 120.0,
                    "box_padding_px": 12.0,
                    "bounds_x": 0,
                    "bounds_y": 0,
                    "bounds_width": 1280,
                    "bounds_height": 720,
                    "require_fresh": True,
                },
            ),
            BlueprintV2Node(
                id="drag_select",
                spec="input.drag_target",
                title="Left drag-box friendly squad",
                params={"button": "left", "duration_ms": 20},
            ),
            BlueprintV2Node(
                id="focus_fire",
                spec="input.click_target",
                title="Right-click priority enemy",
                params={"button": "right", "duration": 0.0, "hold_ms": 0},
            ),
            BlueprintV2Node(id="out_transport", spec="resource.output_transport", title="Transport", params={"resource_id": "v2a_transport"}),
            BlueprintV2Node(id="input_policy", spec="resource.supervised_desktop_io_policy", title="Policy", params={"resource_id": "v2a_input_policy"}),
            BlueprintV2Node(id="wb_node", spec="resource.window_binding", title="Window Binding", params={"resource_id": "v2a_window_binding"}),
        ],
        edges=[
            BlueprintV2Edge(id="e1", kind="exec", src_node="observe_rts", src_port="success", dst_node="tactical_targets", dst_port="exec_in"),
            BlueprintV2Edge(id="e2", kind="exec", src_node="tactical_targets", src_port="success", dst_node="drag_select", dst_port="exec_in"),
            BlueprintV2Edge(id="e3", kind="exec", src_node="drag_select", src_port="success", dst_node="focus_fire", dst_port="exec_in"),
            BlueprintV2Edge(id="d_scene", kind="data", src_node="observe_rts", src_port="scene_state", dst_node="tactical_targets", dst_port="scene_state"),
            BlueprintV2Edge(id="d_from", kind="data", src_node="tactical_targets", src_port="from_target", dst_node="drag_select", dst_port="from_target"),
            BlueprintV2Edge(id="d_to", kind="data", src_node="tactical_targets", src_port="to_target", dst_node="drag_select", dst_port="to_target"),
            BlueprintV2Edge(id="d_order", kind="data", src_node="tactical_targets", src_port="order_target", dst_node="focus_fire", dst_port="target"),
            BlueprintV2Edge(id="r_t1", kind="resource", src_node="out_transport", src_port="output_transport", dst_node="drag_select", dst_port="output_transport"),
            BlueprintV2Edge(id="r_t2", kind="resource", src_node="out_transport", src_port="output_transport", dst_node="focus_fire", dst_port="output_transport"),
            BlueprintV2Edge(id="r_p1", kind="resource", src_node="input_policy", src_port="supervised_desktop_io_policy", dst_node="drag_select", dst_port="supervised_desktop_io_policy"),
            BlueprintV2Edge(id="r_p2", kind="resource", src_node="input_policy", src_port="supervised_desktop_io_policy", dst_node="focus_fire", dst_port="supervised_desktop_io_policy"),
        ],
        resources=[
            BlueprintV2Resource(
                id="v2a_transport",
                resource_type="output_transport",
                name="Targeted Transport",
                value={
                    "schema": "output_transport_resource_v0_1",
                    "transport_id": "transport:v2a:auto_rts",
                    "backend_id": TARGETED_BACKEND,
                    "enabled": True,
                    "fallback_policy": "none",
                    "settings": {"message_timeout_ms": 250},
                    "resource_revision": "rev-v2a-auto-1",
                },
            ),
            BlueprintV2Resource(
                id="v2a_window_binding",
                resource_type="window_binding",
                name="V2-A Window Binding",
                value={
                    "schema": "window_binding_resource_v0_1",
                    "binding_id": "v2a_window_binding",
                    "title_match": {"mode": "contains", "value": "S6.1a"},
                    "window_class": "",
                    "process_executable": "s6_1a.exe",
                    "selected_window_role": "primary",
                    "ambiguity_policy": "fail_closed",
                    "resource_revision": "rev-v2a-wb-auto-1",
                },
            ),
            BlueprintV2Resource(
                id="v2a_input_policy",
                resource_type=SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
                name="Fresh RTS micro policy",
                value={
                    "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
                    "policy_id": "policy:v2a:auto_rts_micro",
                    "mode": SUPERVISED_DESKTOP_REAL_MODE,
                    "capture_scope": "window",
                    "window_binding_id": "v2a_window_binding",
                    "monitor_index": 0,
                    "allowed_actions": ["mouse_drag", "mouse_click"],
                    "allowed_coordinate_spaces": ["window_client"],
                    "max_actions": 4,
                    "max_total_duration_ms": 5000,
                    "max_actions_per_second": 20,
                    "max_action_burst": 4,
                    "max_target_age_ms": 2000,
                    "require_fresh_action_target": True,
                    "require_operator_presence": False,
                    "require_emergency_stop": False,
                    "allow_human_takeover": True,
                },
            ),
        ],
    )
    bp_path = tmp_path / "v2a_auto_rts.blueprint_v2.json"
    save_blueprint_v2(bp, bp_path)

    app_service = CanonicalApplicationRunService(
        window_target_lease_provider=lambda role: lease if role in {"primary", lease.profile_id} else None,
        window_target_lease_validator=_validator_for(lease),
    )
    outcome = app_service.run(
        CanonicalApplicationRunRequest(
            project_path=bp_path,
            execution_mode=APPLICATION_MODE_LIVE_AUTO,
            operator_confirmed_real_input=True,
        ),
        services=RuntimeServiceBundle(
            input_service=input_service,
            input_window_service=_V2AWindowService(),
        ),
    )
    assert outcome.unique_runner is True and outcome.second_runner is False
    assert outcome.receipt.ok is True, outcome.receipt.error
    assert outcome.result is not None and outcome.result.ok is True

    tactical_out = outcome.result.data_outputs["tactical_targets"]
    assert tactical_out["decision"] == "FOCUS_FIRE"
    assert tactical_out["member_count"] == 4
    # Exact Win32 sequence computed autonomously by Runner from live structured JSON (zero hardcoded coords!)
    assert [m[0] for m in sent_messages] == [
        input_module._WM_LBUTTONDOWN,
        input_module._WM_MOUSEMOVE,
        input_module._WM_LBUTTONUP,
        input_module._WM_RBUTTONDOWN,
        input_module._WM_RBUTTONUP,
    ]
    # Drag box wraps the 4-tank cluster (x in [208..277], y in [288..352] padded by 12px -> [196..289], [276..364])
    assert 190 <= sent_messages[0][1] <= 210 and 270 <= sent_messages[0][2] <= 290
    assert 275 <= sent_messages[2][1] <= 300 and 350 <= sent_messages[2][2] <= 375
    # Right-click lands on high-threat enemy artillery (700, 280), NOT the nearer rifleman (450, 320)!
    assert sent_messages[3][1:] == (700, 280)
    assert outcome.result.input_results["drag_select"]["metadata"]["mouse_drag_release"] == {"down_accepted": True, "up_confirmed": True}
    assert outcome.result.input_results["focus_fire"]["metadata"]["mouse_click_release"] == {"down_accepted": True, "up_confirmed": True}
