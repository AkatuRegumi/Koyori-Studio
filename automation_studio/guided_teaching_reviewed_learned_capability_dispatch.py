from __future__ import annotations

"""GTL6 source-neutral reviewed Learned Capability dispatch.

The route consumes one exact current GTL2 APPROVE fact over one GT6
``verified_learned_capability_candidate``.  It re-reads the exact GT6 durable
feedback record, revalidates the same normal Saved Blueprint v2 that completed
through the canonical product service / unique Runner, and delegates to the
generic source-neutral reviewed Learned Capability admission service.

It never relabels Guided Teaching as Human Demonstration/HD12C, never mutates
the verified source Blueprint, never directly mutates the derived capability
registry/semantic index, and never grants RuntimePlan/Runner/Input/Shell/MCP or
automatic-promotion authority.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Mapping

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.guided_teaching_action_teaching import (
    GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND,
)
from automation_studio.guided_teaching_learned_capability_semantic_reuse import (
    GuidedTeachingCanonicalSemanticReuseError,
    canonicalize_guided_teaching_learned_capability_semantics,
)
from automation_studio.guided_teaching_verified_feedback_candidate_review import (
    DECISION_APPROVE,
    REVIEW_APPROVED,
    GuidedTeachingVerifiedFeedbackCandidateReviewService,
)
from automation_studio.guided_teaching_verified_feedback_consumer_projection import (
    CONSUMER_LEARNED_CAPABILITY,
    ROUTE_LEARNED_CAPABILITY,
)
from automation_studio.guided_teaching_verified_learning_feedback import (
    CANDIDATE_LEARNED_CAPABILITY,
    GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT,
    GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA,
)
from automation_studio.saved_blueprint_executable_identity import (
    SavedBlueprintExecutableIdentityError,
    verify_current_saved_blueprint_executable_identity,
)
from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    state_hash,
)
from automation_studio.reviewed_learned_capability_admission import (
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
    ReviewedLearnedCapabilityAdmissionService,
)


GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_SCHEMA = (
    "guided_teaching_reviewed_learned_capability_dispatch_v0_1"
)
GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_STATE_SCHEMA = (
    "guided_teaching_reviewed_learned_capability_dispatch_state_v0_1"
)
GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_CONTRACT = (
    "exact_current_gtl2_approve_verified_learned_capability_candidate_to_source_neutral_reviewed_"
    "learned_capability_admission_exact_gt5_normal_saved_blueprint_canonical_unique_runner_and_"
    "observed_postcondition_provenance_no_hd12c_relabel_no_source_blueprint_mutation_no_registry_"
    "direct_mutation_no_runtimeplan_runner_input_shell_mcp_or_automatic_promotion_v0_1"
)

SOURCE_KIND_GUIDED_TEACHING_VERIFIED_FEEDBACK = "guided_teaching_verified_feedback"
ROUTE_LEARNED_CAPABILITY_REVIEWED_ADMISSION = ROUTE_LEARNED_CAPABILITY
DISPATCH_NOT_REVIEWED = "NOT_REVIEWED"
DISPATCH_REVIEW_NOT_APPROVED = "REVIEW_NOT_APPROVED"
DISPATCH_ROUTE_NOT_OPEN = "ROUTE_NOT_OPEN"
DISPATCH_SOURCE_ARTIFACT_UNAVAILABLE = "SOURCE_ARTIFACT_UNAVAILABLE"
DISPATCH_READY = "READY"
DISPATCHED = "DISPATCHED"
MAX_RECEIPTS = 4096

RecentFeedbackProvider = Callable[[int], Mapping[str, Any]]
ExactFeedbackProvider = Callable[[str], Mapping[str, Any]]


class GuidedTeachingReviewedLearnedCapabilityDispatchError(ValueError):
    pass


def _text(value: Any, *, code: str, max_chars: int = 4096) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError(code)
    return result


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _semantic_hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _dispatch_id(review_id: str, source_binding_hash: str) -> str:
    digest = _semantic_hash({"review_id": review_id, "source_binding_hash": source_binding_hash})
    return "teaching.feedback.learned_capability.dispatch." + digest[7:39]


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_STATE_SCHEMA,
        "contract": GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_CONTRACT,
        "revision": 0,
        "receipts": [],
        "state_hash": "",
    }
    payload["state_hash"] = state_hash(payload)
    return payload


def _validate_receipt(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    if item.get("schema") != GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_SCHEMA:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_SCHEMA_UNSUPPORTED")
    if item.get("contract") != GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_CONTRACT:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_CONTRACT_UNSUPPORTED")
    for key in (
        "dispatch_id",
        "feedback_id",
        "feedback_content_hash",
        "candidate_id",
        "candidate_kind",
        "consumer_kind",
        "review_id",
        "source_binding_hash",
        "route",
        "run_ref",
        "source_blueprint_path",
        "source_blueprint_sha256",
        "capability_id",
        "learned_capability_revision",
        "learned_capability_content_hash",
        "membership_revision_id",
        "library_blueprint_path",
        "library_blueprint_sha256",
        "library_manifest_path",
        "library_manifest_sha256",
    ):
        _text(item.get(key), code=f"GTL6_RECEIPT_{key.upper()}_INVALID")
    if item.get("candidate_kind") != CANDIDATE_LEARNED_CAPABILITY:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_CANDIDATE_KIND_INVALID")
    if item.get("consumer_kind") != CONSUMER_LEARNED_CAPABILITY:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_CONSUMER_KIND_INVALID")
    if item.get("route") != ROUTE_LEARNED_CAPABILITY_REVIEWED_ADMISSION:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_ROUTE_INVALID")
    for key in ("review_revision", "library_revision_before", "library_revision_after", "dispatched_at_ms"):
        number = item.get(key)
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError(
                f"GTL6_RECEIPT_{key.upper()}_INVALID"
            )
    if int(item.get("review_revision", 0)) < 1:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_REVIEW_REVISION_INVALID")
    if int(item.get("library_revision_after", 0)) < int(item.get("library_revision_before", 0)):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_LIBRARY_REVISION_REGRESSED")
    for key in (
        "explicit_approved_review_required",
        "consumer_dispatch_performed",
        "learned_capability_admitted",
        "restart_safe",
        "exact_source_blueprint_bytes_preserved",
    ):
        if item.get(key) is not True:
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError(f"GTL6_RECEIPT_{key.upper()}_REQUIRED")
    for key in (
        "source_blueprint_mutated",
        "hd12c_human_demonstration_relabelled",
        "source_specific_hd12c_route_reused",
        "registry_direct_mutation_performed",
        "semantic_index_direct_mutation_performed",
        "runtime_plan_authority",
        "runner_authority",
        "input_authority",
        "shell_authority",
        "mcp_plugin_execution_authority",
        "automatic_promotion_performed",
    ):
        if item.get(key) is not False:
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError(
                f"GTL6_RECEIPT_{key.upper()}_MUST_BE_FALSE"
            )
    expected = _dispatch_id(
        _text(item.get("review_id"), code="GTL6_RECEIPT_REVIEW_ID_INVALID"),
        _text(item.get("source_binding_hash"), code="GTL6_RECEIPT_SOURCE_BINDING_HASH_INVALID"),
    )
    if item.get("dispatch_id") != expected:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECEIPT_DISPATCH_ID_MISMATCH")
    return item


def _validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_STATE_OBJECT_REQUIRED")
    payload = deepcopy(dict(value))
    if payload.get("schema") != GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_STATE_SCHEMA:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_STATE_SCHEMA_UNSUPPORTED")
    if payload.get("contract") != GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_CONTRACT:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_STATE_REVISION_INVALID")
    receipts = payload.get("receipts")
    if not isinstance(receipts, list) or len(receipts) > MAX_RECEIPTS:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_STATE_RECEIPTS_INVALID")
    payload["receipts"] = [_validate_receipt(item) for item in receipts]
    review_ids = [item["review_id"] for item in payload["receipts"]]
    if len(review_ids) != len(set(review_ids)):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_STATE_DUPLICATE_REVIEW_DISPATCH")
    if str(payload.get("state_hash", "") or "") != state_hash(payload):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_STATE_HASH_MISMATCH")
    return payload


def _exact_feedback(
    recent_provider: RecentFeedbackProvider,
    exact_provider: ExactFeedbackProvider | None,
    feedback_id: str,
    expected_hash: str,
) -> dict[str, Any]:
    if exact_provider is not None:
        payload = exact_provider(feedback_id)
        if not isinstance(payload, Mapping) or payload.get("found") is not True:
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_EXACT_GT6_FEEDBACK_REQUIRED")
        raw = payload.get("record")
        if not isinstance(raw, Mapping):
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_EXACT_GT6_FEEDBACK_REQUIRED")
        record = dict(raw)
        if (
            record.get("schema") != GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA
            or record.get("contract") != GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT
            or str(record.get("feedback_id", "") or "") != feedback_id
        ):
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_EXACT_GT6_FEEDBACK_REQUIRED")
    else:
        # Backward-compatible bounded fallback for isolated callers/tests.  Product
        # wiring uses the exact GT6 snapshot provider and does not depend on the
        # public recent-query window.
        payload = recent_provider(1000)
        records = [dict(item) for item in list(payload.get("records", []) or []) if isinstance(item, Mapping)]
        matches = [
            item
            for item in records
            if item.get("schema") == GUIDED_TEACHING_LEARNING_FEEDBACK_SCHEMA
            and item.get("contract") == GUIDED_TEACHING_LEARNING_FEEDBACK_CONTRACT
            and str(item.get("feedback_id", "") or "") == feedback_id
        ]
        if len(matches) != 1:
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_EXACT_GT6_FEEDBACK_REQUIRED")
        record = matches[0]
    if str(record.get("feedback_content_hash", "") or "") != expected_hash:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_FEEDBACK_CONTENT_HASH_CONFLICT")
    return record


def _candidate_in_record(record: Mapping[str, Any], candidate_id: str) -> dict[str, Any]:
    matches = [
        dict(item)
        for item in list(record.get("candidates", []) or [])
        if isinstance(item, Mapping) and str(item.get("candidate_id", "") or "") == candidate_id
    ]
    if len(matches) != 1:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_EXACT_GT6_CANDIDATE_REQUIRED")
    candidate = matches[0]
    if str(candidate.get("candidate_kind", "") or "") != CANDIDATE_LEARNED_CAPABILITY:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_CANDIDATE_KIND_INVALID")
    return candidate


def _guided_teaching_source(record: Mapping[str, Any]) -> dict[str, Any]:
    action = record.get("action_verification") if isinstance(record.get("action_verification"), Mapping) else {}
    from automation_studio.guided_teaching_verified_learning_feedback import verified_action_learning_eligible
    if not verified_action_learning_eligible(action):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_CANONICAL_TERMINAL_CAUSAL_RELEASE_REQUIRED")
    run = action.get("run") if isinstance(action.get("run"), Mapping) else {}
    postcondition = action.get("postcondition") if isinstance(action.get("postcondition"), Mapping) else {}
    if (
        action.get("present") is not True
        or action.get("semantic_effect_verified") is not True
        or run.get("canonical_product_service") is not True
        or run.get("unique_runner") is not True
        or run.get("second_runner") is not False
        or str(run.get("lifecycle_state", "") or "") != "SUCCEEDED"
        or postcondition.get("requested") is not True
        or postcondition.get("observed") is not True
    ):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_VERIFIED_ACTION_PROVENANCE_REQUIRED")
    run_ref = _text(run.get("run_id"), code="GTL6_CANONICAL_RUN_ID_REQUIRED")
    if run.get("executable_identity_pinned_before_submission") is not True:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_VERIFIED_EXECUTABLE_IDENTITY_PIN_REQUIRED")
    if run.get("terminal_executable_identity_confirmed") is not True:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_TERMINAL_EXECUTABLE_IDENTITY_CONFIRMATION_REQUIRED")
    blueprint_path = Path(_text(run.get("blueprint_path"), code="GTL6_SAVED_BLUEPRINT_PATH_REQUIRED")).expanduser().resolve(strict=False)
    if not blueprint_path.is_file():
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_SAVED_BLUEPRINT_MISSING")
    try:
        verified_executable_identity = verify_current_saved_blueprint_executable_identity(
            blueprint_path,
            run.get("verified_executable_identity") if isinstance(run.get("verified_executable_identity"), Mapping) else {},
        )
    except SavedBlueprintExecutableIdentityError as exc:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError(
            f"GTL6_VERIFIED_EXECUTABLE_IDENTITY_MISMATCH:{exc.code}"
        ) from exc
    try:
        project = load_blueprint_v2(blueprint_path)
    except Exception as exc:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError(
            f"GTL6_SAVED_BLUEPRINT_INVALID:{type(exc).__name__}"
        ) from exc
    exports = [item for item in project.project_capability_exports if bool(item.enabled)]
    if len(exports) != 1:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_GUIDED_TEACHING_CAPABILITY_EXPORT_REQUIRED")
    export = exports[0]
    interface = project.blueprint_interface
    if interface is None:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_GUIDED_TEACHING_CAPABILITY_INTERFACE_REQUIRED")
    metadata = dict(export.metadata or {})
    if str(metadata.get("schema") or "") != "dr3_source_neutral_capability_export_v0_1":
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_SOURCE_NEUTRAL_CAPABILITY_EXPORT_REQUIRED")
    if str(metadata.get("realization_source_kind") or "") != GUIDED_TEACHING_ACTION_REALIZATION_SOURCE_KIND:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_GUIDED_TEACHING_REALIZATION_SOURCE_REQUIRED")
    provenance = metadata.get("source_authoring_provenance") if isinstance(metadata.get("source_authoring_provenance"), Mapping) else {}
    if provenance.get("gt5") is not True:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_GT5_SOURCE_AUTHORING_PROVENANCE_REQUIRED")
    semantics = provenance.get("capability_semantics") if isinstance(provenance.get("capability_semantics"), Mapping) else {}
    required_semantics = {
        "intent_family",
        "intent_signature",
        "preconditions",
        "action_effect_signature",
        "applicability",
        "side_effect_policy",
    }
    if required_semantics - set(semantics):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_CAPABILITY_SEMANTICS_INCOMPLETE")
    if not isinstance(semantics.get("preconditions"), list):
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_CAPABILITY_PRECONDITIONS_INVALID")
    for key in ("intent_signature", "action_effect_signature", "applicability"):
        if not isinstance(semantics.get(key), Mapping) or not dict(semantics.get(key) or {}):
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError(f"GTL6_CAPABILITY_{key.upper()}_INVALID")
    source_refs = [str(item or "").strip() for item in list(record.get("source_refs", []) or []) if str(item or "").strip()]
    if not source_refs:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_SOURCE_REFS_REQUIRED")
    try:
        canonical_semantic_reuse = canonicalize_guided_teaching_learned_capability_semantics(
            semantics,
            postcondition,
            source_run_id=run_ref,
        )
    except GuidedTeachingCanonicalSemanticReuseError as exc:
        raise GuidedTeachingReviewedLearnedCapabilityDispatchError(
            f"GTL6_CANONICAL_SEMANTIC_REUSE_REQUIRED:{exc.code}"
        ) from exc
    semantic_contract = {
        "intent_family": canonical_semantic_reuse["intent_family"],
        "intent_signature": deepcopy(dict(canonical_semantic_reuse["intent_signature"])),
        "preconditions": [deepcopy(dict(item)) for item in canonical_semantic_reuse["preconditions"]],
        "effect_signature": deepcopy(dict(canonical_semantic_reuse["effect_signature"])),
        "verification": deepcopy(dict(canonical_semantic_reuse["verification"])),
        "applicability": deepcopy(dict(canonical_semantic_reuse["applicability"])),
        "side_effect_policy": canonical_semantic_reuse["side_effect_policy"],
        "semantic_tags": list(canonical_semantic_reuse["semantic_tags"]),
        "role_tags": list(canonical_semantic_reuse["role_tags"]),
    }
    return {
        "run_ref": run_ref,
        "blueprint_path": str(blueprint_path),
        "blueprint_sha256": verified_executable_identity["blueprint_sha256"],
        "verified_blueprint_identity_schema": verified_executable_identity["blueprint_identity_schema"],
        "verified_blueprint_identity": verified_executable_identity["blueprint_identity"],
        "capability_id": _text(export.capability_id, code="GTL6_CAPABILITY_ID_REQUIRED"),
        "source_refs": source_refs,
        "semantic_contract": semantic_contract,
    }


class GuidedTeachingReviewedLearnedCapabilityDispatchService:
    """Admit one exact approved GT6 capability candidate through a neutral LC seam."""

    @staticmethod
    def route_descriptor() -> dict[str, str]:
        return {
            "candidate_kind": CANDIDATE_LEARNED_CAPABILITY,
            "consumer_kind": CONSUMER_LEARNED_CAPABILITY,
            "route": ROUTE_LEARNED_CAPABILITY_REVIEWED_ADMISSION,
        }

    def __init__(
        self,
        *,
        review_service: GuidedTeachingVerifiedFeedbackCandidateReviewService,
        recent_feedback: RecentFeedbackProvider,
        admission_service: ReviewedLearnedCapabilityAdmissionService,
        feedback_snapshot: ExactFeedbackProvider | None = None,
        repository_root: str | Path,
        now_ms=None,
    ) -> None:
        if not isinstance(review_service, GuidedTeachingVerifiedFeedbackCandidateReviewService):
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_GTL2_REVIEW_SERVICE_REQUIRED")
        if not callable(recent_feedback):
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_RECENT_FEEDBACK_PROVIDER_REQUIRED")
        if not isinstance(admission_service, ReviewedLearnedCapabilityAdmissionService):
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_REVIEWED_CAPABILITY_ADMISSION_SERVICE_REQUIRED")
        if feedback_snapshot is not None and not callable(feedback_snapshot):
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_EXACT_FEEDBACK_PROVIDER_INVALID")
        self._review = review_service
        self._recent_feedback = recent_feedback
        self._feedback_snapshot = feedback_snapshot
        self._admission = admission_service
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._repo = IdentityMemoryAuthorityRepository(
            root=Path(repository_root).expanduser().resolve(strict=False),
            authority_kind="guided_teaching_reviewed_learned_capability_dispatch",
            filename="dispatch_receipts.json",
            state_schema=GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_STATE_SCHEMA,
            state_contract=GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=_validate_state,
        )
        self._lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        try:
            state = self._repo.load()
            admission_status = dict(self._admission.status())
            available = bool(admission_status.get("available", False))
            reason = "" if available else str(admission_status.get("reason", "GTL6_ADMISSION_UNAVAILABLE") or "GTL6_ADMISSION_UNAVAILABLE")
        except Exception as exc:
            state = _empty_state()
            admission_status = {}
            available = False
            reason = f"GTL6_ROUTE_UNAVAILABLE:{type(exc).__name__}"
        return {
            "schema": GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_STATE_SCHEMA,
            "contract": GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_CONTRACT,
            "available": available,
            "reason": reason,
            "route": ROUTE_LEARNED_CAPABILITY_REVIEWED_ADMISSION,
            "candidate_kind": CANDIDATE_LEARNED_CAPABILITY,
            "consumer_kind": CONSUMER_LEARNED_CAPABILITY,
            "repository_revision": int(state.get("revision", 0) or 0),
            "dispatch_count": len(list(state.get("receipts", []) or [])),
            "library_revision": int(admission_status.get("library_revision", 0) or 0),
            "explicit_approved_review_required": True,
            "source_neutral_reviewed_capability_admission": True,
            "canonical_semantic_reuse_required": True,
            "typed_postcondition_semantic_effect_required": True,
            "exact_gt5_saved_blueprint_required": True,
            "canonical_unique_runner_success_required": True,
            "observed_postcondition_required": True,
            "consumer_dispatch_authority": True,
            "learned_capability_mutation_authority": True,
            "source_blueprint_mutation_authority": False,
            "hd12c_human_demonstration_relabel_authority": False,
            "source_specific_hd12c_route_reuse_authority": False,
            "registry_direct_mutation_authority": False,
            "semantic_index_direct_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "automatic_promotion_authority": False,
        }

    @staticmethod
    def _route_supported(review: Mapping[str, Any]) -> bool:
        return (
            str(review.get("candidate_kind", "") or "") == CANDIDATE_LEARNED_CAPABILITY
            and str(review.get("consumer_kind", "") or "") == CONSUMER_LEARNED_CAPABILITY
        )

    def snapshot(self, *, feedback_id: str, candidate_id: str) -> dict[str, Any]:
        feedback_id = _text(feedback_id, code="GTL6_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL6_CANDIDATE_ID_REQUIRED")
        review = self._review.snapshot(feedback_id=feedback_id, candidate_id=candidate_id)
        base = {**self.status(), "feedback_id": feedback_id, "candidate_id": candidate_id}
        if review.get("found") is not True:
            return {**base, "found": False, "dispatch_state": DISPATCH_NOT_REVIEWED, "dispatch_ready": False}
        if not self._route_supported(review):
            return {**base, "found": True, "dispatch_state": DISPATCH_ROUTE_NOT_OPEN, "dispatch_ready": False}
        if review.get("review_state") != REVIEW_APPROVED or review.get("current_decision") != DECISION_APPROVE:
            return {
                **base,
                "found": True,
                "dispatch_state": DISPATCH_REVIEW_NOT_APPROVED,
                "dispatch_ready": False,
                "review_revision": int(review.get("review_revision", 0) or 0),
            }
        state = self._repo.load()
        review_id = _text(review.get("review_id"), code="GTL6_REVIEW_ID_REQUIRED")
        existing = next((item for item in state["receipts"] if item.get("review_id") == review_id), None)
        if existing is not None:
            return {
                **base,
                "found": True,
                "dispatch_state": DISPATCHED,
                "dispatch_ready": False,
                "dispatch_receipt": deepcopy(existing),
                "review_revision": int(review.get("review_revision", 0) or 0),
            }
        try:
            record = _exact_feedback(self._recent_feedback, self._feedback_snapshot, feedback_id, str(review.get("feedback_content_hash", "") or ""))
            _candidate_in_record(record, candidate_id)
            source = _guided_teaching_source(record)
            ready = True
            reason = ""
        except Exception as exc:
            source = {}
            ready = False
            reason = str(exc).split(":", 1)[0]
        return {
            **base,
            "found": True,
            "dispatch_state": DISPATCH_READY if ready else DISPATCH_SOURCE_ARTIFACT_UNAVAILABLE,
            "dispatch_ready": ready,
            "reason": reason,
            "review_revision": int(review.get("review_revision", 0) or 0),
            "feedback_content_hash": str(review.get("feedback_content_hash", "") or ""),
            "source_binding_hash": str(review.get("source_binding_hash", "") or ""),
            "capability_id": str(source.get("capability_id", "") or ""),
            "source_blueprint_sha256": str(source.get("blueprint_sha256", "") or ""),
        }

    def dispatch(
        self,
        *,
        feedback_id: str,
        candidate_id: str,
        expected_feedback_content_hash: str,
        expected_source_binding_hash: str,
        expected_review_revision: int,
    ) -> dict[str, Any]:
        feedback_id = _text(feedback_id, code="GTL6_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL6_CANDIDATE_ID_REQUIRED")
        expected_feedback_content_hash = _text(
            expected_feedback_content_hash, code="GTL6_EXPECTED_FEEDBACK_CONTENT_HASH_REQUIRED"
        )
        expected_source_binding_hash = _text(
            expected_source_binding_hash, code="GTL6_EXPECTED_SOURCE_BINDING_HASH_REQUIRED"
        )
        if isinstance(expected_review_revision, bool) or not isinstance(expected_review_revision, int) or expected_review_revision < 1:
            raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_EXPECTED_REVIEW_REVISION_INVALID")

        with self._lock:
            review = self._review.snapshot(feedback_id=feedback_id, candidate_id=candidate_id)
            if review.get("found") is not True:
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_REVIEWED_CANDIDATE_NOT_FOUND")
            if str(review.get("feedback_content_hash", "") or "") != expected_feedback_content_hash:
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_FEEDBACK_CONTENT_HASH_CONFLICT")
            if str(review.get("source_binding_hash", "") or "") != expected_source_binding_hash:
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_SOURCE_BINDING_HASH_CONFLICT")
            if int(review.get("review_revision", 0) or 0) != expected_review_revision:
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_REVIEW_REVISION_CONFLICT")
            if review.get("review_state") != REVIEW_APPROVED or review.get("current_decision") != DECISION_APPROVE:
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_CURRENT_REVIEW_MUST_BE_APPROVE")
            if not self._route_supported(review):
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_CONSUMER_ROUTE_NOT_OPEN")

            review_id = _text(review.get("review_id"), code="GTL6_REVIEW_ID_REQUIRED")
            dispatch_id = _dispatch_id(review_id, expected_source_binding_hash)
            state = self._repo.load()
            existing = next((item for item in state["receipts"] if item.get("review_id") == review_id), None)
            if existing is not None:
                if existing.get("dispatch_id") != dispatch_id:
                    raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_EXISTING_DISPATCH_SOURCE_CONFLICT")
                return {
                    **self.status(),
                    "ok": True,
                    "changed": False,
                    "idempotent": True,
                    "dispatch_receipt": deepcopy(existing),
                    "consumer_dispatch_performed": True,
                    "learned_capability_mutated": False,
                    "automatic_promotion_performed": False,
                }
            if len(state["receipts"]) >= MAX_RECEIPTS:
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_REPOSITORY_RECEIPT_LIMIT_REACHED")

            record = _exact_feedback(self._recent_feedback, self._feedback_snapshot, feedback_id, expected_feedback_content_hash)
            candidate = _candidate_in_record(record, candidate_id)
            source = _guided_teaching_source(record)
            source_binding = review.get("source_binding") if isinstance(review.get("source_binding"), Mapping) else {}
            if list(source_binding.get("source_refs", []) or []) != list(candidate.get("source_refs", []) or []):
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_CANDIDATE_SOURCE_REFS_DRIFT")

            admission_status_before = dict(self._admission.status())
            library_revision_before = int(admission_status_before.get("library_revision", 0) or 0)
            admission = {
                "schema": REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
                "contract": REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
                "source_kind": SOURCE_KIND_GUIDED_TEACHING_VERIFIED_FEEDBACK,
                "feedback_id": feedback_id,
                "source_subject_id": candidate_id,
                "source_subject_hash": expected_source_binding_hash,
                "source_refs": list(source["source_refs"]),
                "review_id": review_id,
                "review_revision": expected_review_revision,
                "review_decided_at_ms": int((review.get("review_record") or {}).get("updated_at_ms", 0) or 0),
                "capability_id": source["capability_id"],
                "blueprint_path": source["blueprint_path"],
                "blueprint_sha256": source["blueprint_sha256"],
                "run_ref": source["run_ref"],
                "semantic_contract": deepcopy(source["semantic_contract"]),
                "human_review_approved": True,
                "verified_terminal_success": True,
                "semantic_effect_verified": True,
                "source_neutral": True,
                "source_blueprint_mutated": False,
                "hd12c_human_demonstration_relabelled": False,
                "source_specific_hd12c_route_reused": False,
                "automatic_promotion_requested": False,
            }
            admission_result = dict(self._admission.admit(admission, review_owner=self._review) or {})
            if admission_result.get("ok") is not True or admission_result.get("learned_capability_admitted") is not True:
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_LEARNED_CAPABILITY_ADMISSION_FAILED")

            receipt = {
                "schema": GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_SCHEMA,
                "contract": GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_CONTRACT,
                "dispatch_id": dispatch_id,
                "feedback_id": feedback_id,
                "feedback_content_hash": expected_feedback_content_hash,
                "candidate_id": candidate_id,
                "candidate_kind": CANDIDATE_LEARNED_CAPABILITY,
                "consumer_kind": CONSUMER_LEARNED_CAPABILITY,
                "review_id": review_id,
                "review_revision": expected_review_revision,
                "source_binding_hash": expected_source_binding_hash,
                "route": ROUTE_LEARNED_CAPABILITY_REVIEWED_ADMISSION,
                "run_ref": source["run_ref"],
                "source_blueprint_path": source["blueprint_path"],
                "source_blueprint_sha256": source["blueprint_sha256"],
                "capability_id": _text(admission_result.get("capability_id"), code="GTL6_ADMITTED_CAPABILITY_ID_REQUIRED"),
                "learned_capability_revision": _text(admission_result.get("learned_capability_revision"), code="GTL6_ADMITTED_CAPABILITY_REVISION_REQUIRED"),
                "learned_capability_content_hash": _text(admission_result.get("learned_capability_content_hash"), code="GTL6_ADMITTED_CAPABILITY_CONTENT_HASH_REQUIRED"),
                "membership_revision_id": _text(admission_result.get("membership_revision_id"), code="GTL6_MEMBERSHIP_REVISION_ID_REQUIRED"),
                "library_blueprint_path": _text(admission_result.get("library_blueprint_path"), code="GTL6_LIBRARY_BLUEPRINT_PATH_REQUIRED"),
                "library_blueprint_sha256": _text(admission_result.get("library_blueprint_sha256"), code="GTL6_LIBRARY_BLUEPRINT_SHA_REQUIRED"),
                "library_manifest_path": _text(admission_result.get("library_manifest_path"), code="GTL6_LIBRARY_MANIFEST_PATH_REQUIRED"),
                "library_manifest_sha256": _text(admission_result.get("library_manifest_sha256"), code="GTL6_LIBRARY_MANIFEST_SHA_REQUIRED"),
                "library_revision_before": library_revision_before,
                "library_revision_after": int(admission_result.get("library_revision", library_revision_before) or 0),
                "dispatched_at_ms": int(self._now_ms()),
                "explicit_approved_review_required": True,
                "consumer_dispatch_performed": True,
                "learned_capability_admitted": True,
                "learned_capability_mutated": bool(admission_result.get("learned_capability_library_mutated", False)),
                "restart_safe": True,
                "exact_source_blueprint_bytes_preserved": True,
                "source_blueprint_mutated": False,
                "hd12c_human_demonstration_relabelled": False,
                "source_specific_hd12c_route_reused": False,
                "registry_direct_mutation_performed": False,
                "semantic_index_direct_mutation_performed": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_authority": False,
                "shell_authority": False,
                "mcp_plugin_execution_authority": False,
                "automatic_promotion_performed": False,
            }
            receipt = _validate_receipt(receipt)
            target = deepcopy(state)
            target["revision"] = int(state["revision"]) + 1
            target["receipts"].append(receipt)
            target["receipts"].sort(key=lambda item: str(item.get("dispatch_id", "")))
            target["state_hash"] = ""
            target["state_hash"] = state_hash(target)
            try:
                persisted = self._repo.compare_and_swap_write(
                    target,
                    expected_revision=int(state["revision"]),
                )
            except IdentityMemoryRepositoryError as exc:
                # Library admission is deterministic/idempotent; an exact retry may
                # finish only this route receipt without duplicating membership.
                raise GuidedTeachingReviewedLearnedCapabilityDispatchError("GTL6_REPOSITORY_CAS_FAILED") from exc
            return {
                **self.status(),
                "ok": True,
                "changed": True,
                "idempotent": False,
                "repository_revision": int(persisted["revision"]),
                "dispatch_receipt": deepcopy(receipt),
                "consumer_dispatch_performed": True,
                "learned_capability_mutated": bool(receipt["learned_capability_mutated"]),
                "source_blueprint_mutated": False,
                "hd12c_human_demonstration_relabelled": False,
                "source_specific_hd12c_route_reused": False,
                "automatic_promotion_performed": False,
            }


__all__ = [
    "GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_STATE_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_LEARNED_CAPABILITY_DISPATCH_CONTRACT",
    "ROUTE_LEARNED_CAPABILITY_REVIEWED_ADMISSION",
    "SOURCE_KIND_GUIDED_TEACHING_VERIFIED_FEEDBACK",
    "DISPATCH_NOT_REVIEWED",
    "DISPATCH_REVIEW_NOT_APPROVED",
    "DISPATCH_ROUTE_NOT_OPEN",
    "DISPATCH_SOURCE_ARTIFACT_UNAVAILABLE",
    "DISPATCH_READY",
    "DISPATCHED",
    "GuidedTeachingReviewedLearnedCapabilityDispatchError",
    "GuidedTeachingReviewedLearnedCapabilityDispatchService",
]
