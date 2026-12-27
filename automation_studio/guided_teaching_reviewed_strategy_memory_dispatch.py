from __future__ import annotations

"""GTL5 reviewed Strategy Memory episode admission.

One exact current GTL2 APPROVE decision over a GT6 verified-strategy candidate
may admit one source-neutral, content-addressed StrategyEpisode to the existing
host-owned VerifiedStrategyMemoryStore.  The route does not pretend Guided
Teaching produced an ActiveIntent or generic dispatch-evidence envelope.  It
reuses the existing Strategy Memory CAS commit authority and never promotes a
strategy automatically.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Mapping

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.guided_teaching_verified_feedback_candidate_review import (
    DECISION_APPROVE,
    REVIEW_APPROVED,
    GuidedTeachingVerifiedFeedbackCandidateReviewService,
)
from automation_studio.guided_teaching_verified_feedback_consumer_projection import (
    CONSUMER_STRATEGY_MEMORY,
    ROUTE_STRATEGY_MEMORY,
)
from automation_studio.guided_teaching_verified_learning_feedback import CANDIDATE_STRATEGY
from automation_studio.saved_blueprint_executable_identity import (
    SavedBlueprintExecutableIdentityError,
    verify_current_saved_blueprint_executable_identity,
)
from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    state_hash,
)
from automation_studio.reviewed_strategy_episode_admission import (
    REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT,
    REVIEWED_STRATEGY_EPISODE_ADMISSION_SCHEMA,
)
from automation_studio.strategy_memory import STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA


GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_SCHEMA = (
    "guided_teaching_reviewed_strategy_memory_dispatch_v0_1"
)
GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_STATE_SCHEMA = (
    "guided_teaching_reviewed_strategy_memory_dispatch_state_v0_1"
)
GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_CONTRACT = (
    "explicit_exact_current_gtl2_approve_verified_strategy_candidate_to_source_neutral_reviewed_strategy_"
    "episode_existing_verified_strategy_memory_cas_commit_with_content_addressed_saved_blueprint_identity_"
    "no_activeintent_or_dispatch_evidence_fabrication_no_blueprint_runtimeplan_runner_input_shell_mcp_"
    "authority_no_automatic_strategy_promotion_v0_1"
)

ROUTE_STRATEGY_MEMORY_REVIEWED_EPISODE = ROUTE_STRATEGY_MEMORY
SOURCE_KIND_GUIDED_TEACHING_VERIFIED_FEEDBACK = "guided_teaching_verified_feedback"
DISPATCH_NOT_REVIEWED = "NOT_REVIEWED"
DISPATCH_REVIEW_NOT_APPROVED = "REVIEW_NOT_APPROVED"
DISPATCH_ROUTE_NOT_OPEN = "ROUTE_NOT_OPEN"
DISPATCH_SOURCE_ARTIFACT_UNAVAILABLE = "SOURCE_ARTIFACT_UNAVAILABLE"
DISPATCH_READY = "READY"
DISPATCHED = "DISPATCHED"
MAX_RECEIPTS = 4096

StrategyMemorySnapshotProvider = Callable[[], Mapping[str, Any]]
StrategyMemoryReviewedEpisodeAdmitter = Callable[..., Mapping[str, Any]]


class GuidedTeachingReviewedStrategyMemoryDispatchError(ValueError):
    pass


def _text(value: Any, *, code: str = "GTL5_IDENTIFIER_REQUIRED", max_chars: int = 4096) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingReviewedStrategyMemoryDispatchError(code)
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
    digest = _semantic_hash({"review_id": review_id, "source_binding_hash": source_binding_hash})
    return "teaching.feedback.strategy_memory.dispatch." + digest[7:39]


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_STATE_SCHEMA,
        "contract": GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_CONTRACT,
        "revision": 0,
        "receipts": [],
        "state_hash": "",
    }
    payload["state_hash"] = state_hash(payload)
    return payload


def _validate_receipt(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    if item.get("schema") != GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_SCHEMA:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_SCHEMA_UNSUPPORTED")
    if item.get("contract") != GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_CONTRACT:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_CONTRACT_UNSUPPORTED")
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
        "strategy_artifact_ref",
        "strategy_artifact_hash",
        "strategy_memory_episode_id",
        "strategy_id",
        "strategy_memory_commit_id",
    ):
        _text(item.get(key), code=f"GTL5_RECEIPT_{key.upper()}_INVALID")
    if item.get("candidate_kind") != CANDIDATE_STRATEGY:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_CANDIDATE_KIND_INVALID")
    if item.get("consumer_kind") != CONSUMER_STRATEGY_MEMORY:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_CONSUMER_KIND_INVALID")
    if item.get("route") != ROUTE_STRATEGY_MEMORY_REVIEWED_EPISODE:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_ROUTE_INVALID")
    for key in (
        "review_revision",
        "strategy_memory_revision_before",
        "strategy_memory_revision_after",
        "dispatched_at_ms",
    ):
        number = item.get(key)
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise GuidedTeachingReviewedStrategyMemoryDispatchError(
                f"GTL5_RECEIPT_{key.upper()}_INVALID"
            )
    if int(item.get("review_revision", 0)) < 1:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_REVIEW_REVISION_INVALID")
    if int(item.get("strategy_memory_revision_after", 0)) <= int(
        item.get("strategy_memory_revision_before", 0)
    ):
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_MEMORY_REVISION_TRANSITION_INVALID")
    for key in (
        "explicit_approved_review_required",
        "consumer_dispatch_performed",
        "strategy_memory_episode_admitted",
        "strategy_memory_mutated",
        "restart_safe",
    ):
        if item.get(key) is not True:
            raise GuidedTeachingReviewedStrategyMemoryDispatchError(f"GTL5_RECEIPT_{key.upper()}_REQUIRED")
    for key in (
        "active_intent_fabricated",
        "dispatch_evidence_fabricated",
        "blueprint_mutated",
        "runtime_plan_authority",
        "runner_authority",
        "input_authority",
        "shell_authority",
        "mcp_plugin_execution_authority",
        "automatic_strategy_promotion_performed",
        "automatic_promotion_performed",
        "learned_capability_mutated",
    ):
        if item.get(key) is not False:
            raise GuidedTeachingReviewedStrategyMemoryDispatchError(
                f"GTL5_RECEIPT_{key.upper()}_MUST_BE_FALSE"
            )
    expected = _dispatch_id(
        _text(item.get("review_id")),
        _text(item.get("source_binding_hash")),
    )
    if item.get("dispatch_id") != expected:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_RECEIPT_DISPATCH_ID_MISMATCH")
    return item


def _validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STATE_OBJECT_REQUIRED")
    payload = deepcopy(dict(value))
    if payload.get("schema") != GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_STATE_SCHEMA:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STATE_SCHEMA_UNSUPPORTED")
    if payload.get("contract") != GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_CONTRACT:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STATE_REVISION_INVALID")
    receipts = payload.get("receipts")
    if not isinstance(receipts, list) or len(receipts) > MAX_RECEIPTS:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STATE_RECEIPTS_INVALID")
    payload["receipts"] = [_validate_receipt(item) for item in receipts]
    review_ids = [item["review_id"] for item in payload["receipts"]]
    if len(review_ids) != len(set(review_ids)):
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STATE_DUPLICATE_REVIEW_DISPATCH")
    if str(payload.get("state_hash", "") or "") != state_hash(payload):
        raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STATE_HASH_MISMATCH")
    return payload


def _saved_blueprint_artifact(path_value: Any, identity_value: Any) -> dict[str, Any]:
    raw_path = _text(path_value, code="GTL5_SAVED_BLUEPRINT_PATH_REQUIRED")
    resolved = Path(raw_path).expanduser().resolve(strict=False)
    if not resolved.is_file():
        raise GuidedTeachingReviewedStrategyMemoryDispatchError(
            "GTL5_SAVED_BLUEPRINT_INVALID:FileNotFoundError"
        )
    if not isinstance(identity_value, Mapping):
        raise GuidedTeachingReviewedStrategyMemoryDispatchError(
            "GTL5_VERIFIED_EXECUTABLE_IDENTITY_REQUIRED"
        )
    try:
        verified_identity = verify_current_saved_blueprint_executable_identity(
            raw_path, identity_value
        )
    except SavedBlueprintExecutableIdentityError as exc:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError(
            f"GTL5_VERIFIED_EXECUTABLE_IDENTITY_MISMATCH:{exc.code}"
        ) from exc
    try:
        project = load_blueprint_v2(raw_path)
    except Exception as exc:
        raise GuidedTeachingReviewedStrategyMemoryDispatchError(
            f"GTL5_SAVED_BLUEPRINT_INVALID:{type(exc).__name__}"
        ) from exc
    canonical = project.to_dict()
    artifact_hash = _semantic_hash(canonical)
    return {
        "artifact_ref": f"saved_blueprint_v2:{resolved}",
        "artifact_hash": artifact_hash,
        "verified_blueprint_sha256": verified_identity["blueprint_sha256"],
        "verified_blueprint_identity_schema": verified_identity["blueprint_identity_schema"],
        "verified_blueprint_identity": verified_identity["blueprint_identity"],
        "project_name": str(project.name or ""),
        "entry_node": str(project.entry_node or ""),
        "node_count": len(project.nodes),
        "resource_count": len(project.resources),
    }


class GuidedTeachingReviewedStrategyMemoryDispatchService:
    """Admit one approved verified-strategy candidate to Strategy Memory."""

    @staticmethod
    def route_descriptor() -> dict[str, str]:
        return {
            "candidate_kind": CANDIDATE_STRATEGY,
            "consumer_kind": CONSUMER_STRATEGY_MEMORY,
            "route": ROUTE_STRATEGY_MEMORY_REVIEWED_EPISODE,
        }

    def __init__(
        self,
        *,
        review_service: GuidedTeachingVerifiedFeedbackCandidateReviewService,
        strategy_memory_snapshot_provider: StrategyMemorySnapshotProvider,
        strategy_memory_reviewed_episode_admitter: StrategyMemoryReviewedEpisodeAdmitter,
        repository_root: str | Path,
        now_ms=None,
    ) -> None:
        if not isinstance(review_service, GuidedTeachingVerifiedFeedbackCandidateReviewService):
            raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_GTL2_REVIEW_SERVICE_REQUIRED")
        if not callable(strategy_memory_snapshot_provider):
            raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STRATEGY_MEMORY_SNAPSHOT_PROVIDER_REQUIRED")
        if not callable(strategy_memory_reviewed_episode_admitter):
            raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STRATEGY_MEMORY_ADMITTER_REQUIRED")
        self._review = review_service
        self._memory_snapshot = strategy_memory_snapshot_provider
        self._memory_admit = strategy_memory_reviewed_episode_admitter
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._repo = IdentityMemoryAuthorityRepository(
            root=Path(repository_root).expanduser().resolve(strict=False),
            authority_kind="guided_teaching_reviewed_strategy_memory_dispatch",
            filename="dispatch_receipts.json",
            state_schema=GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_STATE_SCHEMA,
            state_contract=GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=_validate_state,
        )
        self._lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        try:
            state = self._repo.load()
            memory = dict(self._memory_snapshot() or {})
            available = True
            reason = ""
        except Exception as exc:
            state = _empty_state()
            memory = {}
            available = False
            reason = f"GTL5_STRATEGY_MEMORY_ROUTE_UNAVAILABLE:{type(exc).__name__}"
        return {
            "schema": GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_STATE_SCHEMA,
            "contract": GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_CONTRACT,
            "available": available,
            "reason": reason,
            "route": ROUTE_STRATEGY_MEMORY_REVIEWED_EPISODE,
            "candidate_kind": CANDIDATE_STRATEGY,
            "consumer_kind": CONSUMER_STRATEGY_MEMORY,
            "repository_revision": int(state.get("revision", 0) or 0),
            "dispatch_count": len(list(state.get("receipts", []) or [])),
            "strategy_memory_revision": int(memory.get("revision", 0) or 0),
            "explicit_approved_review_required": True,
            "source_neutral_reviewed_episode_admission": True,
            "content_addressed_saved_blueprint_strategy_identity": True,
            "consumer_dispatch_authority": True,
            "strategy_memory_mutation_authority": True,
            "active_intent_fabrication_authority": False,
            "dispatch_evidence_fabrication_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "automatic_strategy_promotion_authority": False,
            "automatic_promotion_authority": False,
        }

    def _route_supported(self, review: Mapping[str, Any]) -> bool:
        return (
            str(review.get("candidate_kind", "") or "") == CANDIDATE_STRATEGY
            and str(review.get("consumer_kind", "") or "") == CONSUMER_STRATEGY_MEMORY
        )

    def snapshot(self, *, feedback_id: str, candidate_id: str) -> dict[str, Any]:
        feedback_id = _text(feedback_id, code="GTL5_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL5_CANDIDATE_ID_REQUIRED")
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
        review_id = _text(review.get("review_id"), code="GTL5_REVIEW_ID_REQUIRED")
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
        source_binding = review.get("source_binding") if isinstance(review.get("source_binding"), Mapping) else {}
        action = source_binding.get("verified_action_provenance") if isinstance(source_binding.get("verified_action_provenance"), Mapping) else {}
        try:
            artifact = _saved_blueprint_artifact(
                action.get("blueprint_path"), action.get("verified_executable_identity")
            )
            artifact_ready = True
            artifact_reason = ""
        except Exception as exc:
            artifact = {}
            artifact_ready = False
            artifact_reason = str(exc).split(":", 1)[0]
        provenance_ready = bool(
            action.get("present") is True
            and action.get("semantic_effect_verified") is True
            and action.get("canonical_product_service") is True
            and action.get("unique_runner") is True
            and action.get("second_runner") is False
            and action.get("executable_identity_pinned_before_submission") is True
            and action.get("terminal_executable_identity_confirmed") is True
            and str(action.get("run_id", "") or "").strip()
        )
        ready = bool(artifact_ready and provenance_ready)
        return {
            **base,
            "found": True,
            "dispatch_state": DISPATCH_READY if ready else DISPATCH_SOURCE_ARTIFACT_UNAVAILABLE,
            "dispatch_ready": ready,
            "reason": "" if ready else (artifact_reason or "GTL5_VERIFIED_ACTION_PROVENANCE_INCOMPLETE"),
            "review_revision": int(review.get("review_revision", 0) or 0),
            "feedback_content_hash": str(review.get("feedback_content_hash", "") or ""),
            "source_binding_hash": str(review.get("source_binding_hash", "") or ""),
            "strategy_artifact": artifact,
            "strategy_memory_mutated": False,
            "automatic_strategy_promotion_performed": False,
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
        feedback_id = _text(feedback_id, code="GTL5_FEEDBACK_ID_REQUIRED")
        candidate_id = _text(candidate_id, code="GTL5_CANDIDATE_ID_REQUIRED")
        expected_feedback_content_hash = _text(
            expected_feedback_content_hash, code="GTL5_EXPECTED_FEEDBACK_CONTENT_HASH_REQUIRED"
        )
        expected_source_binding_hash = _text(
            expected_source_binding_hash, code="GTL5_EXPECTED_SOURCE_BINDING_HASH_REQUIRED"
        )
        if isinstance(expected_review_revision, bool) or not isinstance(expected_review_revision, int) or expected_review_revision < 1:
            raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_EXPECTED_REVIEW_REVISION_INVALID")

        with self._lock:
            review = self._review.snapshot(feedback_id=feedback_id, candidate_id=candidate_id)
            if review.get("found") is not True:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_REVIEWED_CANDIDATE_NOT_FOUND")
            if str(review.get("feedback_content_hash", "") or "") != expected_feedback_content_hash:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_FEEDBACK_CONTENT_HASH_CONFLICT")
            if str(review.get("source_binding_hash", "") or "") != expected_source_binding_hash:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_SOURCE_BINDING_HASH_CONFLICT")
            observed_review_revision = int(review.get("review_revision", 0) or 0)
            if observed_review_revision != expected_review_revision:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError(
                    f"GTL5_REVIEW_REVISION_CONFLICT:expected={expected_review_revision}:observed={observed_review_revision}"
                )
            if review.get("review_state") != REVIEW_APPROVED or review.get("current_decision") != DECISION_APPROVE:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_CURRENT_REVIEW_MUST_BE_APPROVE")
            if not self._route_supported(review):
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_CONSUMER_ROUTE_NOT_OPEN")

            review_id = _text(review.get("review_id"), code="GTL5_REVIEW_ID_REQUIRED")
            dispatch_id = _dispatch_id(review_id, expected_source_binding_hash)
            state = self._repo.load()
            existing = next((item for item in state["receipts"] if item.get("review_id") == review_id), None)
            if existing is not None:
                if existing.get("dispatch_id") != dispatch_id:
                    raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_EXISTING_DISPATCH_SOURCE_CONFLICT")
                return {
                    **self.status(),
                    "ok": True,
                    "changed": False,
                    "idempotent": True,
                    "dispatch_receipt": deepcopy(existing),
                    "consumer_dispatch_performed": True,
                    "strategy_memory_mutated": False,
                    "automatic_strategy_promotion_performed": False,
                    "automatic_promotion_performed": False,
                }
            if len(state["receipts"]) >= MAX_RECEIPTS:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_REPOSITORY_RECEIPT_LIMIT_REACHED")

            source_binding = review.get("source_binding") if isinstance(review.get("source_binding"), Mapping) else {}
            action = source_binding.get("verified_action_provenance") if isinstance(source_binding.get("verified_action_provenance"), Mapping) else {}
            from automation_studio.guided_teaching_verified_learning_feedback import verified_action_learning_eligible
            if not verified_action_learning_eligible(action):
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_CANONICAL_TERMINAL_CAUSAL_RELEASE_REQUIRED")
            if (
                action.get("present") is not True
                or action.get("semantic_effect_verified") is not True
                or action.get("canonical_product_service") is not True
                or action.get("unique_runner") is not True
                or action.get("second_runner") is not False
                or action.get("executable_identity_pinned_before_submission") is not True
                or action.get("terminal_executable_identity_confirmed") is not True
            ):
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_VERIFIED_ACTION_PROVENANCE_REQUIRED")
            run_ref = _text(action.get("run_id"), code="GTL5_CANONICAL_RUN_ID_REQUIRED")
            artifact = _saved_blueprint_artifact(
                action.get("blueprint_path"), action.get("verified_executable_identity")
            )
            source_refs = [str(item or "").strip() for item in list(source_binding.get("source_refs", []) or []) if str(item or "").strip()]
            if not source_refs:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_SOURCE_REFS_REQUIRED")

            memory_before = dict(self._memory_snapshot() or {})
            memory_revision_before = memory_before.get("revision")
            if isinstance(memory_revision_before, bool) or not isinstance(memory_revision_before, int) or memory_revision_before < 0:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STRATEGY_MEMORY_REVISION_INVALID")

            admission = {
                "schema": REVIEWED_STRATEGY_EPISODE_ADMISSION_SCHEMA,
                "contract": REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT,
                "source_kind": SOURCE_KIND_GUIDED_TEACHING_VERIFIED_FEEDBACK,
                "feedback_id": feedback_id,
                "source_subject_id": candidate_id,
                "source_subject_hash": expected_source_binding_hash,
                "source_refs": source_refs,
                "review_id": review_id,
                "review_revision": expected_review_revision,
                "strategy_artifact_ref": artifact["artifact_ref"],
                "strategy_artifact_hash": artifact["artifact_hash"],
                "run_ref": run_ref,
                "human_review_approved": True,
                "verified_terminal_success": True,
                "semantic_effect_verified": True,
                "source_neutral": True,
                "active_intent_fabricated": False,
                "dispatch_evidence_fabricated": False,
                "blueprint_mutated": False,
                "automatic_promotion_requested": False,
            }
            admission_result = dict(
                self._memory_admit(
                    admission,
                    expected_revision=memory_revision_before,
                    review_owner=self._review,
                )
                or {}
            )
            if admission_result.get("ok") is not True:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError(
                    "GTL5_STRATEGY_MEMORY_ADMISSION_FAILED:"
                    + str(admission_result.get("error_code", "UNKNOWN") or "UNKNOWN")
                )
            episode = admission_result.get("episode") if isinstance(admission_result.get("episode"), Mapping) else {}
            commit = admission_result.get("commit_receipt") if isinstance(admission_result.get("commit_receipt"), Mapping) else {}
            if commit.get("schema") != STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA or commit.get("ok") is not True or commit.get("committed") is not True:
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STRATEGY_MEMORY_COMMIT_RECEIPT_REQUIRED")
            if str(commit.get("episode_id", "") or "") != str(episode.get("episode_id", "") or ""):
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_STRATEGY_MEMORY_EPISODE_COMMIT_MISMATCH")

            receipt = {
                "schema": GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_SCHEMA,
                "contract": GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_CONTRACT,
                "dispatch_id": dispatch_id,
                "feedback_id": feedback_id,
                "feedback_content_hash": expected_feedback_content_hash,
                "candidate_id": candidate_id,
                "candidate_kind": CANDIDATE_STRATEGY,
                "consumer_kind": CONSUMER_STRATEGY_MEMORY,
                "review_id": review_id,
                "review_revision": expected_review_revision,
                "source_binding_hash": expected_source_binding_hash,
                "route": ROUTE_STRATEGY_MEMORY_REVIEWED_EPISODE,
                "run_ref": run_ref,
                "strategy_artifact_ref": artifact["artifact_ref"],
                "strategy_artifact_hash": artifact["artifact_hash"],
                "strategy_memory_episode_id": _text(episode.get("episode_id"), code="GTL5_STRATEGY_EPISODE_ID_REQUIRED"),
                "strategy_id": _text(episode.get("strategy_id"), code="GTL5_STRATEGY_ID_REQUIRED"),
                "strategy_memory_commit_id": _text(commit.get("commit_id"), code="GTL5_STRATEGY_COMMIT_ID_REQUIRED"),
                "strategy_memory_revision_before": int(commit.get("previous_revision", commit.get("expected_revision", 0)) or 0),
                "strategy_memory_revision_after": int(commit.get("committed_revision", 0) or 0),
                "dispatched_at_ms": int(self._now_ms()),
                "explicit_approved_review_required": True,
                "consumer_dispatch_performed": True,
                "strategy_memory_episode_admitted": True,
                "strategy_memory_mutated": True,
                "restart_safe": True,
                "active_intent_fabricated": False,
                "dispatch_evidence_fabricated": False,
                "blueprint_mutated": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_authority": False,
                "shell_authority": False,
                "mcp_plugin_execution_authority": False,
                "automatic_strategy_promotion_performed": False,
                "automatic_promotion_performed": False,
                "learned_capability_mutated": False,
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
                # Strategy Memory admission is itself deterministic/idempotent by
                # episode id. A retry will observe the existing CAS receipt and
                # finish this GTL5 dispatch receipt without a second memory write.
                raise GuidedTeachingReviewedStrategyMemoryDispatchError("GTL5_REPOSITORY_CAS_FAILED") from exc

            return {
                **self.status(),
                "ok": True,
                "changed": True,
                "idempotent": False,
                "repository_revision": int(persisted["revision"]),
                "dispatch_receipt": deepcopy(receipt),
                "consumer_dispatch_performed": True,
                "strategy_memory_mutated": bool(admission_result.get("strategy_memory_mutated", False)),
                "active_intent_fabricated": False,
                "dispatch_evidence_fabricated": False,
                "automatic_strategy_promotion_performed": False,
                "automatic_promotion_performed": False,
                "learned_capability_mutated": False,
            }


__all__ = [
    "GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_STATE_SCHEMA",
    "GUIDED_TEACHING_REVIEWED_STRATEGY_MEMORY_DISPATCH_CONTRACT",
    "ROUTE_STRATEGY_MEMORY_REVIEWED_EPISODE",
    "SOURCE_KIND_GUIDED_TEACHING_VERIFIED_FEEDBACK",
    "DISPATCH_NOT_REVIEWED",
    "DISPATCH_REVIEW_NOT_APPROVED",
    "DISPATCH_ROUTE_NOT_OPEN",
    "DISPATCH_SOURCE_ARTIFACT_UNAVAILABLE",
    "DISPATCH_READY",
    "DISPATCHED",
    "GuidedTeachingReviewedStrategyMemoryDispatchError",
    "GuidedTeachingReviewedStrategyMemoryDispatchService",
]
