from __future__ import annotations

import json
from pathlib import Path

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan

BLUEPRINT = Path("examples/intent_arbitration_observatory_wgc_v4332_hotfix9.blueprint_v2.json")
HTML = Path("examples/intent_arbitration_observatory_v4332_hotfix9.html")

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "intent_arbitration_observatory_product_asset",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def test_saved_blueprint_compiles_through_standard_product_compiler() -> None:
    project = load_blueprint_v2(BLUEPRINT)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry(), source_path=BLUEPRINT)
    nodes = {node.id: node for node in plan.nodes}
    assert nodes["scene"].op == "scene_state_source"
    assert nodes["candidates"].op == "declarative_candidate_evaluator"
    assert nodes["arbiter"].op == "intent_arbiter"
    assert nodes["admission"].op == "intent_dispatch_admission"
    assert nodes["mouse_click"].op == "mouse_click"
    assert nodes["fresh_observation"].op == "await_fresh_observation"
    assert nodes["admission"].params["max_issue_source_frame_age_ms"] == 130.0
    assert nodes["admission"].params["max_revalidated_source_frame_age_ms"] == 260.0
    assert nodes["admission"].params["max_scene_observation_age_ms"] == 180.0
    assert nodes["admission"].params["max_target_revalidation_delta_px"] == 2.0
    assert nodes["admission"].params["require_latest_priority_revalidation"] is True


def test_intent_dispatch_nodespec_exposes_fresh_scene_revalidation_policy() -> None:
    spec = default_registry().get("orchestrator.intent_dispatch_admission")
    params = {item.name for item in spec.params}
    assert {
        "max_revalidated_source_frame_age_ms",
        "max_scene_observation_age_ms",
        "max_target_revalidation_delta_px",
        "require_latest_priority_revalidation",
    }.issubset(params)
    assert "fresh_scene_revalidation_grace" in set(spec.capabilities or [])
    assert "latest_priority_revalidation" in set(spec.capabilities or [])
    inputs = {item.name: item.port_type for item in spec.inputs}
    assert inputs["candidate_revalidation_context"] == "declarative_candidate_revalidation_context"


def test_declarative_candidate_nodespec_advertises_anchored_deadline_capability() -> None:
    spec = default_registry().get("orchestrator.declarative_candidate_evaluator")
    assert "anchored_absolute_deadline" in set(spec.capabilities or [])


def test_perception_profile_uses_four_semantic_observers_not_one_observer_per_instance() -> None:
    payload = json.loads(BLUEPRINT.read_text(encoding="utf-8"))
    scene = next(node for node in payload["nodes"] if node["id"] == "scene")
    observers = scene["params"]["perception_profile"]["observers"]
    color_observers = [item for item in observers if item["observer_type"] == "rgb_color_region"]
    assert [item["observer_id"] for item in color_observers] == [
        "normal_targets", "level1_targets", "level2_targets", "level3_targets"
    ]
    assert all(item["params"]["multi_instance"] is True for item in color_observers)
    assert all(item["params"]["component_max_instances"] >= 8 for item in color_observers)
    assert scene["params"]["perception_profile"]["observer_evaluation_mode"] == "all"


def test_candidate_rules_expand_current_entities_and_declare_priority_in_blueprint() -> None:
    payload = json.loads(BLUEPRINT.read_text(encoding="utf-8"))
    candidate_node = next(node for node in payload["nodes"] if node["id"] == "candidates")
    rules = candidate_node["params"]["rules"]
    assert len(rules) == 4
    priorities = {}
    for rule in rules:
        assert rule["for_each"]["path"] == "entities"
        observer_id = rule["for_each"]["where"][1]["expected"]
        priorities[observer_id] = rule["candidate"]["priority"]
        assert rule["candidate"]["retention_policy"] == "target_must_be_present"
        if observer_id == "normal_targets":
            assert "deadline_in_ms" not in rule["candidate"]
        else:
            assert rule["candidate"]["deadline_anchor_path"] == "entity.first_seen_ms"
            assert rule["candidate"]["deadline_anchor_required"] is True
            assert "deadline_in_ms" not in rule["candidate"]
    assert priorities == {
        "normal_targets": 10,
        "level1_targets": 100,
        "level2_targets": 200,
        "level3_targets": 300,
    }
    offsets = {
        rule["for_each"]["where"][1]["expected"]: rule["candidate"].get("deadline_offset_ms", 0)
        for rule in rules
    }
    assert offsets == {
        "normal_targets": 0,
        "level1_targets": 3000,
        "level2_targets": 2600,
        "level3_targets": 2200,
    }


def test_blueprint_delivers_saved_candidate_rules_and_lightweight_wgc_recovery() -> None:
    payload = json.loads(BLUEPRINT.read_text(encoding="utf-8"))
    assert any(
        edge.get("src_node") == "candidates"
        and edge.get("src_port") == "revalidation_context"
        and edge.get("dst_node") == "admission"
        and edge.get("dst_port") == "candidate_revalidation_context"
        for edge in payload["edges"]
    )
    capture = next(
        resource
        for resource in payload["resources"]
        if resource.get("resource_type") == "capture_transport"
        and resource.get("value", {}).get("provider_id") == "native_wgc_gpu_surface"
    )
    settings = capture["value"]["settings"]
    assert settings["liveness_recovery_enabled"] is True
    assert settings["liveness_recovery_min_consecutive_idle_count"] == 3
    assert settings["liveness_recovery_min_stall_ms"] == 1800
    assert settings["liveness_recovery_max_session_restarts"] == 1
    assert settings["liveness_recovery_cooldown_ms"] == 5000
    assert settings["liveness_host_recovery_enabled"] is True
    assert settings["liveness_post_restart_probation_max_success_frames"] == 12
    assert settings["liveness_post_restart_probation_ms"] == 30000
    assert settings["liveness_host_recovery_max_rebuilds"] == 1
    assert settings["liveness_host_recovery_cooldown_ms"] == 5000


def test_html_ground_truth_scores_priority_violations_and_inflight_boundary_separately() -> None:
    source = HTML.read_text(encoding="utf-8")
    assert "automation_studio_intent_arbitration_ground_truth_v0_1" in source
    assert "priority_violations" in source
    assert "anomaly_misses" in source
    assert "inflight_overlaps" in source
    assert "INFLIGHT_GRACE_MS = 140" in source
    assert "highestAlivePriority" in source
    assert "Priority Closure · 50 decisions" in source
    assert "Arbitration Storm · 60 seconds" in source
    assert "navigator.clipboard" in source
    assert "Download JSON" in source
