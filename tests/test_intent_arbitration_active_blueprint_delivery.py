from __future__ import annotations

import json
from pathlib import Path

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "examples" / "intent_arbitration_observatory_wgc_v4332_hotfix9.blueprint_v2.json"
ACTIVE = ROOT / "INTENT_ARBITRATION_OBSERVATORY_WGC_DISPATCH_ISSUED_FINAL_ADMISSION_V4332_HOTFIX9.blueprint_v2.json"

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "intent_arbitration_active_blueprint_delivery",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _compiled_admission(path: Path):
    project = load_blueprint_v2(path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry(), source_path=path)
    return next(node for node in plan.nodes if node.id == "admission")


def test_active_validation_alias_is_byte_identical_to_canonical_saved_blueprint() -> None:
    assert ACTIVE.read_bytes() == CANONICAL.read_bytes()


def test_active_validation_alias_compiles_required_revalidation_policy() -> None:
    node = _compiled_admission(ACTIVE)
    assert node.params["max_issue_source_frame_age_ms"] == 130.0
    assert node.params["max_revalidated_source_frame_age_ms"] == 260.0
    assert node.params["max_scene_observation_age_ms"] == 180.0
    assert node.params["max_target_revalidation_delta_px"] == 2.0


def test_asset_revision_identifies_the_policy_delivery_boundary() -> None:
    payload = json.loads(ACTIVE.read_text(encoding="utf-8"))
    metadata = payload["metadata"]
    assert metadata["fresh_scene_revalidation_policy_revision"] == "fresh_scene_revalidation_liveness_v0_1"
    assert metadata["active_validation_asset_alias"] == ACTIVE.name
