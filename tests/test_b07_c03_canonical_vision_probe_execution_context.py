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
    NODE_EXECUTION_HOST_CAPABILITY_MISSING,
    default_registry,
    runtime_plan_execution_context_requirements,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import RuntimeProbeResult


_C03_SPECS = (
    "vision.template_match",
    "vision.wait_template_match",
    "vision.multi_template_match",
    "vision.wait_multi_template_match",
    "vision.color_match",
    "vision.wait_color_match",
)

_UNCLASSIFIED_WATCHERS = (
    "watcher.template_match",
    "watcher.multi_template_match",
    "watcher.color_match",
    "watcher.multi_color_match",
)


class _RecordingClassicProbeExecutor:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, node, plan) -> RuntimeProbeResult:
        op = str(node.op)
        self.calls.append(op)
        result_type = {
            "template_match": "template_match",
            "wait_template_match": "template_match",
            "multi_template_match": "multi_template_match",
            "wait_multi_template_match": "multi_template_match",
            "color_match": "color_match",
            "wait_color_match": "color_match",
        }[op]
        recognition = {
            "schema_version": "recognition_result_v1",
            "schema": "recognition_result_v0",
            "result_type": result_type,
            "evidence_origin": "real_capture",
            "ok": True,
            "matched": True,
            "hit": True,
            "score": 0.99,
            "threshold": 0.80,
            "center": {"x": 40, "y": 24},
            "point": {"x": 40, "y": 24},
            "coordinate_space": "screen",
            "source_node": str(node.id),
            "source_port": "result",
            "op": op,
            "metadata": {
                "evidence_origin": "real_capture",
                "host_probe_executor": True,
            },
        }
        if "multi_template" in op:
            recognition.update(
                {
                    "matched_template": "shared-template",
                    "matched_index": 0,
                    "candidates": [
                        {
                            "index": 0,
                            "name": "shared-template",
                            "matched": True,
                            "score": 0.99,
                            "threshold": 0.80,
                            "priority": 0,
                        }
                    ],
                }
            )
        if "color_match" in op:
            point = {
                "x": 40,
                "y": 24,
                "color": "#FFFFFF",
                "observed_color": "#FFFFFF",
                "coordinate_space": "screen",
            }
            recognition.update(
                {
                    "color": "#FFFFFF",
                    "observed_color": "#FFFFFF",
                    "tolerance": 4,
                    "points": [point],
                    "matched_points": [point],
                    "failed_points": [],
                    "point_count": 1,
                    "matched_count": 1,
                    "failed_count": 0,
                }
            )
        return RuntimeProbeResult(
            ok=True,
            matched=True,
            detail=f"C03 host probe success op={op}",
            recognition_result=recognition,
        )


def _c03_project() -> BlueprintV2Project:
    nodes = [
        BlueprintV2Node("start", "core.start"),
        BlueprintV2Node(
            "template_ref",
            "resource.template_image",
            params={
                "path": "c03-shared-template.png",
                "name": "shared-template",
                "threshold": 0.80,
            },
        ),
        BlueprintV2Node("template", "vision.template_match"),
        BlueprintV2Node(
            "wait_template",
            "vision.wait_template_match",
            params={"timeout": 0.01, "interval": 0.0},
        ),
        BlueprintV2Node("multi_template", "vision.multi_template_match"),
        BlueprintV2Node(
            "wait_multi_template",
            "vision.wait_multi_template_match",
            params={"timeout": 0.01, "interval": 0.0},
        ),
        BlueprintV2Node(
            "color",
            "vision.color_match",
            params={
                "mock_x": 40,
                "mock_y": 24,
                "color": "#FFFFFF",
                "tolerance": 4,
                "threshold": 0.80,
                "coordinate_space": "screen",
            },
        ),
        BlueprintV2Node(
            "wait_color",
            "vision.wait_color_match",
            params={
                "mock_x": 40,
                "mock_y": 24,
                "color": "#FFFFFF",
                "tolerance": 4,
                "threshold": 0.80,
                "coordinate_space": "screen",
                "timeout": 0.01,
                "interval": 0.0,
            },
        ),
        BlueprintV2Node(
            "done",
            "core.log",
            params={"message": "C03 classic probes done"},
        ),
    ]
    edges = [
        BlueprintV2Edge("e_start_template", "exec", "start", "success", "template", "exec_in"),
        BlueprintV2Edge("e_template_wait", "exec", "template", "success", "wait_template", "exec_in"),
        BlueprintV2Edge("e_wait_multi", "exec", "wait_template", "success", "multi_template", "exec_in"),
        BlueprintV2Edge("e_multi_wait_multi", "exec", "multi_template", "success", "wait_multi_template", "exec_in"),
        BlueprintV2Edge("e_wait_multi_color", "exec", "wait_multi_template", "success", "color", "exec_in"),
        BlueprintV2Edge("e_color_wait_color", "exec", "color", "success", "wait_color", "exec_in"),
        BlueprintV2Edge("e_wait_color_done", "exec", "wait_color", "success", "done", "exec_in"),
        BlueprintV2Edge("r_template", "resource", "template_ref", "template", "template", "template"),
        BlueprintV2Edge("r_wait_template", "resource", "template_ref", "template", "wait_template", "template"),
        BlueprintV2Edge("r_multi_template", "resource", "template_ref", "template", "multi_template", "templates"),
        BlueprintV2Edge(
            "r_wait_multi_template",
            "resource",
            "template_ref",
            "template",
            "wait_multi_template",
            "templates",
        ),
    ]
    return BlueprintV2Project(
        name="B07 C03 Classic Vision Probe Product Proof",
        entry_node="start",
        nodes=nodes,
        edges=edges,
    )


def test_c03_b06_query_requires_exact_probe_executor_for_live_product() -> None:
    registry = default_registry()

    missing = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=_C03_SPECS,
        limit=64,
    )
    missing_by_id = {item["spec_id"]: item for item in missing["candidates"]}
    assert set(missing_by_id) == set(_C03_SPECS)
    for spec_id in _C03_SPECS:
        assessment = missing_by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is False, spec_id
        assert assessment["required_host_capabilities"] == ["probe_executor"], spec_id
        assert assessment["missing_host_capabilities"] == ["probe_executor"], spec_id
        assert assessment["reason_code"] == NODE_EXECUTION_HOST_CAPABILITY_MISSING, spec_id

    available = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("probe_executor",),
        spec_ids=_C03_SPECS,
        limit=64,
    )
    available_by_id = {item["spec_id"]: item for item in available["candidates"]}
    for spec_id in _C03_SPECS:
        assessment = available_by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is True, spec_id
        assert assessment["required_host_capabilities"] == ["probe_executor"], spec_id
        assert assessment["missing_host_capabilities"] == [], spec_id


def test_c03_context_contract_keeps_mock_only_in_self_check_not_live_admission() -> None:
    registry = default_registry()
    for spec_id in _C03_SPECS:
        compatibility = registry.get(spec_id).execution_compatibility
        assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_COMPILE) == "supported"
        assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT) == "supported"
        assert (
            compatibility.status_for(
                EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION
            )
            == "supported"
        )
        assert compatibility.status_for(EXECUTION_CONTEXT_SELF_CHECK) == "supported"
        assert compatibility.requirements_for(
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
        ) == ("probe_executor",)
        assert compatibility.requirements_for(EXECUTION_CONTEXT_SELF_CHECK) == ()


def test_c03_does_not_mass_promote_watcher_family() -> None:
    # F-17: these four classic watchers now have an explicit, separate live
    # requirement. A synchronous probe or authored mock cannot satisfy it.
    registry = default_registry()
    for spec_id in _UNCLASSIFIED_WATCHERS:
        compatibility = registry.get(spec_id).execution_compatibility
        assert (
            compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT)
            == "supported"
        )
        assert compatibility.required_host_capabilities_by_context == {
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT: ("watcher_probe_executor",)
        }


def test_c03_runtime_plan_aggregates_one_host_capability_with_per_node_claims(
    tmp_path: Path,
) -> None:
    project = _c03_project()
    path = tmp_path / "c03_classic_probes.blueprint_v2.json"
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
    assert len(requirements.claims) == len(_C03_SPECS)
    assert {claim.spec_id for claim in requirements.claims} == set(_C03_SPECS)
    assert {claim.capability for claim in requirements.claims} == {"probe_executor"}


def test_c03_missing_probe_executor_fails_closed_before_runner(
    tmp_path: Path,
) -> None:
    project = _c03_project()
    path = tmp_path / "c03_missing_host.blueprint_v2.json"
    save_blueprint_v2(project, path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=path,
            max_steps=32,
            skip_wait=True,
        )
    )

    assert outcome.receipt.ok is False
    assert outcome.receipt.phase == "materialization"
    assert outcome.receipt.runner_started is False
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert "NodeExecutionContextAdmissionError" in outcome.receipt.error
    assert NODE_EXECUTION_HOST_CAPABILITY_MISSING in outcome.receipt.error
    assert "probe_executor" in outcome.receipt.error
    assert outcome.receipt.failure_provenance["error_code"] == (
        NODE_EXECUTION_HOST_CAPABILITY_MISSING
    )


def test_c03_host_probe_executor_admits_and_executes_all_six_on_unique_runner(
    tmp_path: Path,
) -> None:
    project = _c03_project()
    path = tmp_path / "c03_host_probe.blueprint_v2.json"
    save_blueprint_v2(project, path)
    executor = _RecordingClassicProbeExecutor()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=path,
            max_steps=32,
            skip_wait=True,
        ),
        services=RuntimeServiceBundle(probe_executor=executor),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True

    assert executor.calls == [
        "template_match",
        "wait_template_match",
        "multi_template_match",
        "wait_multi_template_match",
        "color_match",
        "wait_color_match",
    ]

    for node_id in (
        "template",
        "wait_template",
        "multi_template",
        "wait_multi_template",
        "color",
        "wait_color",
    ):
        recognition = outcome.result.recognition_results[node_id]
        assert recognition["matched"] is True
        assert recognition["evidence_origin"] == "real_capture"
        assert recognition["metadata"]["host_probe_executor"] is True
        assert outcome.result.data_outputs[node_id]["matched"] is True

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert requirements["required_host_capabilities"] == ["probe_executor"]
    assert requirements["claim_count"] == len(_C03_SPECS)
    assert admission["required_host_capabilities"] == ["probe_executor"]
    assert "probe_executor" in admission["available_host_capabilities"]
    assert admission["issue_count"] == 0

    probe_diag = outcome.service_diagnostics["canonical_live_template_probe"]
    assert probe_diag["materialized"] is False
    assert probe_diag["reason"] == "host_probe_executor_already_present"
    assert probe_diag["mock_fallback"] is False
