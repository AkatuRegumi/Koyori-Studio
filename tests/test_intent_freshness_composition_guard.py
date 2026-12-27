from __future__ import annotations

import copy
from pathlib import Path

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.intent_freshness_composition import (
    INTENT_FRESHNESS_COMPOSITION_CONTRACT,
    validate_intent_freshness_composition,
)
from automation_studio.nodes.builtin import default_registry

PROJECT = Path("examples/intent_arbitration_observatory_wgc_v4332_hotfix9.blueprint_v2.json")

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "intent_freshness_composition_guard",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def test_formal_intent_observatory_satisfies_same_scene_and_post_action_freshness_lineage() -> None:
    project = load_blueprint_v2(PROJECT)
    issues = validate_intent_freshness_composition(project, default_registry())
    assert issues == ()
    assert "post_action_freshness_lineage" in INTENT_FRESHNESS_COMPOSITION_CONTRACT


def test_guard_rejects_revision_from_a_different_source() -> None:
    project = load_blueprint_v2(PROJECT)
    broken = copy.deepcopy(project)
    edge = next(item for item in broken.edges if item.id == "d_arbiter_revision_admission")
    edge.src_node = "candidates"
    edge.src_port = "scene_fresh"
    report = validate_blueprint_v2(broken, default_registry(), source_path=PROJECT)
    assert any("INTENT_ADMISSION_ARBITRATION_REVISION_LINEAGE_REQUIRED" in item for item in report.errors)


def test_guard_rejects_input_that_bypasses_fresh_observation_barrier() -> None:
    project = load_blueprint_v2(PROJECT)
    broken = copy.deepcopy(project)
    broken.edges = [
        edge for edge in broken.edges
        if edge.id not in {"e_click_barrier", "d_click_receipt_barrier"}
    ]
    report = validate_blueprint_v2(broken, default_registry(), source_path=PROJECT)
    assert any("INTENT_POST_ACTION_BARRIER_REQUIRED" in item for item in report.errors)


def test_guard_does_not_apply_to_unrelated_input_blueprints() -> None:
    project = load_blueprint_v2(
        Path("examples/control_observatory_spatial_stress_60s_wgc_observation_barrier_v4332_hotfix9.blueprint_v2.json")
    )
    assert validate_intent_freshness_composition(project, default_registry()) == ()
