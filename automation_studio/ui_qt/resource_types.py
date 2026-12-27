from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from automation_studio.formal_resource_authoring import (
    FORMAL_RESOURCE_TYPE_DESCRIPTORS,
    default_formal_resource_value,
)


@dataclass(frozen=True)
class ResourceTypeSpec:
    type_id: str
    label: str
    default_name: str
    default_value: dict[str, Any]
    identity_key: str = ""


# Legacy/general resource types keep their existing Qt authoring descriptors.
# Formal P1 resources are sourced from the product-layer authoring registry so
# labels, identity and candidate defaults no longer live in a second Qt copy.
_LEGACY_RESOURCE_TYPE_SPECS: list[ResourceTypeSpec] = [
    ResourceTypeSpec(
        "template_image",
        "模板图 template_image",
        "新模板图",
        {"path": "", "threshold": 0.85},
    ),
    ResourceTypeSpec(
        "color_point_set",
        "颜色点集 color_point_set",
        "新颜色点集",
        {"coordinate_space": "screen", "tolerance": 12, "points": []},
    ),
    ResourceTypeSpec(
        "region",
        "区域 region",
        "新区域",
        {"x": 0, "y": 0, "w": 0, "h": 0, "coordinate_space": "screen"},
    ),
    ResourceTypeSpec(
        "ocr_config",
        "OCR 配置 ocr_config",
        "新 OCR 配置",
        {"backend": "rapidocr", "language": "auto", "params": {}},
    ),
    ResourceTypeSpec(
        "yolo_model",
        "YOLO 模型 yolo_model",
        "新 YOLO 模型",
        {"path": "", "backend_id": "auto", "device": "auto", "labels": [], "enabled": True},
    ),
]

_FORMAL_RESOURCE_TYPE_SPECS = [
    ResourceTypeSpec(
        descriptor.type_id,
        descriptor.label,
        descriptor.default_name,
        descriptor.make_default(""),
        descriptor.identity_key,
    )
    for descriptor in FORMAL_RESOURCE_TYPE_DESCRIPTORS
]

RESOURCE_TYPE_SPECS: list[ResourceTypeSpec] = [*_LEGACY_RESOURCE_TYPE_SPECS, *_FORMAL_RESOURCE_TYPE_SPECS]
RESOURCE_TYPE_IDS = [spec.type_id for spec in RESOURCE_TYPE_SPECS]
RESOURCE_CREATABLE_TYPE_IDS = [
    spec.type_id
    for spec in RESOURCE_TYPE_SPECS
    if not (
        (descriptor := next((item for item in FORMAL_RESOURCE_TYPE_DESCRIPTORS if item.type_id == spec.type_id), None))
        and descriptor.legacy_compatibility_only
    )
]
RESOURCE_TYPE_LABEL_BY_ID = {spec.type_id: spec.label for spec in RESOURCE_TYPE_SPECS}
RESOURCE_DEFAULT_NAME_BY_ID = {spec.type_id: spec.default_name for spec in RESOURCE_TYPE_SPECS}
RESOURCE_DEFAULT_VALUE_BY_ID = {spec.type_id: spec.default_value for spec in RESOURCE_TYPE_SPECS}
RESOURCE_IDENTITY_KEY_BY_ID = {spec.type_id: spec.identity_key for spec in RESOURCE_TYPE_SPECS}


def label_for_resource_type(type_id: str) -> str:
    return RESOURCE_TYPE_LABEL_BY_ID.get(type_id, type_id or "unknown")


def default_resource_name(type_id: str) -> str:
    return RESOURCE_DEFAULT_NAME_BY_ID.get(type_id, "新资源")


def default_resource_value(type_id: str, resource_id: str = "") -> dict[str, Any]:
    formal = default_formal_resource_value(type_id, resource_id)
    if formal is not None:
        return formal
    value = deepcopy(RESOURCE_DEFAULT_VALUE_BY_ID.get(type_id, {}))
    identity_key = RESOURCE_IDENTITY_KEY_BY_ID.get(type_id, "")
    if identity_key and resource_id and not value.get(identity_key):
        value[identity_key] = str(resource_id)
    return value


def normalize_resource_type(type_id: str) -> str:
    """Normalize whitespace without destroying forward-compatible identity."""

    normalized = str(type_id or "").strip()
    return normalized or "unknown"


def merge_default_value(type_id: str, value: dict[str, Any] | None) -> dict[str, Any]:
    # Unknown/future resource types remain byte-semantically lossless.  Known
    # types merge only their authoring defaults; no type normalization occurs.
    if type_id not in RESOURCE_DEFAULT_VALUE_BY_ID:
        return deepcopy(value) if isinstance(value, dict) else {}
    merged = default_resource_value(type_id)
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict) and isinstance(merged.get(key), dict):
                nested = deepcopy(merged[key])
                nested.update(deepcopy(item))
                merged[key] = nested
            else:
                merged[key] = deepcopy(item)
    return merged


__all__ = [
    "RESOURCE_TYPE_SPECS",
    "RESOURCE_TYPE_IDS",
    "RESOURCE_CREATABLE_TYPE_IDS",
    "default_resource_name",
    "default_resource_value",
    "label_for_resource_type",
    "merge_default_value",
    "normalize_resource_type",
]
