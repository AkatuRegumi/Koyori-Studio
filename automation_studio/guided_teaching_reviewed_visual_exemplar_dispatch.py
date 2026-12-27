from __future__ import annotations

"""GTL4 reviewed visual-exemplar candidate dispatch.

One exact current GTL2 APPROVE decision may dispatch the matching GT6 visual
exemplar candidate into the source-neutral visual exemplar resource review
ingress.  The result is a durable pending review artifact only; it is not a
formal Blueprint resource and is never promoted automatically.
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
    CONSUMER_VISUAL_EXEMPLAR,
)
from automation_studio.guided_teaching_verified_learning_feedback import (
    CANDIDATE_VISUAL_EXEMPLAR,
)
from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    state_hash,
)
from automation_studio.training_dataset_project import (
    AnnotationProjectStore,
    TrainingDatasetProjectError,
)
from automation_studio.visual_exemplar_resource_review_ingress import (
    SOURCE_KIND_GUIDED_TEACHING,
    VisualExemplarResourceReviewIngressService,
)


GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_SCHEMA = (
    "guided_teaching_reviewed_visual_exemplar_dispatch_v0_1"
)
GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_STATE_SCHEMA = (
    "guided_teaching_reviewed_visual_exemplar_dispatch_state_v0_1"
)
GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_CONTRACT = (
    "explicit_exact_current_gtl2_approve_visual_exemplar_candidate_to_source_neutral_pending_visual_exemplar_"
    "resource_review_ingress_with_durable_restart_safe_dispatch_receipt_no_blueprint_resource_promotion_observer_"
    "binding_training_strategy_capability_runtimeplan_runner_input_shell_mcp_or_automatic_promotion_v0_1"
)

ROUTE_VISUAL_EXEMPLAR_RESOURCE_REVIEW = "visual_exemplar_pending_resource_review_ingress"
DISPATCH_NOT_REVIEWED = "NOT_REVIEWED"
DISPATCH_REVIEW_NOT_APPROVED = "REVIEW_NOT_APPROVED"
DISPATCH_ROUTE_NOT_OPEN = "ROUTE_NOT_OPEN"
DISPATCH_READY = "READY"
DISPATCHED = "DISPATCHED"
MAX_RECEIPTS = 4096


class GuidedTeachingReviewedVisualExemplarDispatchError(ValueError):
    pass


def _text(value: Any, *, code: str = "GTL4_IDENTIFIER_REQUIRED", max_chars: int = 2048) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingReviewedVisualExemplarDispatchError(code)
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
    return "teaching.feedback.visual_exemplar.dispatch." + _semantic_hash(
        {"review_id": review_id, "source_binding_hash": source_binding_hash}
    )[7:39]


def _validated_current_correction_anchor(
    *,
    project_root: str,
    correction: Mapping[str, Any],
    frame_id: str,
    annotation_id: str,
) -> dict[str, Any]:
    """Revalidate the immutable human correction against current project truth.

    Training reviewed-ingress may append a pending HardSample to the same
    AnnotationProject before the Visual Exemplar route is dispatched.  That
    review-queue mutation legitimately changes the project revision/hash but
    must not invalidate the exact human-confirmed frame/annotation anchor.

    New GT3 correction evidence carries the full immutable annotation anchor and
    can therefore tolerate unrelated project-hash drift.  Older/minimal evidence
    without that anchor retains the previous strict project-hash requirement.
    """

    root = Path(project_root).expanduser().resolve(strict=False)
    try:
        project = AnnotationProjectStore(root).load(verify_frame_files=True)
    except TrainingDatasetProjectError as exc:
        raise GuidedTeachingReviewedVisualExemplarDispatchError(
            "GTL4_CURRENT_CORRECTION_PROJECT_UNAVAILABLE"
        ) from exc

    expected_project_id = str(correction.get("project_id", "") or "").strip()
    if expected_project_id and project.project_id != expected_project_id:
        raise GuidedTeachingReviewedVisualExemplarDispatchError(
            "GTL4_CURRENT_CORRECTION_PROJECT_ID_CONFLICT"
        )

    frame = next((item for item in project.frames if item.frame_id == frame_id), None)
    if frame is None:
        raise GuidedTeachingReviewedVisualExemplarDispatchError(
            "GTL4_CURRENT_CORRECTION_FRAME_NOT_FOUND"
        )
    expected_frame_hash = _text(
        correction.get("frame_content_sha256"),
        code="GTL4_FRAME_CONTENT_HASH_REQUIRED",
    )
    if frame.content_sha256 != expected_frame_hash:
        raise GuidedTeachingReviewedVisualExemplarDispatchError(
            "GTL4_CURRENT_CORRECTION_FRAME_HASH_CONFLICT"
        )

    annotation = next(
        (item for item in project.annotations if item.annotation_id == annotation_id and item.frame_id == frame_id),
        None,
    )
    if annotation is None:
        raise GuidedTeachingReviewedVisualExemplarDispatchError(
            "GTL4_CURRENT_CORRECTION_ANNOTATION_NOT_FOUND"
        )

    expected_annotation = correction.get("annotation") if isinstance(correction.get("annotation"), Mapping) else {}
    expected_bbox = expected_annotation.get("bbox") if isinstance(expected_annotation.get("bbox"), Mapping) else {}
    full_anchor_available = bool(
        expected_annotation.get("annotation_id")
        and "class_id" in expected_annotation
        and expected_annotation.get("source")
        and expected_annotation.get("review_status")
        and all(key in expected_bbox for key in ("x", "y", "width", "height"))
    )
    if full_anchor_available:
        observed_bbox = annotation.bbox.to_dict()
        if (
            str(expected_annotation.get("annotation_id") or "") != annotation.annotation_id
            or int(expected_annotation.get("class_id", -1)) != int(annotation.class_id)
            or str(expected_annotation.get("source", "") or "") != str(annotation.source)
            or str(expected_annotation.get("review_status", "") or "") != str(annotation.review_status)
            or {key: float(expected_bbox[key]) for key in ("x", "y", "width", "height")}
            != {key: float(observed_bbox[key]) for key in ("x", "y", "width", "height")}
        ):
            raise GuidedTeachingReviewedVisualExemplarDispatchError(
                "GTL4_CURRENT_CORRECTION_ANNOTATION_CONFLICT"
            )
    else:
        # Compatibility/fail-closed fallback for old/minimal correction evidence:
        # without an exact annotation anchor, only an unchanged project hash is
        # strong enough to preserve the original GTL4 semantics.
        original_project_hash = _text(
            correction.get("project_hash"),
            code="GTL4_PROJECT_HASH_REQUIRED",
        )
        if project.project_hash != original_project_hash:
            raise GuidedTeachingReviewedVisualExemplarDispatchError(
                "GTL4_CURRENT_CORRECTION_PROJECT_HASH_CONFLICT"
            )

    return {
        "project_id": project.project_id,
        "project_revision": int(project.revision),
        "project_hash": str(project.project_hash),
        "frame_content_sha256": str(frame.content_sha256),
        "exact_annotation_anchor_verified": full_anchor_available,
    }


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_STATE_SCHEMA,
        "contract": GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_CONTRACT,
        "revision": 0,
        "receipts": [],
        "state_hash": "",
    }
    payload["state_hash"] = state_hash(payload)
    return payload


def _validate_receipt(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_RECEIPT_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    if item.get("schema") != GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_SCHEMA:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_RECEIPT_SCHEMA_UNSUPPORTED")
    if item.get("contract") != GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_CONTRACT:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_RECEIPT_CONTRACT_UNSUPPORTED")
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
        "project_hash",
        "frame_id",
        "frame_content_sha256",
        "annotation_id",
        "visual_exemplar_review_item_id",
        "artifact_sha256",
    ):
        _text(item.get(key), code=f"GTL4_RECEIPT_{key.upper()}_INVALID")
    if item.get("candidate_kind") != CANDIDATE_VISUAL_EXEMPLAR:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_RECEIPT_CANDIDATE_KIND_INVALID")
    if item.get("consumer_kind") != CONSUMER_VISUAL_EXEMPLAR:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_RECEIPT_CONSUMER_KIND_INVALID")
    if item.get("route") != ROUTE_VISUAL_EXEMPLAR_RESOURCE_REVIEW:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_RECEIPT_ROUTE_INVALID")
    for key in ("review_revision", "project_revision", "dispatched_at_ms"):
        number = item.get(key)
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise GuidedTeachingReviewedVisualExemplarDispatchError(
                f"GTL4_RECEIPT_{key.upper()}_INVALID"
            )
    if int(item.get("review_revision", 0)) < 1:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_RECEIPT_REVIEW_REVISION_INVALID")
    for key in (
        "explicit_approved_review_required",
        "consumer_dispatch_performed",
        "visual_exemplar_review_queue_mutated",
        "restart_safe",
    ):
        if item.get(key) is not True:
            raise GuidedTeachingReviewedVisualExemplarDispatchError(
                f"GTL4_RECEIPT_{key.upper()}_REQUIRED"
            )
    for key in (
        "blueprint_mutated",
        "resource_promoted",
        "observer_bound",
        "training_job_started",
        "strategy_memory_mutated",
        "learned_capability_mutated",
        "runtime_plan_authority",
        "runner_authority",
        "input_authority",
        "shell_authority",
        "mcp_plugin_execution_authority",
        "automatic_promotion_performed",
    ):
        if item.get(key) is not False:
            raise GuidedTeachingReviewedVisualExemplarDispatchError(
                f"GTL4_RECEIPT_{key.upper()}_MUST_BE_FALSE"
            )
    expected_id = _dispatch_id(
        _text(item.get("review_id")),
        _text(item.get("source_binding_hash")),
    )
    if item.get("dispatch_id") != expected_id:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_RECEIPT_DISPATCH_ID_MISMATCH")
    return item


def _validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_STATE_OBJECT_REQUIRED")
    payload = deepcopy(dict(value))
    if payload.get("schema") != GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_STATE_SCHEMA:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_STATE_SCHEMA_UNSUPPORTED")
    if payload.get("contract") != GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_CONTRACT:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_STATE_REVISION_INVALID")
    receipts = payload.get("receipts")
    if not isinstance(receipts, list) or len(receipts) > MAX_RECEIPTS:
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_STATE_RECEIPTS_INVALID")
    payload["receipts"] = [_validate_receipt(item) for item in receipts]
    review_ids = [item["review_id"] for item in payload["receipts"]]
    if len(review_ids) != len(set(review_ids)):
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_STATE_DUPLICATE_REVIEW_DISPATCH")
    if str(payload.get("state_hash", "") or "") != state_hash(payload):
        raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_STATE_HASH_MISMATCH")
    return payload


class GuidedTeachingReviewedVisualExemplarDispatchService:
    """Dispatch one approved visual-exemplar candidate to one pending review item."""

    def __init__(
        self,
        *,
        review_service: GuidedTeachingVerifiedFeedbackCandidateReviewService,
        failure_inspection_service: Any,
        visual_exemplar_ingress_service: VisualExemplarResourceReviewIngressService,
        repository_root: str | Path,
        now_ms=None,
    ) -> None:
        if not isinstance(review_service, GuidedTeachingVerifiedFeedbackCandidateReviewService):
            raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_GTL2_REVIEW_SERVICE_REQUIRED")
        if not callable(getattr(failure_inspection_service, "resolve_durable_correction_bundle", None)):
            raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_GT3_DURABLE_CORRECTION_RESOLVER_REQUIRED")
        if not callable(getattr(failure_inspection_service, "snapshot", None)):
            raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_GT3_BUNDLE_SNAPSHOT_REQUIRED")
        if not isinstance(visual_exemplar_ingress_service, VisualExemplarResourceReviewIngressService):
            raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_VISUAL_EXEMPLAR_INGRESS_REQUIRED")
        self._review = review_service
        self._failure_inspection = failure_inspection_service
        self._ingress = visual_exemplar_ingress_service
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._repo = IdentityMemoryAuthorityRepository(
            root=Path(repository_root).expanduser().resolve(strict=False),
            authority_kind="guided_teaching_reviewed_visual_exemplar_dispatch",
            filename="visual_exemplar_dispatch_receipts.json",
            state_schema=GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_STATE_SCHEMA,
            state_contract=GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=_validate_state,
        )
        self._lock = threading.RLock()

    @staticmethod
    def route_descriptor() -> dict[str, str]:
        return {
            "candidate_kind": CANDIDATE_VISUAL_EXEMPLAR,
            "consumer_kind": CONSUMER_VISUAL_EXEMPLAR,
            "route": ROUTE_VISUAL_EXEMPLAR_RESOURCE_REVIEW,
        }

    def status(self) -> dict[str, Any]:
        try:
            state = self._repo.load()
            available = True
            reason = ""
        except Exception as exc:
            state = _empty_state()
            available = False
            reason = f"GTL4_REPOSITORY_UNAVAILABLE:{type(exc).__name__}"
        return {
            "schema": GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_STATE_SCHEMA,
            "contract": GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_CONTRACT,
            "available": available,
            "reason": reason,
            "durable": True,
            "restart_safe": True,
            "repository_revision": int(state.get("revision", 0) or 0),
            "receipt_count": len(list(state.get("receipts", []) or [])),
            "route_descriptor": self.route_descriptor(),
            "consumer_dispatch_authority": True,
            "visual_exemplar_review_queue_mutation_authority": True,
            "formal_resource_promotion_authority": False,
            "blueprint_mutation_authority": False,
            "observer_binding_authority": False,
            "training_job_authority": False,
            "strategy_memory_mutation_authority": False,
            "learned_capability_mutation_authority": False,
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
            raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_REVIEWED_CANDIDATE_NOT_FOUND")
        return review

    @staticmethod
    def _route_supported(review: Mapping[str, Any]) -> bool:
        return (
            str(review.get("candidate_kind", "") or "") == CANDIDATE_VISUAL_EXEMPLAR
            and str(review.get("consumer_kind", "") or "") == CONSUMER_VISUAL_EXEMPLAR
        )

    def snapshot(self, *, feedback_id: str, candidate_id: str) -> dict[str, Any]:
        feedback_id = _text(feedback_id, code="GTL4_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL4_CANDIDATE_ID_REQUIRED")
        review = self._review_snapshot(feedback_id, candidate_id)
        state = self._repo.load()
        review_id = str(review.get("review_id", "") or "")
        receipt = next((item for item in state["receipts"] if item.get("review_id") == review_id), None)
        supported = self._route_supported(review)
        if receipt is not None:
            readiness, reason = DISPATCHED, ""
        elif not review.get("admission_decision_recorded"):
            readiness, reason = DISPATCH_NOT_REVIEWED, "GTL4_EXPLICIT_REVIEW_REQUIRED"
        elif review.get("review_state") != REVIEW_APPROVED or review.get("current_decision") != DECISION_APPROVE:
            readiness, reason = DISPATCH_REVIEW_NOT_APPROVED, "GTL4_CURRENT_REVIEW_MUST_BE_APPROVE"
        elif not supported:
            readiness, reason = DISPATCH_ROUTE_NOT_OPEN, "GTL4_CONSUMER_ROUTE_NOT_OPEN"
        else:
            readiness, reason = DISPATCH_READY, ""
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
            "source_binding_hash": str(review.get("source_binding_hash", "") or ""),
            "route_supported": supported,
            "route": ROUTE_VISUAL_EXEMPLAR_RESOURCE_REVIEW if supported else "",
            "dispatch_readiness": readiness,
            "dispatch_ready": readiness == DISPATCH_READY,
            "reason": reason,
            "dispatched": receipt is not None,
            "dispatch_receipt": deepcopy(receipt) if receipt is not None else {},
            "multi_consumer_fanout_performed": False,
            "resource_promoted": False,
            "blueprint_mutated": False,
            "observer_bound": False,
            "training_job_started": False,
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
        feedback_id = _text(feedback_id, code="GTL4_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL4_CANDIDATE_ID_REQUIRED")
        expected_feedback_content_hash = _text(
            expected_feedback_content_hash,
            code="GTL4_EXPECTED_FEEDBACK_CONTENT_HASH_REQUIRED",
        )
        expected_source_binding_hash = _text(
            expected_source_binding_hash,
            code="GTL4_EXPECTED_SOURCE_BINDING_HASH_REQUIRED",
        )
        if (
            isinstance(expected_review_revision, bool)
            or not isinstance(expected_review_revision, int)
            or expected_review_revision < 1
        ):
            raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_EXPECTED_REVIEW_REVISION_INVALID")

        with self._lock:
            review = self._review_snapshot(feedback_id, candidate_id)
            if str(review.get("feedback_content_hash", "") or "") != expected_feedback_content_hash:
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_FEEDBACK_CONTENT_HASH_CONFLICT")
            if str(review.get("source_binding_hash", "") or "") != expected_source_binding_hash:
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_SOURCE_BINDING_HASH_CONFLICT")
            observed_revision = int(review.get("review_revision", 0) or 0)
            if observed_revision != expected_review_revision:
                raise GuidedTeachingReviewedVisualExemplarDispatchError(
                    f"GTL4_REVIEW_REVISION_CONFLICT:expected={expected_review_revision}:observed={observed_revision}"
                )
            if review.get("review_state") != REVIEW_APPROVED or review.get("current_decision") != DECISION_APPROVE:
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_CURRENT_REVIEW_MUST_BE_APPROVE")
            if not self._route_supported(review):
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_CONSUMER_ROUTE_NOT_OPEN")

            review_id = _text(review.get("review_id"), code="GTL4_REVIEW_ID_REQUIRED")
            dispatch_id = _dispatch_id(review_id, expected_source_binding_hash)
            state = self._repo.load()
            existing = next((item for item in state["receipts"] if item.get("review_id") == review_id), None)
            if existing is not None:
                if existing.get("dispatch_id") != dispatch_id:
                    raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_EXISTING_DISPATCH_SOURCE_CONFLICT")
                return {
                    **self.status(),
                    "ok": True,
                    "changed": False,
                    "idempotent": True,
                    "dispatch_receipt": deepcopy(existing),
                    "consumer_dispatch_performed": True,
                    "visual_exemplar_review_queue_mutated": False,
                    "resource_promoted": False,
                    "automatic_promotion_performed": False,
                }
            if len(state["receipts"]) >= MAX_RECEIPTS:
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_REPOSITORY_RECEIPT_LIMIT_REACHED")

            source_binding = review.get("source_binding") if isinstance(review.get("source_binding"), Mapping) else {}
            source_session_id = _text(
                source_binding.get("source_session_id"),
                code="GTL4_SOURCE_SESSION_ID_REQUIRED",
            )
            source_refs = [str(item or "").strip() for item in list(source_binding.get("source_refs", []) or [])]
            correction_refs = [item for item in source_refs if item.startswith("teaching-correction-evidence.")]
            if len(correction_refs) != 1:
                raise GuidedTeachingReviewedVisualExemplarDispatchError(
                    "GTL4_APPROVED_SOURCE_BINDING_EXACT_CORRECTION_EVIDENCE_REQUIRED"
                )
            correction_ref = correction_refs[0]
            resolved = self._failure_inspection.resolve_durable_correction_bundle(
                session_id=source_session_id,
                correction_evidence_ref=correction_ref,
            )
            if str(resolved.get("correction_evidence_ref", "") or "") != correction_ref:
                raise GuidedTeachingReviewedVisualExemplarDispatchError(
                    "GTL4_CORRECTION_EVIDENCE_NOT_IN_APPROVED_SOURCE_BINDING"
                )
            bundle_id = _text(resolved.get("bundle_id"), code="GTL4_BUNDLE_ID_REQUIRED")
            bundle = self._failure_inspection.snapshot(bundle_id=bundle_id)
            manifest = bundle.get("manifest") if isinstance(bundle.get("manifest"), Mapping) else {}
            project_summary = bundle.get("project") if isinstance(bundle.get("project"), Mapping) else {}
            correction = (
                bundle.get("human_correction_evidence")
                if isinstance(bundle.get("human_correction_evidence"), Mapping)
                else {}
            )
            if str(correction.get("correction_evidence_ref", "") or "") != correction_ref:
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_CORRECTION_EVIDENCE_BUNDLE_MISMATCH")
            if correction.get("human_confirmed") is not True:
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_HUMAN_CONFIRMED_CORRECTION_REQUIRED")
            if str(correction.get("session_id", "") or "") != source_session_id:
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_CORRECTION_SESSION_MISMATCH")
            project_root = _text(manifest.get("project_root"), code="GTL4_PROJECT_ROOT_REQUIRED")
            project_revision = int(project_summary.get("revision", -1) or -1)
            if project_revision < 0:
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_PROJECT_REVISION_REQUIRED")
            _text(correction.get("project_hash"), code="GTL4_PROJECT_HASH_REQUIRED")
            frame_id = _text(resolved.get("frame_id"), code="GTL4_FRAME_ID_REQUIRED")
            frame_content_sha256 = _text(
                correction.get("frame_content_sha256"),
                code="GTL4_FRAME_CONTENT_HASH_REQUIRED",
            )
            annotation_id = _text(resolved.get("annotation_id"), code="GTL4_ANNOTATION_ID_REQUIRED")
            current_anchor = _validated_current_correction_anchor(
                project_root=project_root,
                correction=correction,
                frame_id=frame_id,
                annotation_id=annotation_id,
            )
            project_revision = int(current_anchor["project_revision"])
            project_hash = _text(current_anchor["project_hash"], code="GTL4_PROJECT_HASH_REQUIRED")

            ingress = self._ingress.submit(
                project_root=project_root,
                frame_id=frame_id,
                annotation_id=annotation_id,
                source_kind=SOURCE_KIND_GUIDED_TEACHING,
                source_ref=dispatch_id,
                provenance={
                    "feedback_id": feedback_id,
                    "feedback_content_hash": expected_feedback_content_hash,
                    "candidate_id": candidate_id,
                    "candidate_kind": CANDIDATE_VISUAL_EXEMPLAR,
                    "consumer_kind": CONSUMER_VISUAL_EXEMPLAR,
                    "review_id": review_id,
                    "review_revision": expected_review_revision,
                    "source_binding_hash": expected_source_binding_hash,
                    "correction_evidence_ref": correction_ref,
                    "bundle_id": bundle_id,
                },
                expected_project_revision=project_revision,
                expected_project_hash=project_hash,
                expected_frame_content_sha256=frame_content_sha256,
            )
            review_item = ingress.get("review_item") if isinstance(ingress.get("review_item"), Mapping) else {}
            receipt = {
                "schema": GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_SCHEMA,
                "contract": GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_CONTRACT,
                "dispatch_id": dispatch_id,
                "feedback_id": feedback_id,
                "feedback_content_hash": expected_feedback_content_hash,
                "candidate_id": candidate_id,
                "candidate_kind": CANDIDATE_VISUAL_EXEMPLAR,
                "consumer_kind": CONSUMER_VISUAL_EXEMPLAR,
                "review_id": review_id,
                "review_revision": expected_review_revision,
                "source_binding_hash": expected_source_binding_hash,
                "route": ROUTE_VISUAL_EXEMPLAR_RESOURCE_REVIEW,
                "correction_evidence_ref": correction_ref,
                "bundle_id": bundle_id,
                "project_id": _text(review_item.get("project_id"), code="GTL4_INGRESS_PROJECT_ID_REQUIRED"),
                "project_revision": int(review_item.get("project_revision", -1) or -1),
                "project_hash": _text(review_item.get("project_hash"), code="GTL4_INGRESS_PROJECT_HASH_REQUIRED"),
                "frame_id": frame_id,
                "frame_content_sha256": frame_content_sha256,
                "annotation_id": annotation_id,
                "visual_exemplar_review_item_id": _text(
                    review_item.get("item_id"),
                    code="GTL4_REVIEW_ITEM_ID_REQUIRED",
                ),
                "artifact_sha256": _text(
                    review_item.get("artifact_sha256"),
                    code="GTL4_ARTIFACT_HASH_REQUIRED",
                ),
                "dispatched_at_ms": int(self._now_ms()),
                "explicit_approved_review_required": True,
                "consumer_dispatch_performed": True,
                "visual_exemplar_review_queue_mutated": True,
                "restart_safe": True,
                "blueprint_mutated": False,
                "resource_promoted": False,
                "observer_bound": False,
                "training_job_started": False,
                "strategy_memory_mutated": False,
                "learned_capability_mutated": False,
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
                raise GuidedTeachingReviewedVisualExemplarDispatchError("GTL4_REPOSITORY_CAS_FAILED") from exc
            return {
                **self.status(),
                "ok": True,
                "changed": True,
                "idempotent": False,
                "repository_revision": int(persisted["revision"]),
                "dispatch_receipt": deepcopy(receipt),
                "consumer_dispatch_performed": True,
                "visual_exemplar_review_queue_mutated": bool(
                    ingress.get("visual_exemplar_review_queue_mutated", False)
                ),
                "resource_promoted": False,
                "blueprint_mutated": False,
                "observer_bound": False,
                "training_job_started": False,
                "strategy_memory_mutated": False,
                "learned_capability_mutated": False,
                "automatic_promotion_performed": False,
            }


__all__ = [
    "GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_STATE_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_VISUAL_EXEMPLAR_DISPATCH_CONTRACT",
    "ROUTE_VISUAL_EXEMPLAR_RESOURCE_REVIEW",
    "DISPATCH_NOT_REVIEWED",
    "DISPATCH_REVIEW_NOT_APPROVED",
    "DISPATCH_ROUTE_NOT_OPEN",
    "DISPATCH_READY",
    "DISPATCHED",
    "GuidedTeachingReviewedVisualExemplarDispatchError",
    "GuidedTeachingReviewedVisualExemplarDispatchService",
]
