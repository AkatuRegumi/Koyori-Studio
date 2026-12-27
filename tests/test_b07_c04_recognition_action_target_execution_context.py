from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_authoring_query import (
    query_blueprint_authoring_capabilities,
)
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_COMPILE,
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
    EXECUTION_CONTEXT_SELF_CHECK,
    default_registry,
    runtime_plan_execution_context_requirements,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import RuntimeProbeResult


_C04_SPEC = "target.from_recognition"


class _RecognitionProbeExecutor:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, node, plan) -> RuntimeProbeResult:
        self.calls.append(str(node.op))
        recognition = {
            "schema_version": "recognition_result_v1",
            "schema": "recognition_result_v0",
            "result_type": "template_match",
            "evidence_origin": "real_capture",
            "ok": True,
            "matched": True,
            "hit": True,
            "score": 0.99,
            "threshold": 0.80,
            "center": {"x": 120, "y": 80},
            "box": {
                "x": 100,
                "y": 60,
                "width": 40,
                "height": 40,
                "left": 100,
                "top": 60,
                "right": 140,
                "bottom": 100,
                "center_x": 120,
                "center_y": 80,
            },
            "coordinate_space": "screen",
            "source_node": str(node.id),
            "source_port": "result",
            "op": str(node.op),
            "track_id": "track:c04-target",
            "entity_id": "entity:c04-target",
            "metadata": {
                "evidence_origin": "real_capture",
                "frame_manifest": {
                    "frame_id": "frame:c04:1",
                    "captured_at_monotonic": 10.0,
                    "materialization_id": "capture:c04:1",
                    "source_generation": 7,
                    "backend_generation": 3,
                    "device_generation": 2,
                    "window_generation": 5,
                    "coordinate_space": "screen",
                },
            },
        }
        return RuntimeProbeResult(
            ok=True,
            matched=True,
            detail="C04 recognition source",
            recognition_result=recognition,
        )


def _c04_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 C04 Recognition To ActionTarget Proof",
        entry_node="start",
        nodes=[
            BlueprintV2Node(id="start", spec="core.start"),
            BlueprintV2Node(
                id="template_ref",
                spec="resource.template_image",
                params={
                    "path": "c04-template.png",
                    "name": "c04-template",
                    "threshold": 0.80,
                },
            ),
            BlueprintV2Node(id="recognize", spec="vision.template_match"),
            BlueprintV2Node(
                id="target",
                spec="target.from_recognition",
                params={
                    "anchor": "center",
                    "offset_x": 5,
                    "offset_y": -3,
                    "coordinate_space": "source",
                    "require_match": True,
                    "allow_fallback": False,
                    "max_issue_source_frame_age_ms": 250,
                    "revalidate_position_on_newer_scene": True,
                    "max_target_revalidation_delta_px": 12.5,
                },
            ),
            BlueprintV2Node(
                id="done",
                spec="core.log",
                params={"message": "C04 target constructed without input"},
            ),
        ],
        edges=[
            BlueprintV2Edge(
                id="e_start_recognize",
                kind="exec",
                src_node="start",
                src_port="success",
                dst_node="recognize",
                dst_port="exec_in",
            ),
            BlueprintV2Edge(
                id="e_recognize_target",
                kind="exec",
                src_node="recognize",
                src_port="success",
                dst_node="target",
                dst_port="exec_in",
            ),
            BlueprintV2Edge(
                id="e_target_done",
                kind="exec",
                src_node="target",
                src_port="success",
                dst_node="done",
                dst_port="exec_in",
            ),
            BlueprintV2Edge(
                id="r_template",
                kind="resource",
                src_node="template_ref",
                src_port="template",
                dst_node="recognize",
                dst_port="template",
            ),
            BlueprintV2Edge(
                id="d_recognition",
                kind="data",
                src_node="recognize",
                src_port="result",
                dst_node="target",
                dst_port="recognition",
            ),
        ],
    )


def test_c04_b06_classifies_target_from_recognition_as_host_free_live_transform() -> None:
    registry = default_registry()
    payload = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=(_C04_SPEC,),
        limit=16,
    )
    assert payload["candidate_count"] == 1
    candidate = payload["candidates"][0]
    assert candidate["spec_id"] == _C04_SPEC
    assessment = candidate["context_assessment"]
    assert assessment["status"] == "supported"
    assert assessment["admissible"] is True
    assert assessment["required_host_capabilities"] == []
    assert assessment["missing_host_capabilities"] == []
    assert assessment["reason_code"] == ""


def test_c04_context_contract_is_runner_local_and_does_not_claim_input_or_scene_state() -> None:
    spec = default_registry().get(_C04_SPEC)
    compatibility = spec.execution_compatibility
    assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_COMPILE) == "supported"
    assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT) == "supported"
    assert (
        compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION)
        == "supported"
    )
    assert compatibility.status_for(EXECUTION_CONTEXT_SELF_CHECK) == "supported"
    assert compatibility.requirements_for(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT) == ()

    assert "recognition_target_bridge" in set(spec.capabilities)
    assert "optional_exact_issue_final_admission" in set(spec.capabilities)
    assert "optional_newer_scene_position_revalidation" in set(spec.capabilities)


def test_c04_plan_requirements_attribute_probe_executor_only_to_recognition_consumer(
    tmp_path: Path,
) -> None:
    project = _c04_project()
    path = tmp_path / "c04_requirements.blueprint_v2.json"
    save_blueprint_v2(project, path)
    registry = default_registry()
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        registry,
        source_path=path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )

    requirements = runtime_plan_execution_context_requirements(
        plan,
        registry,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert requirements.required_host_capabilities == ("probe_executor",)
    assert len(requirements.claims) == 1
    claim = requirements.claims[0]
    assert claim.node_id == "recognize"
    assert claim.spec_id == "vision.template_match"
    assert claim.capability == "probe_executor"

    target_node = plan.node_map()["target"]
    assert target_node.op == "target_from_recognition"
    assert target_node.input_bindings["recognition"].source_node == "recognize"
    assert target_node.input_bindings["recognition"].source_port == "result"


def test_c04_canonical_product_constructs_action_target_without_input_or_scene_host(
    tmp_path: Path,
) -> None:
    project = _c04_project()
    path = tmp_path / "c04_product.blueprint_v2.json"
    save_blueprint_v2(project, path)
    executor = _RecognitionProbeExecutor()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=path,
            max_steps=16,
            skip_wait=True,
        ),
        services=RuntimeServiceBundle(probe_executor=executor),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    assert executor.calls == ["template_match"]

    assert outcome.result.input_results == {}
    target = outcome.result.action_targets["target"]
    assert target["schema_version"] == "action_target_v1"
    assert target["x"] == 125
    assert target["y"] == 77
    assert target["coordinate_space"] == "screen"
    assert target["source_node"] == "recognize"
    assert target["source_port"] == "result"

    metadata = target["metadata"]
    assert metadata["recognition"]["evidence_origin"] == "real_capture"
    assert metadata["evidence_origin"] == "real_capture"
    assert metadata["source_frame_captured_at_monotonic"] == 10.0
    assert metadata["frame_id"] == "frame:c04:1"
    assert metadata["materialization_id"] == "capture:c04:1"
    assert metadata["source_generation"] == 7
    assert metadata["target_identity"] == "track:c04-target"
    assert metadata["target_track_id"] == "track:c04-target"
    assert metadata["target_entity_id"] == "entity:c04-target"

    policy = metadata["dispatch_final_admission"]
    assert policy["required"] is True
    assert policy["max_source_frame_age_ms"] == 250.0
    assert policy["target_identity"] == "track:c04-target"
    assert policy["position_revalidation"]["configured"] is True
    assert policy["position_revalidation"]["max_delta_px"] == 12.5
    assert policy["position_revalidation"]["blocking_wait_allowed"] is False
    assert policy["position_revalidation"]["automatic_coordinate_refresh"] is False

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert requirements["required_host_capabilities"] == ["probe_executor"]
    assert requirements["claim_count"] == 1
    assert admission["required_host_capabilities"] == ["probe_executor"]
    assert admission["issue_count"] == 0
    assert "input_executor" not in admission["required_host_capabilities"]
    assert "scene_state_provider" not in admission["required_host_capabilities"]
