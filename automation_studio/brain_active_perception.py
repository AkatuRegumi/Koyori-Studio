from __future__ import annotations

"""EC1 bounded active-perception orchestration for Brain Embodiment.

EC1 closes the local gap between a routed BE4 ``OBSERVATION_REQUEST`` work item
and Koyori's already-existing read-only perception owners.  The Brain may ask for
one *typed, product-advertised observation capability*; it never receives a
capture handle, arbitrary filesystem path, ROI coordinate authority, OCR/model
runtime, SceneState write authority, or a second scheduler.

The product owns the binding from an opaque capability id to one local observation
owner and fixed target semantics.  One explicit call materializes one bounded
plan, invokes exactly one registered owner once, validates freshness/deadline and
payload budgets, optionally registers owner-produced ephemeral visual artifacts
through the sealed EC0 attachment repository, resolves the BE4 work item, and
returns ordinary BE1 source facts for a later Brain turn.

There is intentionally no retry loop and no direct dependency on Capture,
RuntimePlan, Runner, InputService, UI Automation, OCR, YOLO, or network code.
Those systems remain behind their existing local product owners/adapters.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import time
from typing import Any, Callable, Mapping, Sequence

from automation_studio.brain_context_projection import (
    BrainContextProjection,
    BrainContextSourceFact,
    create_brain_context_source_fact,
)
from automation_studio.brain_sensory_attachment import (
    SENSORY_ATTACHMENT_KINDS,
    BrainSensoryAttachmentRef,
    BrainSensoryAttachmentRepository,
)
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskWorkItem
from automation_studio.brain_operation_lifecycle import (
    BrainOperationSupervisor,
    OP_COMPLETED,
    OP_FAILED,
    OP_TIMED_OUT_KNOWN_NO_EFFECT,
    OP_CANCELLED,
)


BRAIN_ACTIVE_PERCEPTION_CONTRACT = (
    "ec1_product_advertised_typed_observation_capability_exact_be4_work_and_fresh_be1_"
    "grounding_product_owned_target_owner_binding_bounded_deadline_result_and_payload_"
    "budgets_exactly_one_local_owner_invocation_normal_evidence_plus_optional_ec0_"
    "attachment_refs_no_brain_capture_filesystem_roi_coordinate_model_runtime_scene_truth_"
    "runtimeplan_runner_input_memory_capability_trust_network_second_scheduler_retry_or_"
    "hidden_fallback_authority_hard_owner_timeout_cancel_late_result_discard_authoritative_"
    "catalog_reobservation_bootstrap_v0_2"
)
BRAIN_OBSERVATION_CAPABILITY_SCHEMA = "brain_observation_capability_binding_v0_1"
BRAIN_OBSERVATION_PLAN_SCHEMA = "brain_observation_plan_v0_1"
BRAIN_OBSERVATION_RESULT_SCHEMA = "brain_observation_result_v0_1"
BRAIN_OBSERVATION_LOCAL_EVIDENCE_SCHEMA = "brain_observation_local_evidence_v0_1"
BRAIN_OBSERVATION_LOCAL_ARTIFACT_SCHEMA = "brain_observation_local_artifact_candidate_v0_1"
BRAIN_OBSERVATION_LOCAL_BUNDLE_SCHEMA = "brain_observation_local_bundle_v0_1"
BRAIN_ACTIVE_PERCEPTION_DIAGNOSTICS_SCHEMA = "brain_active_perception_diagnostics_v0_1"

OBSERVATION_ROUTE_OWNER = "resident.cognition.observation_request"
OBSERVATION_WORK_KIND = "OBSERVATION_REQUEST"
OBSERVATION_SOURCE_KINDS = frozenset(
    {
        "SCENE_STATE",
        "IMAGE_FRAME",
        "IMAGE_ROI",
        "DOCUMENT_PAGE",
        "UI_ACCESSIBILITY",
        "OCR_TEXT",
        "VISUAL_OBSERVER",
        "PROCESS_WINDOW_STATE",
        "AUDIO_CLIP",
    }
)

RESULT_OBSERVED = "OBSERVED"
RESULT_FAILED = "FAILED"
RESULT_TIMED_OUT = "TIMED_OUT"
RESULT_CANCELLED = "CANCELLED"

MAX_BINDINGS = 128
MAX_OWNER_ID_CHARS = 256
MAX_CAPABILITY_ID_CHARS = 512
MAX_TARGET_REF_CHARS = 512
MAX_LOCAL_EVIDENCE_ITEMS = 16
MAX_LOCAL_ARTIFACTS = 8
MAX_LOCAL_EVIDENCE_PAYLOAD_BYTES = 12 * 1024
DEFAULT_RESULT_TTL_MS = 2 * 60 * 1000


class BrainActivePerceptionError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BrainActivePerceptionError("EC1_VALUE_NOT_JSON_SAFE") from exc


def _digest(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, *, code: str, limit: int = 512, allow_empty: bool = False) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > limit or any(ord(ch) < 9 for ch in result):
        raise BrainActivePerceptionError(code)
    return result


def _positive_int(value: Any, *, code: str, minimum: int = 1, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BrainActivePerceptionError(code)
    if value < minimum or (maximum is not None and value > maximum):
        raise BrainActivePerceptionError(code)
    return int(value)


def _tuple_text(values: Sequence[str], *, code: str, limit: int, max_items: int) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)) or len(values) > max_items:
        raise BrainActivePerceptionError(code)
    result: list[str] = []
    for raw in values:
        item = _text(raw, code=code, limit=limit)
        if item not in result:
            result.append(item)
    return tuple(result)


def _contains_binary(value: Any) -> bool:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True
    if isinstance(value, Mapping):
        return any(_contains_binary(k) or _contains_binary(v) for k, v in value.items())
    if isinstance(value, (list, tuple, set)):
        return any(_contains_binary(item) for item in value)
    return False


def _safe_mapping(value: Mapping[str, Any], *, code: str, max_bytes: int) -> dict[str, Any]:
    if not isinstance(value, Mapping) or _contains_binary(value):
        raise BrainActivePerceptionError(code)
    encoded = _canonical_json(dict(value))
    if len(encoded.encode("utf-8")) > int(max_bytes):
        raise BrainActivePerceptionError("EC1_EVIDENCE_PAYLOAD_BUDGET_EXCEEDED")
    return json.loads(encoded)


def _artifact_kind_for_role(role: str, role_map: Sequence[tuple[str, str]]) -> str:
    normalized = str(role or "").strip()
    for known_role, kind in role_map:
        if normalized == known_role:
            return kind
    return ""


@dataclass(frozen=True, slots=True)
class BrainObservationCapabilityBinding:
    """Product-owned capability advertised to the Brain as an AVAILABLE_CAPABILITY.

    ``capability_ref`` is the only valid BE3 subject ref for this binding.
    ``binding_id`` is the candidate_ref the Brain may request.  Neither value is a
    filesystem path, capture backend id, model id, nor executable endpoint.
    """

    binding_id: str
    capability_ref: str
    owner_id: str
    target_ref: str
    source_kinds: tuple[str, ...]
    artifact_role_kind_map: tuple[tuple[str, str], ...] = (
        ("desktop_full", "IMAGE_FRAME"),
        ("foreground_window", "IMAGE_ROI"),
    )
    allowed_goal_refs: tuple[str, ...] = ()
    deadline_ms: int = 5_000
    max_fresh_age_ms: int = 5_000
    max_evidence_items: int = 4
    max_attachment_items: int = 2
    max_evidence_payload_bytes: int = MAX_LOCAL_EVIDENCE_PAYLOAD_BYTES
    schema: str = BRAIN_OBSERVATION_CAPABILITY_SCHEMA

    def __post_init__(self) -> None:
        _text(self.binding_id, code="EC1_BINDING_ID_INVALID", limit=MAX_CAPABILITY_ID_CHARS)
        _text(self.capability_ref, code="EC1_CAPABILITY_REF_INVALID", limit=MAX_CAPABILITY_ID_CHARS)
        _text(self.owner_id, code="EC1_OWNER_ID_INVALID", limit=MAX_OWNER_ID_CHARS)
        _text(self.target_ref, code="EC1_TARGET_REF_INVALID", limit=MAX_TARGET_REF_CHARS)
        kinds = _tuple_text(self.source_kinds, code="EC1_SOURCE_KINDS_INVALID", limit=64, max_items=16)
        if not kinds or any(item not in OBSERVATION_SOURCE_KINDS for item in kinds):
            raise BrainActivePerceptionError("EC1_SOURCE_KIND_UNSUPPORTED")
        if len(self.artifact_role_kind_map) > 16:
            raise BrainActivePerceptionError("EC1_ARTIFACT_ROLE_MAP_INVALID")
        seen_roles: set[str] = set()
        for role, kind in self.artifact_role_kind_map:
            normalized_role = _text(role, code="EC1_ARTIFACT_ROLE_INVALID", limit=128)
            normalized_kind = _text(kind, code="EC1_ARTIFACT_KIND_INVALID", limit=64).upper()
            if normalized_role in seen_roles or normalized_kind not in SENSORY_ATTACHMENT_KINDS:
                raise BrainActivePerceptionError("EC1_ARTIFACT_ROLE_MAP_INVALID")
            seen_roles.add(normalized_role)
        _tuple_text(self.allowed_goal_refs, code="EC1_ALLOWED_GOAL_REFS_INVALID", limit=512, max_items=32)
        _positive_int(self.deadline_ms, code="EC1_DEADLINE_INVALID", minimum=100, maximum=120_000)
        _positive_int(self.max_fresh_age_ms, code="EC1_FRESH_AGE_INVALID", minimum=100, maximum=10 * 60 * 1000)
        _positive_int(self.max_evidence_items, code="EC1_EVIDENCE_ITEM_BUDGET_INVALID", maximum=MAX_LOCAL_EVIDENCE_ITEMS)
        _positive_int(self.max_attachment_items, code="EC1_ATTACHMENT_ITEM_BUDGET_INVALID", maximum=MAX_LOCAL_ARTIFACTS)
        _positive_int(
            self.max_evidence_payload_bytes,
            code="EC1_EVIDENCE_PAYLOAD_BUDGET_INVALID",
            minimum=512,
            maximum=MAX_LOCAL_EVIDENCE_PAYLOAD_BYTES,
        )

    @property
    def attachment_kinds(self) -> tuple[str, ...]:
        result: list[str] = []
        for _, kind in self.artifact_role_kind_map:
            if kind in self.source_kinds and kind not in result:
                result.append(kind)
        return tuple(result)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": BRAIN_ACTIVE_PERCEPTION_CONTRACT,
            "binding_id": self.binding_id,
            "capability_ref": self.capability_ref,
            "target_ref": self.target_ref,
            "source_kinds": list(self.source_kinds),
            "attachment_kinds": list(self.attachment_kinds),
            "allowed_goal_refs": list(self.allowed_goal_refs),
            "deadline_ms": int(self.deadline_ms),
            "max_fresh_age_ms": int(self.max_fresh_age_ms),
            "max_evidence_items": int(self.max_evidence_items),
            "max_attachment_items": int(self.max_attachment_items),
            "max_evidence_payload_bytes": int(self.max_evidence_payload_bytes),
            "product_owned": True,
            "provider_mutable": False,
            "owner_id_exposed_to_brain": False,
            "brain_selects_capture_backend": False,
            "brain_supplies_roi_coordinates": False,
            "brain_supplies_filesystem_path": False,
            "brain_supplies_model_id": False,
            "local_owner_performs_observation": True,
        }


@dataclass(frozen=True, slots=True)
class BrainObservationPlan:
    plan_id: str
    session_id: str
    work_ref: str
    route_ticket_id: str
    goal_ref: str
    binding_id: str
    capability_ref: str
    owner_id: str
    target_ref: str
    source_kinds: tuple[str, ...]
    source_evidence_refs: tuple[str, ...]
    grounding_mode: str
    capability_catalog_digest: str
    current_projection_digest: str
    created_at_ms: int
    deadline_at_ms: int
    max_fresh_age_ms: int
    max_evidence_items: int
    max_attachment_items: int
    max_evidence_payload_bytes: int
    schema: str = BRAIN_OBSERVATION_PLAN_SCHEMA
    contract: str = BRAIN_ACTIVE_PERCEPTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "plan_id": self.plan_id,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "route_ticket_id": self.route_ticket_id,
            "goal_ref": self.goal_ref,
            "binding_id": self.binding_id,
            "capability_ref": self.capability_ref,
            "target_ref": self.target_ref,
            "source_kinds": list(self.source_kinds),
            "source_evidence_refs": list(self.source_evidence_refs),
            "grounding_mode": self.grounding_mode,
            "capability_catalog_digest": self.capability_catalog_digest,
            "current_projection_digest": self.current_projection_digest,
            "created_at_ms": int(self.created_at_ms),
            "deadline_at_ms": int(self.deadline_at_ms),
            "max_fresh_age_ms": int(self.max_fresh_age_ms),
            "max_evidence_items": int(self.max_evidence_items),
            "max_attachment_items": int(self.max_attachment_items),
            "max_evidence_payload_bytes": int(self.max_evidence_payload_bytes),
            "product_owned": True,
            "provider_mutable": False,
            "owner_id_exposed_to_brain": False,
            "brain_capture_authority": False,
            "direct_body_authority": False,
        }


@dataclass(frozen=True, slots=True)
class LocalObservationEvidence:
    evidence_ref: str
    kind: str
    source_schema: str
    payload: Mapping[str, Any]
    summary: str
    observed_at_ms: int
    expires_at_ms: int = 0
    provenance_refs: tuple[str, ...] = ()
    relevance_terms: tuple[str, ...] = ()
    schema: str = BRAIN_OBSERVATION_LOCAL_EVIDENCE_SCHEMA

    def __post_init__(self) -> None:
        _text(self.evidence_ref, code="EC1_LOCAL_EVIDENCE_REF_INVALID")
        normalized_kind = _text(self.kind, code="EC1_LOCAL_EVIDENCE_KIND_INVALID", limit=64).upper()
        if normalized_kind not in OBSERVATION_SOURCE_KINDS:
            raise BrainActivePerceptionError("EC1_LOCAL_EVIDENCE_KIND_UNSUPPORTED")
        _text(self.source_schema, code="EC1_LOCAL_EVIDENCE_SCHEMA_INVALID", limit=256)
        _text(self.summary, code="EC1_LOCAL_EVIDENCE_SUMMARY_INVALID", limit=1_500)
        _positive_int(self.observed_at_ms, code="EC1_LOCAL_EVIDENCE_OBSERVED_AT_INVALID")
        if self.expires_at_ms:
            _positive_int(self.expires_at_ms, code="EC1_LOCAL_EVIDENCE_EXPIRES_AT_INVALID")
            if self.expires_at_ms <= self.observed_at_ms:
                raise BrainActivePerceptionError("EC1_LOCAL_EVIDENCE_EXPIRY_INVALID")
        if _contains_binary(self.payload):
            raise BrainActivePerceptionError("EC1_LOCAL_EVIDENCE_BINARY_FORBIDDEN")
        _tuple_text(self.provenance_refs, code="EC1_LOCAL_EVIDENCE_PROVENANCE_INVALID", limit=512, max_items=16)
        _tuple_text(self.relevance_terms, code="EC1_LOCAL_EVIDENCE_TERMS_INVALID", limit=256, max_items=32)

    def to_dict(self, *, max_payload_bytes: int = MAX_LOCAL_EVIDENCE_PAYLOAD_BYTES) -> dict[str, Any]:
        payload = _safe_mapping(self.payload, code="EC1_LOCAL_EVIDENCE_PAYLOAD_INVALID", max_bytes=max_payload_bytes)
        return {
            "schema": self.schema,
            "evidence_ref": self.evidence_ref,
            "kind": self.kind,
            "source_schema": self.source_schema,
            "payload": payload,
            "summary": self.summary,
            "observed_at_ms": int(self.observed_at_ms),
            "expires_at_ms": int(self.expires_at_ms),
            "provenance_refs": list(self.provenance_refs),
            "relevance_terms": list(self.relevance_terms),
            "raw_media_embedded": False,
            "local_truth_mutated": False,
        }


@dataclass(frozen=True, slots=True)
class LocalSensoryArtifactCandidate:
    kind: str
    path: str = field(repr=False, compare=False)
    source_refs: tuple[str, ...] = ()
    provenance_refs: tuple[str, ...] = ()
    observed_at_ms: int = 0
    expires_at_ms: int = 0
    media_type: str = ""
    role: str = ""
    schema: str = BRAIN_OBSERVATION_LOCAL_ARTIFACT_SCHEMA

    def __post_init__(self) -> None:
        kind = _text(self.kind, code="EC1_LOCAL_ARTIFACT_KIND_INVALID", limit=64).upper()
        if kind not in SENSORY_ATTACHMENT_KINDS:
            raise BrainActivePerceptionError("EC1_LOCAL_ARTIFACT_KIND_UNSUPPORTED")
        _text(self.path, code="EC1_LOCAL_ARTIFACT_PATH_INVALID", limit=4096)
        _tuple_text(self.source_refs, code="EC1_LOCAL_ARTIFACT_SOURCE_REFS_INVALID", limit=512, max_items=8)
        _tuple_text(self.provenance_refs, code="EC1_LOCAL_ARTIFACT_PROVENANCE_INVALID", limit=512, max_items=16)
        if self.observed_at_ms:
            _positive_int(self.observed_at_ms, code="EC1_LOCAL_ARTIFACT_OBSERVED_AT_INVALID")
        if self.expires_at_ms:
            _positive_int(self.expires_at_ms, code="EC1_LOCAL_ARTIFACT_EXPIRES_AT_INVALID")
            if self.observed_at_ms and self.expires_at_ms <= self.observed_at_ms:
                raise BrainActivePerceptionError("EC1_LOCAL_ARTIFACT_EXPIRY_INVALID")

    def public_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "kind": self.kind,
            "role": self.role,
            "source_refs": list(self.source_refs),
            "provenance_refs": list(self.provenance_refs),
            "observed_at_ms": int(self.observed_at_ms),
            "expires_at_ms": int(self.expires_at_ms),
            "media_type": self.media_type,
            "filesystem_path_exposed": False,
            "raw_media_embedded": False,
        }


@dataclass(frozen=True, slots=True)
class LocalObservationBundle:
    ok: bool
    reason: str
    owner_id: str
    target_ref: str
    evidence: tuple[LocalObservationEvidence, ...] = ()
    artifacts: tuple[LocalSensoryArtifactCandidate, ...] = ()
    schema: str = BRAIN_OBSERVATION_LOCAL_BUNDLE_SCHEMA

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "ok": bool(self.ok),
            "reason": str(self.reason),
            "target_ref": str(self.target_ref),
            "evidence_count": len(self.evidence),
            "artifacts": [item.public_dict() for item in self.artifacts],
            "owner_id_exposed_to_brain": False,
            "filesystem_path_exposed": False,
            "raw_media_embedded": False,
            "execution_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BrainActivePerceptionResult:
    result_id: str
    session_id: str
    work_ref: str
    plan_id: str
    binding_id: str
    capability_ref: str
    target_ref: str
    status: str
    ok: bool
    reason: str
    observed_at_ms: int
    completed_at_ms: int
    evidence_refs: tuple[str, ...]
    attachment_refs: tuple[BrainSensoryAttachmentRef, ...]
    source_evidence_refs: tuple[str, ...]
    operation_state: str = OP_COMPLETED
    effect_known: bool = True
    retry_safe: bool = False
    late_result_possible: bool = False
    owner_invocation_count: int = 1
    schema: str = BRAIN_OBSERVATION_RESULT_SCHEMA
    contract: str = BRAIN_ACTIVE_PERCEPTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "result_id": self.result_id,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "plan_id": self.plan_id,
            "binding_id": self.binding_id,
            "capability_ref": self.capability_ref,
            "target_ref": self.target_ref,
            "status": self.status,
            "ok": bool(self.ok),
            "reason": self.reason,
            "observed_at_ms": int(self.observed_at_ms),
            "completed_at_ms": int(self.completed_at_ms),
            "evidence_refs": list(self.evidence_refs),
            "attachments": [item.to_dict() for item in self.attachment_refs],
            "attachment_count": len(self.attachment_refs),
            "source_evidence_refs": list(self.source_evidence_refs),
            "operation_state": self.operation_state,
            "effect_known": bool(self.effect_known),
            "retry_safe": bool(self.retry_safe),
            "late_result_possible": bool(self.late_result_possible),
            "owner_invocation_count": int(self.owner_invocation_count),
            "filesystem_path_exposed": False,
            "raw_media_embedded": False,
            "local_owner_performed_observation": True,
            "scene_truth_mutated": False,
            "brain_capture_authority": False,
            "runtime_plan_created": False,
            "runner_dispatched": False,
            "input_authority": False,
            "automatic_retry": False,
            "hidden_fallback": False,
        }


ObservationOwner = Callable[[BrainObservationPlan], LocalObservationBundle]


class BrainActivePerceptionCoordinator:
    """Explicit-call EC1 coordinator over product-owned local observation owners."""

    def __init__(
        self,
        kernel: BrainTaskKernel,
        bindings: Sequence[BrainObservationCapabilityBinding],
        owners: Mapping[str, ObservationOwner],
        *,
        sensory_attachment_repository: BrainSensoryAttachmentRepository | None = None,
        max_recent_results_per_session: int = 16,
        result_ttl_ms: int = DEFAULT_RESULT_TTL_MS,
    ) -> None:
        if not isinstance(kernel, BrainTaskKernel):
            raise BrainActivePerceptionError("EC1_KERNEL_TYPE_INVALID")
        if not 1 <= len(bindings) <= MAX_BINDINGS:
            raise BrainActivePerceptionError("EC1_BINDING_COUNT_INVALID")
        if not isinstance(owners, Mapping):
            raise BrainActivePerceptionError("EC1_OWNER_MAP_INVALID")
        _positive_int(max_recent_results_per_session, code="EC1_RESULT_BUDGET_INVALID", maximum=128)
        _positive_int(result_ttl_ms, code="EC1_RESULT_TTL_INVALID", minimum=1_000, maximum=10 * 60 * 1000)
        self._kernel = kernel
        self._repo = sensory_attachment_repository
        self._result_budget = int(max_recent_results_per_session)
        self._result_ttl_ms = int(result_ttl_ms)
        self._bindings: dict[str, BrainObservationCapabilityBinding] = {}
        self._capability_refs: set[str] = set()
        for binding in bindings:
            if not isinstance(binding, BrainObservationCapabilityBinding):
                raise BrainActivePerceptionError("EC1_BINDING_TYPE_INVALID")
            if binding.binding_id in self._bindings or binding.capability_ref in self._capability_refs:
                raise BrainActivePerceptionError("EC1_BINDING_DUPLICATE")
            if binding.owner_id not in owners or not callable(owners[binding.owner_id]):
                raise BrainActivePerceptionError("EC1_BINDING_OWNER_UNAVAILABLE")
            if binding.attachment_kinds and self._repo is None:
                raise BrainActivePerceptionError("EC1_ATTACHMENT_REPOSITORY_REQUIRED")
            self._bindings[binding.binding_id] = binding
            self._capability_refs.add(binding.capability_ref)
        self._owners = dict(owners)
        self._plans: dict[str, BrainObservationPlan] = {}
        self._work_plan: dict[tuple[str, str], str] = {}
        self._consumed_plans: set[str] = set()
        self._results: dict[str, list[tuple[BrainActivePerceptionResult, tuple[BrainContextSourceFact, ...]]]] = {}
        self._owner_invocation_count = 0
        self._released_session_count = 0
        self._released_plan_count = 0
        self._released_result_count = 0
        self._operation_supervisor = BrainOperationSupervisor(name="ec1-observation-owner")
        self._capability_catalog_digest = _digest([
            self._bindings[key].to_dict() for key in sorted(self._bindings)
        ])

    def authoritative_capability_refs(self) -> tuple[str, ...]:
        return tuple(sorted(self._capability_refs))

    @property
    def capability_catalog_digest(self) -> str:
        return self._capability_catalog_digest

    def cancel_plan(self, plan_id: str, *, reason: str = "ec1_local_cancel") -> bool:
        return self._operation_supervisor.cancel(str(plan_id or ""), reason=reason)

    def cancel_session(self, session_id: str, *, reason: str = "session_cancelled") -> int:
        """Accepted exact-plan signals, not terminal/cleanup confirmations."""
        return sum(
            self._operation_supervisor.cancel(plan.plan_id, reason=reason)
            for plan in tuple(self._plans.values()) if plan.session_id == session_id
        )

    def cancel_all(self, *, reason: str = "ec1_local_cancel") -> int:
        return self._operation_supervisor.cancel_all(reason=reason)

    def release_session(self, session_id: str) -> dict[str, int]:
        session = str(session_id or "").strip()
        if not session:
            raise BrainActivePerceptionError("EC1_RELEASE_SESSION_ID_REQUIRED")
        if self._operation_supervisor.active_count() > 0:
            raise BrainActivePerceptionError("EC1_RELEASE_ACTIVE_OPERATION_FORBIDDEN")
        plan_ids = {plan_id for plan_id, plan in self._plans.items() if plan.session_id == session}
        for plan_id in plan_ids:
            self._plans.pop(plan_id, None)
        for key in [key for key in self._work_plan if key[0] == session]:
            self._work_plan.pop(key, None)
        self._consumed_plans.difference_update(plan_ids)
        result_count = len(self._results.pop(session, []))
        self._released_session_count += 1
        self._released_plan_count += len(plan_ids)
        self._released_result_count += result_count
        return {"released_session_count": 1, "released_plan_count": len(plan_ids), "released_result_count": result_count}

    def _pending_observation_work(self, session_id: str, work_ref: str) -> BrainTaskWorkItem:
        session = self._kernel.session(session_id)
        if session.status != "RUNNING":
            raise BrainActivePerceptionError("EC1_SESSION_NOT_RUNNING")
        try:
            work = session.outstanding_work[work_ref]
        except KeyError as exc:
            raise BrainActivePerceptionError("EC1_WORK_NOT_FOUND") from exc
        if work.status != "PENDING":
            raise BrainActivePerceptionError("EC1_WORK_NOT_PENDING")
        if work.work_kind != OBSERVATION_WORK_KIND or work.route_owner != OBSERVATION_ROUTE_OWNER:
            raise BrainActivePerceptionError("EC1_WORK_NOT_OBSERVATION_REQUEST")
        return work

    def available_capability_source_facts(self, *, now_ms: int | None = None) -> tuple[BrainContextSourceFact, ...]:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        result: list[BrainContextSourceFact] = []
        for binding in sorted(self._bindings.values(), key=lambda item: item.binding_id):
            public = binding.to_dict()
            result.append(
                create_brain_context_source_fact(
                    kind="AVAILABLE_CAPABILITY",
                    ref=binding.capability_ref,
                    source_schema=BRAIN_OBSERVATION_CAPABILITY_SCHEMA,
                    payload={
                        "binding_id": binding.binding_id,
                        "capability_ref": binding.capability_ref,
                        "target_ref": binding.target_ref,
                        "source_kinds": list(binding.source_kinds),
                        "attachment_kinds": list(binding.attachment_kinds),
                        "deadline_ms": binding.deadline_ms,
                        "max_fresh_age_ms": binding.max_fresh_age_ms,
                        "request_contract": {
                            "intent_kind": "REQUEST_OBSERVATION",
                            "subject_ref": binding.capability_ref,
                            "candidate_ref": binding.binding_id,
                        },
                        "product_owned": True,
                        "brain_selects_capture_backend": False,
                        "brain_supplies_roi_coordinates": False,
                        "brain_supplies_filesystem_path": False,
                    },
                    summary=(
                        f"Active perception capability {binding.binding_id} can request bounded local "
                        f"{', '.join(binding.source_kinds)} evidence for {binding.target_ref}."
                    ),
                    observed_at_ms=max(1, now),
                    freshness="NOT_APPLICABLE",
                    priority=90,
                    relevance_terms=("observe", "observation", "perception", *[item.lower() for item in binding.source_kinds]),
                )
            )
        return tuple(result)

    def create_plan(
        self,
        *,
        session_id: str,
        work_ref: str,
        current_projection: BrainContextProjection,
        now_ms: int | None = None,
    ) -> BrainObservationPlan:
        work = self._pending_observation_work(session_id, work_ref)
        session = self._kernel.session(session_id)
        if not isinstance(current_projection, BrainContextProjection):
            raise BrainActivePerceptionError("EC1_PROJECTION_TYPE_INVALID")
        if current_projection.goal_ref != session.goal_ref:
            raise BrainActivePerceptionError("EC1_PROJECTION_GOAL_MISMATCH")
        binding = self._bindings.get(work.candidate_ref)
        if binding is None:
            raise BrainActivePerceptionError("EC1_BINDING_NOT_FOUND")
        if work.subject_ref != binding.capability_ref:
            raise BrainActivePerceptionError("EC1_CAPABILITY_SUBJECT_BINDING_MISMATCH")
        if binding.allowed_goal_refs and session.goal_ref not in binding.allowed_goal_refs:
            raise BrainActivePerceptionError("EC1_BINDING_GOAL_NOT_ALLOWED")
        key = (session_id, work_ref)
        if key in self._work_plan:
            raise BrainActivePerceptionError("EC1_WORK_ALREADY_PLANNED")

        current_fresh_refs = {
            item.source.ref
            for item in current_projection.selected
            if item.source.kind in {"FRESH_EVIDENCE", "WORLD_STATE", "RECENT_ACTION_RESULT", "COGNITIVE_STATE", "HONEYCOMB_ADVICE"}
            and item.effective_freshness == "FRESH"
        }
        grounded = tuple(ref for ref in work.evidence_refs if ref in current_fresh_refs)

        # Re-observation must remain possible when every scene/world fact is stale.
        # The bootstrap is deliberately limited to *current* product/body authority
        # facts and the exact typed observation capability.  No stale scene evidence
        # is re-timestamped or promoted.
        bootstrap_refs = {
            item.source.ref
            for item in current_projection.selected
            if item.source.kind in {"AUTHORITY", "SELF_CONTEXT", "AVAILABLE_CAPABILITY"}
            and item.effective_freshness in {"FRESH", "NOT_APPLICABLE"}
        }
        bootstrap_grounded = tuple(ref for ref in work.evidence_refs if ref in bootstrap_refs)
        if grounded:
            grounding = grounded
            grounding_mode = "FRESH_ENVIRONMENT_EVIDENCE"
        elif bootstrap_grounded:
            grounding = bootstrap_grounded
            grounding_mode = "TRUSTED_REOBSERVATION_BOOTSTRAP"
        else:
            raise BrainActivePerceptionError("EC1_FRESH_OR_BOOTSTRAP_GROUNDING_REQUIRED")

        # Capability authority comes from the product-owned binding catalog, not
        # from whether BE1 happened to include this entry in the current top-k turn.
        # Exact subject/binding identity and goal policy above remain mandatory.
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        body = {
            "session_id": session_id,
            "work_ref": work_ref,
            "route_ticket_id": work.route_ticket_id,
            "goal_ref": session.goal_ref,
            "binding_id": binding.binding_id,
            "capability_ref": binding.capability_ref,
            "target_ref": binding.target_ref,
            "source_kinds": list(binding.source_kinds),
            "source_evidence_refs": list(grounding),
            "grounding_mode": grounding_mode,
            "capability_catalog_digest": self._capability_catalog_digest,
            "projection_digest": current_projection.projection_digest,
            "created_at_ms": now,
            "deadline_at_ms": now + binding.deadline_ms,
        }
        plan = BrainObservationPlan(
            plan_id="brain.observation.plan." + _digest(body).split(":", 1)[1][:32],
            session_id=session_id,
            work_ref=work_ref,
            route_ticket_id=work.route_ticket_id,
            goal_ref=session.goal_ref,
            binding_id=binding.binding_id,
            capability_ref=binding.capability_ref,
            owner_id=binding.owner_id,
            target_ref=binding.target_ref,
            source_kinds=binding.source_kinds,
            source_evidence_refs=grounding,
            grounding_mode=grounding_mode,
            capability_catalog_digest=self._capability_catalog_digest,
            current_projection_digest=current_projection.projection_digest,
            created_at_ms=now,
            deadline_at_ms=now + binding.deadline_ms,
            max_fresh_age_ms=binding.max_fresh_age_ms,
            max_evidence_items=binding.max_evidence_items,
            max_attachment_items=binding.max_attachment_items,
            max_evidence_payload_bytes=binding.max_evidence_payload_bytes,
        )
        self._plans[plan.plan_id] = plan
        self._work_plan[key] = plan.plan_id
        return plan

    def _failure_facts(
        self,
        *,
        plan: BrainObservationPlan,
        result: BrainActivePerceptionResult,
    ) -> tuple[BrainContextSourceFact, ...]:
        return (
            create_brain_context_source_fact(
                kind="FRESH_EVIDENCE",
                ref=result.result_id,
                source_schema=BRAIN_OBSERVATION_RESULT_SCHEMA,
                payload=result.to_dict(),
                summary=f"Active perception {result.status.lower()}: {result.reason}.",
                observed_at_ms=max(1, result.completed_at_ms),
                expires_at_ms=result.completed_at_ms + self._result_ttl_ms,
                freshness="FRESH",
                priority=100,
                provenance_refs=(plan.plan_id, plan.route_ticket_id),
                relevance_terms=("observation", "perception", result.status.lower(), plan.binding_id.lower()),
            ),
        )

    def perform_plan(self, plan_id: str, *, now_ms: int | None = None) -> BrainActivePerceptionResult:
        plan = self._plans.get(str(plan_id or ""))
        if plan is None:
            raise BrainActivePerceptionError("EC1_PLAN_NOT_FOUND")
        if plan.plan_id in self._consumed_plans:
            raise BrainActivePerceptionError("EC1_PLAN_REPLAY_REJECTED")
        work = self._pending_observation_work(plan.session_id, plan.work_ref)
        if work.route_ticket_id != plan.route_ticket_id:
            raise BrainActivePerceptionError("EC1_PLAN_WORK_BINDING_MISMATCH")
        start_now = int(now_ms if now_ms is not None else time.time() * 1000)
        if start_now > plan.deadline_at_ms:
            return self._finalize_failure(
                plan,
                status=RESULT_TIMED_OUT,
                reason="EC1_PLAN_DEADLINE_EXPIRED",
                now_ms=start_now,
                operation_state=OP_TIMED_OUT_KNOWN_NO_EFFECT,
                effect_known=True,
                retry_safe=True,
                late_result_possible=False,
            )

        owner = self._owners.get(plan.owner_id)
        if not callable(owner):
            return self._finalize_failure(plan, status=RESULT_FAILED, reason="EC1_OWNER_UNAVAILABLE", now_ms=start_now)

        self._owner_invocation_count += 1
        remaining_ms = max(1, plan.deadline_at_ms - start_now)
        operation = self._operation_supervisor.invoke(
            operation_id=plan.plan_id,
            cancel_event=self._kernel.session(plan.session_id).cancellation_event,
            owner=owner,
            plan=plan,
            timeout_ms=remaining_ms,
            effect_class="OBSERVATION_READ_ONLY",
        )
        completed = (
            int(time.time() * 1000)
            if now_ms is None
            else min(plan.deadline_at_ms, start_now + int(operation.elapsed_ms))
        )
        if operation.state == OP_TIMED_OUT_KNOWN_NO_EFFECT:
            return self._finalize_failure(
                plan,
                status=RESULT_TIMED_OUT,
                reason="EC1_OWNER_DEADLINE_EXCEEDED",
                now_ms=completed,
                operation_state=operation.state,
                effect_known=operation.effect_known,
                retry_safe=operation.retry_safe,
                late_result_possible=operation.late_result_possible,
            )
        if operation.state == OP_CANCELLED:
            return self._finalize_failure(
                plan,
                status=RESULT_CANCELLED,
                reason=f"EC1_OWNER_CANCELLED:{operation.cancel_reason or 'local_cancel'}",
                now_ms=completed,
                operation_state=operation.state,
                effect_known=operation.effect_known,
                retry_safe=operation.retry_safe,
                late_result_possible=operation.late_result_possible,
            )
        if operation.state == OP_FAILED:
            return self._finalize_failure(
                plan,
                status=RESULT_FAILED,
                reason=f"EC1_OWNER_INVOCATION_FAILED:{operation.error_type}:{operation.error_detail[:256]}",
                now_ms=completed,
                operation_state=operation.state,
                effect_known=operation.effect_known,
                retry_safe=operation.retry_safe,
                late_result_possible=operation.late_result_possible,
            )
        if operation.state != OP_COMPLETED:
            return self._finalize_failure(
                plan,
                status=RESULT_FAILED,
                reason=f"EC1_OWNER_OPERATION_STATE_INVALID:{operation.state}",
                now_ms=completed,
                operation_state=operation.state,
                effect_known=operation.effect_known,
                retry_safe=operation.retry_safe,
                late_result_possible=operation.late_result_possible,
            )
        bundle = operation.value
        if not isinstance(bundle, LocalObservationBundle):
            return self._finalize_failure(plan, status=RESULT_FAILED, reason="EC1_OWNER_RESULT_TYPE_INVALID", now_ms=completed)
        if bundle.owner_id != plan.owner_id or bundle.target_ref != plan.target_ref:
            return self._finalize_failure(plan, status=RESULT_FAILED, reason="EC1_OWNER_RESULT_BINDING_MISMATCH", now_ms=completed)
        if not bundle.ok:
            return self._finalize_failure(plan, status=RESULT_FAILED, reason=bundle.reason or "EC1_OWNER_RESULT_FAILED", now_ms=completed)
        if len(bundle.evidence) > plan.max_evidence_items:
            return self._finalize_failure(plan, status=RESULT_FAILED, reason="EC1_EVIDENCE_ITEM_BUDGET_EXCEEDED", now_ms=completed)
        if len(bundle.artifacts) > plan.max_attachment_items:
            return self._finalize_failure(plan, status=RESULT_FAILED, reason="EC1_ATTACHMENT_ITEM_BUDGET_EXCEEDED", now_ms=completed)
        if not bundle.evidence and not bundle.artifacts:
            return self._finalize_failure(plan, status=RESULT_FAILED, reason="EC1_OWNER_EMPTY_RESULT", now_ms=completed)

        binding = self._bindings[plan.binding_id]
        facts: list[BrainContextSourceFact] = []
        seen_evidence: set[str] = set()
        observed_at = completed
        try:
            for item in bundle.evidence:
                if not isinstance(item, LocalObservationEvidence):
                    raise BrainActivePerceptionError("EC1_LOCAL_EVIDENCE_TYPE_INVALID")
                if item.evidence_ref in seen_evidence:
                    raise BrainActivePerceptionError("EC1_LOCAL_EVIDENCE_DUPLICATE")
                if str(item.kind or "").upper() not in plan.source_kinds:
                    raise BrainActivePerceptionError("EC1_LOCAL_EVIDENCE_KIND_NOT_ADMITTED")
                seen_evidence.add(item.evidence_ref)
                payload = _safe_mapping(
                    item.payload,
                    code="EC1_LOCAL_EVIDENCE_PAYLOAD_INVALID",
                    max_bytes=plan.max_evidence_payload_bytes,
                )
                if completed - item.observed_at_ms > plan.max_fresh_age_ms:
                    raise BrainActivePerceptionError("EC1_LOCAL_EVIDENCE_STALE")
                if item.expires_at_ms and completed > item.expires_at_ms:
                    raise BrainActivePerceptionError("EC1_LOCAL_EVIDENCE_EXPIRED")
                observed_at = max(observed_at, item.observed_at_ms)
                facts.append(
                    create_brain_context_source_fact(
                        kind="FRESH_EVIDENCE",
                        ref=item.evidence_ref,
                        source_schema=item.source_schema,
                        payload=payload,
                        summary=item.summary,
                        observed_at_ms=item.observed_at_ms,
                        expires_at_ms=item.expires_at_ms,
                        freshness="FRESH",
                        priority=100,
                        provenance_refs=tuple(dict.fromkeys((*item.provenance_refs, plan.plan_id))),
                        relevance_terms=tuple(dict.fromkeys((*item.relevance_terms, "observation", "perception"))),
                    )
                )
        except Exception as exc:
            return self._finalize_failure(plan, status=RESULT_FAILED, reason=f"EC1_EVIDENCE_REJECTED:{exc}", now_ms=completed)

        attachment_refs: list[BrainSensoryAttachmentRef] = []
        if bundle.artifacts:
            if self._repo is None:
                return self._finalize_failure(plan, status=RESULT_FAILED, reason="EC1_ATTACHMENT_REPOSITORY_REQUIRED", now_ms=completed)
            try:
                for artifact in bundle.artifacts:
                    if not isinstance(artifact, LocalSensoryArtifactCandidate):
                        raise BrainActivePerceptionError("EC1_LOCAL_ARTIFACT_TYPE_INVALID")
                    kind = str(artifact.kind or "").upper()
                    expected_kind = _artifact_kind_for_role(artifact.role, binding.artifact_role_kind_map)
                    if expected_kind and kind != expected_kind:
                        raise BrainActivePerceptionError("EC1_ARTIFACT_ROLE_KIND_MISMATCH")
                    if kind not in binding.source_kinds or kind not in binding.attachment_kinds:
                        raise BrainActivePerceptionError("EC1_ARTIFACT_KIND_NOT_ADMITTED")
                    if artifact.observed_at_ms and completed - artifact.observed_at_ms > plan.max_fresh_age_ms:
                        raise BrainActivePerceptionError("EC1_ARTIFACT_STALE")
                    if artifact.expires_at_ms and completed > artifact.expires_at_ms:
                        raise BrainActivePerceptionError("EC1_ARTIFACT_EXPIRED")
                    refs = tuple(dict.fromkeys((*artifact.source_refs, *seen_evidence, plan.capability_ref)))
                    if not refs:
                        refs = (plan.capability_ref,)
                    attachment_refs.append(
                        self._repo.register_file(
                            Path(artifact.path),
                            kind=kind,
                            source_refs=refs[:8],
                            provenance_refs=tuple(dict.fromkeys((*artifact.provenance_refs, plan.plan_id)))[:16],
                            observed_at_ms=(artifact.observed_at_ms or completed),
                            expires_at_ms=artifact.expires_at_ms,
                            freshness="FRESH",
                            media_type=artifact.media_type,
                        )
                    )
            except Exception as exc:
                return self._finalize_failure(plan, status=RESULT_FAILED, reason=f"EC1_ATTACHMENT_REJECTED:{exc}", now_ms=completed)

        body = {
            "session_id": plan.session_id,
            "work_ref": plan.work_ref,
            "plan_id": plan.plan_id,
            "binding_id": plan.binding_id,
            "capability_ref": plan.capability_ref,
            "target_ref": plan.target_ref,
            "status": RESULT_OBSERVED,
            "evidence_refs": [item.ref for item in facts],
            "attachment_ids": [item.attachment_id for item in attachment_refs],
            "source_evidence_refs": list(plan.source_evidence_refs),
            "completed_at_ms": completed,
        }
        result = BrainActivePerceptionResult(
            result_id="brain.observation.result." + _digest(body).split(":", 1)[1][:32],
            session_id=plan.session_id,
            work_ref=plan.work_ref,
            plan_id=plan.plan_id,
            binding_id=plan.binding_id,
            capability_ref=plan.capability_ref,
            target_ref=plan.target_ref,
            status=RESULT_OBSERVED,
            ok=True,
            reason="EC1_OBSERVATION_COMPLETED",
            observed_at_ms=observed_at,
            completed_at_ms=completed,
            evidence_refs=tuple(item.ref for item in facts),
            attachment_refs=tuple(attachment_refs),
            source_evidence_refs=plan.source_evidence_refs,
            operation_state=OP_COMPLETED,
            effect_known=True,
            retry_safe=False,
            late_result_possible=False,
        )
        terminal_fact = create_brain_context_source_fact(
            kind="FRESH_EVIDENCE",
            ref=result.result_id,
            source_schema=BRAIN_OBSERVATION_RESULT_SCHEMA,
            payload=result.to_dict(),
            summary=(
                f"Active perception completed via {plan.binding_id}: "
                f"{len(facts)} structured evidence item(s), {len(attachment_refs)} sensory attachment(s)."
            ),
            observed_at_ms=max(1, completed),
            expires_at_ms=completed + self._result_ttl_ms,
            freshness="FRESH",
            priority=100,
            provenance_refs=(plan.plan_id, plan.route_ticket_id),
            relevance_terms=("observation", "perception", "completed", plan.binding_id.lower()),
        )
        self._finalize(plan, result, tuple((*facts, terminal_fact)), completed)
        return result

    def _finalize_failure(
        self,
        plan: BrainObservationPlan,
        *,
        status: str,
        reason: str,
        now_ms: int,
        operation_state: str = OP_FAILED,
        effect_known: bool = True,
        retry_safe: bool = False,
        late_result_possible: bool = False,
    ) -> BrainActivePerceptionResult:
        body = {
            "session_id": plan.session_id,
            "work_ref": plan.work_ref,
            "plan_id": plan.plan_id,
            "binding_id": plan.binding_id,
            "status": status,
            "reason": reason,
            "completed_at_ms": int(now_ms),
        }
        result = BrainActivePerceptionResult(
            result_id="brain.observation.result." + _digest(body).split(":", 1)[1][:32],
            session_id=plan.session_id,
            work_ref=plan.work_ref,
            plan_id=plan.plan_id,
            binding_id=plan.binding_id,
            capability_ref=plan.capability_ref,
            target_ref=plan.target_ref,
            status=status,
            ok=False,
            reason=_text(reason, code="EC1_RESULT_REASON_INVALID", limit=1_500),
            observed_at_ms=int(now_ms),
            completed_at_ms=int(now_ms),
            evidence_refs=(),
            attachment_refs=(),
            source_evidence_refs=plan.source_evidence_refs,
            operation_state=operation_state,
            effect_known=effect_known,
            retry_safe=retry_safe,
            late_result_possible=late_result_possible,
        )
        self._finalize(plan, result, self._failure_facts(plan=plan, result=result), int(now_ms))
        return result

    def _finalize(
        self,
        plan: BrainObservationPlan,
        result: BrainActivePerceptionResult,
        facts: tuple[BrainContextSourceFact, ...],
        now_ms: int,
    ) -> None:
        with self._kernel.transition_lock:
            self._consumed_plans.add(plan.plan_id)
            if self._kernel.session(plan.session_id).cancellation_event.is_set():
                return
            self._kernel.resolve_work(plan.session_id, plan.work_ref, resolution_ref=result.result_id, now_ms=now_ms)
            bucket = self._results.setdefault(plan.session_id, [])
            bucket.append((result, facts))
            if len(bucket) > self._result_budget:
                del bucket[: len(bucket) - self._result_budget]

    def recent_observation_source_facts(self, session_id: str) -> tuple[BrainContextSourceFact, ...]:
        result: list[BrainContextSourceFact] = []
        for _, facts in self._results.get(session_id, ()):
            result.extend(facts)
        return tuple(result)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": BRAIN_ACTIVE_PERCEPTION_DIAGNOSTICS_SCHEMA,
            "contract": BRAIN_ACTIVE_PERCEPTION_CONTRACT,
            "binding_count": len(self._bindings),
            "owner_count": len(self._owners),
            "plan_count": len(self._plans),
            "consumed_plan_count": len(self._consumed_plans),
            "result_count": sum(len(items) for items in self._results.values()),
            "released_session_count": int(self._released_session_count),
            "released_plan_count": int(self._released_plan_count),
            "released_result_count": int(self._released_result_count),
            "owner_invocation_count": self._owner_invocation_count,
            "authoritative_capability_catalog_digest": self._capability_catalog_digest,
            "authoritative_capability_catalog_required": True,
            "current_capability_projection_required": False,
            "trusted_reobservation_bootstrap_present": True,
            "operation_lifecycle": self._operation_supervisor.diagnostics(),
            "exactly_one_owner_invocation_per_plan": True,
            "automatic_retry": False,
            "hidden_fallback": False,
            "background_scheduler_present": False,
            "brain_selects_capture_backend": False,
            "brain_supplies_roi_coordinates": False,
            "brain_supplies_filesystem_path": False,
            "provider_filesystem_path_exposed": False,
            "raw_media_in_be1_context": False,
            "local_owner_performs_observation": True,
            "scene_truth_authority": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "memory_write_authority": False,
            "cognitive_state_write_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
            "nc1_authority": False,
        }


def make_resident_cognition_observation_owner(
    visual_context_service: Any,
    *,
    owner_id: str = "resident.perception.cognition_evidence",
    target_ref: str = "resident.current_environment",
    evidence_ttl_ms: int = 30_000,
    now_ms: Callable[[], int] | None = None,
    monotonic_ms: Callable[[], int] | None = None,
) -> ObservationOwner:
    """Adapt the existing Resident visual-context owner without importing capture.

    The service must expose ``materialize_cognition_evidence()``.  That existing
    product owner is responsible for the fresh SceneState + detached visual pair.
    EC1 only converts its already-bounded public result into typed local evidence
    and private EC0 artifact candidates.
    """

    normalized_owner = _text(owner_id, code="EC1_OWNER_ID_INVALID", limit=MAX_OWNER_ID_CHARS)
    normalized_target = _text(target_ref, code="EC1_TARGET_REF_INVALID", limit=MAX_TARGET_REF_CHARS)
    _positive_int(evidence_ttl_ms, code="EC1_RESULT_TTL_INVALID", minimum=1_000, maximum=10 * 60 * 1000)
    clock = now_ms or (lambda: int(time.time() * 1000))
    monotonic_clock = monotonic_ms or (lambda: int(time.monotonic() * 1000))
    materialize = getattr(visual_context_service, "materialize_cognition_evidence", None)
    if not callable(materialize):
        raise BrainActivePerceptionError("EC1_RESIDENT_VISUAL_CONTEXT_SERVICE_REQUIRED")

    def _owner(plan: BrainObservationPlan) -> LocalObservationBundle:
        if plan.owner_id != normalized_owner or plan.target_ref != normalized_target:
            return LocalObservationBundle(False, "EC1_RESIDENT_OWNER_PLAN_BINDING_MISMATCH", normalized_owner, normalized_target)
        payload = materialize()
        if not isinstance(payload, Mapping):
            return LocalObservationBundle(False, "EC1_RESIDENT_OWNER_RESULT_INVALID", normalized_owner, normalized_target)
        data = dict(payload)
        if not bool(data.get("ok", False)):
            return LocalObservationBundle(
                False,
                str(data.get("reason", "EC1_RESIDENT_OBSERVATION_FAILED") or "EC1_RESIDENT_OBSERVATION_FAILED"),
                normalized_owner,
                normalized_target,
            )
        scene = data.get("scene_state")
        if not isinstance(scene, Mapping) or scene.get("fresh") is not True:
            return LocalObservationBundle(False, "EC1_RESIDENT_FRESH_SCENE_REQUIRED", normalized_owner, normalized_target)
        scene_payload = dict(scene)
        # Any artifact path is carried only by the private artifact candidate below,
        # never by the structured evidence payload that can enter BE1.
        now = int(clock())
        raw_observed = int(scene_payload.get("observed_at_ms", 0) or scene_payload.get("timestamp_ms", 0) or now)
        observed = raw_observed

        # Resident SceneState freshness uses the canonical perception product clock,
        # which is monotonic milliseconds.  EC1 evidence freshness is deliberately
        # wall-clock based because it crosses provider/process boundaries.  Preserve
        # the source age while translating clock domains instead of re-timestamping
        # an old scene as fresh.  A normal epoch-millisecond SceneState keeps its
        # original timestamp unchanged.
        perception = scene_payload.get("perception")
        perception = dict(perception) if isinstance(perception, Mapping) else {}
        frame_manifest = perception.get("frame_manifest")
        frame_manifest = dict(frame_manifest) if isinstance(frame_manifest, Mapping) else {}
        try:
            captured_at_monotonic = float(frame_manifest.get("captured_at_monotonic", 0.0) or 0.0)
        except (TypeError, ValueError):
            captured_at_monotonic = 0.0
        monotonic_now = int(monotonic_clock())
        source_is_monotonic_ms = bool(
            raw_observed > 0
            and monotonic_now > 0
            and (
                captured_at_monotonic > 0.0
                or (now >= 1_000_000_000_000 and raw_observed < 1_000_000_000_000)
            )
        )
        if source_is_monotonic_ms:
            source_age_ms = max(0, monotonic_now - raw_observed)
            observed = max(1, now - source_age_ms)
        elif observed <= 0 or observed > now + 5_000:
            observed = now
        scene_identity = {
            key: scene_payload.get(key)
            for key in ("frame_id", "scene_id", "room_id", "phase_id", "coordinate_space")
            if scene_payload.get(key) not in (None, "")
        }
        evidence_ref = "brain.observation.evidence." + _digest(
            {"target_ref": normalized_target, "scene_identity": scene_identity, "scene": scene_payload}
        ).split(":", 1)[1][:40]
        evidence = LocalObservationEvidence(
            evidence_ref=evidence_ref,
            kind="SCENE_STATE",
            source_schema=str(scene_payload.get("schema", "resident_scene_state_v0_1") or "resident_scene_state_v0_1"),
            payload=scene_payload,
            summary="Fresh Resident SceneState produced by the existing local perception owner.",
            observed_at_ms=observed,
            expires_at_ms=min(observed + int(evidence_ttl_ms),
                observed + int(scene_payload["expires_at_ms"]) - raw_observed)
                if scene_payload.get("expires_at_ms") else observed + int(evidence_ttl_ms),
            provenance_refs=(plan.capability_ref, plan.route_ticket_id),
            relevance_terms=("scene", "environment", "fresh", "observation"),
        )
        artifacts: list[LocalSensoryArtifactCandidate] = []
        for raw in list(data.get("artifacts", []) or []):
            if not isinstance(raw, Mapping):
                continue
            role = str(raw.get("role", "") or "")
            kind = "IMAGE_ROI" if role == "foreground_window" else "IMAGE_FRAME" if role == "desktop_full" else ""
            if not kind or kind not in plan.source_kinds:
                continue
            path = str(raw.get("path", "") or "")
            if not path:
                continue
            created = int(raw.get("created_at_ms", 0) or observed)
            expires = int(raw.get("expires_at_ms", 0) or (created + int(evidence_ttl_ms)))
            artifacts.append(
                LocalSensoryArtifactCandidate(
                    kind=kind,
                    path=path,
                    source_refs=(evidence_ref, str(raw.get("artifact_id", "") or plan.capability_ref)),
                    provenance_refs=(plan.plan_id, str(raw.get("artifact_id", "") or plan.route_ticket_id)),
                    observed_at_ms=created,
                    expires_at_ms=expires,
                    media_type=str(raw.get("mime_type", "image/png") or "image/png"),
                    role=role,
                )
            )
        return LocalObservationBundle(
            True,
            "EC1_RESIDENT_COGNITION_EVIDENCE_READY",
            normalized_owner,
            normalized_target,
            evidence=(evidence,),
            artifacts=tuple(artifacts),
        )

    return _owner


def brain_active_perception_authority_facts() -> dict[str, Any]:
    return {
        "schema": BRAIN_ACTIVE_PERCEPTION_DIAGNOSTICS_SCHEMA,
        "contract": BRAIN_ACTIVE_PERCEPTION_CONTRACT,
        "typed_observation_capability_present": True,
        "product_owned_capability_binding_required": True,
        "fresh_be1_grounding_required": True,
        "trusted_reobservation_bootstrap_present": True,
        "authoritative_capability_catalog_required": True,
        "current_capability_projection_required": False,
        "hard_owner_timeout_required": True,
        "owner_cancellation_supported": True,
        "late_result_discard_required": True,
        "bounded_deadline_required": True,
        "bounded_evidence_payload_required": True,
        "exactly_one_local_owner_invocation_per_plan": True,
        "normal_be1_evidence_result_present": True,
        "optional_ec0_attachment_result_present": True,
        "brain_selects_capture_backend": False,
        "brain_supplies_roi_coordinates": False,
        "brain_supplies_filesystem_path": False,
        "provider_filesystem_path_exposed": False,
        "raw_media_embedded_in_be1_context": False,
        "second_scene_truth_source_present": False,
        "background_scheduler_present": False,
        "automatic_retry": False,
        "hidden_fallback": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "memory_write_authority": False,
        "scene_truth_authority": False,
        "cognitive_state_write_authority": False,
        "capability_admission_authority": False,
        "trust_authority": False,
        "network_authority": False,
        "nc1_authority": False,
    }


__all__ = [
    "BRAIN_ACTIVE_PERCEPTION_CONTRACT",
    "BRAIN_OBSERVATION_CAPABILITY_SCHEMA",
    "BRAIN_OBSERVATION_PLAN_SCHEMA",
    "BRAIN_OBSERVATION_RESULT_SCHEMA",
    "OBSERVATION_ROUTE_OWNER",
    "OBSERVATION_WORK_KIND",
    "OBSERVATION_SOURCE_KINDS",
    "RESULT_OBSERVED",
    "RESULT_FAILED",
    "RESULT_TIMED_OUT",
    "RESULT_CANCELLED",
    "BrainActivePerceptionError",
    "BrainObservationCapabilityBinding",
    "BrainObservationPlan",
    "LocalObservationEvidence",
    "LocalSensoryArtifactCandidate",
    "LocalObservationBundle",
    "BrainActivePerceptionResult",
    "BrainActivePerceptionCoordinator",
    "make_resident_cognition_observation_owner",
    "brain_active_perception_authority_facts",
]
