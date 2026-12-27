from __future__ import annotations

"""Durable product ingress for supervised semantic-grounding review.

GR1 turns the HD9B JSON review file into a typed, durable product service.
The service owns *review workflow state only*: it never infers semantics and it
never gains Runtime/Runner/Capture/Input/Registry authority.

A caller may enqueue one already-validated HD9A projection together with exact
learning provenance. Product-learning provenance becomes a human review request;
validation/benchmark/synthetic/replay provenance is filtered before the human
queue without being misrepresented as a semantic rejection.

Human decisions are submitted one stable core at a time.  Only when every item
has an explicit grounded/reject/defer disposition does GR1 synthesize the exact
HD9B review contract and materialize an immutable HD9B evidence projection.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Mapping

from automation_studio.human_demonstration_stable_recurrence_core_evidence import (
    validate_human_demonstration_stable_recurrence_core_evidence,
)
from automation_studio.human_demonstration_supervised_semantic_grounding_evidence import (
    REVIEW_DISPOSITION_DEFER,
    REVIEW_DISPOSITION_GROUNDED,
    REVIEW_DISPOSITION_REJECT,
    prepare_human_demonstration_supervised_semantic_grounding_review,
    project_human_demonstration_supervised_semantic_grounding_evidence,
    validate_human_demonstration_supervised_semantic_grounding_evidence,
)
from automation_studio.learning_session_provenance import (
    LEARNING_MODES,
    LEARNING_SESSION_CONTRACT,
    LEARNING_SESSION_SCHEMA,
    LEARNING_PURPOSE_PRODUCT,
    LEARNING_PURPOSES,
)

GROUNDING_REVIEW_INGRESS_SCHEMA = "resident_grounding_review_ingress_state_v0_1"
GROUNDING_REVIEW_REQUEST_SCHEMA = "resident_grounding_review_request_v0_1"
GROUNDING_REVIEW_ITEM_SCHEMA = "resident_grounding_review_item_v0_1"
GROUNDING_REVIEW_RECEIPT_SCHEMA = "resident_grounding_review_receipt_v0_1"
GROUNDING_REVIEW_FILTER_RECEIPT_SCHEMA = "resident_grounding_review_filter_receipt_v0_1"
GROUNDING_REVIEW_PROVENANCE_SCHEMA = "resident_grounding_review_provenance_v0_1"
GROUNDING_REVIEW_INGRESS_CONTRACT = (
    "durable_product_human_grounding_review_ingress_over_exact_hd9a_projection_and_explicit_learning_provenance_"
    "product_learning_only_human_queue_validation_benchmark_synthetic_replay_filtered_before_review_"
    "per_core_typed_grounded_reject_defer_decisions_exact_hd9b_review_materialization_after_all_items_explicit_"
    "within_episode_member_ambiguity_preserved_no_hidden_member_selection_no_semantic_inference_no_capability_registry_"
    "blueprint_runtimeplan_runner_capture_input_or_model_authority_v0_1"
)

REQUEST_PENDING = "PENDING_REVIEW"
REQUEST_COMPLETED = "COMPLETED"
REQUEST_FILTERED = "FILTERED_INELIGIBLE"
REQUEST_STATES = {REQUEST_PENDING, REQUEST_COMPLETED, REQUEST_FILTERED}
ITEM_PENDING = "pending"
ITEM_DISPOSITIONS = {
    ITEM_PENDING,
    REVIEW_DISPOSITION_GROUNDED,
    REVIEW_DISPOSITION_REJECT,
    REVIEW_DISPOSITION_DEFER,
}

DEFAULT_MAX_REQUESTS = 2048
DEFAULT_MAX_PENDING_LIST = 100


class ResidentGroundingReviewIngressError(RuntimeError):
    pass


def _canonical_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(payload: Mapping[str, Any]) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _read_json(path: Path, *, code: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ResidentGroundingReviewIngressError(code) from exc
    if not isinstance(payload, Mapping):
        raise ResidentGroundingReviewIngressError(code)
    return dict(payload)


def _bounded_text(value: Any, *, field: str, max_length: int = 4096, allow_empty: bool = True) -> str:
    text = str(value or "")
    if len(text) > max_length or any((ord(ch) < 32 and ch not in "\n\r\t") for ch in text):
        raise ResidentGroundingReviewIngressError(f"GR1_TEXT_INVALID:{field}")
    if not allow_empty and not text.strip():
        raise ResidentGroundingReviewIngressError(f"GR1_TEXT_REQUIRED:{field}")
    return text


def normalize_grounding_review_provenance(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ResidentGroundingReviewIngressError("GR1_PROVENANCE_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))

    # LS3 may bind one HD9A projection to an exact set of three independent
    # LS1 learning sessions.  Accept that multi-session provenance envelope
    # without weakening the existing exact-LS1 path.  Every embedded source is
    # recursively validated by this same function and the cohort hash/ref are
    # recomputed before GR1 considers review eligibility.
    if data.get("schema") == "learning_evidence_projection_cohort_provenance_v0_1":
        if data.get("contract") != (
            "exact_multi_session_ls1_provenance_set_for_one_ls3_three_episode_projection_batch_all_source_hashes_and_"
            "correlation_refs_preserved_human_demonstration_intent_is_grouping_scope_not_semantic_truth_v0_1"
        ):
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_PROVENANCE_CONTRACT_INVALID")
        source_hash = str(data.get("provenance_hash", "") or "")
        source_correlation_ref = str(data.get("correlation_ref", "") or "")
        if not source_hash.startswith("sha256:") or len(source_hash) != 71:
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_PROVENANCE_HASH_INVALID")
        hash_payload = deepcopy(data)
        hash_payload.pop("provenance_hash", None)
        hash_payload.pop("correlation_ref", None)
        if _sha256(hash_payload) != source_hash:
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_PROVENANCE_HASH_MISMATCH")
        cohort_id = _bounded_text(data.get("cohort_id", ""), field="cohort_id", max_length=256, allow_empty=False)
        expected_ref = f"learning-evidence-cohort:{cohort_id}:{source_hash[7:23]}"
        if source_correlation_ref != expected_ref:
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_CORRELATION_REF_MISMATCH")
        sources = data.get("source_learning_provenances")
        if not isinstance(sources, list) or len(sources) != 3:
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_THREE_SOURCE_PROVENANCES_REQUIRED")
        normalized_sources = [normalize_grounding_review_provenance(item) for item in sources]
        source_session_ids = [str(item["session_id"]) for item in normalized_sources]
        source_provenance_hashes = [str(item["source_learning_provenance_hash"]) for item in normalized_sources]
        source_refs = [str(item["source_learning_correlation_ref"]) for item in normalized_sources]
        if source_session_ids != list(data.get("source_learning_session_ids", []) or []):
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_SESSION_SET_MISMATCH")
        if source_provenance_hashes != list(data.get("source_learning_provenance_hashes", []) or []):
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_HASH_SET_MISMATCH")
        if source_refs != list(data.get("source_learning_correlation_refs", []) or []):
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_REF_SET_MISMATCH")
        if len(set(source_session_ids)) != 3 or len(set(source_provenance_hashes)) != 3:
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_INDEPENDENT_SESSIONS_REQUIRED")
        purposes = {str(item["purpose"]) for item in normalized_sources}
        modes = {str(item["learning_origin"]) for item in normalized_sources}
        if len(purposes) != 1 or len(modes) != 1:
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_SOURCE_PROVENANCE_MISMATCH")
        purpose = purposes.pop()
        mode = modes.pop()
        expected_eligible = purpose == LEARNING_PURPOSE_PRODUCT and all(bool(item["semantic_review_eligible"]) for item in normalized_sources)
        if data.get("semantic_review_eligible") is not expected_eligible:
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_REVIEW_ELIGIBILITY_MISMATCH")
        if data.get("validation_or_test_only") is not (not expected_eligible):
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_VALIDATION_FLAG_MISMATCH")
        if data.get("human_declared_demonstration_intent_is_semantic_truth") is not False or data.get("cohort_scope_is_semantic_truth") is not False:
            raise ResidentGroundingReviewIngressError("GR1_LS3_COHORT_SEMANTIC_TRUTH_FENCE_INVALID")
        demonstration_intent = _bounded_text(data.get("demonstration_intent", ""), field="demonstration_intent", max_length=1024)
        normalized_without_hash = {
            "schema": GROUNDING_REVIEW_PROVENANCE_SCHEMA,
            "session_id": cohort_id,
            "learning_origin": mode,
            "purpose": purpose,
            "source_learning_provenance_hash": source_hash,
            "source_learning_correlation_ref": source_correlation_ref,
            "demonstration_intent": demonstration_intent,
            "semantic_review_eligible": expected_eligible,
            "validation_or_test_only": not expected_eligible,
            "human_declared_demonstration_intent_is_semantic_truth": False,
            "source_learning_provenance": data,
        }
        return {**normalized_without_hash, "provenance_hash": _sha256(normalized_without_hash)}

    if data.get("schema") != LEARNING_SESSION_SCHEMA or data.get("contract") != LEARNING_SESSION_CONTRACT:
        raise ResidentGroundingReviewIngressError("GR1_EXACT_LS1_PROVENANCE_REQUIRED")
    source_hash = str(data.get("provenance_hash", "") or "")
    source_correlation_ref = str(data.get("correlation_ref", "") or "")
    if not source_hash.startswith("sha256:") or len(source_hash) != 71:
        raise ResidentGroundingReviewIngressError("GR1_SOURCE_LS1_PROVENANCE_HASH_INVALID")
    hash_payload = deepcopy(data)
    hash_payload.pop("provenance_hash", None)
    hash_payload.pop("correlation_ref", None)
    if _sha256(hash_payload) != source_hash:
        raise ResidentGroundingReviewIngressError("GR1_SOURCE_LS1_PROVENANCE_HASH_MISMATCH")
    session_id = _bounded_text(data.get("session_id", ""), field="session_id", max_length=256, allow_empty=False)
    expected_correlation_ref = f"learning-session:{session_id}:{source_hash[7:23]}"
    if source_correlation_ref != expected_correlation_ref:
        raise ResidentGroundingReviewIngressError("GR1_SOURCE_LS1_CORRELATION_REF_MISMATCH")
    mode = str(data.get("learning_origin") or data.get("mode") or "")
    if mode not in LEARNING_MODES or str(data.get("mode", "")) != mode:
        raise ResidentGroundingReviewIngressError("GR1_PROVENANCE_LEARNING_ORIGIN_INVALID")
    purpose = str(data.get("purpose") or "")
    if purpose not in LEARNING_PURPOSES:
        raise ResidentGroundingReviewIngressError("GR1_PROVENANCE_PURPOSE_INVALID")
    expected_eligible = purpose == LEARNING_PURPOSE_PRODUCT
    if data.get("semantic_review_eligible") is not expected_eligible:
        raise ResidentGroundingReviewIngressError("GR1_PROVENANCE_SEMANTIC_REVIEW_ELIGIBILITY_MISMATCH")
    if data.get("validation_or_test_only") is not (not expected_eligible):
        raise ResidentGroundingReviewIngressError("GR1_PROVENANCE_VALIDATION_FLAG_MISMATCH")
    if data.get("human_declared_demonstration_intent_is_semantic_truth") is not False:
        raise ResidentGroundingReviewIngressError("GR1_DEMONSTRATION_INTENT_SEMANTIC_TRUTH_FENCE_INVALID")
    demonstration_intent = _bounded_text(data.get("demonstration_intent", ""), field="demonstration_intent", max_length=1024)
    normalized_without_hash = {
        "schema": GROUNDING_REVIEW_PROVENANCE_SCHEMA,
        "session_id": session_id,
        "learning_origin": mode,
        "purpose": purpose,
        "source_learning_provenance_hash": source_hash,
        "source_learning_correlation_ref": source_correlation_ref,
        "demonstration_intent": demonstration_intent,
        "semantic_review_eligible": expected_eligible,
        "validation_or_test_only": not expected_eligible,
        "human_declared_demonstration_intent_is_semantic_truth": False,
        "source_learning_provenance": data,
    }
    return {**normalized_without_hash, "provenance_hash": _sha256(normalized_without_hash)}



class ResidentGroundingReviewIngressService:
    def __init__(
        self,
        root: str | Path,
        *,
        now_ms: Callable[[], int] | None = None,
        max_requests: int = DEFAULT_MAX_REQUESTS,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.sources_dir = self.root / "sources"
        self.receipts_dir = self.root / "receipts"
        self.state_path = self.root / "grounding_review_state_v1.json"
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._max_requests = max(1, int(max_requests))
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self.receipts_dir.mkdir(parents=True, exist_ok=True)
        if not self.state_path.exists():
            self._write_state({
                "schema": GROUNDING_REVIEW_INGRESS_SCHEMA,
                "contract": GROUNDING_REVIEW_INGRESS_CONTRACT,
                "revision": 0,
                "requests": [],
            })
        else:
            self._load_state()

    def _load_state(self) -> dict[str, Any]:
        state = _read_json(self.state_path, code="GR1_STATE_READ_FAILED")
        if state.get("schema") != GROUNDING_REVIEW_INGRESS_SCHEMA or state.get("contract") != GROUNDING_REVIEW_INGRESS_CONTRACT:
            raise ResidentGroundingReviewIngressError("GR1_STATE_CONTRACT_INVALID")
        if not isinstance(state.get("requests"), list):
            raise ResidentGroundingReviewIngressError("GR1_STATE_REQUESTS_INVALID")
        return state

    def _write_state(self, state: Mapping[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    @staticmethod
    def _request_id(source_hash: str, provenance_hash: str) -> str:
        raw = f"{source_hash}|{provenance_hash}".encode("utf-8")
        return "gr1.request." + sha256(raw).hexdigest()[:24]

    def _source_path(self, source_hash: str) -> Path:
        digest = source_hash.removeprefix("sha256:")
        return self.sources_dir / f"{digest}.json"

    def _receipt_path(self, request_id: str) -> Path:
        safe = request_id.replace("/", "_").replace("\\", "_").replace(":", "_")
        return self.receipts_dir / f"{safe}.json"

    def _persist_source(self, source: Mapping[str, Any]) -> None:
        source_hash = str(source["projection_hash"])
        path = self._source_path(source_hash)
        if path.exists():
            existing = _read_json(path, code="GR1_SOURCE_READ_FAILED")
            validated = validate_human_demonstration_stable_recurrence_core_evidence(existing)
            if validated.get("projection_hash") != source_hash:
                raise ResidentGroundingReviewIngressError("GR1_DURABLE_SOURCE_HASH_MISMATCH")
            return
        _atomic_write_json(path, source)

    def _load_source(self, source_hash: str) -> dict[str, Any]:
        source = _read_json(self._source_path(source_hash), code="GR1_DURABLE_SOURCE_MISSING_OR_INVALID")
        validated = validate_human_demonstration_stable_recurrence_core_evidence(source)
        if validated.get("projection_hash") != source_hash:
            raise ResidentGroundingReviewIngressError("GR1_DURABLE_SOURCE_HASH_MISMATCH")
        return validated

    def enqueue_hd9a_projection(
        self,
        source_hd9a_projection: Mapping[str, Any],
        *,
        learning_provenance: Mapping[str, Any],
    ) -> dict[str, Any]:
        source = validate_human_demonstration_stable_recurrence_core_evidence(source_hd9a_projection)
        provenance = normalize_grounding_review_provenance(learning_provenance)
        source_hash = str(source["projection_hash"])
        request_id = self._request_id(source_hash, str(provenance["provenance_hash"]))
        prepared = prepare_human_demonstration_supervised_semantic_grounding_review(source)
        now = int(self._now_ms())
        self._persist_source(source)

        with self._lock:
            state = self._load_state()
            existing = next((item for item in state["requests"] if item.get("request_id") == request_id), None)
            if existing is not None:
                return self._public_request(existing)
            if len(state["requests"]) >= self._max_requests:
                raise ResidentGroundingReviewIngressError("GR1_REQUEST_LIMIT_EXCEEDED")

            eligible = bool(provenance["semantic_review_eligible"])
            request = {
                "schema": GROUNDING_REVIEW_REQUEST_SCHEMA,
                "contract": GROUNDING_REVIEW_INGRESS_CONTRACT,
                "request_id": request_id,
                "source_hd9a_projection_hash": source_hash,
                "source_hd9a_stable_core_count": int(source["stable_recurrence_core_candidate_count"]),
                "learning_provenance": provenance,
                "state": REQUEST_PENDING if eligible else REQUEST_FILTERED,
                "created_at_ms": now,
                "updated_at_ms": now,
                "review_items": [],
                "review_item_count": len(prepared["review_items"]),
                "explicit_decision_count": 0,
                "filtered_before_human_queue": not eligible,
                "filter_reason": "" if eligible else "NON_PRODUCT_LEARNING_PROVENANCE_NOT_SEMANTIC_REVIEW_ELIGIBLE",
                "receipt_path": "",
                "human_review_required": eligible,
                "human_review_completed": False,
                "semantic_inference_performed": False,
                "capability_candidate_formed": False,
                "registry_mutated": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "capture_owned": False,
                "input_observed": False,
                "input_dispatched": False,
            }
            for item in prepared["review_items"]:
                request["review_items"].append({
                    "schema": GROUNDING_REVIEW_ITEM_SCHEMA,
                    "stable_recurrence_core_candidate_id": str(item["stable_recurrence_core_candidate_id"]),
                    "transition_support_signature_hash": str(item["transition_support_signature_hash"]),
                    "review_context": deepcopy(dict(item["review_context"])),
                    "review_disposition": ITEM_PENDING,
                    "human_semantic_label": "",
                    "human_transition_description": "",
                    "human_before_state_description": "",
                    "human_after_state_description": "",
                    "human_notes": "",
                    "within_episode_member_choice_performed": False,
                })

            if not eligible:
                receipt = {
                    "schema": GROUNDING_REVIEW_FILTER_RECEIPT_SCHEMA,
                    "contract": GROUNDING_REVIEW_INGRESS_CONTRACT,
                    "request_id": request_id,
                    "source_hd9a_projection_hash": source_hash,
                    "learning_provenance": provenance,
                    "filtered_at_ms": now,
                    "filter_reason": request["filter_reason"],
                    "human_semantic_rejection_claimed": False,
                    "human_review_performed": False,
                    "semantic_grounding_evidence_materialized": False,
                    "semantic_truth_claimed": False,
                    "capability_candidate_formed": False,
                }
                receipt["receipt_hash"] = _sha256(receipt)
                receipt_path = self._receipt_path(request_id)
                _atomic_write_json(receipt_path, receipt)
                request["receipt_path"] = str(receipt_path)

            state["requests"].append(request)
            state["requests"].sort(key=lambda item: (int(item.get("created_at_ms", 0)), str(item.get("request_id", ""))))
            state["revision"] = int(state.get("revision", 0)) + 1
            self._write_state(state)
        return self._public_request(request)

    @staticmethod
    def _public_request(request: Mapping[str, Any]) -> dict[str, Any]:
        data = deepcopy(dict(request))
        return data

    def pending(self, *, limit: int = DEFAULT_MAX_PENDING_LIST) -> dict[str, Any]:
        limit = max(1, min(DEFAULT_MAX_PENDING_LIST, int(limit)))
        with self._lock:
            state = self._load_state()
            items = [self._public_request(item) for item in state["requests"] if item.get("state") == REQUEST_PENDING]
        # Pending is a read-only review projection.  Prefer the freshest durable
        # requests before bounded slicing so a long unresolved Manual backlog
        # cannot hide a newly committed Human Demonstration from normal-user UX.
        items.sort(
            key=lambda item: (int(item.get("created_at_ms", 0)), str(item.get("request_id", ""))),
            reverse=True,
        )
        return {
            "schema": GROUNDING_REVIEW_INGRESS_SCHEMA,
            "contract": GROUNDING_REVIEW_INGRESS_CONTRACT,
            "pending_requests": items[:limit],
            "pending_request_count": len(items),
            "returned_request_count": min(len(items), limit),
            "human_review_via_product_ingress": True,
            "manual_json_edit_required": False,
            "semantic_inference_performed": False,
            "runner_authority": False,
            "input_authority": False,
        }

    def request_snapshot(self, request_id: str) -> dict[str, Any]:
        request_id = _bounded_text(request_id, field="request_id", max_length=256, allow_empty=False)
        with self._lock:
            state = self._load_state()
            request = next((item for item in state["requests"] if item.get("request_id") == request_id), None)
            if request is None:
                raise ResidentGroundingReviewIngressError("GR1_REQUEST_NOT_FOUND")
            return self._public_request(request)

    def completed_receipts(self, *, limit: int = DEFAULT_MAX_REQUESTS) -> dict[str, Any]:
        """Enumerate immutable completed HD9B receipts for downstream Resident lifecycle use.

        This is a read-only product service surface.  It deliberately excludes
        pending review and non-product/validation filter receipts, and it does
        not infer or advance any semantic/capability state itself.
        """

        limit = max(1, min(self._max_requests, int(limit)))
        with self._lock:
            state = self._load_state()
            requests = [
                self._public_request(item)
                for item in state["requests"]
                if item.get("state") == REQUEST_COMPLETED
            ]
        requests.sort(
            key=lambda item: (
                int(item.get("updated_at_ms", 0)),
                str(item.get("request_id", "")),
            )
        )
        selected = requests[:limit]
        receipts = [self.receipt(str(item["request_id"])) for item in selected]
        return {
            "schema": GROUNDING_REVIEW_INGRESS_SCHEMA,
            "contract": GROUNDING_REVIEW_INGRESS_CONTRACT,
            "completed_receipts": receipts,
            "completed_receipt_count": len(requests),
            "returned_receipt_count": len(receipts),
            "pending_or_filtered_receipts_included": False,
            "semantic_inference_performed": False,
            "capability_candidate_formed": False,
            "registry_mutated": False,
            "runner_authority": False,
            "input_authority": False,
        }

    def _validate_decision_text(
        self,
        *,
        disposition: str,
        semantic_label: str,
        transition_description: str,
        before_description: str,
        after_description: str,
        notes: str,
    ) -> None:
        if disposition == REVIEW_DISPOSITION_GROUNDED:
            if not semantic_label.strip() or not transition_description.strip():
                raise ResidentGroundingReviewIngressError("GR1_GROUNDED_LABEL_AND_TRANSITION_REQUIRED")
        elif disposition == REVIEW_DISPOSITION_REJECT:
            if any((semantic_label, transition_description, before_description, after_description)):
                raise ResidentGroundingReviewIngressError("GR1_REJECT_SEMANTIC_TEXT_FORBIDDEN")
            if not notes.strip():
                raise ResidentGroundingReviewIngressError("GR1_REJECT_HUMAN_NOTES_REQUIRED")
        elif disposition == REVIEW_DISPOSITION_DEFER:
            if any((semantic_label, transition_description, before_description, after_description, notes)):
                raise ResidentGroundingReviewIngressError("GR1_DEFER_HUMAN_TEXT_FORBIDDEN")
        else:
            raise ResidentGroundingReviewIngressError("GR1_REVIEW_DISPOSITION_INVALID")

    def submit_decision(
        self,
        *,
        request_id: str,
        stable_recurrence_core_candidate_id: str,
        review_disposition: str,
        human_semantic_label: str = "",
        human_transition_description: str = "",
        human_before_state_description: str = "",
        human_after_state_description: str = "",
        human_notes: str = "",
    ) -> dict[str, Any]:
        request_id = _bounded_text(request_id, field="request_id", max_length=256, allow_empty=False)
        core_id = _bounded_text(stable_recurrence_core_candidate_id, field="stable_recurrence_core_candidate_id", max_length=256, allow_empty=False)
        disposition = str(review_disposition or "")
        label = _bounded_text(human_semantic_label, field="human_semantic_label", max_length=512)
        transition = _bounded_text(human_transition_description, field="human_transition_description")
        before = _bounded_text(human_before_state_description, field="human_before_state_description")
        after = _bounded_text(human_after_state_description, field="human_after_state_description")
        notes = _bounded_text(human_notes, field="human_notes")
        self._validate_decision_text(
            disposition=disposition,
            semantic_label=label,
            transition_description=transition,
            before_description=before,
            after_description=after,
            notes=notes,
        )

        with self._lock:
            state = self._load_state()
            request = next((item for item in state["requests"] if item.get("request_id") == request_id), None)
            if request is None:
                raise ResidentGroundingReviewIngressError("GR1_REQUEST_NOT_FOUND")
            if request.get("state") != REQUEST_PENDING:
                raise ResidentGroundingReviewIngressError("GR1_REQUEST_NOT_PENDING")
            item = next((entry for entry in request["review_items"] if entry.get("stable_recurrence_core_candidate_id") == core_id), None)
            if item is None:
                raise ResidentGroundingReviewIngressError("GR1_REVIEW_ITEM_NOT_FOUND")
            item.update({
                "review_disposition": disposition,
                "human_semantic_label": label,
                "human_transition_description": transition,
                "human_before_state_description": before,
                "human_after_state_description": after,
                "human_notes": notes,
                "within_episode_member_choice_performed": False,
            })
            request["updated_at_ms"] = int(self._now_ms())
            request["explicit_decision_count"] = sum(1 for entry in request["review_items"] if entry.get("review_disposition") != ITEM_PENDING)

            completed = int(request["explicit_decision_count"]) == int(request["review_item_count"])
            projection: dict[str, Any] | None = None
            if completed:
                source = self._load_source(str(request["source_hd9a_projection_hash"]))
                review = prepare_human_demonstration_supervised_semantic_grounding_review(source)
                decisions_by_core = {str(entry["stable_recurrence_core_candidate_id"]): entry for entry in request["review_items"]}
                for review_item in review["review_items"]:
                    decision = decisions_by_core[str(review_item["stable_recurrence_core_candidate_id"])]
                    review_item["review_disposition"] = str(decision["review_disposition"])
                    review_item["human_semantic_label"] = str(decision["human_semantic_label"])
                    review_item["human_transition_description"] = str(decision["human_transition_description"])
                    review_item["human_before_state_description"] = str(decision["human_before_state_description"])
                    review_item["human_after_state_description"] = str(decision["human_after_state_description"])
                    review_item["human_notes"] = str(decision["human_notes"])
                review["human_review_completed"] = True
                projection = project_human_demonstration_supervised_semantic_grounding_evidence(source, review)
                projection = validate_human_demonstration_supervised_semantic_grounding_evidence(projection)
                receipt = {
                    "schema": GROUNDING_REVIEW_RECEIPT_SCHEMA,
                    "contract": GROUNDING_REVIEW_INGRESS_CONTRACT,
                    "request_id": request_id,
                    "source_hd9a_projection_hash": str(source["projection_hash"]),
                    "learning_provenance": deepcopy(dict(request["learning_provenance"])),
                    "human_review_completed_at_ms": int(self._now_ms()),
                    "review_item_count": int(request["review_item_count"]),
                    "hd9b_projection": projection,
                    "semantic_grounding_verified": False,
                    "human_claim_is_semantic_truth": False,
                    "capability_candidate_formed": False,
                    "registry_mutated": False,
                    "runner_invoked": False,
                    "input_dispatched": False,
                }
                receipt["receipt_hash"] = _sha256(receipt)
                receipt_path = self._receipt_path(request_id)
                _atomic_write_json(receipt_path, receipt)
                request["receipt_path"] = str(receipt_path)
                request["state"] = REQUEST_COMPLETED
                request["human_review_completed"] = True

            state["revision"] = int(state.get("revision", 0)) + 1
            self._write_state(state)
            response = self._public_request(request)
            response["finalized_hd9b_projection"] = deepcopy(projection) if projection is not None else {}
            response["manual_json_edit_required"] = False
            return response

    def receipt(self, request_id: str) -> dict[str, Any]:
        snapshot = self.request_snapshot(request_id)
        path_text = str(snapshot.get("receipt_path", "") or "")
        if not path_text:
            raise ResidentGroundingReviewIngressError("GR1_RECEIPT_NOT_AVAILABLE")
        receipt = _read_json(Path(path_text), code="GR1_RECEIPT_READ_FAILED")
        expected = str(receipt.get("receipt_hash", ""))
        without_hash = dict(receipt)
        without_hash.pop("receipt_hash", None)
        if expected != _sha256(without_hash):
            raise ResidentGroundingReviewIngressError("GR1_RECEIPT_HASH_MISMATCH")
        if receipt.get("schema") == GROUNDING_REVIEW_RECEIPT_SCHEMA:
            projection = receipt.get("hd9b_projection")
            if not isinstance(projection, Mapping):
                raise ResidentGroundingReviewIngressError("GR1_RECEIPT_HD9B_PROJECTION_MISSING")
            validate_human_demonstration_supervised_semantic_grounding_evidence(projection)
        elif receipt.get("schema") != GROUNDING_REVIEW_FILTER_RECEIPT_SCHEMA:
            raise ResidentGroundingReviewIngressError("GR1_RECEIPT_SCHEMA_INVALID")
        return receipt

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            requests = list(state["requests"])
        counts = {key: 0 for key in REQUEST_STATES}
        for item in requests:
            value = str(item.get("state", ""))
            if value in counts:
                counts[value] += 1
        return {
            "schema": GROUNDING_REVIEW_INGRESS_SCHEMA,
            "contract": GROUNDING_REVIEW_INGRESS_CONTRACT,
            "revision": int(state.get("revision", 0)),
            "request_count": len(requests),
            "pending_request_count": counts[REQUEST_PENDING],
            "completed_request_count": counts[REQUEST_COMPLETED],
            "filtered_request_count": counts[REQUEST_FILTERED],
            "manual_json_edit_required": False,
            "product_learning_review_queue_only": True,
            "test_validation_provenance_filtered_before_human_queue": True,
            "semantic_inference_performed": False,
            "capability_candidate_authority": False,
            "registry_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
        }


__all__ = [
    "GROUNDING_REVIEW_INGRESS_SCHEMA",
    "GROUNDING_REVIEW_REQUEST_SCHEMA",
    "GROUNDING_REVIEW_ITEM_SCHEMA",
    "GROUNDING_REVIEW_RECEIPT_SCHEMA",
    "GROUNDING_REVIEW_FILTER_RECEIPT_SCHEMA",
    "GROUNDING_REVIEW_PROVENANCE_SCHEMA",
    "GROUNDING_REVIEW_INGRESS_CONTRACT",
    "REQUEST_PENDING",
    "REQUEST_COMPLETED",
    "REQUEST_FILTERED",
    "ITEM_PENDING",
    "ResidentGroundingReviewIngressError",
    "ResidentGroundingReviewIngressService",
    "normalize_grounding_review_provenance",
]
