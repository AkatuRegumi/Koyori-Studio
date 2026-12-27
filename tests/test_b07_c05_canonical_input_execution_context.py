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
from automation_studio.runtime_plan.runner import (
    RuntimeInputResult,
    run_minimal_runtime_plan,
)


_C05_SPECS = (
    "input.click_target",
    "input.key_press",
    "input.type_text",
    "input.hotkey",
)


class _RecordingInputExecutor:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, node, plan, recognition_results=None) -> RuntimeInputResult:
        params = dict(getattr(node, "params", {}) or {})
        action = str(getattr(node, "op", "") or "")
        self.calls.append(
            {
                "node_id": str(getattr(node, "id", "") or ""),
                "action": action,
                "key": str(params.get("key", "") or ""),
                "x": params.get("x"),
                "y": params.get("y"),
                "target_mode": str(params.get("target_mode", "") or ""),
            }
        )
        input_result = {
            "schema_version": "input_result_v0",
            "ok": True,
            "action": action,
            "backend": "c05_test_host_executor",
            "target_mode": str(params.get("target_mode", "") or ""),
            "coordinate_space": str(params.get("coordinate_space", "screen") or "screen"),
            "requested_xy": (
                {"x": int(params["x"]), "y": int(params["y"])}
                if params.get("x") is not None and params.get("y") is not None
                else None
            ),
            "resolved_xy": (
                {"x": int(params["x"]), "y": int(params["y"])}
                if params.get("x") is not None and params.get("y") is not None
                else None
            ),
            "button": str(params.get("button", "") or ""),
            "key": str(params.get("key", "") or ""),
            "dry_run": True,
            "background": False,
            "cursor_seized": False,
            "requires_foreground": False,
            "foreground_activated": False,
            "real_input_enabled": False,
            "safety_confirmed": False,
            "risk_level": "safe",
            "metadata": {
                "c05_host_executor": True,
                "physical_input_issued": False,
            },
        }
        return RuntimeInputResult(
            ok=True,
            detail=f"C05 host executor handled {action}",
            input_result=input_result,
        )


def _c05_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 C05 Canonical Input Family Proof",
        entry_node="start",
        nodes=[
            BlueprintV2Node(id="start", spec="core.start"),
            BlueprintV2Node(
                id="point",
                spec="target.point",
                params={
                    "x": 320,
                    "y": 240,
                    "coordinate_space": "screen",
                    "source_label": "c05-fixed-target",
                },
            ),
            BlueprintV2Node(
                id="click",
                spec="input.click_target",
                params={"button": "left", "duration": 0.0},
            ),
            BlueprintV2Node(
                id="key",
                spec="input.key_press",
                params={"key": "f4", "duration": 0.0},
            ),
            BlueprintV2Node(
                id="type",
                spec="input.type_text",
                params={"text": "hello", "interval_ms": 0},
            ),
            BlueprintV2Node(
                id="hotkey",
                spec="input.hotkey",
                params={"keys": "ctrl+s"},
            ),
            BlueprintV2Node(
                id="done",
                spec="core.log",
                params={"message": "C05 canonical input family done"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e_start_point", "exec", "start", "success", "point", "exec_in"),
            BlueprintV2Edge("e_point_click", "exec", "point", "success", "click", "exec_in"),
            BlueprintV2Edge("e_click_key", "exec", "click", "success", "key", "exec_in"),
            BlueprintV2Edge("e_key_type", "exec", "key", "success", "type", "exec_in"),
            BlueprintV2Edge("e_type_hotkey", "exec", "type", "success", "hotkey", "exec_in"),
            BlueprintV2Edge("e_hotkey_done", "exec", "hotkey", "success", "done", "exec_in"),
            BlueprintV2Edge("d_point_click", "data", "point", "target", "click", "target"),
        ],
    )


def test_c05_b06_requires_exact_input_executor_for_live_product() -> None:
    registry = default_registry()

    missing = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=_C05_SPECS,
        limit=32,
    )
    missing_by_id = {item["spec_id"]: item for item in missing["candidates"]}
    assert set(missing_by_id) == set(_C05_SPECS)
    for spec_id in _C05_SPECS:
        assessment = missing_by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is False, spec_id
        assert assessment["reason_code"] == NODE_EXECUTION_HOST_CAPABILITY_MISSING, spec_id
        assert assessment["required_host_capabilities"] == ["input_executor"], spec_id
        assert assessment["missing_host_capabilities"] == ["input_executor"], spec_id

    available = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("input_executor",),
        spec_ids=_C05_SPECS,
        limit=32,
    )
    available_by_id = {item["spec_id"]: item for item in available["candidates"]}
    for spec_id in _C05_SPECS:
        assessment = available_by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is True, spec_id
        assert assessment["required_host_capabilities"] == ["input_executor"], spec_id
        assert assessment["missing_host_capabilities"] == [], spec_id


def test_c05_context_contract_keeps_runner_dry_run_separate_from_live_host_requirement() -> None:
    registry = default_registry()
    for spec_id in _C05_SPECS:
        compatibility = registry.get(spec_id).execution_compatibility
        assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_COMPILE) == "supported"
        assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT) == "supported"
        assert (
            compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION)
            == "supported"
        )
        assert compatibility.status_for(EXECUTION_CONTEXT_SELF_CHECK) == "supported"
        assert compatibility.requirements_for(
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
        ) == ("input_executor",)
        assert compatibility.requirements_for(EXECUTION_CONTEXT_SELF_CHECK) == ()


def test_c05_runtime_plan_deduplicates_one_input_executor_with_four_consumer_claims(
    tmp_path: Path,
) -> None:
    project = _c05_project()
    path = tmp_path / "c05_requirements.blueprint_v2.json"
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
    assert requirements.required_host_capabilities == ("input_executor",)
    assert len(requirements.claims) == len(_C05_SPECS)
    assert {claim.spec_id for claim in requirements.claims} == set(_C05_SPECS)
    assert {claim.capability for claim in requirements.claims} == {"input_executor"}


def test_c05_runner_dry_run_stays_available_without_host_executor(
    tmp_path: Path,
) -> None:
    project = _c05_project()
    path = tmp_path / "c05_runner_dry_run.blueprint_v2.json"
    save_blueprint_v2(project, path)
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_COMPILE,
    )

    result = run_minimal_runtime_plan(plan, max_steps=16)
    assert result.ok is True
    assert set(result.input_results) == {"click", "key", "type", "hotkey"}
    for node_id in ("click", "key", "type", "hotkey"):
        payload = result.input_results[node_id]
        assert payload["ok"] is True
        assert payload["dry_run"] is True
        assert payload["backend"] == "dry_run"
        assert payload["real_input_enabled"] is False


def test_c05_canonical_product_without_input_executor_fails_before_runner(
    tmp_path: Path,
) -> None:
    project = _c05_project()
    path = tmp_path / "c05_missing_host.blueprint_v2.json"
    save_blueprint_v2(project, path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=path,
            max_steps=16,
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
    assert "input_executor" in outcome.receipt.error
    assert outcome.receipt.failure_provenance["error_code"] == (
        NODE_EXECUTION_HOST_CAPABILITY_MISSING
    )


def test_c05_service_injected_executor_admits_same_saved_blueprint_on_unique_runner(
    tmp_path: Path,
) -> None:
    project = _c05_project()
    path = tmp_path / "c05_host_executor.blueprint_v2.json"
    save_blueprint_v2(project, path)
    executor = _RecordingInputExecutor()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=path,
            max_steps=16,
            skip_wait=True,
        ),
        services=RuntimeServiceBundle(input_executor=executor),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True

    assert [item["action"] for item in executor.calls] == [
        "mouse_click",
        "key_press",
        "type_text",
        "hotkey",
    ]
    assert executor.calls[0]["x"] == 320
    assert executor.calls[0]["y"] == 240
    assert executor.calls[0]["target_mode"] == "action_target_v1"

    assert set(outcome.result.input_results) == {"click", "key", "type", "hotkey"}
    for node_id in ("click", "key", "type", "hotkey"):
        payload = outcome.result.input_results[node_id]
        assert payload["ok"] is True
        assert payload["backend"] == "c05_test_host_executor"
        assert payload["dry_run"] is True
        assert payload["real_input_enabled"] is False
        assert payload["metadata"]["c05_host_executor"] is True
        assert payload["metadata"]["physical_input_issued"] is False

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert requirements["required_host_capabilities"] == ["input_executor"]
    assert requirements["claim_count"] == len(_C05_SPECS)
    assert admission["required_host_capabilities"] == ["input_executor"]
    assert "input_executor" in admission["available_host_capabilities"]
    assert admission["issue_count"] == 0
