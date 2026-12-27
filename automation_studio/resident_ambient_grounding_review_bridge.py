from __future__ import annotations

"""GR2 durable human-review bridge for LS4 stable ambient recurrence patterns.

GR2 intentionally does *not* rewrite ambient recurrence into HD9A/HD9B.  It owns
only review workflow state over an exact LS4 stable-pattern source.  Human
labels are recorded as supervised semantic-grounding evidence, never as verified
semantic truth or Capability truth.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Mapping

from automation_studio.human_demonstration_supervised_semantic_grounding_evidence import (
    REVIEW_DISPOSITION_DEFER,
    REVIEW_DISPOSITION_GROUNDED,
    REVIEW_DISPOSITION_REJECT,
)
from automation_studio.resident_ambient_learning_evidence_consolidation import (
    AMBIENT_STABLE_PATTERN_SCHEMA,
    RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT,
)

AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA = "resident_ambient_grounding_review_bridge_state_v0_1"
AMBIENT_GROUNDING_REVIEW_REQUEST_SCHEMA = "resident_ambient_grounding_review_request_v0_1"
AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA = "resident_ambient_grounding_review_receipt_v0_1"
AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA = (
    "ambient_learning_supervised_semantic_grounding_evidence_v0_1"
)
AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT = (
    "resident_owned_gr2_human_review_bridge_over_exact_ls4_stable_ambient_recurrence_pattern_"
    "source_hash_signature_application_scope_and_independent_session_provenance_bound_one_typed_"
    "grounded_reject_defer_decision_human_words_are_evidence_not_truth_no_hd9a_hd9b_synthesis_no_"
    "hidden_transition_member_selection_no_semantic_inference_capability_registry_blueprint_runtime_"
    "runner_capture_input_or_model_authority_v0_1"
)

REQUEST_PENDING = "PENDING_REVIEW"
REQUEST_COMPLETED = "COMPLETED"
ITEM_PENDING = "pending"
DEFAULT_MAX_REQUESTS = 2048
DEFAULT_MAX_PENDING_LIST = 100


class ResidentAmbientGroundingReviewBridgeError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(payload: Any) -> str:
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
        raise ResidentAmbientGroundingReviewBridgeError(code) from exc
    if not isinstance(payload, Mapping):
        raise ResidentAmbientGroundingReviewBridgeError(code)
    return dict(payload)


def _bounded_text(value: Any, *, field: str, max_length: int = 4096, allow_empty: bool = True) -> str:
    text = str(value or "")
    if len(text) > max_length or any((ord(ch) < 32 and ch not in "\n\r\t") for ch in text):
        raise ResidentAmbientGroundingReviewBridgeError(f"GR2_TEXT_INVALID:{field}")
    if not allow_empty and not text.strip():
        raise ResidentAmbientGroundingReviewBridgeError(f"GR2_TEXT_REQUIRED:{field}")
    return text


def validate_ambient_stable_pattern_for_review(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != AMBIENT_STABLE_PATTERN_SCHEMA:
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_SCHEMA_INVALID")
    if data.get("contract") != RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT:
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_CONTRACT_INVALID")
    expected_hash = str(data.get("pattern_hash", "") or "")
    if not expected_hash.startswith("sha256:") or len(expected_hash) != 71:
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_HASH_INVALID")
    without_hash = deepcopy(data)
    without_hash.pop("pattern_hash", None)
    if _sha256(without_hash) != expected_hash:
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_HASH_MISMATCH")
    session_ids = [str(x) for x in list(data.get("source_learning_session_ids", []) or [])]
    if len(session_ids) < 3 or len(set(session_ids)) != len(session_ids):
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_INDEPENDENT_SESSIONS_INVALID")
    if int(data.get("distinct_learning_session_count", 0) or 0) != len(session_ids):
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_SESSION_COUNT_MISMATCH")
    if data.get("minimum_three_independent_sessions_proven") is not True:
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_MINIMUM_RECURRENCE_NOT_PROVEN")
    if data.get("human_demonstration_claimed") is not False or data.get("ambient_recurrence_evidence_only") is not True:
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_EVIDENCE_BOUNDARY_INVALID")
    if data.get("transition_support_signature_is_semantic_identity") is not False:
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_SEMANTIC_IDENTITY_FENCE_INVALID")
    if data.get("semantic_review_eligible") is not True:
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_NOT_REVIEW_ELIGIBLE")
    if str(data.get("learning_origin", "")) != "autonomous_ambient":
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_ORIGIN_INVALID")
    if str(data.get("purpose", "")) != "product_learning":
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_PURPOSE_INVALID")
    provenance_hashes = [str(x) for x in list(data.get("source_learning_provenance_hashes", []) or [])]
    if len(provenance_hashes) != len(session_ids) or any(not x.startswith("sha256:") or len(x) != 71 for x in provenance_hashes):
        raise ResidentAmbientGroundingReviewBridgeError("GR2_AMBIENT_PATTERN_PROVENANCE_HASHES_INVALID")
    return data


class ResidentAmbientGroundingReviewBridgeService:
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
        self.state_path = self.root / "ambient_grounding_review_state_v1.json"
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._max_requests = max(1, int(max_requests))
        self._lock = threading.RLock()
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self.receipts_dir.mkdir(parents=True, exist_ok=True)
        if not self.state_path.exists():
            self._write_state({
                "schema": AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA,
                "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
                "revision": 0,
                "requests": [],
            })
        else:
            self._load_state()

    def _load_state(self) -> dict[str, Any]:
        state = _read_json(self.state_path, code="GR2_STATE_READ_FAILED")
        if state.get("schema") != AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA or state.get("contract") != AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT:
            raise ResidentAmbientGroundingReviewBridgeError("GR2_STATE_CONTRACT_INVALID")
        if not isinstance(state.get("requests"), list):
            raise ResidentAmbientGroundingReviewBridgeError("GR2_STATE_REQUESTS_INVALID")
        return state

    def _write_state(self, state: Mapping[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    @staticmethod
    def _request_id(pattern_hash: str) -> str:
        return "gr2.ambient.request." + sha256(pattern_hash.encode("utf-8")).hexdigest()[:24]

    def _source_path(self, pattern_hash: str) -> Path:
        return self.sources_dir / f"{pattern_hash.removeprefix('sha256:')}.json"

    def _receipt_path(self, request_id: str) -> Path:
        return self.receipts_dir / f"{request_id.replace(':', '_')}.json"

    def _persist_source(self, pattern: Mapping[str, Any]) -> None:
        path = self._source_path(str(pattern["pattern_hash"]))
        if path.exists():
            validate_ambient_stable_pattern_for_review(_read_json(path, code="GR2_SOURCE_READ_FAILED"))
            return
        _atomic_write_json(path, pattern)

    def _load_source(self, pattern_hash: str) -> dict[str, Any]:
        pattern = validate_ambient_stable_pattern_for_review(
            _read_json(self._source_path(pattern_hash), code="GR2_DURABLE_SOURCE_MISSING_OR_INVALID")
        )
        if str(pattern["pattern_hash"]) != pattern_hash:
            raise ResidentAmbientGroundingReviewBridgeError("GR2_DURABLE_SOURCE_HASH_MISMATCH")
        return pattern

    def enqueue_stable_pattern(self, pattern: Mapping[str, Any]) -> dict[str, Any]:
        source = validate_ambient_stable_pattern_for_review(pattern)
        pattern_hash = str(source["pattern_hash"])
        request_id = self._request_id(pattern_hash)
        now = int(self._now_ms())
        self._persist_source(source)
        context = {
            "support_kind": "ambient_visual_transition_only",
            "transition_support_signature_hash": str(source["transition_support_signature_hash"]),
            "application_scope": str(source["application_scope"]),
            "distinct_learning_session_count": int(source["distinct_learning_session_count"]),
            "total_transition_option_count": int(source["total_transition_option_count"]),
            "within_session_transition_identity_ambiguous": bool(source["within_session_transition_identity_ambiguous"]),
            "source_learning_session_ids": list(source["source_learning_session_ids"]),
            "source_learning_provenance_hashes": list(source["source_learning_provenance_hashes"]),
            "human_demonstration_claimed": False,
            "ambient_recurrence_evidence_only": True,
        }
        with self._lock:
            state = self._load_state()
            existing = next((x for x in state["requests"] if x.get("request_id") == request_id), None)
            if existing is not None:
                return deepcopy(existing)
            if len(state["requests"]) >= self._max_requests:
                raise ResidentAmbientGroundingReviewBridgeError("GR2_REQUEST_LIMIT_EXCEEDED")
            request = {
                "schema": AMBIENT_GROUNDING_REVIEW_REQUEST_SCHEMA,
                "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
                "request_id": request_id,
                "review_source_kind": "ambient_stable_recurrence_pattern",
                "source_pattern_hash": pattern_hash,
                "source_pattern_candidate_id": str(source["stable_pattern_candidate_id"]),
                "review_subject_id": str(source["stable_pattern_candidate_id"]),
                "review_context": context,
                "state": REQUEST_PENDING,
                "created_at_ms": now,
                "updated_at_ms": now,
                "review_disposition": ITEM_PENDING,
                "human_semantic_label": "",
                "human_transition_description": "",
                "human_before_state_description": "",
                "human_after_state_description": "",
                "human_notes": "",
                "within_session_transition_choice_performed": False,
                "human_review_required": True,
                "human_review_completed": False,
                "receipt_path": "",
                "semantic_inference_performed": False,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
                "registry_mutated": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "capture_owned": False,
                "input_observed": False,
                "input_dispatched": False,
            }
            state["requests"].append(request)
            state["requests"].sort(key=lambda x: (int(x.get("created_at_ms", 0)), str(x.get("request_id", ""))))
            state["revision"] = int(state.get("revision", 0)) + 1
            self._write_state(state)
            return deepcopy(request)

    def pending(self, *, limit: int = DEFAULT_MAX_PENDING_LIST) -> dict[str, Any]:
        limit = max(1, min(DEFAULT_MAX_PENDING_LIST, int(limit)))
        with self._lock:
            state = self._load_state()
            items = [deepcopy(x) for x in state["requests"] if x.get("state") == REQUEST_PENDING]
        # Match the unified normal-user review projection: newest durable pending
        # evidence is presented first, without changing or resolving queue state.
        items.sort(
            key=lambda item: (int(item.get("created_at_ms", 0)), str(item.get("request_id", ""))),
            reverse=True,
        )
        return {
            "schema": AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA,
            "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
            "pending_requests": items[:limit],
            "pending_request_count": len(items),
            "returned_request_count": min(len(items), limit),
            "ambient_patterns_share_human_review_surface": True,
            "manual_json_edit_required": False,
            "semantic_inference_performed": False,
        }

    def request_snapshot(self, request_id: str) -> dict[str, Any]:
        request_id = _bounded_text(request_id, field="request_id", max_length=256, allow_empty=False)
        with self._lock:
            state = self._load_state()
            request = next((x for x in state["requests"] if x.get("request_id") == request_id), None)
            if request is None:
                raise ResidentAmbientGroundingReviewBridgeError("GR2_REQUEST_NOT_FOUND")
            return deepcopy(request)

    @staticmethod
    def _validate_decision(disposition: str, label: str, transition: str, before: str, after: str, notes: str) -> None:
        if disposition == REVIEW_DISPOSITION_GROUNDED:
            if not label.strip() or not transition.strip():
                raise ResidentAmbientGroundingReviewBridgeError("GR2_GROUNDED_LABEL_AND_TRANSITION_REQUIRED")
        elif disposition == REVIEW_DISPOSITION_REJECT:
            if any((label, transition, before, after)):
                raise ResidentAmbientGroundingReviewBridgeError("GR2_REJECT_SEMANTIC_TEXT_FORBIDDEN")
            if not notes.strip():
                raise ResidentAmbientGroundingReviewBridgeError("GR2_REJECT_HUMAN_NOTES_REQUIRED")
        elif disposition == REVIEW_DISPOSITION_DEFER:
            if any((label, transition, before, after, notes)):
                raise ResidentAmbientGroundingReviewBridgeError("GR2_DEFER_HUMAN_TEXT_FORBIDDEN")
        else:
            raise ResidentAmbientGroundingReviewBridgeError("GR2_REVIEW_DISPOSITION_INVALID")

    def submit_decision(
        self,
        *,
        request_id: str,
        review_subject_id: str,
        review_disposition: str,
        human_semantic_label: str = "",
        human_transition_description: str = "",
        human_before_state_description: str = "",
        human_after_state_description: str = "",
        human_notes: str = "",
    ) -> dict[str, Any]:
        request_id = _bounded_text(request_id, field="request_id", max_length=256, allow_empty=False)
        subject_id = _bounded_text(review_subject_id, field="review_subject_id", max_length=256, allow_empty=False)
        disposition = str(review_disposition or "")
        label = _bounded_text(human_semantic_label, field="human_semantic_label", max_length=512)
        transition = _bounded_text(human_transition_description, field="human_transition_description")
        before = _bounded_text(human_before_state_description, field="human_before_state_description")
        after = _bounded_text(human_after_state_description, field="human_after_state_description")
        notes = _bounded_text(human_notes, field="human_notes")
        self._validate_decision(disposition, label, transition, before, after, notes)
        with self._lock:
            state = self._load_state()
            request = next((x for x in state["requests"] if x.get("request_id") == request_id), None)
            if request is None:
                raise ResidentAmbientGroundingReviewBridgeError("GR2_REQUEST_NOT_FOUND")
            if request.get("state") != REQUEST_PENDING:
                raise ResidentAmbientGroundingReviewBridgeError("GR2_REQUEST_NOT_PENDING")
            if str(request.get("review_subject_id", "")) != subject_id:
                raise ResidentAmbientGroundingReviewBridgeError("GR2_REVIEW_SUBJECT_MISMATCH")
            source = self._load_source(str(request["source_pattern_hash"]))
            evidence = {
                "schema": AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
                "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
                "source_pattern_hash": str(source["pattern_hash"]),
                "source_pattern_candidate_id": str(source["stable_pattern_candidate_id"]),
                "transition_support_signature_hash": str(source["transition_support_signature_hash"]),
                "application_scope": str(source["application_scope"]),
                "source_learning_session_ids": list(source["source_learning_session_ids"]),
                "source_learning_provenance_hashes": list(source["source_learning_provenance_hashes"]),
                "review_disposition": disposition,
                "human_semantic_label": label,
                "human_transition_description": transition,
                "human_before_state_description": before,
                "human_after_state_description": after,
                "human_notes": notes,
                "human_authored": True,
                "human_review_completed": True,
                "within_session_transition_identity_ambiguous": bool(source["within_session_transition_identity_ambiguous"]),
                "within_session_transition_choice_performed": False,
                "ambient_pattern_rewritten_as_hd9a": False,
                "ambient_pattern_rewritten_as_human_demonstration": False,
                "semantic_grounding_verified": False,
                "human_claim_is_semantic_truth": False,
                "semantic_identity_inferred": False,
                "semantic_effect_inferred": False,
                "causal_attribution_claimed": False,
                "capability_candidate_formed": False,
                "registry_mutated": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "capture_owned": False,
                "input_observed": False,
                "input_dispatched": False,
            }
            evidence["evidence_hash"] = _sha256(evidence)
            now = int(self._now_ms())
            receipt = {
                "schema": AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
                "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
                "request_id": request_id,
                "review_source_kind": "ambient_stable_recurrence_pattern",
                "human_review_completed_at_ms": now,
                "ambient_semantic_grounding_evidence": evidence,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
                "runner_invoked": False,
                "input_dispatched": False,
            }
            receipt["receipt_hash"] = _sha256(receipt)
            path = self._receipt_path(request_id)
            _atomic_write_json(path, receipt)
            request.update({
                "updated_at_ms": now,
                "review_disposition": disposition,
                "human_semantic_label": label,
                "human_transition_description": transition,
                "human_before_state_description": before,
                "human_after_state_description": after,
                "human_notes": notes,
                "state": REQUEST_COMPLETED,
                "human_review_completed": True,
                "receipt_path": str(path),
            })
            state["revision"] = int(state.get("revision", 0)) + 1
            self._write_state(state)
            response = deepcopy(request)
            response["finalized_ambient_semantic_grounding_evidence"] = evidence
            response["manual_json_edit_required"] = False
            return response

    def receipt(self, request_id: str) -> dict[str, Any]:
        request = self.request_snapshot(request_id)
        path_text = str(request.get("receipt_path", "") or "")
        if not path_text:
            raise ResidentAmbientGroundingReviewBridgeError("GR2_RECEIPT_NOT_AVAILABLE")
        receipt = _read_json(Path(path_text), code="GR2_RECEIPT_READ_FAILED")
        expected = str(receipt.get("receipt_hash", ""))
        without_hash = dict(receipt)
        without_hash.pop("receipt_hash", None)
        if expected != _sha256(without_hash):
            raise ResidentAmbientGroundingReviewBridgeError("GR2_RECEIPT_HASH_MISMATCH")
        evidence = receipt.get("ambient_semantic_grounding_evidence")
        if not isinstance(evidence, Mapping):
            raise ResidentAmbientGroundingReviewBridgeError("GR2_RECEIPT_EVIDENCE_MISSING")
        evidence_copy = dict(evidence)
        evidence_hash = str(evidence_copy.pop("evidence_hash", ""))
        if evidence_hash != _sha256(evidence_copy):
            raise ResidentAmbientGroundingReviewBridgeError("GR2_EVIDENCE_HASH_MISMATCH")
        self._load_source(str(evidence["source_pattern_hash"]))
        return receipt

    def completed_receipts(self, *, limit: int = DEFAULT_MAX_REQUESTS) -> dict[str, Any]:
        """Enumerate immutable completed GR2 receipts for downstream source-aware learning.

        This is read-only.  It excludes pending requests and performs no semantic
        inference, capability admission, Blueprint materialization, RuntimePlan,
        Runner, Capture, or input work.
        """

        limit = max(1, min(self._max_requests, int(limit)))
        with self._lock:
            state = self._load_state()
            requests = [
                deepcopy(item)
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
            "schema": AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA,
            "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
            "completed_receipts": receipts,
            "completed_receipt_count": len(requests),
            "returned_receipt_count": len(receipts),
            "pending_receipts_included": False,
            "ambient_provenance_preserved": True,
            "ambient_pattern_rewritten_as_human_demonstration": False,
            "semantic_inference_performed": False,
            "capability_candidate_formed": False,
            "registry_mutated": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            requests = list(state["requests"])
        return {
            "schema": AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA,
            "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
            "revision": int(state.get("revision", 0)),
            "request_count": len(requests),
            "pending_request_count": sum(x.get("state") == REQUEST_PENDING for x in requests),
            "completed_request_count": sum(x.get("state") == REQUEST_COMPLETED for x in requests),
            "ambient_patterns_share_human_review_surface": True,
            "ambient_pattern_rewritten_as_hd9a": False,
            "ambient_pattern_rewritten_as_human_demonstration": False,
            "manual_json_edit_required": False,
            "semantic_inference_performed": False,
            "capability_candidate_authority": False,
            "registry_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "model_authority": False,
        }


__all__ = [
    "AMBIENT_GROUNDING_REVIEW_BRIDGE_SCHEMA",
    "AMBIENT_GROUNDING_REVIEW_REQUEST_SCHEMA",
    "AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA",
    "AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA",
    "AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT",
    "ResidentAmbientGroundingReviewBridgeError",
    "ResidentAmbientGroundingReviewBridgeService",
    "validate_ambient_stable_pattern_for_review",
]
