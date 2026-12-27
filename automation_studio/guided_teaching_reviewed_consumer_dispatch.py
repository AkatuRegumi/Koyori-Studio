from __future__ import annotations

"""GTL3 explicit reviewed-candidate dispatch into one downstream consumer.

GTL3 deliberately opens only the Training Workbench verified-correction review
route.  One exact GTL2 APPROVE decision may dispatch the exact GT6 training
correction candidate into the source-neutral Training Workbench ingress as a
pending HardSample review item.  No annotation truth, dataset snapshot,
training job, model approval, Strategy Memory, Learned Capability, Blueprint,
RuntimePlan, Runner, Input, Shell, MCP, or automatic promotion authority is
introduced here.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import threading
import time
from typing import Any, Mapping

from automation_studio.guided_teaching_verified_feedback_candidate_review import (
    DECISION_APPROVE,
    REVIEW_APPROVED,
    GuidedTeachingVerifiedFeedbackCandidateReviewService,
)
from automation_studio.guided_teaching_verified_feedback_consumer_projection import (
    CONSUMER_TRAINING_WORKBENCH,
)
from automation_studio.guided_teaching_verified_learning_feedback import (
    CANDIDATE_TRAINING_CORRECTION,
)
from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    state_hash,
)
from automation_studio.training_verified_correction_review_ingress import (
    SOURCE_KIND_GUIDED_TEACHING,
    TrainingVerifiedCorrectionReviewIngressService,
)


GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_SCHEMA = (
    "guided_teaching_reviewed_consumer_dispatch_v0_1"
)
GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_STATE_SCHEMA = (
    "guided_teaching_reviewed_consumer_dispatch_state_v0_1"
)
GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_CONTRACT = (
    "explicit_exact_current_gtl2_approve_review_to_one_open_consumer_route_training_workbench_source_neutral_"
    "verified_correction_pending_hard_sample_ingress_with_durable_restart_safe_dispatch_receipt_no_multi_consumer_"
    "fanout_no_annotation_snapshot_training_model_strategy_capability_blueprint_runtimeplan_runner_input_shell_mcp_"
    "mutation_or_automatic_promotion_v0_1"
)

ROUTE_TRAINING_VERIFIED_CORRECTION_REVIEW = "training_workbench_verified_correction_pending_review_ingress"
DISPATCH_NOT_REVIEWED = "NOT_REVIEWED"
DISPATCH_REVIEW_NOT_APPROVED = "REVIEW_NOT_APPROVED"
DISPATCH_ROUTE_NOT_OPEN = "ROUTE_NOT_OPEN"
DISPATCH_READY = "READY"
DISPATCHED = "DISPATCHED"

MAX_RECEIPTS = 4096


class GuidedTeachingReviewedConsumerDispatchError(ValueError):
    pass


def _text(value: Any, *, code: str = "GTL3_IDENTIFIER_REQUIRED", max_chars: int = 2048) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingReviewedConsumerDispatchError(code)
    return result


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _semantic_hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _dispatch_id(review_id: str, source_binding_hash: str) -> str:
    payload = {"review_id": review_id, "source_binding_hash": source_binding_hash}
    return "teaching.feedback.consumer.dispatch." + _semantic_hash(payload)[7:39]


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_STATE_SCHEMA,
        "contract": GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_CONTRACT,
        "revision": 0,
        "receipts": [],
        "state_hash": "",
    }
    payload["state_hash"] = state_hash(payload)
    return payload


def _validate_receipt(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_RECEIPT_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    if item.get("schema") != GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_SCHEMA:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_RECEIPT_SCHEMA_UNSUPPORTED")
    if item.get("contract") != GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_CONTRACT:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_RECEIPT_CONTRACT_UNSUPPORTED")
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
        "correction_evidence_ref",
        "bundle_id",
        "project_id",
        "frame_id",
        "annotation_id",
        "hard_sample_id",
    ):
        _text(item.get(key), code=f"GTL3_RECEIPT_{key.upper()}_INVALID")
    if item.get("candidate_kind") != CANDIDATE_TRAINING_CORRECTION:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_RECEIPT_CANDIDATE_KIND_INVALID")
    if item.get("consumer_kind") != CONSUMER_TRAINING_WORKBENCH:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_RECEIPT_CONSUMER_KIND_INVALID")
    if item.get("route") != ROUTE_TRAINING_VERIFIED_CORRECTION_REVIEW:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_RECEIPT_ROUTE_INVALID")
    review_revision = item.get("review_revision")
    if isinstance(review_revision, bool) or not isinstance(review_revision, int) or review_revision < 1:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_RECEIPT_REVIEW_REVISION_INVALID")
    for key in ("project_revision_before", "project_revision_after", "dispatched_at_ms"):
        number = item.get(key)
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise GuidedTeachingReviewedConsumerDispatchError(f"GTL3_RECEIPT_{key.upper()}_INVALID")
    for key in (
        "explicit_approved_review_required",
        "consumer_dispatch_performed",
        "training_workbench_review_queue_mutated",
        "restart_safe",
    ):
        if item.get(key) is not True:
            raise GuidedTeachingReviewedConsumerDispatchError(f"GTL3_RECEIPT_{key.upper()}_REQUIRED")
    for key in (
        "annotation_truth_mutated",
        "dataset_snapshot_mutated",
        "training_job_started",
        "model_approved",
        "strategy_memory_mutated",
        "learned_capability_mutated",
        "blueprint_mutated",
        "runtime_plan_authority",
        "runner_authority",
        "input_authority",
        "shell_authority",
        "mcp_plugin_execution_authority",
        "automatic_promotion_performed",
    ):
        if item.get(key) is not False:
            raise GuidedTeachingReviewedConsumerDispatchError(f"GTL3_RECEIPT_{key.upper()}_MUST_BE_FALSE")
    expected_id = _dispatch_id(_text(item.get("review_id")), _text(item.get("source_binding_hash")))
    if item.get("dispatch_id") != expected_id:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_RECEIPT_DISPATCH_ID_MISMATCH")
    return item


def _validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_STATE_OBJECT_REQUIRED")
    payload = deepcopy(dict(value))
    if payload.get("schema") != GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_STATE_SCHEMA:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_STATE_SCHEMA_UNSUPPORTED")
    if payload.get("contract") != GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_CONTRACT:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_STATE_REVISION_INVALID")
    receipts = payload.get("receipts")
    if not isinstance(receipts, list) or len(receipts) > MAX_RECEIPTS:
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_STATE_RECEIPTS_INVALID")
    payload["receipts"] = [_validate_receipt(item) for item in receipts]
    ids = [item["dispatch_id"] for item in payload["receipts"]]
    if len(ids) != len(set(ids)):
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_STATE_DUPLICATE_DISPATCH_ID")
    review_ids = [item["review_id"] for item in payload["receipts"]]
    if len(review_ids) != len(set(review_ids)):
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_STATE_DUPLICATE_REVIEW_DISPATCH")
    if str(payload.get("state_hash", "") or "") != state_hash(payload):
        raise GuidedTeachingReviewedConsumerDispatchError("GTL3_STATE_HASH_MISMATCH")
    return payload


class GuidedTeachingReviewedConsumerDispatchService:
    """GTL3 Training Workbench route with durable receipt and fail-closed provenance."""

    @staticmethod
    def route_descriptor() -> dict[str, str]:
        return {
            "candidate_kind": CANDIDATE_TRAINING_CORRECTION,
            "consumer_kind": CONSUMER_TRAINING_WORKBENCH,
            "route": ROUTE_TRAINING_VERIFIED_CORRECTION_REVIEW,
        }

    def __init__(
        self,
        *,
        review_service: GuidedTeachingVerifiedFeedbackCandidateReviewService,
        failure_inspection_service: Any,
        training_ingress_service: TrainingVerifiedCorrectionReviewIngressService,
        repository_root: str | Path,
        now_ms=None,
    ) -> None:
        if not isinstance(review_service, GuidedTeachingVerifiedFeedbackCandidateReviewService):
            raise GuidedTeachingReviewedConsumerDispatchError("GTL3_GTL2_REVIEW_SERVICE_REQUIRED")
        if not callable(getattr(failure_inspection_service, "resolve_durable_correction_bundle", None)):
            raise GuidedTeachingReviewedConsumerDispatchError("GTL3_GT3_DURABLE_CORRECTION_RESOLVER_REQUIRED")
        if not callable(getattr(failure_inspection_service, "snapshot", None)):
            raise GuidedTeachingReviewedConsumerDispatchError("GTL3_GT3_BUNDLE_SNAPSHOT_REQUIRED")
        if not isinstance(training_ingress_service, TrainingVerifiedCorrectionReviewIngressService):
            raise GuidedTeachingReviewedConsumerDispatchError("GTL3_TRAINING_INGRESS_SERVICE_REQUIRED")
        self._review = review_service
        self._failure_inspection = failure_inspection_service
        self._training_ingress = training_ingress_service
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._repo = IdentityMemoryAuthorityRepository(
            root=Path(repository_root).expanduser().resolve(strict=False),
            authority_kind="guided_teaching_reviewed_consumer_dispatch",
            filename="consumer_dispatch_receipts.json",
            state_schema=GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_STATE_SCHEMA,
            state_contract=GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=_validate_state,
        )
        self._lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        try:
            state = self._repo.load()
            available = True
            reason = ""
        except Exception as exc:
            state = _empty_state()
            available = False
            reason = f"GTL3_REPOSITORY_UNAVAILABLE:{type(exc).__name__}"
        return {
            "schema": GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_STATE_SCHEMA,
            "contract": GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_CONTRACT,
            "available": available,
            "reason": reason,
            "durable": True,
            "restart_safe": True,
            "repository_revision": int(state.get("revision", 0) or 0),
            "receipt_count": len(list(state.get("receipts", []) or [])),
            "repository_path": self._repo.path.as_posix(),
            "consumer_dispatch_authority": True,
            "opened_consumer_route_count": 1,
            "opened_consumer_routes": [ROUTE_TRAINING_VERIFIED_CORRECTION_REVIEW],
            "multi_consumer_fanout_authority": False,
            "training_workbench_review_queue_mutation_authority": True,
            "annotation_truth_mutation_authority": False,
            "dataset_snapshot_authority": False,
            "training_job_authority": False,
            "resource_mutation_authority": False,
            "strategy_memory_mutation_authority": False,
            "learned_capability_mutation_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "automatic_promotion_authority": False,
        }

    def _review_snapshot(self, feedback_id: str, candidate_id: str) -> dict[str, Any]:
        review = self._review.snapshot(feedback_id=feedback_id, candidate_id=candidate_id)
        if review.get("found") is not True:
            raise GuidedTeachingReviewedConsumerDispatchError("GTL3_REVIEWED_CANDIDATE_NOT_FOUND")
        return review

    @staticmethod
    def _route_supported(review: Mapping[str, Any]) -> bool:
        return (
            str(review.get("candidate_kind", "") or "") == CANDIDATE_TRAINING_CORRECTION
            and str(review.get("consumer_kind", "") or "") == CONSUMER_TRAINING_WORKBENCH
        )

    def snapshot(self, *, feedback_id: str, candidate_id: str) -> dict[str, Any]:
        feedback_id = _text(feedback_id, code="GTL3_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL3_CANDIDATE_ID_REQUIRED")
        review = self._review_snapshot(feedback_id, candidate_id)
        state = self._repo.load()
        review_id = str(review.get("review_id", "") or "")
        receipt = next((item for item in state["receipts"] if item.get("review_id") == review_id), None)
        route_supported = self._route_supported(review)
        if receipt is not None:
            readiness = DISPATCHED
            reason = ""
        elif not review.get("admission_decision_recorded"):
            readiness = DISPATCH_NOT_REVIEWED
            reason = "GTL3_EXPLICIT_REVIEW_REQUIRED"
        elif review.get("review_state") != REVIEW_APPROVED or review.get("current_decision") != DECISION_APPROVE:
            readiness = DISPATCH_REVIEW_NOT_APPROVED
            reason = "GTL3_CURRENT_REVIEW_MUST_BE_APPROVE"
        elif not route_supported:
            readiness = DISPATCH_ROUTE_NOT_OPEN
            reason = "GTL3_CONSUMER_ROUTE_NOT_OPEN"
        else:
            readiness = DISPATCH_READY
            reason = ""
        return {
            **self.status(),
            "found": True,
            "feedback_id": feedback_id,
            "feedback_content_hash": str(review.get("feedback_content_hash", "") or ""),
            "candidate_id": candidate_id,
            "candidate_kind": str(review.get("candidate_kind", "") or ""),
            "consumer_kind": str(review.get("consumer_kind", "") or ""),
            "review_id": review_id,
            "review_revision": int(review.get("review_revision", 0) or 0),
            "review_state": str(review.get("review_state", "") or ""),
            "current_decision": str(review.get("current_decision", "") or ""),
            "source_binding_hash": str(review.get("source_binding_hash", "") or ""),
            "route_supported": route_supported,
            "route": ROUTE_TRAINING_VERIFIED_CORRECTION_REVIEW if route_supported else "",
            "dispatch_readiness": readiness,
            "dispatch_ready": readiness == DISPATCH_READY,
            "reason": reason,
            "dispatched": receipt is not None,
            "dispatch_receipt": deepcopy(receipt) if receipt is not None else {},
            "multi_consumer_fanout_performed": False,
            "annotation_truth_mutated": False,
            "dataset_snapshot_mutated": False,
            "training_job_started": False,
            "model_approved": False,
            "strategy_memory_mutated": False,
            "learned_capability_mutated": False,
            "automatic_promotion_performed": False,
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
        feedback_id = _text(feedback_id, code="GTL3_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL3_CANDIDATE_ID_REQUIRED")
        expected_feedback_content_hash = _text(
            expected_feedback_content_hash,
            code="GTL3_EXPECTED_FEEDBACK_CONTENT_HASH_REQUIRED",
        )
        expected_source_binding_hash = _text(
            expected_source_binding_hash,
            code="GTL3_EXPECTED_SOURCE_BINDING_HASH_REQUIRED",
        )
        if (
            isinstance(expected_review_revision, bool)
            or not isinstance(expected_review_revision, int)
            or expected_review_revision < 1
        ):
            raise GuidedTeachingReviewedConsumerDispatchError("GTL3_EXPECTED_REVIEW_REVISION_INVALID")

        with self._lock:
            review = self._review_snapshot(feedback_id, candidate_id)
            if str(review.get("feedback_content_hash", "") or "") != expected_feedback_content_hash:
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_FEEDBACK_CONTENT_HASH_CONFLICT")
            if str(review.get("source_binding_hash", "") or "") != expected_source_binding_hash:
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_SOURCE_BINDING_HASH_CONFLICT")
            observed_review_revision = int(review.get("review_revision", 0) or 0)
            if observed_review_revision != expected_review_revision:
                raise GuidedTeachingReviewedConsumerDispatchError(
                    f"GTL3_REVIEW_REVISION_CONFLICT:expected={expected_review_revision}:observed={observed_review_revision}"
                )
            if review.get("review_state") != REVIEW_APPROVED or review.get("current_decision") != DECISION_APPROVE:
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_CURRENT_REVIEW_MUST_BE_APPROVE")
            if not self._route_supported(review):
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_CONSUMER_ROUTE_NOT_OPEN")

            review_id = _text(review.get("review_id"), code="GTL3_REVIEW_ID_REQUIRED")
            dispatch_id = _dispatch_id(review_id, expected_source_binding_hash)
            state = self._repo.load()
            existing = next((item for item in state["receipts"] if item.get("review_id") == review_id), None)
            if existing is not None:
                if existing.get("dispatch_id") != dispatch_id:
                    raise GuidedTeachingReviewedConsumerDispatchError("GTL3_EXISTING_DISPATCH_SOURCE_CONFLICT")
                return {
                    **self.status(),
                    "ok": True,
                    "changed": False,
                    "idempotent": True,
                    "dispatch_receipt": deepcopy(existing),
                    "consumer_dispatch_performed": True,
                    "training_workbench_review_queue_mutated": False,
                    "automatic_promotion_performed": False,
                }
            if len(state["receipts"]) >= MAX_RECEIPTS:
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_REPOSITORY_RECEIPT_LIMIT_REACHED")

            source_binding = review.get("source_binding") if isinstance(review.get("source_binding"), Mapping) else {}
            source_session_id = _text(
                source_binding.get("source_session_id"),
                code="GTL3_SOURCE_SESSION_ID_REQUIRED",
            )
            source_refs = [str(item or "").strip() for item in list(source_binding.get("source_refs", []) or [])]
            correction_refs = [item for item in source_refs if item.startswith("teaching-correction-evidence.")]
            if len(correction_refs) != 1:
                raise GuidedTeachingReviewedConsumerDispatchError(
                    "GTL3_APPROVED_SOURCE_BINDING_EXACT_CORRECTION_EVIDENCE_REQUIRED"
                )
            correction_ref = correction_refs[0]
            resolved = self._failure_inspection.resolve_durable_correction_bundle(
                session_id=source_session_id,
                correction_evidence_ref=correction_ref,
            )
            if str(resolved.get("correction_evidence_ref", "") or "") != correction_ref:
                raise GuidedTeachingReviewedConsumerDispatchError(
                    "GTL3_CORRECTION_EVIDENCE_NOT_IN_APPROVED_SOURCE_BINDING"
                )
            bundle_id = _text(resolved.get("bundle_id"), code="GTL3_BUNDLE_ID_REQUIRED")
            bundle = self._failure_inspection.snapshot(bundle_id=bundle_id)
            manifest = bundle.get("manifest") if isinstance(bundle.get("manifest"), Mapping) else {}
            correction = (
                bundle.get("human_correction_evidence")
                if isinstance(bundle.get("human_correction_evidence"), Mapping)
                else {}
            )
            if str(correction.get("correction_evidence_ref", "") or "") != correction_ref:
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_CORRECTION_EVIDENCE_BUNDLE_MISMATCH")
            if correction.get("human_confirmed") is not True:
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_HUMAN_CONFIRMED_CORRECTION_REQUIRED")
            if str(correction.get("session_id", "") or "") != source_session_id:
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_CORRECTION_SESSION_MISMATCH")
            project_root = _text(manifest.get("project_root"), code="GTL3_PROJECT_ROOT_REQUIRED")
            frame_id = _text(resolved.get("frame_id"), code="GTL3_FRAME_ID_REQUIRED")
            annotation_id = _text(resolved.get("annotation_id"), code="GTL3_ANNOTATION_ID_REQUIRED")
            project_revision = int((bundle.get("project") or {}).get("revision", -1)) if isinstance(bundle.get("project"), Mapping) else -1
            if project_revision < 0:
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_PROJECT_REVISION_REQUIRED")

            ingress_provenance = {
                "feedback_id": feedback_id,
                "feedback_content_hash": expected_feedback_content_hash,
                "candidate_id": candidate_id,
                "candidate_kind": CANDIDATE_TRAINING_CORRECTION,
                "consumer_kind": CONSUMER_TRAINING_WORKBENCH,
                "review_id": review_id,
                "review_revision": expected_review_revision,
                "source_binding_hash": expected_source_binding_hash,
                "correction_evidence_ref": correction_ref,
                "bundle_id": bundle_id,
            }
            ingress = self._training_ingress.submit(
                project_root=project_root,
                frame_id=frame_id,
                annotation_id=annotation_id,
                source_kind=SOURCE_KIND_GUIDED_TEACHING,
                source_ref=dispatch_id,
                provenance=ingress_provenance,
                expected_project_revision=project_revision,
            )

            receipt = {
                "schema": GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_SCHEMA,
                "contract": GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_CONTRACT,
                "dispatch_id": dispatch_id,
                "feedback_id": feedback_id,
                "feedback_content_hash": expected_feedback_content_hash,
                "candidate_id": candidate_id,
                "candidate_kind": CANDIDATE_TRAINING_CORRECTION,
                "consumer_kind": CONSUMER_TRAINING_WORKBENCH,
                "review_id": review_id,
                "review_revision": expected_review_revision,
                "source_binding_hash": expected_source_binding_hash,
                "route": ROUTE_TRAINING_VERIFIED_CORRECTION_REVIEW,
                "correction_evidence_ref": correction_ref,
                "bundle_id": bundle_id,
                "project_id": _text(ingress.get("project_id"), code="GTL3_INGRESS_PROJECT_ID_REQUIRED"),
                "project_revision_before": int(ingress.get("project_revision_before", 0) or 0),
                "project_revision_after": int(ingress.get("project_revision_after", 0) or 0),
                "frame_id": frame_id,
                "annotation_id": annotation_id,
                "hard_sample_id": _text(ingress.get("hard_sample_id"), code="GTL3_HARD_SAMPLE_ID_REQUIRED"),
                "dispatched_at_ms": int(self._now_ms()),
                "explicit_approved_review_required": True,
                "consumer_dispatch_performed": True,
                "training_workbench_review_queue_mutated": True,
                "restart_safe": True,
                "annotation_truth_mutated": False,
                "dataset_snapshot_mutated": False,
                "training_job_started": False,
                "model_approved": False,
                "strategy_memory_mutated": False,
                "learned_capability_mutated": False,
                "blueprint_mutated": False,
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
                # The Training Workbench ingress is deterministic/idempotent.  A
                # retry can safely observe the already-queued hard sample and
                # finish the durable receipt after a concurrent repository race.
                raise GuidedTeachingReviewedConsumerDispatchError("GTL3_REPOSITORY_CAS_FAILED") from exc
            return {
                **self.status(),
                "ok": True,
                "changed": True,
                "idempotent": False,
                "repository_revision": int(persisted["revision"]),
                "dispatch_receipt": deepcopy(receipt),
                "consumer_dispatch_performed": True,
                "training_workbench_review_queue_mutated": bool(
                    ingress.get("training_workbench_review_queue_mutated", False)
                ),
                "annotation_truth_mutated": False,
                "dataset_snapshot_mutated": False,
                "training_job_started": False,
                "model_approved": False,
                "strategy_memory_mutated": False,
                "learned_capability_mutated": False,
                "automatic_promotion_performed": False,
            }


__all__ = [
    "GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_STATE_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_CONSUMER_DISPATCH_CONTRACT",
    "ROUTE_TRAINING_VERIFIED_CORRECTION_REVIEW",
    "DISPATCH_NOT_REVIEWED",
    "DISPATCH_REVIEW_NOT_APPROVED",
    "DISPATCH_ROUTE_NOT_OPEN",
    "DISPATCH_READY",
    "DISPATCHED",
    "GuidedTeachingReviewedConsumerDispatchError",
    "GuidedTeachingReviewedConsumerDispatchService",
]
