from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_authoring_query import (
    BLUEPRINT_AUTHORING_QUERY_CONTRACT,
    BLUEPRINT_AUTHORING_QUERY_SCHEMA,
    NODE_EXECUTION_HOST_CAPABILITY_AVAILABILITY_UNKNOWN,
    BlueprintAuthoringQueryRequest,
    find_admissible_blueprint_nodes,
    query_blueprint_authoring_capabilities,
)
from automation_studio.canonical_authoring_contract import (
    query_admissible_blueprint_authoring_candidates,
    query_blueprint_authoring_manifest,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    NODE_EXECUTION_HOST_CAPABILITY_MISSING,
    default_registry,
)


def _candidate(payload: dict, spec_id: str) -> dict:
    return next(
        item for item in payload["candidates"] if item["spec_id"] == spec_id
    )


def test_b06_manifest_projects_canonical_nodespec_ports_params_resources_and_context() -> None:
    registry = default_registry()
    payload = query_blueprint_authoring_manifest(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=("vision.ocr_read",),
    )

    assert payload["schema"] == BLUEPRINT_AUTHORING_QUERY_SCHEMA
    assert payload["contract"] == BLUEPRINT_AUTHORING_QUERY_CONTRACT
    assert payload["registry_fingerprint"].startswith("sha256:")
    assert payload["projection_only"] is True
    assert payload["runtime_invoked"] is False
    assert payload["hidden_fallback"] is False
    assert payload["selection_authority"] == "brain_or_authoring_caller"

    ocr = _candidate(payload, "vision.ocr_read")
    assert ocr["label"] == registry.get("vision.ocr_read").label
    assert ocr["category"] == registry.get("vision.ocr_read").category
    assert ocr["capabilities"] == registry.get("vision.ocr_read").capabilities
    assert ocr["role_tags"] == registry.get("vision.ocr_read").role_tags

    region = next(
        item for item in ocr["resource_bindings"] if item["name"] == "region"
    )
    assert region["resource_type"] == "region"
    assert region["required"] is False  # Conditional requirement checked at compilation.
    assert region["multiple"] is False

    output_names = {item["name"] for item in ocr["outputs"]}
    assert {"result", "matched", "text", "lines", "words", "boxes"} <= output_names

    params = {item["name"]: item for item in ocr["params"]}
    assert params["backend_id"]["choices"] == ["auto", "tesseract_cli", "rapidocr"]
    assert params["min_confidence"]["min_value"] == 0.0
    assert params["min_confidence"]["max_value"] == 1.0

    assessment = ocr["context_assessment"]
    assert assessment["status"] == "supported"
    assert assessment["admissible"] is False
    assert assessment["reason_code"] == NODE_EXECUTION_HOST_CAPABILITY_MISSING
    assert assessment["required_host_capabilities"] == ["ocr_executor"]
    assert assessment["missing_host_capabilities"] == ["ocr_executor"]


def test_b06_brain_can_reject_impossible_node_before_constructing_a_graph() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        BlueprintAuthoringQueryRequest.build(
            execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            available_host_capabilities=(),
            spec_ids=("vision.ocr_read",),
        ),
    )

    assert payload["candidate_count"] == 1
    candidate = payload["candidates"][0]
    assert candidate["spec_id"] == "vision.ocr_read"
    assert candidate["context_assessment"]["admissible"] is False
    assert (
        candidate["context_assessment"]["reason_code"]
        == NODE_EXECUTION_HOST_CAPABILITY_MISSING
    )
    assert payload["runtime_invoked"] is False


def test_b06_host_availability_unknown_is_not_mislabeled_as_currently_admissible() -> None:
    payload = query_blueprint_authoring_manifest(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=None,
        spec_ids=("vision.ocr_read",),
    )
    assessment = payload["candidates"][0]["context_assessment"]

    assert assessment["status"] == "supported"
    assert assessment["admissible"] is None
    assert (
        assessment["reason_code"]
        == NODE_EXECUTION_HOST_CAPABILITY_AVAILABILITY_UNKNOWN
    )
    assert assessment["host_capability_availability_known"] is False


def test_b06_same_spec_becomes_admissible_when_required_host_capability_is_known() -> None:
    payload = query_blueprint_authoring_manifest(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=("ocr_executor",),
        spec_ids=("vision.ocr_read",),
    )
    assessment = payload["candidates"][0]["context_assessment"]

    assert assessment["admissible"] is True
    assert assessment["reason_code"] == ""
    assert assessment["missing_host_capabilities"] == []


def test_b06_brain_can_filter_explicit_candidates_to_an_admissible_alternative_without_fallback() -> None:
    registry = default_registry()
    requested_candidates = ("vision.ocr_read", "data.literal")

    payload = query_admissible_blueprint_authoring_candidates(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=requested_candidates,
    )

    assert [item["spec_id"] for item in payload["candidates"]] == ["data.literal"]
    assert payload["request"]["admissible_only"] is True
    assert payload["hidden_fallback"] is False
    assert payload["selection_authority"] == "brain_or_authoring_caller"

    # The query only filtered the exact candidates supplied by the caller. It
    # did not invent a replacement for the rejected OCR node.
    assert set(item["spec_id"] for item in payload["candidates"]) <= set(
        requested_candidates
    )


def test_b06_structured_data_query_uses_existing_nodespec_truth_not_a_second_catalog() -> None:
    registry = default_registry()
    payload = find_admissible_blueprint_nodes(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        capabilities=("structured_data",),
        role_tags=("data", "structured"),
    )

    ids = {item["spec_id"] for item in payload["candidates"]}
    assert {
        "data.object_get",
        "data.collection_info",
        "data.collection_get",
        "data.collection_find",
        "data.collection_filter",
        "data.collection_quantifier",
        "data.collection_project",
    } <= ids
    assert all(
        item["context_assessment"]["admissible"] is True
        for item in payload["candidates"]
    )


def test_b06_registry_fingerprint_is_stable_across_equivalent_queries() -> None:
    registry = default_registry()
    first = query_blueprint_authoring_manifest(
        registry,
        search="collection",
    )
    second = query_blueprint_authoring_manifest(
        registry,
        spec_ids=("data.literal",),
    )

    assert first["registry_fingerprint"] == second["registry_fingerprint"]


def test_b06_authoring_query_source_has_no_compile_runtime_or_hidden_fallback_authority() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (
        root / "automation_studio" / "blueprint_authoring_query.py"
    ).read_text(encoding="utf-8")

    assert "run_minimal_runtime_plan" not in source
    assert "compile_blueprint_v2_to_runtime_plan" not in source
    assert "materialize_" not in source
    assert "fallback_spec" not in source
    assert "hidden_fallback" in source
