from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""LS3 durable learning-evidence projection orchestration.

LS3 closes the product gap between an LS2 committed *manual supervised* learning
Episode and the already accepted read-only HD3 -> HD9A evidence stack.  It does
not create a new observer, Capture producer, Runner, or semantic authority.

Manual product-learning Episodes are projected independently through HD3/4/6/7.
Only Episodes carrying the same explicit human demonstration-intent scope and
application scope are eligible for an automatic three-Episode comparison batch.
That scope is a grouping hint, never semantic truth.  Each batch is bounded to
exactly three independent Episodes, then reuses HD8A -> HD8B -> HD8C -> HD9A and
hands any stable cores to the existing GR1 human-review queue.

Ambient LS2 observations are deliberately *not* converted into Human
Demonstration Episodes.  LS3 records their durable receipts as an independent
ambient-learning lane for a later ambient-specific projection contract.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Mapping

from automation_studio.human_demonstration_episode_evidence import validate_human_demonstration_episode
from automation_studio.human_demonstration_episode_segmentation import project_human_demonstration_segments
from automation_studio.human_demonstration_segment_transition_evidence import project_human_demonstration_segment_transitions
from automation_studio.human_demonstration_visual_anchor_evidence import validate_visual_anchor_record
from automation_studio.human_demonstration_segment_visual_transition_evidence import (
    project_human_demonstration_segment_visual_transitions,
)
from automation_studio.human_demonstration_semantic_transition_hypothesis import (
    project_human_demonstration_semantic_transition_hypotheses,
)
from automation_studio.human_demonstration_cross_episode_alignment_evidence import (
    project_human_demonstration_cross_episode_alignment_evidence,
)
from automation_studio.human_demonstration_cross_episode_recurrent_pattern_evidence import (
    project_human_demonstration_cross_episode_recurrent_pattern_evidence,
)
from automation_studio.human_demonstration_cross_episode_recurrence_consolidation_evidence import (
    project_human_demonstration_cross_episode_recurrence_consolidation_evidence,
)
from automation_studio.human_demonstration_stable_recurrence_core_evidence import (
    project_human_demonstration_stable_recurrence_core_evidence,
)
from automation_studio.learning_session_provenance import (
    LEARNING_MODE_MANUAL_SUPERVISED,
    LEARNING_PURPOSE_PRODUCT,
)
from automation_studio.resident_grounding_review_ingress import (
    ResidentGroundingReviewIngressService,
    normalize_grounding_review_provenance,
)
from automation_studio.activity_ledger import (
    AUTHORITY_LEARNING_EVIDENCE,
    EVENT_LEARNING_EVIDENCE_COMMITTED,
    ActivityLedgerService,
    safe_typed_ref,
)


RESIDENT_LEARNING_EVIDENCE_PROJECTION_SCHEMA = "resident_learning_evidence_projection_orchestration_v0_1"
RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT = (
    "resident_owned_ls3_durable_projection_orchestration_over_committed_ls2_manual_supervised_learning_evidence_"
    "reusing_exact_hd3_hd4_hd6_hd7_and_bounded_three_episode_hd8a_hd8b_hd8c_hd9a_readonly_contracts_"
    "explicit_human_demonstration_intent_and_application_scope_only_as_nonsemantic_cohort_hint_gr1_review_ingress_"
    "ambient_observations_preserved_as_separate_non_human_demonstration_lane_no_capture_input_runtime_runner_model_"
    "registry_capability_or_semantic_truth_authority_v0_1"
)
LEARNING_EVIDENCE_COHORT_PROVENANCE_SCHEMA = "learning_evidence_projection_cohort_provenance_v0_1"
LEARNING_EVIDENCE_COHORT_PROVENANCE_CONTRACT = (
    "exact_multi_session_ls1_provenance_set_for_one_ls3_three_episode_projection_batch_all_source_hashes_and_"
    "correlation_refs_preserved_human_demonstration_intent_is_grouping_scope_not_semantic_truth_v0_1"
)

STATE_SCHEMA = "resident_learning_evidence_projection_state_v0_1"
SOURCE_BUNDLE_SCHEMA = "resident_learning_evidence_manual_source_bundle_v0_1"
PROJECTION_BUNDLE_SCHEMA = "resident_learning_evidence_hd7_projection_bundle_v0_1"
AGGREGATE_BUNDLE_SCHEMA = "resident_learning_evidence_three_episode_aggregate_bundle_v0_1"

SOURCE_PENDING = "PENDING_PROJECTION"
SOURCE_HD7_READY = "HD7_READY"
SOURCE_FILTERED_NON_PRODUCT = "FILTERED_NON_PRODUCT"
SOURCE_FAILED = "PROJECTION_FAILED"

DEFAULT_POLL_INTERVAL_MS = 250
MAX_RECENT_AMBIENT_RECEIPTS = 128
MAX_SOURCES = 4096
MAX_BATCHES = 2048
BATCH_SIZE = 3


class ResidentLearningEvidenceProjectionError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


@observe_background_work('resident_learning_evidence_projection._atomic_write_json', counter='filesystem_write_calls')
def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


@observe_background_work('resident_learning_evidence_projection._read_json', counter='filesystem_read_calls')
def _read_json(path: Path, *, code: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ResidentLearningEvidenceProjectionError(code) from exc
    if not isinstance(value, Mapping):
        raise ResidentLearningEvidenceProjectionError(code)
    return dict(value)


def _normalize_scope_text(value: Any) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def _normalize_executable(value: Any) -> str:
    return str(value or "").strip().replace("/", "\\").casefold()


def _validate_recording_result(result: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    data = deepcopy(dict(result))
    if data.get("committed") is not True:
        raise ResidentLearningEvidenceProjectionError("LS3_MANUAL_RECORDING_NOT_COMMITTED")
    if data.get("visual_evidence_requested") is not True or data.get("visual_evidence_committed") is not True:
        raise ResidentLearningEvidenceProjectionError("LS3_MANUAL_VISUAL_EVIDENCE_REQUIRED")
    if data.get("second_capture_producer") is not False or data.get("input_dispatched") is not False:
        raise ResidentLearningEvidenceProjectionError("LS3_MANUAL_RECORDING_AUTHORITY_FENCE_INVALID")
    episode = validate_human_demonstration_episode(data.get("episode"))
    visual_append = data.get("visual_evidence")
    if not isinstance(visual_append, Mapping) or visual_append.get("committed") is not True:
        raise ResidentLearningEvidenceProjectionError("LS3_MANUAL_VISUAL_APPEND_REQUIRED")
    visual_record = validate_visual_anchor_record(visual_append.get("record"))
    if str(visual_record["source_episode_id"]) != str(episode["episode_id"]):
        raise ResidentLearningEvidenceProjectionError("LS3_MANUAL_EPISODE_VISUAL_ID_MISMATCH")
    if str(visual_record["source_episode_content_hash"]) != str(episode["content_hash"]):
        raise ResidentLearningEvidenceProjectionError("LS3_MANUAL_EPISODE_VISUAL_HASH_MISMATCH")
    provenance = data.get("learning_session_provenance")
    if not isinstance(provenance, Mapping):
        raise ResidentLearningEvidenceProjectionError("LS3_EXACT_LS1_PROVENANCE_REQUIRED")
    # Reuse GR1's exact LS1 provenance validator.  The returned wrapper is not
    # used as source truth here; the exact original provenance is preserved.
    normalize_grounding_review_provenance(provenance)
    return episode, visual_record, deepcopy(dict(provenance))


def build_learning_evidence_cohort_provenance(
    *, cohort_key: str, source_learning_provenances: list[Mapping[str, Any]], demonstration_intent: str
) -> dict[str, Any]:
    if len(source_learning_provenances) != BATCH_SIZE:
        raise ResidentLearningEvidenceProjectionError("LS3_COHORT_PROVENANCE_REQUIRES_THREE_SOURCES")
    originals: list[dict[str, Any]] = []
    normalized = []
    for raw in source_learning_provenances:
        original = deepcopy(dict(raw))
        normalized.append(normalize_grounding_review_provenance(original))
        originals.append(original)
    if any(item["learning_origin"] != LEARNING_MODE_MANUAL_SUPERVISED for item in normalized):
        raise ResidentLearningEvidenceProjectionError("LS3_COHORT_MANUAL_SUPERVISED_REQUIRED")
    purposes = {str(item["purpose"]) for item in normalized}
    if len(purposes) != 1:
        raise ResidentLearningEvidenceProjectionError("LS3_COHORT_PURPOSE_MISMATCH")
    purpose = purposes.pop()
    eligible = purpose == LEARNING_PURPOSE_PRODUCT and all(bool(item["semantic_review_eligible"]) for item in normalized)
    session_ids = [str(item["session_id"]) for item in normalized]
    source_hashes = [str(item["source_learning_provenance_hash"]) for item in normalized]
    refs = [str(item["source_learning_correlation_ref"]) for item in normalized]
    if len(set(session_ids)) != len(session_ids) or len(set(source_hashes)) != len(source_hashes):
        raise ResidentLearningEvidenceProjectionError("LS3_COHORT_INDEPENDENT_LEARNING_SESSIONS_REQUIRED")
    payload = {
        "schema": LEARNING_EVIDENCE_COHORT_PROVENANCE_SCHEMA,
        "contract": LEARNING_EVIDENCE_COHORT_PROVENANCE_CONTRACT,
        "cohort_key": str(cohort_key),
        "cohort_id": f"ls3.cohort.{str(cohort_key).removeprefix('sha256:')[:24]}",
        "mode": LEARNING_MODE_MANUAL_SUPERVISED,
        "learning_origin": LEARNING_MODE_MANUAL_SUPERVISED,
        "purpose": purpose,
        "source_learning_session_ids": session_ids,
        "source_learning_provenance_hashes": source_hashes,
        "source_learning_correlation_refs": refs,
        "source_learning_provenances": originals,
        "demonstration_intent": str(demonstration_intent or ""),
        "human_declared_demonstration_intent": bool(str(demonstration_intent or "").strip()),
        "human_declared_demonstration_intent_is_semantic_truth": False,
        "cohort_scope_is_semantic_truth": False,
        "semantic_review_eligible": bool(eligible),
        "validation_or_test_only": not bool(eligible),
        "capture_authority": False,
        "input_observation_authority": False,
        "input_dispatch_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "model_authority": False,
        "semantic_truth_authority": False,
        "capability_promotion_authority": False,
    }
    payload["provenance_hash"] = _sha256(payload)
    payload["correlation_ref"] = (
        f"learning-evidence-cohort:{payload['cohort_id']}:{payload['provenance_hash'][7:23]}"
    )
    return payload


class ResidentLearningEvidenceProjectionOrchestrationService:
    def __init__(
        self,
        root: str | Path,
        *,
        visual_artifact_root: str | Path,
        grounding_review_ingress: ResidentGroundingReviewIngressService,
        ambient_consolidation_sink: Any | None = None,
        now_ms=None,
        poll_interval_ms: int = DEFAULT_POLL_INTERVAL_MS,
        activity_ledger_service: ActivityLedgerService | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.sources_dir = self.root / "sources"
        self.projections_dir = self.root / "episode_projections"
        self.aggregates_dir = self.root / "aggregate_batches"
        self.state_path = self.root / "learning_evidence_projection_state_v1.json"
        self.visual_artifact_root = Path(visual_artifact_root).expanduser().resolve(strict=False)
        self._grounding = grounding_review_ingress
        self._ambient_consolidation_sink = ambient_consolidation_sink
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._activity_ledger_service = activity_ledger_service
        self._poll_interval_ms = max(50, int(poll_interval_ms))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.root.mkdir(parents=True, exist_ok=True)
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self.projections_dir.mkdir(parents=True, exist_ok=True)
        self.aggregates_dir.mkdir(parents=True, exist_ok=True)
        if not self.state_path.exists():
            self._write_state({
                "schema": STATE_SCHEMA,
                "contract": RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT,
                "revision": 0,
                "sources": [],
                "batches": [],
                "ambient_receipt_count": 0,
                "recent_ambient_receipts": [],
                "last_error": "",
            })
        else:
            self._load_state()

    def _load_state(self) -> dict[str, Any]:
        state = _read_json(self.state_path, code="LS3_STATE_READ_FAILED")
        if state.get("schema") != STATE_SCHEMA or state.get("contract") != RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT:
            raise ResidentLearningEvidenceProjectionError("LS3_STATE_CONTRACT_INVALID")
        if not isinstance(state.get("sources"), list) or not isinstance(state.get("batches"), list):
            raise ResidentLearningEvidenceProjectionError("LS3_STATE_COLLECTION_INVALID")
        return state

    def _write_state(self, state: Mapping[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._wake.clear()
            self._thread = threading.Thread(target=self._loop, name="koyori-learning-evidence-projector", daemon=True)
            self._thread.start()
        self.poke()

    def poke(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self._poll_interval_ms / 1000.0)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self.process_pending_once()
            except Exception as exc:
                with self._lock:
                    state = self._load_state()
                    state["revision"] = int(state["revision"]) + 1
                    state["last_error"] = f"{type(exc).__name__}:{exc}"
                    self._write_state(state)

    def _cohort_scope(self, provenance: Mapping[str, Any]) -> tuple[str, bool]:
        intent = _normalize_scope_text(provenance.get("demonstration_intent", ""))
        target = provenance.get("target_window_identity")
        target = dict(target) if isinstance(target, Mapping) else {}
        exe = _normalize_executable(target.get("process_executable_normalized") or target.get("process_executable"))
        if not intent or not exe:
            return "", False
        payload = {
            "learning_origin": LEARNING_MODE_MANUAL_SUPERVISED,
            "purpose": str(provenance.get("purpose", "")),
            "demonstration_intent_scope": intent,
            "target_process_executable_scope": exe,
            "demonstration_intent_is_semantic_truth": False,
            "window_title_used": False,
            "hwnd_used": False,
        }
        return _sha256(payload), True

    def _activity_append(self, **kwargs: Any) -> None:
        if self._activity_ledger_service is not None:
            self._activity_ledger_service.append_best_effort(**kwargs)

    def enqueue_manual_recording_result(self, recording_result: Mapping[str, Any]) -> dict[str, Any]:
        episode, visual_record, provenance = _validate_recording_result(recording_result)
        source_hash = str(episode["content_hash"])
        source_path = self.sources_dir / f"{source_hash.removeprefix('sha256:')}.json"
        purpose = str(provenance.get("purpose", ""))
        mode = str(provenance.get("learning_origin") or provenance.get("mode") or "")
        cohort_key, cohort_eligible = self._cohort_scope(provenance)
        source_bundle = {
            "schema": SOURCE_BUNDLE_SCHEMA,
            "source_episode": episode,
            "source_visual_anchor_record": visual_record,
            "source_learning_provenance": provenance,
            "source_episode_content_hash": source_hash,
            "visual_artifact_root_external_durable_store": True,
            "capture_owned": False,
            "input_dispatched": False,
        }
        source_bundle["bundle_hash"] = _sha256(source_bundle)
        _atomic_write_json(source_path, source_bundle)
        now = int(self._now_ms())
        with self._lock:
            state = self._load_state()
            existing = next((item for item in state["sources"] if item.get("episode_content_hash") == source_hash), None)
            if existing is not None:
                return deepcopy(existing)
            if len(state["sources"]) >= MAX_SOURCES:
                raise ResidentLearningEvidenceProjectionError("LS3_SOURCE_LIMIT_EXCEEDED")
            product_manual = mode == LEARNING_MODE_MANUAL_SUPERVISED and purpose == LEARNING_PURPOSE_PRODUCT
            entry = {
                "episode_id": str(episode["episode_id"]),
                "episode_content_hash": source_hash,
                "source_bundle_path": str(source_path),
                "learning_session_id": str(provenance.get("session_id", "")),
                "learning_provenance_hash": str(provenance.get("provenance_hash", "")),
                "learning_origin": mode,
                "purpose": purpose,
                "demonstration_intent": str(provenance.get("demonstration_intent", "") or ""),
                "cohort_key": cohort_key,
                "automatic_cross_episode_grouping_eligible": bool(product_manual and cohort_eligible),
                "state": SOURCE_PENDING if product_manual else SOURCE_FILTERED_NON_PRODUCT,
                "enqueued_at_ms": now,
                "projected_at_ms": 0,
                "projection_bundle_path": "",
                "hd7_projection_hash": "",
                "projection_error": "",
                "consumed_batch_id": "",
            }
            state["sources"].append(entry)
            state["revision"] = int(state["revision"]) + 1
            state["last_error"] = ""
            self._write_state(state)
        self._activity_append(
            event_key=f"learning-evidence-manual:{source_hash}",
            event_type=EVENT_LEARNING_EVIDENCE_COMMITTED,
            subject_ref=safe_typed_ref("evidence", entry["episode_id"]),
            subject_hash=source_hash,
            parent_refs=(safe_typed_ref("learning-session", entry["learning_session_id"]),)
            if entry["learning_session_id"] else (),
            source_refs=(safe_typed_ref("learning-provenance", entry["learning_provenance_hash"]),)
            if entry["learning_provenance_hash"] else (),
            outcome=str(entry["state"]),
            authority_class=AUTHORITY_LEARNING_EVIDENCE,
        )
        self.poke()
        return deepcopy(entry)

    def enqueue_ambient_observation_receipt(
        self, receipt: Mapping[str, Any], *, learning_provenance: Mapping[str, Any]
    ) -> dict[str, Any]:
        # Validate the provenance but intentionally do not synthesize HD1 input.
        normalize_grounding_review_provenance(learning_provenance)
        item = deepcopy(dict(receipt))
        if item.get("human_demonstration_claimed") is not False:
            raise ResidentLearningEvidenceProjectionError("LS3_AMBIENT_HUMAN_DEMONSTRATION_CLAIM_FORBIDDEN")
        with self._lock:
            state = self._load_state()
            state["ambient_receipt_count"] = int(state.get("ambient_receipt_count", 0)) + 1
            recent = list(state.get("recent_ambient_receipts", []) or [])
            recent.append({
                "evidence_id": str(item.get("evidence_id", "")),
                "evidence_hash": str(item.get("evidence_hash", "")),
                "source_learning_session_id": str(item.get("source_learning_session_id", "")),
                "recorded_at_ms": int(item.get("recorded_at_ms", 0) or 0),
                "ambient_observation_only": True,
                "converted_to_human_demonstration": False,
                "hd_projection_performed": False,
            })
            state["recent_ambient_receipts"] = recent[-MAX_RECENT_AMBIENT_RECEIPTS:]
            state["revision"] = int(state["revision"]) + 1
            self._write_state(state)
        evidence_id = str(item.get("evidence_id", ""))
        evidence_hash = str(item.get("evidence_hash", ""))
        session_id = str(item.get("source_learning_session_id", ""))
        if evidence_id and evidence_hash:
            self._activity_append(
                event_key=f"learning-evidence-ambient:{evidence_hash}",
                event_type=EVENT_LEARNING_EVIDENCE_COMMITTED,
                subject_ref=safe_typed_ref("evidence", evidence_id),
                subject_hash=evidence_hash,
                parent_refs=(safe_typed_ref("learning-session", session_id),) if session_id else (),
                source_refs=(),
                outcome="AMBIENT_OBSERVATION_COMMITTED",
                authority_class=AUTHORITY_LEARNING_EVIDENCE,
            )
        ambient_forwarded = False
        sink = self._ambient_consolidation_sink
        if sink is not None:
            sink.enqueue_ambient_observation_receipt(item, learning_provenance=learning_provenance)
            ambient_forwarded = True
        return {
            "accepted": True,
            "ambient_observation_only": True,
            "converted_to_human_demonstration": False,
            "hd_projection_performed": False,
            "ambient_consolidation_forwarded": ambient_forwarded,
        }

    def _load_source_bundle(self, entry: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        bundle = _read_json(Path(str(entry["source_bundle_path"])), code="LS3_SOURCE_BUNDLE_READ_FAILED")
        expected = str(bundle.get("bundle_hash", ""))
        hash_payload = deepcopy(bundle)
        hash_payload.pop("bundle_hash", None)
        if expected != _sha256(hash_payload):
            raise ResidentLearningEvidenceProjectionError("LS3_SOURCE_BUNDLE_HASH_MISMATCH")
        episode = validate_human_demonstration_episode(bundle.get("source_episode"))
        visual = validate_visual_anchor_record(bundle.get("source_visual_anchor_record"))
        provenance = bundle.get("source_learning_provenance")
        if not isinstance(provenance, Mapping):
            raise ResidentLearningEvidenceProjectionError("LS3_SOURCE_PROVENANCE_MISSING")
        normalize_grounding_review_provenance(provenance)
        return episode, visual, deepcopy(dict(provenance))

    def _project_entry(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        episode, visual, provenance = self._load_source_bundle(entry)
        hd3 = project_human_demonstration_segments(episode)
        hd4 = project_human_demonstration_segment_transitions(episode, hd3)
        hd6 = project_human_demonstration_segment_visual_transitions(
            episode, hd3, hd4, visual, visual_artifact_root=self.visual_artifact_root
        )
        hd7 = project_human_demonstration_semantic_transition_hypotheses(hd4, hd6)
        bundle = {
            "schema": PROJECTION_BUNDLE_SCHEMA,
            "source_episode_id": str(episode["episode_id"]),
            "source_episode_content_hash": str(episode["content_hash"]),
            "source_learning_provenance_hash": str(provenance.get("provenance_hash", "")),
            "hd3": hd3,
            "hd4": hd4,
            "hd6": hd6,
            "hd7": hd7,
            "semantic_truth_inferred": False,
            "capability_candidate_formed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "input_dispatched": False,
        }
        bundle["bundle_hash"] = _sha256(bundle)
        path = self.projections_dir / f"{str(episode['content_hash']).removeprefix('sha256:')}.json"
        _atomic_write_json(path, bundle)
        return {"path": str(path), "hd7_projection_hash": str(hd7["projection_hash"])}

    def _load_projection_bundle(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        bundle = _read_json(Path(str(entry["projection_bundle_path"])), code="LS3_PROJECTION_BUNDLE_READ_FAILED")
        expected = str(bundle.get("bundle_hash", ""))
        payload = deepcopy(bundle)
        payload.pop("bundle_hash", None)
        if expected != _sha256(payload):
            raise ResidentLearningEvidenceProjectionError("LS3_PROJECTION_BUNDLE_HASH_MISMATCH")
        if str(bundle.get("source_episode_content_hash", "")) != str(entry.get("episode_content_hash", "")):
            raise ResidentLearningEvidenceProjectionError("LS3_PROJECTION_SOURCE_HASH_MISMATCH")
        return bundle

    def _materialize_ready_batches_locked(self, state: dict[str, Any]) -> int:
        made = 0
        if len(state["batches"]) >= MAX_BATCHES:
            return 0
        cohort_keys = sorted({
            str(item.get("cohort_key", ""))
            for item in state["sources"]
            if item.get("state") == SOURCE_HD7_READY and item.get("automatic_cross_episode_grouping_eligible") is True
            and not item.get("consumed_batch_id") and item.get("cohort_key")
        })
        for cohort_key in cohort_keys:
            ready = [
                item for item in state["sources"]
                if item.get("state") == SOURCE_HD7_READY
                and item.get("automatic_cross_episode_grouping_eligible") is True
                and str(item.get("cohort_key", "")) == cohort_key
                and not item.get("consumed_batch_id")
            ]
            ready.sort(key=lambda item: (int(item.get("enqueued_at_ms", 0)), str(item.get("episode_id", ""))))
            while len(ready) >= BATCH_SIZE and len(state["batches"]) < MAX_BATCHES:
                selected = ready[:BATCH_SIZE]
                ready = ready[BATCH_SIZE:]
                episode_hashes = [str(item["episode_content_hash"]) for item in selected]
                if len(set(episode_hashes)) != BATCH_SIZE:
                    raise ResidentLearningEvidenceProjectionError("LS3_BATCH_EPISODES_NOT_INDEPENDENT")
                bundles = [self._load_projection_bundle(item) for item in selected]
                hd7s = [dict(bundle["hd7"]) for bundle in bundles]
                hd8a = project_human_demonstration_cross_episode_alignment_evidence(hd7s)
                hd8b = project_human_demonstration_cross_episode_recurrent_pattern_evidence(hd8a)
                hd8c = project_human_demonstration_cross_episode_recurrence_consolidation_evidence(hd8b)
                hd9a = project_human_demonstration_stable_recurrence_core_evidence(hd8c)
                provenances = [self._load_source_bundle(item)[2] for item in selected]
                intent = str(selected[0].get("demonstration_intent", "") or "")
                cohort_provenance = build_learning_evidence_cohort_provenance(
                    cohort_key=cohort_key,
                    source_learning_provenances=provenances,
                    demonstration_intent=intent,
                )
                batch_identity = {
                    "cohort_key": cohort_key,
                    "source_episode_content_hashes": episode_hashes,
                    "source_hd7_projection_hashes": [str(item["projection_hash"]) for item in hd7s],
                }
                batch_id = f"ls3.batch.{_sha256(batch_identity)[7:31]}"
                review_request: dict[str, Any] = {}
                if int(hd9a.get("stable_recurrence_core_candidate_count", 0) or 0) > 0:
                    review_request = self._grounding.enqueue_hd9a_projection(
                        hd9a, learning_provenance=cohort_provenance
                    )
                aggregate = {
                    "schema": AGGREGATE_BUNDLE_SCHEMA,
                    "batch_id": batch_id,
                    "cohort_key": cohort_key,
                    "source_episode_content_hashes": episode_hashes,
                    "cohort_provenance": cohort_provenance,
                    "hd8a": hd8a,
                    "hd8b": hd8b,
                    "hd8c": hd8c,
                    "hd9a": hd9a,
                    "grounding_review_request": review_request,
                    "demonstration_intent_is_semantic_truth": False,
                    "semantic_truth_inferred": False,
                    "capability_candidate_formed": False,
                    "runner_invoked": False,
                    "capture_owned": False,
                    "input_dispatched": False,
                }
                aggregate["bundle_hash"] = _sha256(aggregate)
                aggregate_path = self.aggregates_dir / f"{batch_id}.json"
                _atomic_write_json(aggregate_path, aggregate)
                batch_entry = {
                    "batch_id": batch_id,
                    "cohort_key": cohort_key,
                    "source_episode_content_hashes": episode_hashes,
                    "source_episode_count": BATCH_SIZE,
                    "hd9a_projection_hash": str(hd9a["projection_hash"]),
                    "stable_core_count": int(hd9a.get("stable_recurrence_core_candidate_count", 0) or 0),
                    "grounding_review_request_id": str(review_request.get("request_id", "")),
                    "aggregate_bundle_path": str(aggregate_path),
                    "created_at_ms": int(self._now_ms()),
                }
                state["batches"].append(batch_entry)
                for source in selected:
                    source["consumed_batch_id"] = batch_id
                made += 1
        return made

    @observe_background_work('resident_learning_evidence_projection.ResidentLearningEvidenceProjectionOrchestrationService.process_pending_once', counter='')
    def process_pending_once(self) -> dict[str, Any]:
        projected = 0
        failed = 0
        with self._lock:
            state = self._load_state()
            pending_hashes = [
                str(item["episode_content_hash"]) for item in state["sources"] if item.get("state") == SOURCE_PENDING
            ]
        for episode_hash in pending_hashes:
            with self._lock:
                state = self._load_state()
                entry = next(item for item in state["sources"] if item.get("episode_content_hash") == episode_hash)
            try:
                result = self._project_entry(entry)
                with self._lock:
                    state = self._load_state()
                    target = next(item for item in state["sources"] if item.get("episode_content_hash") == episode_hash)
                    target["state"] = SOURCE_HD7_READY
                    target["projected_at_ms"] = int(self._now_ms())
                    target["projection_bundle_path"] = result["path"]
                    target["hd7_projection_hash"] = result["hd7_projection_hash"]
                    target["projection_error"] = ""
                    state["revision"] = int(state["revision"]) + 1
                    state["last_error"] = ""
                    self._write_state(state)
                projected += 1
            except Exception as exc:
                with self._lock:
                    state = self._load_state()
                    target = next(item for item in state["sources"] if item.get("episode_content_hash") == episode_hash)
                    target["state"] = SOURCE_FAILED
                    target["projection_error"] = f"{type(exc).__name__}:{exc}"
                    state["revision"] = int(state["revision"]) + 1
                    state["last_error"] = target["projection_error"]
                    self._write_state(state)
                failed += 1
        with self._lock:
            state = self._load_state()
            batches = self._materialize_ready_batches_locked(state)
            if batches:
                state["revision"] = int(state["revision"]) + 1
                state["last_error"] = ""
                self._write_state(state)
        return {
            "projected_episode_count": projected,
            "failed_episode_count": failed,
            "materialized_batch_count": batches,
            "status": self.status(),
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            counts: dict[str, int] = {}
            cohort_ready_counts: dict[str, int] = {}
            for item in state["sources"]:
                key = str(item.get("state", ""))
                counts[key] = counts.get(key, 0) + 1
                cohort_key = str(item.get("cohort_key", "") or "")
                if (
                    key == SOURCE_HD7_READY
                    and item.get("automatic_cross_episode_grouping_eligible") is True
                    and cohort_key
                    and not item.get("consumed_batch_id")
                ):
                    cohort_ready_counts[cohort_key] = cohort_ready_counts.get(cohort_key, 0) + 1
            largest_ready_cohort_size = max(cohort_ready_counts.values(), default=0)
            return {
                "schema": RESIDENT_LEARNING_EVIDENCE_PROJECTION_SCHEMA,
                "contract": RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT,
                "running": bool(self._thread is not None and self._thread.is_alive()),
                "source_count": len(state["sources"]),
                "source_state_counts": counts,
                "automatic_grouping_eligible_ready_source_count": sum(cohort_ready_counts.values()),
                "automatic_grouping_ready_cohort_count": len(cohort_ready_counts),
                "largest_ready_cohort_size": int(largest_ready_cohort_size),
                "projection_failed_count": int(counts.get(SOURCE_FAILED, 0)),
                "batch_count": len(state["batches"]),
                "review_request_count": sum(bool(item.get("grounding_review_request_id")) for item in state["batches"]),
                "ambient_receipt_count": int(state.get("ambient_receipt_count", 0)),
                "recent_ambient_receipts": deepcopy(list(state.get("recent_ambient_receipts", []) or [])),
                "last_error": str(state.get("last_error", "") or ""),
                "manual_hd3_hd9a_projection_automatic": True,
                "automatic_batch_size": BATCH_SIZE,
                "automatic_grouping_requires_explicit_demonstration_intent": True,
                "demonstration_intent_is_semantic_truth": False,
                "ambient_converted_to_human_demonstration": False,
                "ambient_hd3_hd9a_projection_performed": False,
                "ambient_specific_consolidation_forwarding_available": self._ambient_consolidation_sink is not None,
                "second_capture_producer": False,
                "input_observation_authority": False,
                "input_dispatch_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "model_authority": False,
                "semantic_truth_authority": False,
                "capability_promotion_authority": False,
            }

    def source_for_learning_session(self, *, learning_session_id: str) -> dict[str, Any]:
        """Read one exact manual-learning source entry without mutating projection state.

        MT4 uses this only to prove that the foreground-safe LS1/LS2 completion
        already committed an HD2 episode into the existing LS3 evidence pipeline.
        The lookup does not project, group, ground, review, author, execute, or
        promote anything.
        """

        session_id = str(learning_session_id or "").strip()
        if not session_id:
            raise ResidentLearningEvidenceProjectionError("LS3_LEARNING_SESSION_ID_REQUIRED")
        with self._lock:
            state = self._load_state()
            matches = [
                deepcopy(dict(item))
                for item in state["sources"]
                if str(item.get("learning_session_id", "") or "") == session_id
            ]
        if len(matches) > 1:
            raise ResidentLearningEvidenceProjectionError(
                "LS3_LEARNING_SESSION_SOURCE_AMBIGUOUS"
            )
        return {
            "schema": RESIDENT_LEARNING_EVIDENCE_PROJECTION_SCHEMA,
            "contract": RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT,
            "found": bool(matches),
            "learning_session_id": session_id,
            "source": matches[0] if matches else {},
            "read_only": True,
            "projection_performed": False,
            "semantic_truth_authority": False,
            "capability_promotion_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_dispatch_authority": False,
        }

    def cohort_progress(self, *, cohort_key: str) -> dict[str, Any]:
        """Read exact recurrence progress for one existing LS3 cohort.

        This is a read-only projection over durable LS3 source/batch facts.  It
        does not project new HD stages, enqueue Grounding Review, mutate source
        state, or infer semantic truth.
        """

        key = str(cohort_key or "").strip()
        if not key:
            raise ResidentLearningEvidenceProjectionError("LS3_COHORT_KEY_REQUIRED")
        with self._lock:
            state = self._load_state()
            sources = [
                deepcopy(dict(item))
                for item in state["sources"]
                if str(item.get("cohort_key", "") or "") == key
            ]
            batches = [
                deepcopy(dict(item))
                for item in state["batches"]
                if str(item.get("cohort_key", "") or "") == key
            ]
        state_counts: dict[str, int] = {}
        for item in sources:
            state_name = str(item.get("state", "") or "")
            state_counts[state_name] = state_counts.get(state_name, 0) + 1
        ready_unconsumed = [
            item
            for item in sources
            if str(item.get("state", "") or "") == SOURCE_HD7_READY
            and not str(item.get("consumed_batch_id", "") or "")
        ]
        consumed = [
            item for item in sources if str(item.get("consumed_batch_id", "") or "")
        ]
        latest_batch = (
            max(
                batches,
                key=lambda item: (
                    int(item.get("created_at_ms", 0) or 0),
                    str(item.get("batch_id", "") or ""),
                ),
            )
            if batches
            else {}
        )
        return {
            "schema": RESIDENT_LEARNING_EVIDENCE_PROJECTION_SCHEMA,
            "contract": RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT,
            "cohort_key": key,
            "source_count": len(sources),
            "source_state_counts": state_counts,
            "ready_unconsumed_source_count": len(ready_unconsumed),
            "consumed_source_count": len(consumed),
            "automatic_batch_size": BATCH_SIZE,
            "remaining_ready_sources_for_next_batch": max(
                0, int(BATCH_SIZE) - len(ready_unconsumed)
            ),
            "batch_count": len(batches),
            "latest_batch": latest_batch,
            "read_only": True,
            "projection_performed": False,
            "grounding_review_enqueued": False,
            "semantic_truth_authority": False,
            "capability_promotion_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_dispatch_authority": False,
        }

    def cohort_progress_for_learning_provenance(
        self,
        *,
        learning_provenance: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Project the current LS3 recurrence cohort for one exact LS1 provenance.

        This is read-only.  It reuses the same private cohort-key derivation used
        by enqueue_manual_recording_result and never creates a source/counter.
        """

        provenance = deepcopy(dict(learning_provenance)) if isinstance(learning_provenance, Mapping) else {}
        if not provenance:
            return {
                "found": False,
                "reason": "LS3_LEARNING_PROVENANCE_REQUIRED",
                "automatic_batch_size": BATCH_SIZE,
                "read_only": True,
            }
        normalize_grounding_review_provenance(provenance)
        cohort_key, cohort_eligible = self._cohort_scope(provenance)
        if not cohort_key or not cohort_eligible:
            return {
                "found": False,
                "reason": "LS3_RECURRENCE_COHORT_NOT_ELIGIBLE",
                "learning_session_id": str(provenance.get("session_id", "") or ""),
                "cohort_key": cohort_key,
                "automatic_batch_size": BATCH_SIZE,
                "read_only": True,
            }
        progress = self.cohort_progress(cohort_key=cohort_key)
        return {
            **deepcopy(progress),
            "found": True,
            "reason": "LS3_RECURRENCE_COHORT_PROJECTED_FROM_EXACT_LS1_PROVENANCE",
            "learning_session_id": str(provenance.get("session_id", "") or ""),
            "cohort_eligible": True,
            "read_only": True,
        }

    def demonstration_shape_for_learning_session(
        self,
        *,
        learning_session_id: str,
    ) -> dict[str, Any]:
        """Expose only already-derived HD3 atom-shape facts for product guidance."""

        source_result = self.source_for_learning_session(
            learning_session_id=str(learning_session_id or "").strip()
        )
        if not bool(source_result.get("found", False)):
            return {
                "found": False,
                "reason": "LS3_DEMONSTRATION_SOURCE_NOT_FOUND",
                "learning_session_id": str(learning_session_id or "").strip(),
                "projection_ready": False,
                "read_only": True,
            }
        source = deepcopy(dict(source_result.get("source", {}) or {}))
        projection_path = str(source.get("projection_bundle_path", "") or "").strip()
        if not projection_path:
            return {
                "found": True,
                "reason": "LS3_HD3_PROJECTION_NOT_READY",
                "learning_session_id": str(learning_session_id or "").strip(),
                "episode_id": str(source.get("episode_id", "") or ""),
                "projection_ready": False,
                "observed_interaction_atom_kinds": [],
                "observed_residual_atom_kinds": [],
                "observed_atom_kinds": [],
                "read_only": True,
            }

        bundle = self._load_projection_bundle(source)
        hd3 = deepcopy(dict(bundle.get("hd3", {}) or {}))
        interaction_atom_kinds: set[str] = set()
        for candidate in list(hd3.get("segment_candidates", []) or []):
            if not isinstance(candidate, Mapping):
                continue
            if str(candidate.get("candidate_kind", "") or "") != "interaction_atom":
                continue
            interaction_atom_kinds.update(
                str(item or "").strip()
                for item in list(candidate.get("atom_kinds", []) or [])
                if str(item or "").strip()
            )
        residual_atom_kinds = {
            str(item.get("atom_kind", "") or "").strip()
            for item in list(hd3.get("residual_evidence", []) or [])
            if isinstance(item, Mapping) and str(item.get("atom_kind", "") or "").strip()
        }
        observed_atom_kinds = sorted(interaction_atom_kinds | residual_atom_kinds)
        return {
            "found": True,
            "reason": "LS3_EXISTING_HD3_DEMONSTRATION_SHAPE_PROJECTED",
            "learning_session_id": str(learning_session_id or "").strip(),
            "episode_id": str(source.get("episode_id", "") or ""),
            "episode_content_hash": str(source.get("episode_content_hash", "") or ""),
            "projection_ready": True,
            "observed_interaction_atom_kinds": sorted(interaction_atom_kinds),
            "observed_residual_atom_kinds": sorted(residual_atom_kinds),
            "observed_atom_kinds": observed_atom_kinds,
            "observed_atom_count": len(observed_atom_kinds),
            "hd3_projection_hash": str(hd3.get("projection_hash", "") or ""),
            "derived_projection_only": True,
            "semantic_truth_inferred": False,
            "capability_truth_inferred": False,
            "read_only": True,
        }

    def recent_batches(self, *, limit: int = 20) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            items = deepcopy(list(state["batches"])[-max(1, min(100, int(limit))):])
        return {"batch_count": len(items), "batches": items}

    def close(self, *, timeout_s: float = 1.0) -> dict[str, Any]:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, float(timeout_s)))
        with self._lock:
            self._thread = None
        return {"ok": True, "closed": True, "status": self.status()}


__all__ = [
    "AGGREGATE_BUNDLE_SCHEMA",
    "BATCH_SIZE",
    "LEARNING_EVIDENCE_COHORT_PROVENANCE_CONTRACT",
    "LEARNING_EVIDENCE_COHORT_PROVENANCE_SCHEMA",
    "PROJECTION_BUNDLE_SCHEMA",
    "RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT",
    "RESIDENT_LEARNING_EVIDENCE_PROJECTION_SCHEMA",
    "ResidentLearningEvidenceProjectionError",
    "ResidentLearningEvidenceProjectionOrchestrationService",
    "build_learning_evidence_cohort_provenance",
]
