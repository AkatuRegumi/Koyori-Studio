from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    runtime_service_host_capabilities,
)
from automation_studio.blueprint_v2 import (
    BlueprintValidationError,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.canonical_product_run_service import (
    PRODUCT_RUN_MATERIALIZATION_FAILED,
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_COMPILE,
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    ExecutionContextCompatibility,
    NODE_EXECUTION_CONTEXT_UNSUPPORTED,
    NODE_EXECUTION_HOST_CAPABILITY_MISSING,
    NodeSpec,
    RuntimeMapping,
    assess_node_execution_context,
    default_registry,
)
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan


def _project_with(spec_id: str) -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B02 execution context",
        entry_node="start",
        nodes=[
            BlueprintV2Node(id="start", spec="core.start"),
            BlueprintV2Node(id="candidate", spec=spec_id),
        ],
    )


def _register_context_spec(
    spec_id: str,
    *,
    supported_live: bool,
    required_live: tuple[str, ...] = (),
) -> tuple[object, NodeSpec]:
    registry = default_registry()
    compatibility = ExecutionContextCompatibility(
        supported_contexts=(
            (EXECUTION_CONTEXT_CANONICAL_COMPILE,)
            + ((EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,) if supported_live else ())
        ),
        unsupported_contexts=(
            () if supported_live else (EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,)
        ),
        required_host_capabilities_by_context=(
            {EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT: required_live}
            if supported_live and required_live
            else {}
        ),
        unsupported_reasons=(
            {}
            if supported_live
            else {
                EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT:
                    "TEST_LIVE_PRODUCT_UNSUPPORTED"
            }
        ),
    )
    spec = NodeSpec(
        spec_id=spec_id,
        label=spec_id,
        category="Test",
        capabilities=["no_screen_change"],
        role_tags=["diagnostic"],
        runtime=RuntimeMapping(op="noop", task_type="diagnostic"),
        execution_compatibility=compatibility,
    )
    registry.register(spec)
    return registry, spec


def test_b02_shared_assessment_distinguishes_unsupported_and_missing_host_service() -> None:
    _, unsupported = _register_context_spec(
        "test.b02.unsupported",
        supported_live=False,
    )
    unsupported_assessment = assess_node_execution_context(
        unsupported,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert unsupported_assessment.admissible is False
    assert unsupported_assessment.reason == "TEST_LIVE_PRODUCT_UNSUPPORTED"

    _, requires_service = _register_context_spec(
        "test.b02.requires_service",
        supported_live=True,
        required_live=("scene_state_provider",),
    )
    missing = assess_node_execution_context(
        requires_service,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
    )
    assert missing.admissible is False
    assert missing.missing_host_capabilities == ("scene_state_provider",)
    assert missing.reason == NODE_EXECUTION_HOST_CAPABILITY_MISSING

    admitted = assess_node_execution_context(
        requires_service,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("scene_state_provider",),
    )
    assert admitted.admissible is True
    assert admitted.missing_host_capabilities == ()


def test_b02_validator_emits_typed_context_diagnostic_without_mutating_portable_graph() -> None:
    registry, _ = _register_context_spec(
        "test.b02.unsupported",
        supported_live=False,
    )
    project = _project_with("test.b02.unsupported")

    portable = validate_blueprint_v2(project, registry)
    assert not any(
        item.code == NODE_EXECUTION_CONTEXT_UNSUPPORTED
        for item in portable.diagnostics
    )

    contextual = validate_blueprint_v2(
        project,
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    diagnostic = next(
        item
        for item in contextual.diagnostics
        if item.code == NODE_EXECUTION_CONTEXT_UNSUPPORTED
    )
    assert diagnostic.node_id == "candidate"
    assert diagnostic.execution_context == EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    assert "TEST_LIVE_PRODUCT_UNSUPPORTED" in diagnostic.message
    assert project.nodes[1].spec == "test.b02.unsupported"


def test_b02_validator_reports_exact_missing_host_capability() -> None:
    registry, _ = _register_context_spec(
        "test.b02.requires_service",
        supported_live=True,
        required_live=("scene_state_provider",),
    )
    project = _project_with("test.b02.requires_service")

    result = validate_blueprint_v2(
        project,
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
    )
    diagnostic = next(
        item
        for item in result.diagnostics
        if item.code == NODE_EXECUTION_HOST_CAPABILITY_MISSING
    )
    assert diagnostic.node_id == "candidate"
    assert diagnostic.execution_context == EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    assert diagnostic.host_capability == "scene_state_provider"


def test_b02_standard_compiler_consumes_requested_context() -> None:
    registry, _ = _register_context_spec(
        "test.b02.unsupported",
        supported_live=False,
    )
    project = _project_with("test.b02.unsupported")

    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_COMPILE,
    )
    assert plan.node_map()["candidate"].spec == "test.b02.unsupported"

    with pytest.raises(BlueprintValidationError) as exc_info:
        compile_blueprint_v2_to_runtime_plan(
            project,
            registry,
            execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        )
    assert exc_info.value.code == NODE_EXECUTION_CONTEXT_UNSUPPORTED
    assert NODE_EXECUTION_CONTEXT_UNSUPPORTED in str(exc_info.value)
    assert exc_info.value.diagnostics[0].node_id == "candidate"
    assert (
        exc_info.value.diagnostics[0].execution_context
        == EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    )


def test_b02_runtime_service_capability_projection_is_read_only_and_generic() -> None:
    services = RuntimeServiceBundle(
        scene_state_provider=lambda **_: {},
        input_executor=lambda **_: None,
    )
    available = runtime_service_host_capabilities(services)

    assert "scene_state_provider" in available
    assert "input_executor" in available
    assert "probe_executor" not in available


def test_b02_canonical_product_rejects_unsupported_context_before_runner(
    tmp_path: Path,
) -> None:
    registry, _ = _register_context_spec(
        "test.b02.unsupported",
        supported_live=False,
    )
    project = _project_with("test.b02.unsupported")
    path = tmp_path / "unsupported.blueprint_v2.json"
    save_blueprint_v2(project, path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        registry=registry,
    )

    assert outcome.receipt.ok is False
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_MATERIALIZATION_FAILED
    assert outcome.receipt.runner_started is False
    assert (
        outcome.receipt.failure_provenance["error_code"]
        == NODE_EXECUTION_CONTEXT_UNSUPPORTED
    )


def test_b02_canonical_product_rejects_missing_materialized_host_capability_before_runner(
    tmp_path: Path,
) -> None:
    registry, _ = _register_context_spec(
        "test.b02.requires_service",
        supported_live=True,
        required_live=("scene_state_provider",),
    )
    project = _project_with("test.b02.requires_service")
    path = tmp_path / "missing_service.blueprint_v2.json"
    save_blueprint_v2(project, path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        registry=registry,
        services=RuntimeServiceBundle(),
    )

    assert outcome.receipt.ok is False
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_MATERIALIZATION_FAILED
    assert outcome.receipt.runner_started is False
    assert (
        outcome.receipt.failure_provenance["error_code"]
        == NODE_EXECUTION_HOST_CAPABILITY_MISSING
    )


def test_b02_palette_and_details_consume_nodespec_truth_without_private_matrix() -> None:
    root = Path(__file__).resolve().parents[1]
    palette = (
        root / "automation_studio" / "ui_qt" / "panels" / "node_palette_panel.py"
    ).read_text(encoding="utf-8")
    details = (
        root / "automation_studio" / "ui_qt" / "panels" / "details_panel.py"
    ).read_text(encoding="utf-8")
    main_window = (
        root / "automation_studio" / "ui_qt" / "main_window.py"
    ).read_text(encoding="utf-8")

    assert "assess_node_execution_context(" in palette
    assert "def set_execution_context(" in palette
    assert "child.setDisabled(True)" in palette
    assert "spec.execution_compatibility" in details
    assert "EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT" in main_window
    assert "self.node_palette.set_execution_context(" in main_window

    assert "OCR_CANONICAL_PRODUCT_SERVICE_NOT_MATERIALIZED" not in palette
    assert "vision.ocr_read" not in palette
