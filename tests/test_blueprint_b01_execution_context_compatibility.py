from __future__ import annotations

import pytest

from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_COMPILE,
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
    EXECUTION_CONTEXT_MANUAL_PREVIEW,
    EXECUTION_CONTEXT_SELF_CHECK,
    ExecutionContextCompatibility,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.specs import (
    NODE_EXECUTION_COMPATIBILITY_CONTRACT,
    NODE_EXECUTION_COMPATIBILITY_SCHEMA,
    NodeSpec,
)


def test_b01_contract_rejects_conflicting_context_claims() -> None:
    with pytest.raises(ValueError, match="NODE_EXECUTION_CONTEXT_SUPPORT_CONFLICT"):
        ExecutionContextCompatibility(
            supported_contexts=(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,),
            unsupported_contexts=(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,),
        )


def test_b01_contract_rejects_requirements_for_unsupported_or_unspecified_context() -> None:
    with pytest.raises(
        ValueError,
        match="NODE_EXECUTION_REQUIREMENT_CONTEXT_NOT_SUPPORTED",
    ):
        ExecutionContextCompatibility(
            unsupported_contexts=(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,),
            required_host_capabilities_by_context={
                EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT: ("ocr_host_backend",),
            },
        )


def test_b01_unclassified_nodespec_means_unspecified_not_implicit_support() -> None:
    spec = NodeSpec(spec_id="test.unclassified", label="Test", category="Test")
    compatibility = spec.execution_compatibility

    assert compatibility.declared is False
    assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT) == "unspecified"
    assert "execution_compatibility" not in spec.to_dict()


def test_b01_core_and_data_nodes_declare_context_support_from_nodespec_truth() -> None:
    registry = default_registry()
    for spec_id in ("core.start", "data.literal"):
        compatibility = registry.get(spec_id).execution_compatibility
        assert compatibility.declared is True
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
        ) == ()


def test_b01_ocr_declares_context_specific_host_requirements() -> None:
    compatibility = default_registry().get("vision.ocr_read").execution_compatibility

    assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_COMPILE) == "supported"
    assert (
        compatibility.status_for(
            EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION
        )
        == "supported"
    )
    assert compatibility.status_for(EXECUTION_CONTEXT_SELF_CHECK) == "supported"
    assert compatibility.status_for(EXECUTION_CONTEXT_MANUAL_PREVIEW) == "supported"
    assert compatibility.status_for(
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    ) == "supported"
    assert compatibility.requirements_for(
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    ) == ("ocr_executor",)
    assert compatibility.requirements_for(EXECUTION_CONTEXT_MANUAL_PREVIEW) == (
        "ocr_host_backend",
    )


def test_b01_nodespec_serialization_projects_the_same_canonical_contract() -> None:
    spec = default_registry().get("vision.ocr_read")
    payload = spec.to_dict()
    compatibility = payload["execution_compatibility"]

    assert compatibility["schema"] == NODE_EXECUTION_COMPATIBILITY_SCHEMA
    assert compatibility["contract"] == NODE_EXECUTION_COMPATIBILITY_CONTRACT
    assert compatibility["declared"] is True
    assert compatibility["supported_contexts"] == list(
        spec.execution_compatibility.supported_contexts
    )
    assert compatibility["unsupported_contexts"] == list(
        spec.execution_compatibility.unsupported_contexts
    )
    assert compatibility["required_host_capabilities_by_context"][
        EXECUTION_CONTEXT_MANUAL_PREVIEW
    ] == ["ocr_host_backend"]
