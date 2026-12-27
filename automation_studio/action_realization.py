from __future__ import annotations

"""DR1 source-neutral Action Realization capability seam.

The realization layer translates already-grounded evidence into a bounded proposal
for *how an observed semantic transition might be realized*.  It does not choose a
NodeSpec, materialize a Blueprint, create a RuntimePlan, invoke the Runner, own
Capture, or dispatch input.

The seam deliberately separates:

* a stable consumer-facing candidate contract;
* source-specific providers that understand one evidence family; and
* a tiny service/registry that validates provider output before exposing it.

This keeps Human Demonstration as one provider rather than making HD-specific
Blueprint generation a product architecture.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Iterable, Mapping, Protocol


ACTION_REALIZATION_PRIMITIVE_REQUIREMENT_SCHEMA = (
    "action_realization_primitive_requirement_v0_1"
)
ACTION_REALIZATION_CANDIDATE_SCHEMA = "action_realization_candidate_v0_1"
ACTION_REALIZATION_RESULT_SCHEMA = "action_realization_result_v0_1"
ACTION_REALIZATION_CONTRACT = (
    "source_neutral_provider_consumer_action_realization_candidate_exact_evidence_provenance_"
    "unresolved_primitive_requirements_no_nodespec_selection_no_blueprint_materialization_no_"
    "runtimeplan_no_runner_no_capture_no_input_no_registry_or_admission_authority_v0_1"
)

MAPPING_STATUS_UNRESOLVED = "unresolved"
CONFIDENCE_KIND_NOT_SCORED = "not_scored"


class ActionRealizationError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "ACTION_REALIZATION_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any, *, code: str, maximum: int = 1024) -> str:
    if not isinstance(value, str):
        raise ActionRealizationError(code)
    text = value.strip()
    if not text or len(text) > maximum or any(ord(ch) < 32 for ch in text):
        raise ActionRealizationError(code)
    return text


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    ).encode("utf-8")


def _hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value)).hexdigest()


def _json_object(value: Any, *, code: str, allow_empty: bool = False) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ActionRealizationError(code)
    result = deepcopy(dict(value))
    if not allow_empty and not result:
        raise ActionRealizationError(code)
    try:
        _canonical_json(result)
    except Exception as exc:  # pragma: no cover - defensive serialization boundary
        raise ActionRealizationError(code, type(exc).__name__) from exc
    return result


def _string_tuple(values: Iterable[Any], *, code: str, allow_empty: bool = False) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise ActionRealizationError(code)
    result = tuple(sorted({_stable_text(item, code=code) for item in values}))
    if not allow_empty and not result:
        raise ActionRealizationError(code)
    return result


@dataclass(frozen=True, slots=True)
class ActionRealizationPrimitiveRequirement:
    requirement_id: str
    requirement_family: str
    evidence_refs: tuple[str, ...]
    mapping_status: str = MAPPING_STATUS_UNRESOLVED
    mapped_capability_id: str = ""
    mapped_nodespec_id: str = ""
    schema: str = ACTION_REALIZATION_PRIMITIVE_REQUIREMENT_SCHEMA
    contract: str = ACTION_REALIZATION_CONTRACT

    def __post_init__(self) -> None:
        _stable_text(self.requirement_id, code="ACTION_REALIZATION_REQUIREMENT_ID_INVALID")
        _stable_text(self.requirement_family, code="ACTION_REALIZATION_REQUIREMENT_FAMILY_INVALID")
        _string_tuple(self.evidence_refs, code="ACTION_REALIZATION_REQUIREMENT_EVIDENCE_INVALID")
        if self.mapping_status != MAPPING_STATUS_UNRESOLVED:
            raise ActionRealizationError("ACTION_REALIZATION_DR1_MAPPING_STATUS_MUST_REMAIN_UNRESOLVED")
        if str(self.mapped_capability_id or "").strip() or str(self.mapped_nodespec_id or "").strip():
            raise ActionRealizationError("ACTION_REALIZATION_DR1_MAPPING_MUST_REMAIN_EMPTY")

    @classmethod
    def create(
        cls,
        *,
        requirement_family: str,
        evidence_refs: Iterable[str],
    ) -> "ActionRealizationPrimitiveRequirement":
        family = _stable_text(
            requirement_family,
            code="ACTION_REALIZATION_REQUIREMENT_FAMILY_INVALID",
        )
        refs = _string_tuple(
            evidence_refs,
            code="ACTION_REALIZATION_REQUIREMENT_EVIDENCE_INVALID",
        )
        requirement_id = "realization.requirement." + _hash(
            {
                "requirement_family": family,
                "evidence_refs": refs,
                "contract": ACTION_REALIZATION_CONTRACT,
            }
        )[7:31]
        return cls(requirement_id, family, refs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "requirement_id": self.requirement_id,
            "requirement_family": self.requirement_family,
            "evidence_refs": list(self.evidence_refs),
            "mapping_status": self.mapping_status,
            "mapped_capability_id": self.mapped_capability_id,
            "mapped_nodespec_id": self.mapped_nodespec_id,
            "nodespec_selection_performed": False,
            "param_mapping_performed": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "input_dispatched": False,
        }


@dataclass(frozen=True, slots=True)
class ActionRealizationCandidate:
    candidate_id: str
    source_kind: str
    source_evidence_refs: tuple[str, ...]
    environment_contract_id: str
    semantic_action_role: str
    precondition_signature: dict[str, Any]
    effect_signature: dict[str, Any]
    primitive_requirements: tuple[ActionRealizationPrimitiveRequirement, ...]
    ambiguities: tuple[dict[str, Any], ...]
    support: dict[str, Any]
    confidence: dict[str, Any]
    provenance: dict[str, Any]
    schema: str = ACTION_REALIZATION_CANDIDATE_SCHEMA
    contract: str = ACTION_REALIZATION_CONTRACT

    def __post_init__(self) -> None:
        _stable_text(self.candidate_id, code="ACTION_REALIZATION_CANDIDATE_ID_INVALID")
        _stable_text(self.source_kind, code="ACTION_REALIZATION_SOURCE_KIND_INVALID")
        _string_tuple(
            self.source_evidence_refs,
            code="ACTION_REALIZATION_SOURCE_EVIDENCE_INVALID",
        )
        _stable_text(
            self.environment_contract_id,
            code="ACTION_REALIZATION_ENVIRONMENT_CONTRACT_INVALID",
        )
        _stable_text(self.semantic_action_role, code="ACTION_REALIZATION_SEMANTIC_ROLE_INVALID")
        _json_object(self.precondition_signature, code="ACTION_REALIZATION_PRECONDITION_INVALID")
        _json_object(self.effect_signature, code="ACTION_REALIZATION_EFFECT_INVALID")
        if not self.primitive_requirements:
            raise ActionRealizationError("ACTION_REALIZATION_PRIMITIVE_REQUIREMENT_REQUIRED")
        ids = [item.requirement_id for item in self.primitive_requirements]
        if len(ids) != len(set(ids)):
            raise ActionRealizationError("ACTION_REALIZATION_PRIMITIVE_REQUIREMENT_DUPLICATE")
        for item in self.ambiguities:
            _json_object(item, code="ACTION_REALIZATION_AMBIGUITY_INVALID")
        _json_object(self.support, code="ACTION_REALIZATION_SUPPORT_INVALID")
        confidence = _json_object(self.confidence, code="ACTION_REALIZATION_CONFIDENCE_INVALID")
        if confidence != {"kind": CONFIDENCE_KIND_NOT_SCORED, "value": None}:
            raise ActionRealizationError("ACTION_REALIZATION_DR1_CONFIDENCE_MUST_NOT_BE_INVENTED")
        _json_object(self.provenance, code="ACTION_REALIZATION_PROVENANCE_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "candidate_id": self.candidate_id,
            "source_kind": self.source_kind,
            "source_evidence_refs": list(self.source_evidence_refs),
            "environment_contract_id": self.environment_contract_id,
            "semantic_action_role": self.semantic_action_role,
            "precondition_signature": deepcopy(self.precondition_signature),
            "effect_signature": deepcopy(self.effect_signature),
            "primitive_requirements": [item.to_dict() for item in self.primitive_requirements],
            "ambiguities": [deepcopy(item) for item in self.ambiguities],
            "support": deepcopy(self.support),
            "confidence": deepcopy(self.confidence),
            "provenance": deepcopy(self.provenance),
            "candidate_only": True,
            "nodespec_selection_performed": False,
            "param_mapping_performed": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "execution_authority": False,
            "registry_mutated": False,
            "admission_performed": False,
        }


class ActionRealizationProvider(Protocol):
    """Source-specific provider behind the stable realization seam."""

    provider_id: str
    source_kind: str

    def realize(self, source_payload: Mapping[str, Any]) -> tuple[ActionRealizationCandidate, ...]:
        ...


@dataclass(frozen=True, slots=True)
class ActionRealizationResult:
    provider_id: str
    source_kind: str
    candidates: tuple[ActionRealizationCandidate, ...]
    schema: str = ACTION_REALIZATION_RESULT_SCHEMA
    contract: str = ACTION_REALIZATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": True,
            "provider_id": self.provider_id,
            "source_kind": self.source_kind,
            "candidate_count": len(self.candidates),
            "candidates": [item.to_dict() for item in self.candidates],
            "candidate_only": True,
            "provider_execution_authority": False,
            "nodespec_selection_performed": False,
            "param_mapping_performed": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "execution_authority": False,
            "registry_mutated": False,
            "admission_performed": False,
        }


class ActionRealizationService:
    """Small provider registry and consumer-facing projection boundary.

    DR1 intentionally keeps provider resolution exact and local.  It is not a plugin
    runtime and has no lifecycle or execution semantics; it simply prevents consumers
    from depending on Human Demonstration internals.
    """

    def __init__(self, providers: Iterable[ActionRealizationProvider] = ()) -> None:
        self._providers: dict[str, ActionRealizationProvider] = {}
        for provider in providers:
            self.register_provider(provider)

    def register_provider(self, provider: ActionRealizationProvider) -> None:
        provider_id = _stable_text(
            getattr(provider, "provider_id", ""),
            code="ACTION_REALIZATION_PROVIDER_ID_INVALID",
        )
        source_kind = _stable_text(
            getattr(provider, "source_kind", ""),
            code="ACTION_REALIZATION_PROVIDER_SOURCE_KIND_INVALID",
        )
        if source_kind in self._providers:
            existing = self._providers[source_kind]
            raise ActionRealizationError(
                "ACTION_REALIZATION_SOURCE_KIND_PROVIDER_AMBIGUOUS",
                f"{source_kind}:{getattr(existing, 'provider_id', '')}:{provider_id}",
            )
        self._providers[source_kind] = provider

    def provider_ids(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                _stable_text(
                    getattr(provider, "provider_id", ""),
                    code="ACTION_REALIZATION_PROVIDER_ID_INVALID",
                )
                for provider in self._providers.values()
            )
        )

    def realize(
        self,
        *,
        source_kind: str,
        source_payload: Mapping[str, Any],
    ) -> ActionRealizationResult:
        source_kind = _stable_text(source_kind, code="ACTION_REALIZATION_SOURCE_KIND_INVALID")
        if not isinstance(source_payload, Mapping):
            raise ActionRealizationError("ACTION_REALIZATION_SOURCE_PAYLOAD_OBJECT_REQUIRED")
        provider = self._providers.get(source_kind)
        if provider is None:
            raise ActionRealizationError("ACTION_REALIZATION_PROVIDER_UNAVAILABLE", source_kind)
        provider_id = _stable_text(
            getattr(provider, "provider_id", ""),
            code="ACTION_REALIZATION_PROVIDER_ID_INVALID",
        )
        raw_candidates = provider.realize(source_payload)
        if not isinstance(raw_candidates, tuple):
            raise ActionRealizationError("ACTION_REALIZATION_PROVIDER_RESULT_TUPLE_REQUIRED")
        candidates = tuple(sorted(raw_candidates, key=lambda item: item.candidate_id))
        seen: set[str] = set()
        for candidate in candidates:
            if not isinstance(candidate, ActionRealizationCandidate):
                raise ActionRealizationError("ACTION_REALIZATION_PROVIDER_CANDIDATE_TYPE_INVALID")
            if candidate.source_kind != source_kind:
                raise ActionRealizationError("ACTION_REALIZATION_PROVIDER_SOURCE_KIND_MISMATCH")
            if candidate.candidate_id in seen:
                raise ActionRealizationError("ACTION_REALIZATION_PROVIDER_CANDIDATE_DUPLICATE")
            seen.add(candidate.candidate_id)
            # Re-run all invariant checks on a fresh immutable value boundary.
            ActionRealizationCandidate(
                candidate_id=candidate.candidate_id,
                source_kind=candidate.source_kind,
                source_evidence_refs=tuple(candidate.source_evidence_refs),
                environment_contract_id=candidate.environment_contract_id,
                semantic_action_role=candidate.semantic_action_role,
                precondition_signature=deepcopy(candidate.precondition_signature),
                effect_signature=deepcopy(candidate.effect_signature),
                primitive_requirements=tuple(candidate.primitive_requirements),
                ambiguities=tuple(deepcopy(item) for item in candidate.ambiguities),
                support=deepcopy(candidate.support),
                confidence=deepcopy(candidate.confidence),
                provenance=deepcopy(candidate.provenance),
            )
        return ActionRealizationResult(provider_id, source_kind, candidates)


def build_action_realization_candidate(
    *,
    source_kind: str,
    source_evidence_refs: Iterable[str],
    environment_contract_id: str,
    semantic_action_role: str,
    precondition_signature: Mapping[str, Any],
    effect_signature: Mapping[str, Any],
    primitive_requirements: Iterable[ActionRealizationPrimitiveRequirement],
    ambiguities: Iterable[Mapping[str, Any]] = (),
    support: Mapping[str, Any],
    provenance: Mapping[str, Any],
) -> ActionRealizationCandidate:
    source_kind = _stable_text(source_kind, code="ACTION_REALIZATION_SOURCE_KIND_INVALID")
    refs = _string_tuple(source_evidence_refs, code="ACTION_REALIZATION_SOURCE_EVIDENCE_INVALID")
    environment = _stable_text(
        environment_contract_id,
        code="ACTION_REALIZATION_ENVIRONMENT_CONTRACT_INVALID",
    )
    role = _stable_text(semantic_action_role, code="ACTION_REALIZATION_SEMANTIC_ROLE_INVALID")
    precondition = _json_object(precondition_signature, code="ACTION_REALIZATION_PRECONDITION_INVALID")
    effect = _json_object(effect_signature, code="ACTION_REALIZATION_EFFECT_INVALID")
    requirements = tuple(sorted(primitive_requirements, key=lambda item: item.requirement_id))
    if not requirements:
        raise ActionRealizationError("ACTION_REALIZATION_PRIMITIVE_REQUIREMENT_REQUIRED")
    ambiguity_items = tuple(
        sorted(
            (_json_object(item, code="ACTION_REALIZATION_AMBIGUITY_INVALID") for item in ambiguities),
            key=lambda item: _canonical_json(item),
        )
    )
    support_payload = _json_object(support, code="ACTION_REALIZATION_SUPPORT_INVALID")
    provenance_payload = _json_object(provenance, code="ACTION_REALIZATION_PROVENANCE_INVALID")
    identity_payload = {
        "source_kind": source_kind,
        "source_evidence_refs": refs,
        "environment_contract_id": environment,
        "semantic_action_role": role,
        "precondition_signature": precondition,
        "effect_signature": effect,
        "primitive_requirements": [item.to_dict() for item in requirements],
        "ambiguities": list(ambiguity_items),
        "contract": ACTION_REALIZATION_CONTRACT,
    }
    candidate_id = "realization.candidate." + _hash(identity_payload)[7:31]
    return ActionRealizationCandidate(
        candidate_id=candidate_id,
        source_kind=source_kind,
        source_evidence_refs=refs,
        environment_contract_id=environment,
        semantic_action_role=role,
        precondition_signature=precondition,
        effect_signature=effect,
        primitive_requirements=requirements,
        ambiguities=ambiguity_items,
        support=support_payload,
        confidence={"kind": CONFIDENCE_KIND_NOT_SCORED, "value": None},
        provenance=provenance_payload,
    )


__all__ = [
    "ACTION_REALIZATION_CANDIDATE_SCHEMA",
    "ACTION_REALIZATION_CONTRACT",
    "ACTION_REALIZATION_PRIMITIVE_REQUIREMENT_SCHEMA",
    "ACTION_REALIZATION_RESULT_SCHEMA",
    "ActionRealizationCandidate",
    "ActionRealizationError",
    "ActionRealizationPrimitiveRequirement",
    "ActionRealizationProvider",
    "ActionRealizationResult",
    "ActionRealizationService",
    "build_action_realization_candidate",
]
