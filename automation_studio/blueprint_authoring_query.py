from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Iterable, Sequence

from automation_studio.nodes.execution_context import (
    NODE_EXECUTION_CONTEXT_UNSPECIFIED,
    NODE_EXECUTION_CONTEXT_UNSUPPORTED,
    NODE_EXECUTION_HOST_CAPABILITY_MISSING,
    assess_node_execution_context,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.specs import NodeSpec


BLUEPRINT_AUTHORING_QUERY_SCHEMA = "blueprint_authoring_query_v0_1"
BLUEPRINT_AUTHORING_QUERY_CONTRACT = (
    "canonical_nodespec_registry_projection_only_no_runtime_no_hidden_fallback_"
    "no_private_support_matrix_v0_1"
)
NODE_EXECUTION_HOST_CAPABILITY_AVAILABILITY_UNKNOWN = (
    "NODE_EXECUTION_HOST_CAPABILITY_AVAILABILITY_UNKNOWN"
)


@dataclass(frozen=True)
class BlueprintAuthoringQueryRequest:
    execution_context: str | None = None
    available_host_capabilities: tuple[str, ...] | None = None
    search: str = ""
    spec_ids: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    role_tags: tuple[str, ...] = ()
    include_non_authoring: bool = False
    admissible_only: bool = False
    limit: int = 256

    @classmethod
    def build(
        cls,
        *,
        execution_context: str | None = None,
        available_host_capabilities: Iterable[str] | None = None,
        search: str = "",
        spec_ids: Iterable[str] = (),
        categories: Iterable[str] = (),
        capabilities: Iterable[str] = (),
        role_tags: Iterable[str] = (),
        include_non_authoring: bool = False,
        admissible_only: bool = False,
        limit: int = 256,
    ) -> "BlueprintAuthoringQueryRequest":
        def _tuple(values: Iterable[str]) -> tuple[str, ...]:
            return tuple(
                dict.fromkeys(
                    str(item or "").strip()
                    for item in values
                    if str(item or "").strip()
                )
            )

        available = (
            None
            if available_host_capabilities is None
            else _tuple(available_host_capabilities)
        )
        return cls(
            execution_context=(
                str(execution_context or "").strip() or None
            ),
            available_host_capabilities=available,
            search=str(search or "").strip(),
            spec_ids=_tuple(spec_ids),
            categories=_tuple(categories),
            capabilities=_tuple(capabilities),
            role_tags=_tuple(role_tags),
            include_non_authoring=bool(include_non_authoring),
            admissible_only=bool(admissible_only),
            limit=max(1, min(4096, int(limit or 256))),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_context": self.execution_context,
            "available_host_capabilities": (
                None
                if self.available_host_capabilities is None
                else list(self.available_host_capabilities)
            ),
            "search": self.search,
            "spec_ids": list(self.spec_ids),
            "categories": list(self.categories),
            "capabilities": list(self.capabilities),
            "role_tags": list(self.role_tags),
            "include_non_authoring": self.include_non_authoring,
            "admissible_only": self.admissible_only,
            "limit": self.limit,
        }


def _registry_fingerprint(specs: Sequence[NodeSpec]) -> str:
    payload = [spec.to_dict() for spec in sorted(specs, key=lambda item: item.spec_id)]
    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _resource_bindings(spec: NodeSpec) -> list[dict[str, Any]]:
    return [
        {
            "name": port.name,
            "label": port.label,
            "resource_type": port.port_type,
            "required": bool(port.required),
            "multiple": bool(port.multiple),
            "type_policy": port.type_policy,
            "authoring_role": port.authoring_role,
            "description": port.description,
        }
        for port in spec.inputs
        if port.layer == "resource"
    ]


def _matches_query(spec: NodeSpec, request: BlueprintAuthoringQueryRequest) -> bool:
    if request.spec_ids and spec.spec_id not in set(request.spec_ids):
        return False
    if request.categories and spec.category not in set(request.categories):
        return False
    if request.capabilities and not set(request.capabilities).issubset(
        set(spec.capabilities)
    ):
        return False
    if request.role_tags and not set(request.role_tags).issubset(
        set(spec.role_tags)
    ):
        return False
    if request.search:
        query = request.search.casefold()
        haystack = " ".join(
            [
                spec.spec_id,
                spec.label,
                spec.category,
                spec.description,
                " ".join(spec.capabilities),
                " ".join(spec.role_tags),
                " ".join(port.name for port in spec.inputs),
                " ".join(port.name for port in spec.outputs),
                " ".join(param.name for param in spec.params),
            ]
        ).casefold()
        if query not in haystack:
            return False
    return True


def _context_projection(
    spec: NodeSpec,
    request: BlueprintAuthoringQueryRequest,
) -> dict[str, Any]:
    context = request.execution_context
    if not context:
        return {
            "requested": False,
            "context": None,
            "status": "not_requested",
            "admissible": None,
            "reason_code": "",
            "reason_detail": "",
            "required_host_capabilities": [],
            "missing_host_capabilities": [],
            "host_capability_availability_known": (
                request.available_host_capabilities is not None
            ),
        }

    assessment = assess_node_execution_context(
        spec,
        context,
        available_host_capabilities=request.available_host_capabilities,
    )
    reason_code = ""
    reason_detail = str(assessment.reason or "")
    admissible = assessment.admissible

    if assessment.status == "unsupported":
        reason_code = NODE_EXECUTION_CONTEXT_UNSUPPORTED
    elif assessment.status == "unspecified":
        reason_code = NODE_EXECUTION_CONTEXT_UNSPECIFIED
    elif assessment.missing_host_capabilities:
        reason_code = NODE_EXECUTION_HOST_CAPABILITY_MISSING
    elif (
        assessment.status == "supported"
        and assessment.required_host_capabilities
        and request.available_host_capabilities is None
    ):
        # The spec says the context is supported, but a Brain cannot call it
        # "currently admissible" without knowing whether the required host
        # capabilities are available/materializable in its current authoring
        # context.
        admissible = None
        reason_code = NODE_EXECUTION_HOST_CAPABILITY_AVAILABILITY_UNKNOWN
        reason_detail = (
            "host capability availability was not supplied for this authoring query"
        )

    return {
        "requested": True,
        "context": assessment.context,
        "status": assessment.status,
        "admissible": admissible,
        "reason_code": reason_code,
        "reason_detail": reason_detail,
        "required_host_capabilities": list(
            assessment.required_host_capabilities
        ),
        "missing_host_capabilities": list(
            assessment.missing_host_capabilities
        ),
        "host_capability_availability_known": (
            request.available_host_capabilities is not None
        ),
    }


def _node_projection(
    spec: NodeSpec,
    request: BlueprintAuthoringQueryRequest,
) -> dict[str, Any]:
    context = _context_projection(spec, request)
    runtime = spec.runtime.to_dict() if spec.runtime is not None else None
    return {
        "spec_id": spec.spec_id,
        "label": spec.label,
        "category": spec.category,
        "version": spec.version,
        "description": spec.description,
        "authoring_visibility": spec.authoring_visibility,
        "capabilities": list(spec.capabilities),
        "role_tags": list(spec.role_tags),
        "authoring_requirements": [item.to_dict() for item in spec.authoring_requirements],
        "inputs": [port.to_dict() for port in spec.inputs],
        "outputs": [port.to_dict() for port in spec.outputs],
        "params": [param.to_dict() for param in spec.params],
        "resource_bindings": _resource_bindings(spec),
        "runtime": runtime,
        "execution_compatibility": spec.execution_compatibility.to_dict(),
        "context_assessment": context,
    }


def query_blueprint_authoring_capabilities(
    registry: NodeRegistry,
    request: BlueprintAuthoringQueryRequest | None = None,
    **request_kwargs: Any,
) -> dict[str, Any]:
    """Return a compact machine-readable projection of canonical NodeSpec truth.

    This function performs discovery/filtering only. It does not author a graph,
    select a semantic fallback, materialize a service, compile a RuntimePlan or
    invoke the Runner.
    """

    if request is not None and request_kwargs:
        raise ValueError(
            "pass either BlueprintAuthoringQueryRequest or keyword request fields, not both"
        )
    effective = request or BlueprintAuthoringQueryRequest.build(**request_kwargs)

    all_specs = registry.all()
    source_specs = (
        all_specs
        if effective.include_non_authoring
        else [item for item in all_specs if item.authoring_visibility == "active"]
    )
    matched = [
        spec for spec in source_specs if _matches_query(spec, effective)
    ]

    projected = [_node_projection(spec, effective) for spec in matched]
    if effective.admissible_only:
        projected = [
            item
            for item in projected
            if item["context_assessment"]["admissible"] is True
        ]

    projected = projected[: effective.limit]
    return {
        "schema": BLUEPRINT_AUTHORING_QUERY_SCHEMA,
        "contract": BLUEPRINT_AUTHORING_QUERY_CONTRACT,
        "registry_fingerprint": _registry_fingerprint(all_specs),
        "request": effective.to_dict(),
        "candidate_count": len(projected),
        "candidates": projected,
        "projection_only": True,
        "runtime_invoked": False,
        "hidden_fallback": False,
        "selection_authority": "brain_or_authoring_caller",
    }


def find_admissible_blueprint_nodes(
    registry: NodeRegistry,
    *,
    execution_context: str,
    available_host_capabilities: Iterable[str],
    search: str = "",
    spec_ids: Iterable[str] = (),
    categories: Iterable[str] = (),
    capabilities: Iterable[str] = (),
    role_tags: Iterable[str] = (),
    limit: int = 256,
) -> dict[str, Any]:
    """Convenience filter for a Brain that already knows its authoring intent.

    It only filters canonical registry facts to currently admissible candidates;
    it never silently substitutes one spec for another.
    """

    return query_blueprint_authoring_capabilities(
        registry,
        BlueprintAuthoringQueryRequest.build(
            execution_context=execution_context,
            available_host_capabilities=available_host_capabilities,
            search=search,
            spec_ids=spec_ids,
            categories=categories,
            capabilities=capabilities,
            role_tags=role_tags,
            admissible_only=True,
            limit=limit,
        ),
    )


__all__ = [
    "BLUEPRINT_AUTHORING_QUERY_SCHEMA",
    "BLUEPRINT_AUTHORING_QUERY_CONTRACT",
    "NODE_EXECUTION_HOST_CAPABILITY_AVAILABILITY_UNKNOWN",
    "BlueprintAuthoringQueryRequest",
    "query_blueprint_authoring_capabilities",
    "find_admissible_blueprint_nodes",
]
