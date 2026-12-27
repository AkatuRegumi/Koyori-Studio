from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .registry import NodeRegistry
from .specs import KNOWN_EXECUTION_CONTEXTS, NodeSpec


NODE_EXECUTION_CONTEXT_ASSESSMENT_SCHEMA = "node_execution_context_assessment_v0_1"
NODE_EXECUTION_CONTEXT_UNSUPPORTED = "NODE_EXECUTION_CONTEXT_UNSUPPORTED"
NODE_EXECUTION_HOST_CAPABILITY_MISSING = "NODE_EXECUTION_HOST_CAPABILITY_MISSING"
NODE_EXECUTION_CONTEXT_UNSPECIFIED = "NODE_EXECUTION_CONTEXT_UNSPECIFIED"


@dataclass(frozen=True)
class NodeExecutionContextAssessment:
    spec_id: str
    context: str
    status: str
    admissible: bool | None
    required_host_capabilities: tuple[str, ...] = ()
    missing_host_capabilities: tuple[str, ...] = ()
    reason: str = ""
    schema: str = NODE_EXECUTION_CONTEXT_ASSESSMENT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "spec_id": self.spec_id,
            "context": self.context,
            "status": self.status,
            "admissible": self.admissible,
            "required_host_capabilities": list(self.required_host_capabilities),
            "missing_host_capabilities": list(self.missing_host_capabilities),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class NodeExecutionContextIssue:
    code: str
    node_id: str
    spec_id: str
    context: str
    reason: str
    missing_host_capabilities: tuple[str, ...] = ()
    provenance: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "node_id": self.node_id,
            "spec_id": self.spec_id,
            "context": self.context,
            "reason": self.reason,
            "missing_host_capabilities": list(self.missing_host_capabilities),
            "provenance": dict(self.provenance),
        }


@dataclass(frozen=True)
class RuntimePlanHostCapabilityRequirementClaim:
    capability: str
    node_id: str
    spec_id: str
    context: str
    provenance: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "node_id": self.node_id,
            "spec_id": self.spec_id,
            "context": self.context,
            "provenance": dict(self.provenance),
        }


@dataclass(frozen=True)
class RuntimePlanHostCapabilityRequirements:
    context: str
    required_host_capabilities: tuple[str, ...]
    claims: tuple[RuntimePlanHostCapabilityRequirementClaim, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "runtime_plan_host_capability_requirements_v0_1",
            "context": self.context,
            "required_host_capabilities": list(self.required_host_capabilities),
            "claim_count": len(self.claims),
            "claims": [item.to_dict() for item in self.claims],
            "deduplicated": True,
            "runtime_plan_owned_projection": True,
        }


class NodeExecutionContextAdmissionError(ValueError):
    def __init__(self, issues: Iterable[NodeExecutionContextIssue]) -> None:
        normalized = tuple(issues)
        if not normalized:
            raise ValueError("NodeExecutionContextAdmissionError requires at least one issue")
        self.issues = normalized
        first = normalized[0]
        self.code = first.code
        self.detail = "; ".join(
            (
                f"{item.code}:node={item.node_id}:spec={item.spec_id}:"
                f"context={item.context}:reason={item.reason}:"
                f"missing={','.join(item.missing_host_capabilities) or '-'}"
            )
            for item in normalized
        )
        super().__init__(self.detail)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": self.code,
            "issues": [item.to_dict() for item in self.issues],
        }


def _normalize_context(context: str) -> str:
    normalized = str(context or "").strip()
    if normalized not in KNOWN_EXECUTION_CONTEXTS:
        raise ValueError(f"NODE_EXECUTION_CONTEXT_UNKNOWN:{normalized}")
    return normalized


def assess_node_execution_context(
    spec: NodeSpec,
    context: str,
    *,
    available_host_capabilities: Iterable[str] | None = None,
) -> NodeExecutionContextAssessment:
    normalized_context = _normalize_context(context)
    compatibility = spec.execution_compatibility
    status = compatibility.status_for(normalized_context)
    requirements = compatibility.requirements_for(normalized_context)

    if status == "unsupported":
        return NodeExecutionContextAssessment(
            spec_id=spec.spec_id,
            context=normalized_context,
            status=status,
            admissible=False,
            required_host_capabilities=requirements,
            reason=(
                compatibility.reason_for(normalized_context)
                or NODE_EXECUTION_CONTEXT_UNSUPPORTED
            ),
        )

    if status == "unspecified":
        return NodeExecutionContextAssessment(
            spec_id=spec.spec_id,
            context=normalized_context,
            status=status,
            admissible=None,
            reason=NODE_EXECUTION_CONTEXT_UNSPECIFIED,
        )

    missing: tuple[str, ...] = ()
    if available_host_capabilities is not None:
        available = {
            str(item or "").strip()
            for item in available_host_capabilities
            if str(item or "").strip()
        }
        missing = tuple(item for item in requirements if item not in available)

    return NodeExecutionContextAssessment(
        spec_id=spec.spec_id,
        context=normalized_context,
        status=status,
        admissible=not bool(missing),
        required_host_capabilities=requirements,
        missing_host_capabilities=missing,
        reason=(
            NODE_EXECUTION_HOST_CAPABILITY_MISSING
            if missing
            else ""
        ),
    )


def runtime_plan_execution_context_requirements(
    plan: Any,
    registry: NodeRegistry,
    context: str,
) -> RuntimePlanHostCapabilityRequirements:
    normalized_context = _normalize_context(context)
    claims: list[RuntimePlanHostCapabilityRequirementClaim] = []
    unique: set[str] = set()
    for node in list(getattr(plan, "nodes", []) or []):
        if not bool(getattr(node, "enabled", True)):
            continue
        spec_id = str(getattr(node, "spec", "") or "")
        if not spec_id or not registry.has(spec_id):
            continue
        compatibility = registry.get(spec_id).execution_compatibility
        if compatibility.status_for(normalized_context) != "supported":
            continue
        provenance_raw = getattr(node, "provenance", {}) or {}
        provenance = (
            {str(key): str(value) for key, value in provenance_raw.items()}
            if isinstance(provenance_raw, dict)
            else {}
        )
        for capability in compatibility.requirements_for(normalized_context):
            normalized_capability = str(capability or "").strip()
            if not normalized_capability:
                continue
            unique.add(normalized_capability)
            claims.append(
                RuntimePlanHostCapabilityRequirementClaim(
                    capability=normalized_capability,
                    node_id=str(getattr(node, "id", "") or ""),
                    spec_id=spec_id,
                    context=normalized_context,
                    provenance=provenance,
                )
            )
    return RuntimePlanHostCapabilityRequirements(
        context=normalized_context,
        required_host_capabilities=tuple(sorted(unique)),
        claims=tuple(claims),
    )


def runtime_plan_execution_context_issues(
    plan: Any,
    registry: NodeRegistry,
    context: str,
    *,
    available_host_capabilities: Iterable[str] | None = None,
) -> tuple[NodeExecutionContextIssue, ...]:
    issues: list[NodeExecutionContextIssue] = []
    for node in list(getattr(plan, "nodes", []) or []):
        if not bool(getattr(node, "enabled", True)):
            continue
        spec_id = str(getattr(node, "spec", "") or "")
        if not spec_id or not registry.has(spec_id):
            continue
        assessment = assess_node_execution_context(
            registry.get(spec_id),
            context,
            available_host_capabilities=available_host_capabilities,
        )
        if assessment.admissible is not False:
            continue
        code = (
            NODE_EXECUTION_HOST_CAPABILITY_MISSING
            if assessment.missing_host_capabilities
            else NODE_EXECUTION_CONTEXT_UNSUPPORTED
        )
        provenance_raw = getattr(node, "provenance", {}) or {}
        provenance = (
            {str(key): str(value) for key, value in provenance_raw.items()}
            if isinstance(provenance_raw, dict)
            else {}
        )
        issues.append(
            NodeExecutionContextIssue(
                code=code,
                node_id=str(getattr(node, "id", "") or ""),
                spec_id=spec_id,
                context=assessment.context,
                reason=assessment.reason or code,
                missing_host_capabilities=assessment.missing_host_capabilities,
                provenance=provenance,
            )
        )
    return tuple(issues)


def require_runtime_plan_execution_context(
    plan: Any,
    registry: NodeRegistry,
    context: str,
    *,
    available_host_capabilities: Iterable[str] | None = None,
) -> tuple[NodeExecutionContextIssue, ...]:
    issues = runtime_plan_execution_context_issues(
        plan,
        registry,
        context,
        available_host_capabilities=available_host_capabilities,
    )
    if issues:
        raise NodeExecutionContextAdmissionError(issues)
    return issues
