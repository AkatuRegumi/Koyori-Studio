from __future__ import annotations

from automation_studio.blueprint_authoring_query import (
    query_blueprint_authoring_capabilities,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    NODE_EXECUTION_HOST_CAPABILITY_MISSING,
    default_registry,
)


_REQUIRED_PURE_SPECS = (
    "core.start",
    "core.log",
    "core.wait",
    "data.object_get",
    "data.collection_info",
    "data.collection_get",
    "data.collection_find",
    "data.collection_filter",
    "data.collection_quantifier",
    "data.collection_project",
    "logic.compare",
    "logic.branch",
    "logic.selector",
    "logic.wait_until",
    "logic.wait_any",
    "logic.bool_and",
    "logic.bool_or",
    "logic.bool_not",
    "flow.sequence",
    "variable.set",
    "variable.get",
    "variable.add",
    "resource.region",
    "resource.template_image",
    "resource.capture_source",
    "resource.capture_transport",
    "resource.output_transport",
    "resource.supervised_desktop_io_policy",
    "target.from_recognition",
)

_REQUIRED_OCR_SPECS = ("vision.ocr_read",)

_REQUIRED_CLASSIC_VISION_SPECS = (
    "vision.template_match",
    "vision.wait_template_match",
    "vision.multi_template_match",
    "vision.wait_multi_template_match",
    "vision.color_match",
    "vision.wait_color_match",
)

_REQUIRED_INPUT_SPECS = (
    "input.click_target",
    "input.key_press",
    "input.type_text",
    "input.hotkey",
)

_REQUIRED_SPECS = (
    *_REQUIRED_PURE_SPECS,
    *_REQUIRED_OCR_SPECS,
    *_REQUIRED_CLASSIC_VISION_SPECS,
    *_REQUIRED_INPUT_SPECS,
)

_ALL_LIVE_HOST_CAPABILITIES = (
    "ocr_executor",
    "probe_executor",
    "input_executor",
)


def _by_id(payload: dict) -> dict[str, dict]:
    return {item["spec_id"]: item for item in payload["candidates"]}


def test_c06_same_required_authoring_set_has_no_unspecified_live_product_nodes() -> None:
    registry = default_registry()
    payload = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=_REQUIRED_SPECS,
        limit=256,
    )

    assert payload["runtime_invoked"] is False
    assert payload["hidden_fallback"] is False
    assert payload["selection_authority"] == "brain_or_authoring_caller"

    by_id = _by_id(payload)
    assert set(by_id) == set(_REQUIRED_SPECS)

    for spec_id in _REQUIRED_SPECS:
        assessment = by_id[spec_id]["context_assessment"]
        assert assessment["status"] != "unspecified", spec_id

    for spec_id in _REQUIRED_PURE_SPECS:
        assessment = by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is True, spec_id
        assert assessment["required_host_capabilities"] == [], spec_id
        assert assessment["missing_host_capabilities"] == [], spec_id

    for spec_id in _REQUIRED_OCR_SPECS:
        assessment = by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is False, spec_id
        assert assessment["reason_code"] == NODE_EXECUTION_HOST_CAPABILITY_MISSING
        assert assessment["required_host_capabilities"] == ["ocr_executor"]
        assert assessment["missing_host_capabilities"] == ["ocr_executor"]

    for spec_id in _REQUIRED_CLASSIC_VISION_SPECS:
        assessment = by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is False, spec_id
        assert assessment["reason_code"] == NODE_EXECUTION_HOST_CAPABILITY_MISSING
        assert assessment["required_host_capabilities"] == ["probe_executor"]
        assert assessment["missing_host_capabilities"] == ["probe_executor"]

    for spec_id in _REQUIRED_INPUT_SPECS:
        assessment = by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is False, spec_id
        assert assessment["reason_code"] == NODE_EXECUTION_HOST_CAPABILITY_MISSING
        assert assessment["required_host_capabilities"] == ["input_executor"]
        assert assessment["missing_host_capabilities"] == ["input_executor"]


def test_c06_same_required_authoring_set_becomes_fully_admissible_with_exact_hosts() -> None:
    payload = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=_ALL_LIVE_HOST_CAPABILITIES,
        spec_ids=_REQUIRED_SPECS,
        limit=256,
    )
    by_id = _by_id(payload)

    assert set(by_id) == set(_REQUIRED_SPECS)
    for spec_id in _REQUIRED_SPECS:
        assessment = by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is True, spec_id
        assert assessment["missing_host_capabilities"] == [], spec_id


def test_c06_canonical_subblueprint_composition_is_not_legacy_call_nodespec() -> None:
    registry = default_registry()
    legacy_call = registry.get("subblueprint.call")

    assert legacy_call.runtime is None
    assert "not_runtime_node" in set(legacy_call.capabilities)
    assert "subblueprint.call" not in set(_REQUIRED_SPECS)

    # B07 depends on the already-sealed canonical hierarchical composition path
    # (saved child definition -> standard compiler flattening -> one RuntimePlan),
    # not on the old runtime-disabled call NodeSpec.
    payload = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=_ALL_LIVE_HOST_CAPABILITIES,
        spec_ids=_REQUIRED_SPECS,
        limit=256,
    )
    assert "subblueprint.call" not in _by_id(payload)


def test_c06_structured_data_foundation_remains_public_after_gap02_progress() -> None:
    registry = default_registry()

    data_surface = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=_ALL_LIVE_HOST_CAPABILITIES,
        categories=("数据",),
        limit=256,
    )
    data_ids = {item["spec_id"] for item in data_surface["candidates"]}

    # C06 originally exposed GAP-02 when this exact base surface was all that
    # existed. Later GAP-02 slices may add generic data transforms, so the
    # sealed regression preserves the original public foundation as a subset
    # instead of freezing the registry against legitimate extension.
    base_ids = {
        "data.literal",
        "data.object_get",
        "data.collection_info",
        "data.collection_get",
        "data.collection_find",
        "data.collection_filter",
        "data.collection_quantifier",
        "data.collection_project",
    }
    assert base_ids <= data_ids

    structured = query_blueprint_authoring_capabilities(
        registry,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=_ALL_LIVE_HOST_CAPABILITIES,
        capabilities=("structured_data",),
        role_tags=("data", "structured"),
        limit=256,
    )
    structured_ids = {item["spec_id"] for item in structured["candidates"]}
    assert base_ids - {"data.literal"} <= structured_ids
