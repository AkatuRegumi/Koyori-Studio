from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""Resident-owned deterministic learned-capability induction lifecycle.

HD12A closes the product-owned lifecycle gap after explicit HD9B human grounding.
The service consumes only immutable completed receipts from
``ResidentGroundingReviewIngressService`` and deterministically advances the
existing proposal/evidence contracts through HD9C..HD10B.

This service is deliberately *not* a promotion or execution authority.  It does
not perform HD10C authoritative grounding, HD10D canonical execution evidence
binding, HD10E admission, LearnedBehaviorLibrary mutation, Registry mutation,
Blueprint materialization, RuntimePlan construction, Runner invocation, Capture,
input dispatch, or model inference.

A completed source-set projection is persisted as an immutable snapshot keyed by
the exact unique HD9B projection hashes.  Repeated exact HD9B projections do not
fake independent evidence.  Process restart simply reconciles the durable GR1
receipts and reuses the same validated snapshot; a crash before snapshot commit
is safe because every stage is deterministic and content-validated.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Callable, Mapping

from automation_studio.resident_grounding_review_ingress import (
    GROUNDING_REVIEW_RECEIPT_SCHEMA,
    ResidentGroundingReviewIngressService,
)
from automation_studio.resident_ambient_grounding_review_bridge import (
    AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
    ResidentAmbientGroundingReviewBridgeService,
)
from automation_studio.supervised_typed_semantic_transition_proposal import (
    MAX_SOURCES as HD9C_MAX_SOURCES,
    project_supervised_typed_semantic_transition_proposals,
    validate_supervised_typed_semantic_transition_proposals,
)
from automation_studio.supervised_semantic_state_predicate_proposal import (
    project_supervised_semantic_state_predicate_proposals,
    validate_supervised_semantic_state_predicate_proposals,
)
from automation_studio.supervised_semantic_state_pair_recurrence_evidence import (
    project_supervised_semantic_state_pair_recurrence_evidence,
    validate_supervised_semantic_state_pair_recurrence_evidence,
)
from automation_studio.supervised_semantic_precondition_effect_signature_proposal import (
    project_supervised_semantic_precondition_effect_signature_proposals,
    validate_supervised_semantic_precondition_effect_signature_proposals,
)
from automation_studio.supervised_transition_support_semantic_effect_correspondence_evidence import (
    project_supervised_transition_support_semantic_effect_correspondence_evidence,
    validate_supervised_transition_support_semantic_effect_correspondence_evidence,
)
from automation_studio.supervised_correspondence_contrast_counterevidence import (
    project_supervised_correspondence_contrast_counterevidence,
    validate_supervised_correspondence_contrast_counterevidence,
)
from automation_studio.supervised_semantic_capability_boundary_hypothesis import (
    project_supervised_semantic_capability_boundary_hypotheses,
    validate_supervised_semantic_capability_boundary_hypotheses,
)
from automation_studio.human_demonstration_capability_candidate_proposal import (
    project_human_demonstration_capability_candidate_proposals,
    validate_human_demonstration_capability_candidate_proposals,
)
from automation_studio.human_demonstration_capability_candidate_admission_assessment import (
    assess_human_demonstration_capability_candidate_admission_readiness,
    validate_human_demonstration_capability_candidate_admission_assessment,
)


RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SCHEMA = (
    "resident_learned_capability_lifecycle_state_v0_1"
)
RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SNAPSHOT_SCHEMA = (
    "resident_learned_capability_lifecycle_snapshot_v0_1"
)
RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT = (
    "resident_owned_hd12a_durable_reconciliation_over_completed_exact_gr1_hd9b_receipts_"
    "deterministic_existing_hd9c_hd9d_hd9e_hd9f_hd9g_hd9h_hd9i_hd10a_hd10b_projection_"
    "chain_unique_exact_hd9b_projection_hashes_only_duplicate_receipts_never_fake_independence_"
    "immutable_source_set_snapshots_restart_safe_fail_closed_source_limit_no_hd10c_grounding_"
    "hd10d_execution_evidence_hd10e_admission_library_registry_blueprint_runtimeplan_runner_"
    "capture_input_or_model_authority_v0_1"
)
AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT = (
    "al2_source_aware_extension_completed_exact_gr2_ambient_review_receipts_join_existing_hd9c_"
    "through_hd10b_deterministic_chain_without_rewriting_ambient_as_human_demonstration_manual_"
    "only_source_set_identity_backward_compatible_mixed_source_identity_source_kind_qualified_no_"
    "hd10c_admission_blueprint_runtimeplan_runner_capture_input_or_model_authority_v0_1"
)

STATE_EMPTY = "EMPTY"
STATE_READY = "HD10B_READY"
STATE_FAILED = "DERIVATION_FAILED"
STATE_SOURCE_LIMIT_BLOCKED = "SOURCE_LIMIT_BLOCKED"
SNAPSHOT_STATES = {STATE_READY, STATE_FAILED, STATE_SOURCE_LIMIT_BLOCKED}

DEFAULT_POLL_INTERVAL_MS = 500
MIN_POLL_INTERVAL_MS = 100
MAX_SNAPSHOT_HISTORY = 256
MAX_COMPLETED_RECEIPTS = 4096

STAGE_HD9C = "hd9c"
STAGE_HD9D = "hd9d"
STAGE_HD9E = "hd9e"
STAGE_HD9F = "hd9f"
STAGE_HD9G = "hd9g"
STAGE_HD9H = "hd9h"
STAGE_HD9I = "hd9i"
STAGE_HD10A = "hd10a"
STAGE_HD10B = "hd10b"
STAGES = (
    STAGE_HD9C,
    STAGE_HD9D,
    STAGE_HD9E,
    STAGE_HD9F,
    STAGE_HD9G,
    STAGE_HD9H,
    STAGE_HD9I,
    STAGE_HD10A,
    STAGE_HD10B,
)


class ResidentLearnedCapabilityLifecycleError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temp.write_text(
        json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temp, path)


def _read_json(path: Path, *, code: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ResidentLearnedCapabilityLifecycleError(code) from exc
    if not isinstance(payload, Mapping):
        raise ResidentLearnedCapabilityLifecycleError(code)
    return dict(payload)


def _source_set_hash(projection_hashes: list[str]) -> str:
    return _sha256({
        "contract": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT,
        "unique_hd9b_projection_hashes": sorted(projection_hashes),
    })


def _source_set_hash_with_ambient(
    manual_projection_hashes: list[str],
    ambient_receipt_hashes: list[str],
) -> str:
    if not ambient_receipt_hashes:
        # Preserve the sealed HD12A manual-only durable identity exactly.
        return _source_set_hash(manual_projection_hashes)
    return _sha256({
        "contract": AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT,
        "sources": [
            *({"source_kind": "manual_hd9b", "source_hash": value} for value in sorted(manual_projection_hashes)),
            *({"source_kind": "ambient_gr2", "source_hash": value} for value in sorted(ambient_receipt_hashes)),
        ],
    })


def _stage_validator(stage: str):
    return {
        STAGE_HD9C: validate_supervised_typed_semantic_transition_proposals,
        STAGE_HD9D: validate_supervised_semantic_state_predicate_proposals,
        STAGE_HD9E: validate_supervised_semantic_state_pair_recurrence_evidence,
        STAGE_HD9F: validate_supervised_semantic_precondition_effect_signature_proposals,
        STAGE_HD9G: validate_supervised_transition_support_semantic_effect_correspondence_evidence,
        STAGE_HD9H: validate_supervised_correspondence_contrast_counterevidence,
        STAGE_HD9I: validate_supervised_semantic_capability_boundary_hypotheses,
        STAGE_HD10A: validate_human_demonstration_capability_candidate_proposals,
        STAGE_HD10B: validate_human_demonstration_capability_candidate_admission_assessment,
    }[stage]


class ResidentLearnedCapabilityLifecycleService:
    def __init__(
        self,
        root: str | Path,
        *,
        grounding_review_ingress: ResidentGroundingReviewIngressService,
        ambient_grounding_review_bridge: ResidentAmbientGroundingReviewBridgeService | None = None,
        now_ms: Callable[[], int] | None = None,
        poll_interval_ms: int = DEFAULT_POLL_INTERVAL_MS,
        max_snapshot_history: int = MAX_SNAPSHOT_HISTORY,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.snapshots_dir = self.root / "snapshots"
        self.state_path = self.root / "learned_capability_lifecycle_state_v1.json"
        self._grounding_review_ingress = grounding_review_ingress
        self._ambient_grounding_review_bridge = ambient_grounding_review_bridge
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._poll_interval_ms = max(MIN_POLL_INTERVAL_MS, int(poll_interval_ms))
        self._max_snapshot_history = max(1, int(max_snapshot_history))
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_polled_grounding_revision: tuple[int, int] | None = None

        self.root.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        if not self.state_path.exists():
            self._write_state({
                "schema": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SCHEMA,
                "contract": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT,
                "revision": 0,
                "latest_source_set_hash": "",
                "latest_snapshot_state": STATE_EMPTY,
                "observed_completed_receipt_count": 0,
                "observed_unique_hd9b_projection_count": 0,
                "duplicate_exact_hd9b_receipt_count": 0,
                "observed_completed_ambient_receipt_count": 0,
                "observed_unique_ambient_receipt_count": 0,
                "duplicate_exact_ambient_receipt_count": 0,
                "snapshots": [],
                "last_error": "",
            })
        else:
            self._load_state()

    def _load_state(self) -> dict[str, Any]:
        state = _read_json(self.state_path, code="HD12A_STATE_READ_FAILED")
        if (
            state.get("schema") != RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SCHEMA
            or state.get("contract") != RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT
        ):
            raise ResidentLearnedCapabilityLifecycleError("HD12A_STATE_CONTRACT_INVALID")
        if not isinstance(state.get("snapshots"), list):
            raise ResidentLearnedCapabilityLifecycleError("HD12A_STATE_SNAPSHOTS_INVALID")
        return state

    def _write_state(self, state: Mapping[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._wake.clear()
            thread = threading.Thread(
                target=self._loop,
                name="koyori-learned-capability-lifecycle",
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def poke(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.process_pending_once()
            except Exception as exc:
                with self._lock:
                    state = self._load_state()
                    state["revision"] = int(state.get("revision", 0)) + 1
                    state["last_error"] = f"{type(exc).__name__}:{exc}"
                    self._write_state(state)
            self._wake.wait(self._poll_interval_ms / 1000.0)
            self._wake.clear()

    def close(self, *, timeout_s: float = 1.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(timeout_s)))
        self._thread = None

    def _snapshot_root(self, source_set_hash: str) -> Path:
        digest = str(source_set_hash).removeprefix("sha256:")
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ResidentLearnedCapabilityLifecycleError("HD12A_SOURCE_SET_HASH_INVALID")
        return self.snapshots_dir / digest

    def _persist_stage(
        self,
        *,
        source_set_hash: str,
        stage: str,
        projection: Mapping[str, Any],
    ) -> dict[str, Any]:
        validator = _stage_validator(stage)
        validated = validator(projection)
        projection_hash = str(validated.get("projection_hash", "") or "")
        if not projection_hash.startswith("sha256:") or len(projection_hash) != 71:
            raise ResidentLearnedCapabilityLifecycleError(
                f"HD12A_STAGE_PROJECTION_HASH_INVALID:{stage}"
            )
        root = self._snapshot_root(source_set_hash)
        path = root / f"{stage}.json"
        if path.exists():
            existing = validator(_read_json(path, code=f"HD12A_STAGE_READ_FAILED:{stage}"))
            if str(existing.get("projection_hash", "")) != projection_hash or existing != validated:
                raise ResidentLearnedCapabilityLifecycleError(
                    f"HD12A_DURABLE_STAGE_HASH_MISMATCH:{stage}"
                )
        else:
            _atomic_write_json(path, validated)
        return {
            "stage": stage,
            "projection_hash": projection_hash,
            "artifact_path": str(path),
            "artifact_relative_path": str(path.relative_to(self.root)),
        }

    def _derive(
        self,
        hd9b_sources: list[dict[str, Any]],
        ambient_gr2_receipts: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        hd9c = validate_supervised_typed_semantic_transition_proposals(
            project_supervised_typed_semantic_transition_proposals(
                manual_hd9b_projections=hd9b_sources,
                ambient_gr2_receipts=ambient_gr2_receipts,
            )
        )
        hd9d = validate_supervised_semantic_state_predicate_proposals(
            project_supervised_semantic_state_predicate_proposals([hd9c])
        )
        hd9e = validate_supervised_semantic_state_pair_recurrence_evidence(
            project_supervised_semantic_state_pair_recurrence_evidence([hd9d])
        )
        hd9f = validate_supervised_semantic_precondition_effect_signature_proposals(
            project_supervised_semantic_precondition_effect_signature_proposals([hd9e])
        )
        hd9g = validate_supervised_transition_support_semantic_effect_correspondence_evidence(
            project_supervised_transition_support_semantic_effect_correspondence_evidence([hd9f])
        )
        hd9h = validate_supervised_correspondence_contrast_counterevidence(
            project_supervised_correspondence_contrast_counterevidence([hd9g])
        )
        hd9i = validate_supervised_semantic_capability_boundary_hypotheses(
            project_supervised_semantic_capability_boundary_hypotheses([hd9h])
        )
        hd10a = validate_human_demonstration_capability_candidate_proposals(
            project_human_demonstration_capability_candidate_proposals([hd9i])
        )
        hd10b = validate_human_demonstration_capability_candidate_admission_assessment(
            assess_human_demonstration_capability_candidate_admission_readiness([hd10a])
        )
        return {
            STAGE_HD9C: hd9c,
            STAGE_HD9D: hd9d,
            STAGE_HD9E: hd9e,
            STAGE_HD9F: hd9f,
            STAGE_HD9G: hd9g,
            STAGE_HD9H: hd9h,
            STAGE_HD9I: hd9i,
            STAGE_HD10A: hd10a,
            STAGE_HD10B: hd10b,
        }

    @staticmethod
    def _snapshot_summary(
        *,
        source_set_hash: str,
        source_receipts: list[dict[str, Any]],
        unique_hd9b_sources: list[dict[str, Any]],
        ambient_receipts: list[dict[str, Any]],
        unique_ambient_receipts: list[dict[str, Any]],
        stage_refs: Mapping[str, Mapping[str, Any]],
        hd10b: Mapping[str, Any],
        created_at_ms: int,
        completed_at_ms: int,
    ) -> dict[str, Any]:
        source_request_ids = sorted(str(item["request_id"]) for item in source_receipts)
        source_receipt_hashes = sorted(str(item["receipt_hash"]) for item in source_receipts)
        unique_projection_hashes = sorted(
            str(item["projection_hash"]) for item in unique_hd9b_sources
        )
        ambient_request_ids = sorted(str(item["request_id"]) for item in ambient_receipts)
        ambient_receipt_hashes = sorted(str(item["receipt_hash"]) for item in ambient_receipts)
        unique_ambient_receipt_hashes = sorted(
            str(item["receipt_hash"]) for item in unique_ambient_receipts
        )
        return {
            "schema": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SNAPSHOT_SCHEMA,
            "contract": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT,
            "source_set_hash": source_set_hash,
            "state": STATE_READY,
            "created_at_ms": int(created_at_ms),
            "completed_at_ms": int(completed_at_ms),
            "source_grounding_request_ids": source_request_ids,
            "source_grounding_receipt_hashes": source_receipt_hashes,
            "source_grounding_receipt_count": len(source_receipts),
            "unique_hd9b_projection_hashes": unique_projection_hashes,
            "unique_hd9b_projection_count": len(unique_projection_hashes),
            "duplicate_exact_hd9b_receipt_count": len(source_receipts) - len(unique_projection_hashes),
            "source_ambient_grounding_request_ids": ambient_request_ids,
            "source_ambient_grounding_receipt_hashes": ambient_receipt_hashes,
            "source_ambient_grounding_receipt_count": len(ambient_receipts),
            "unique_ambient_gr2_receipt_hashes": unique_ambient_receipt_hashes,
            "unique_ambient_gr2_receipt_count": len(unique_ambient_receipt_hashes),
            "duplicate_exact_ambient_receipt_count": len(ambient_receipts) - len(unique_ambient_receipt_hashes),
            "source_evidence_receipt_count": len(source_receipts) + len(ambient_receipts),
            "source_kind_counts": {
                "manual_hd9b": len(unique_projection_hashes),
                "ambient_gr2": len(unique_ambient_receipt_hashes),
            },
            "ambient_learning_lifecycle_extension_contract": AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT,
            "ambient_provenance_preserved": True,
            "ambient_evidence_rewritten_as_human_demonstration": False,
            "stage_artifacts": {key: deepcopy(dict(stage_refs[key])) for key in STAGES},
            "hd10a_capability_candidate_proposal_count": int(
                hd10b.get("source_hd10a_projections", [{}])[0].get(
                    "capability_candidate_proposal_count", 0
                )
            ),
            "hd10b_candidate_assessment_count": int(
                hd10b.get("capability_candidate_admission_assessment_count", 0)
            ),
            "hd10b_admission_ready_count": int(hd10b.get("admission_ready_count", 0)),
            "deterministic_derivation_only": True,
            "hd10c_authoritative_grounding_performed": False,
            "hd10d_canonical_execution_evidence_bound": False,
            "hd10e_admission_performed": False,
            "learned_behavior_library_mutated": False,
            "learned_capability_registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "input_observed": False,
            "input_dispatched": False,
            "model_inference_performed": False,
        }

    def _replace_or_append_snapshot_locked(
        self,
        state: dict[str, Any],
        snapshot: Mapping[str, Any],
    ) -> None:
        source_set_hash = str(snapshot.get("source_set_hash", ""))
        items = [
            deepcopy(dict(item))
            for item in state.get("snapshots", [])
            if str(item.get("source_set_hash", "")) != source_set_hash
        ]
        items.append(deepcopy(dict(snapshot)))
        items.sort(
            key=lambda item: (
                int(item.get("completed_at_ms", item.get("created_at_ms", 0))),
                str(item.get("source_set_hash", "")),
            )
        )
        if len(items) > self._max_snapshot_history:
            items = items[-self._max_snapshot_history :]
        state["snapshots"] = items

    @observe_background_work('resident_learned_capability_lifecycle.ResidentLearnedCapabilityLifecycleService.process_pending_once', counter='')
    def process_pending_once(self) -> dict[str, Any]:
        manual_status = self._grounding_review_ingress.status()
        manual_revision = int(manual_status.get("revision", 0))
        ambient_status = (
            self._ambient_grounding_review_bridge.status()
            if self._ambient_grounding_review_bridge is not None
            else {"revision": 0}
        )
        ambient_revision = int(ambient_status.get("revision", 0))
        source_revisions = (manual_revision, ambient_revision)
        if self._last_polled_grounding_revision == source_revisions:
            with self._lock:
                state = self._load_state()
            return {
                "discovered_completed_receipt_count": int(state.get("observed_completed_receipt_count", 0)),
                "unique_hd9b_projection_count": int(state.get("observed_unique_hd9b_projection_count", 0)),
                "discovered_completed_ambient_receipt_count": int(state.get("observed_completed_ambient_receipt_count", 0)),
                "unique_ambient_gr2_receipt_count": int(state.get("observed_unique_ambient_receipt_count", 0)),
                "projection_performed": False,
                "grounding_revision_unchanged": True,
                "state": str(state.get("latest_snapshot_state", STATE_EMPTY)),
                "source_set_hash": str(state.get("latest_source_set_hash", "") or ""),
            }

        completed = self._grounding_review_ingress.completed_receipts(limit=MAX_COMPLETED_RECEIPTS)
        source_receipts_raw = completed.get("completed_receipts", [])
        if not isinstance(source_receipts_raw, list):
            raise ResidentLearnedCapabilityLifecycleError("HD12A_GROUNDING_COMPLETED_RECEIPTS_INVALID")
        source_receipts: list[dict[str, Any]] = []
        unique_by_hd9b_hash: dict[str, dict[str, Any]] = {}
        for raw in source_receipts_raw:
            if not isinstance(raw, Mapping):
                raise ResidentLearnedCapabilityLifecycleError("HD12A_GROUNDING_RECEIPT_OBJECT_REQUIRED")
            receipt = deepcopy(dict(raw))
            if receipt.get("schema") != GROUNDING_REVIEW_RECEIPT_SCHEMA:
                continue
            projection = receipt.get("hd9b_projection")
            if not isinstance(projection, Mapping):
                raise ResidentLearnedCapabilityLifecycleError("HD12A_HD9B_PROJECTION_REQUIRED")
            validated_hd9b = deepcopy(dict(projection))
            projection_hash = str(validated_hd9b.get("projection_hash", "") or "")
            if not projection_hash.startswith("sha256:") or len(projection_hash) != 71:
                raise ResidentLearnedCapabilityLifecycleError("HD12A_HD9B_PROJECTION_HASH_INVALID")
            source_receipts.append(receipt)
            unique_by_hd9b_hash.setdefault(projection_hash, validated_hd9b)

        ambient_receipts_raw: list[Any] = []
        if self._ambient_grounding_review_bridge is not None:
            ambient_completed = self._ambient_grounding_review_bridge.completed_receipts(
                limit=MAX_COMPLETED_RECEIPTS
            )
            ambient_receipts_raw = ambient_completed.get("completed_receipts", [])
            if not isinstance(ambient_receipts_raw, list):
                raise ResidentLearnedCapabilityLifecycleError("AL2_AMBIENT_COMPLETED_RECEIPTS_INVALID")
        ambient_receipts: list[dict[str, Any]] = []
        unique_by_ambient_hash: dict[str, dict[str, Any]] = {}
        for raw in ambient_receipts_raw:
            if not isinstance(raw, Mapping):
                raise ResidentLearnedCapabilityLifecycleError("AL2_AMBIENT_RECEIPT_OBJECT_REQUIRED")
            receipt = deepcopy(dict(raw))
            if receipt.get("schema") != AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA:
                continue
            receipt_hash = str(receipt.get("receipt_hash", "") or "")
            if not receipt_hash.startswith("sha256:") or len(receipt_hash) != 71:
                raise ResidentLearnedCapabilityLifecycleError("AL2_AMBIENT_RECEIPT_HASH_INVALID")
            ambient_receipts.append(receipt)
            unique_by_ambient_hash.setdefault(receipt_hash, receipt)

        unique_hashes = sorted(unique_by_hd9b_hash)
        unique_hd9b_sources = [unique_by_hd9b_hash[key] for key in unique_hashes]
        ambient_hashes = sorted(unique_by_ambient_hash)
        unique_ambient_receipts = [unique_by_ambient_hash[key] for key in ambient_hashes]
        duplicate_count = len(source_receipts) - len(unique_hd9b_sources)
        ambient_duplicate_count = len(ambient_receipts) - len(unique_ambient_receipts)
        total_unique_source_count = len(unique_hd9b_sources) + len(unique_ambient_receipts)

        def update_observation_counts(state: dict[str, Any]) -> None:
            state["observed_completed_receipt_count"] = len(source_receipts)
            state["observed_unique_hd9b_projection_count"] = len(unique_hd9b_sources)
            state["duplicate_exact_hd9b_receipt_count"] = duplicate_count
            state["observed_completed_ambient_receipt_count"] = len(ambient_receipts)
            state["observed_unique_ambient_receipt_count"] = len(unique_ambient_receipts)
            state["duplicate_exact_ambient_receipt_count"] = ambient_duplicate_count

        with self._lock:
            state = self._load_state()
            observations_changed = (
                int(state.get("observed_completed_receipt_count", 0)) != len(source_receipts)
                or int(state.get("observed_unique_hd9b_projection_count", 0)) != len(unique_hd9b_sources)
                or int(state.get("duplicate_exact_hd9b_receipt_count", 0)) != duplicate_count
                or int(state.get("observed_completed_ambient_receipt_count", 0)) != len(ambient_receipts)
                or int(state.get("observed_unique_ambient_receipt_count", 0)) != len(unique_ambient_receipts)
                or int(state.get("duplicate_exact_ambient_receipt_count", 0)) != ambient_duplicate_count
            )
            update_observation_counts(state)
            if not total_unique_source_count:
                lifecycle_changed = (
                    str(state.get("latest_snapshot_state", STATE_EMPTY)) != STATE_EMPTY
                    or bool(str(state.get("last_error", "") or ""))
                )
                state["latest_snapshot_state"] = STATE_EMPTY
                state["last_error"] = ""
                if observations_changed or lifecycle_changed:
                    state["revision"] = int(state.get("revision", 0)) + 1
                    self._write_state(state)
                self._last_polled_grounding_revision = source_revisions
                return {
                    "discovered_completed_receipt_count": len(source_receipts),
                    "unique_hd9b_projection_count": 0,
                    "discovered_completed_ambient_receipt_count": len(ambient_receipts),
                    "unique_ambient_gr2_receipt_count": 0,
                    "projection_performed": False,
                    "grounding_revision_unchanged": False,
                    "state": STATE_EMPTY,
                }

        source_set_hash = _source_set_hash_with_ambient(unique_hashes, ambient_hashes)
        if total_unique_source_count > int(HD9C_MAX_SOURCES):
            now = int(self._now_ms())
            blocked = {
                "schema": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SNAPSHOT_SCHEMA,
                "contract": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT,
                "source_set_hash": source_set_hash,
                "state": STATE_SOURCE_LIMIT_BLOCKED,
                "created_at_ms": now,
                "completed_at_ms": 0,
                "source_grounding_receipt_count": len(source_receipts),
                "unique_hd9b_projection_count": len(unique_hd9b_sources),
                "source_ambient_grounding_receipt_count": len(ambient_receipts),
                "unique_ambient_gr2_receipt_count": len(unique_ambient_receipts),
                "unique_source_count": total_unique_source_count,
                "maximum_unique_source_count": int(HD9C_MAX_SOURCES),
                "ambient_learning_lifecycle_extension_contract": AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT,
                "error": "HD12A_HD9C_SOURCE_LIMIT_EXCEEDED",
                "runner_invoked": False,
                "input_dispatched": False,
            }
            with self._lock:
                state = self._load_state()
                existing_blocked = next((item for item in state.get("snapshots", []) if str(item.get("source_set_hash", "")) == source_set_hash and str(item.get("state", "")) == STATE_SOURCE_LIMIT_BLOCKED), None)
                changed = (
                    existing_blocked is None
                    or str(state.get("latest_source_set_hash", "") or "") != source_set_hash
                    or str(state.get("latest_snapshot_state", "")) != STATE_SOURCE_LIMIT_BLOCKED
                    or str(state.get("last_error", "") or "") != blocked["error"]
                    or observations_changed
                )
                if existing_blocked is None:
                    self._replace_or_append_snapshot_locked(state, blocked)
                state["latest_source_set_hash"] = source_set_hash
                state["latest_snapshot_state"] = STATE_SOURCE_LIMIT_BLOCKED
                state["last_error"] = blocked["error"]
                update_observation_counts(state)
                if changed:
                    state["revision"] = int(state.get("revision", 0)) + 1
                    self._write_state(state)
            self._last_polled_grounding_revision = source_revisions
            return {
                "discovered_completed_receipt_count": len(source_receipts),
                "unique_hd9b_projection_count": len(unique_hd9b_sources),
                "discovered_completed_ambient_receipt_count": len(ambient_receipts),
                "unique_ambient_gr2_receipt_count": len(unique_ambient_receipts),
                "projection_performed": False,
                "grounding_revision_unchanged": False,
                "state": STATE_SOURCE_LIMIT_BLOCKED,
                "source_set_hash": source_set_hash,
            }

        with self._lock:
            state = self._load_state()
            existing_any = next((deepcopy(dict(item)) for item in state.get("snapshots", []) if str(item.get("source_set_hash", "")) == source_set_hash), None)
        if existing_any is not None and str(existing_any.get("state", "")) == STATE_READY:
            self.projection(STAGE_HD10B, source_set_hash=source_set_hash)
            with self._lock:
                state = self._load_state()
                changed = (
                    str(state.get("latest_source_set_hash", "") or "") != source_set_hash
                    or str(state.get("latest_snapshot_state", "")) != STATE_READY
                    or bool(str(state.get("last_error", "") or ""))
                    or observations_changed
                )
                state["latest_source_set_hash"] = source_set_hash
                state["latest_snapshot_state"] = STATE_READY
                state["last_error"] = ""
                update_observation_counts(state)
                if changed:
                    state["revision"] = int(state.get("revision", 0)) + 1
                    self._write_state(state)
            self._last_polled_grounding_revision = source_revisions
            return {
                "discovered_completed_receipt_count": len(source_receipts),
                "unique_hd9b_projection_count": len(unique_hd9b_sources),
                "discovered_completed_ambient_receipt_count": len(ambient_receipts),
                "unique_ambient_gr2_receipt_count": len(unique_ambient_receipts),
                "projection_performed": False,
                "grounding_revision_unchanged": False,
                "restart_safe_snapshot_reused": True,
                "state": STATE_READY,
                "source_set_hash": source_set_hash,
            }
        if existing_any is not None and str(existing_any.get("state", "")) in {STATE_FAILED, STATE_SOURCE_LIMIT_BLOCKED}:
            self._last_polled_grounding_revision = source_revisions
            return {
                "discovered_completed_receipt_count": len(source_receipts),
                "unique_hd9b_projection_count": len(unique_hd9b_sources),
                "discovered_completed_ambient_receipt_count": len(ambient_receipts),
                "unique_ambient_gr2_receipt_count": len(unique_ambient_receipts),
                "projection_performed": False,
                "grounding_revision_unchanged": False,
                "restart_safe_snapshot_reused": False,
                "state": str(existing_any.get("state", "")),
                "source_set_hash": source_set_hash,
                "blocked_or_failed_snapshot_requires_source_change": True,
            }

        created_at_ms = int(self._now_ms())
        try:
            projections = self._derive(unique_hd9b_sources, unique_ambient_receipts)
            stage_refs: dict[str, dict[str, Any]] = {}
            for stage in STAGES:
                stage_refs[stage] = self._persist_stage(
                    source_set_hash=source_set_hash,
                    stage=stage,
                    projection=projections[stage],
                )
            completed_at_ms = int(self._now_ms())
            snapshot = self._snapshot_summary(
                source_set_hash=source_set_hash,
                source_receipts=source_receipts,
                unique_hd9b_sources=unique_hd9b_sources,
                ambient_receipts=ambient_receipts,
                unique_ambient_receipts=unique_ambient_receipts,
                stage_refs=stage_refs,
                hd10b=projections[STAGE_HD10B],
                created_at_ms=created_at_ms,
                completed_at_ms=completed_at_ms,
            )
            with self._lock:
                state = self._load_state()
                self._replace_or_append_snapshot_locked(state, snapshot)
                state["latest_source_set_hash"] = source_set_hash
                state["latest_snapshot_state"] = STATE_READY
                state["last_error"] = ""
                update_observation_counts(state)
                state["revision"] = int(state.get("revision", 0)) + 1
                self._write_state(state)
            self._last_polled_grounding_revision = source_revisions
            return {
                "discovered_completed_receipt_count": len(source_receipts),
                "unique_hd9b_projection_count": len(unique_hd9b_sources),
                "duplicate_exact_hd9b_receipt_count": duplicate_count,
                "discovered_completed_ambient_receipt_count": len(ambient_receipts),
                "unique_ambient_gr2_receipt_count": len(unique_ambient_receipts),
                "duplicate_exact_ambient_receipt_count": ambient_duplicate_count,
                "projection_performed": True,
                "grounding_revision_unchanged": False,
                "restart_safe_snapshot_reused": False,
                "state": STATE_READY,
                "source_set_hash": source_set_hash,
                "hd10a_capability_candidate_proposal_count": int(snapshot["hd10a_capability_candidate_proposal_count"]),
                "hd10b_candidate_assessment_count": int(snapshot["hd10b_candidate_assessment_count"]),
            }
        except Exception as exc:
            failed_at_ms = int(self._now_ms())
            failed = {
                "schema": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SNAPSHOT_SCHEMA,
                "contract": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT,
                "source_set_hash": source_set_hash,
                "state": STATE_FAILED,
                "created_at_ms": created_at_ms,
                "completed_at_ms": 0,
                "failed_at_ms": failed_at_ms,
                "source_grounding_receipt_count": len(source_receipts),
                "unique_hd9b_projection_count": len(unique_hd9b_sources),
                "source_ambient_grounding_receipt_count": len(ambient_receipts),
                "unique_ambient_gr2_receipt_count": len(unique_ambient_receipts),
                "ambient_learning_lifecycle_extension_contract": AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT,
                "error": f"{type(exc).__name__}:{exc}",
                "runner_invoked": False,
                "input_dispatched": False,
            }
            with self._lock:
                state = self._load_state()
                self._replace_or_append_snapshot_locked(state, failed)
                state["latest_source_set_hash"] = source_set_hash
                state["latest_snapshot_state"] = STATE_FAILED
                state["last_error"] = failed["error"]
                update_observation_counts(state)
                state["revision"] = int(state.get("revision", 0)) + 1
                self._write_state(state)
            self._last_polled_grounding_revision = source_revisions
            raise

    def latest_snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            latest_hash = str(state.get("latest_source_set_hash", "") or "")
            if not latest_hash:
                return {}
            item = next(
                (
                    deepcopy(dict(entry))
                    for entry in reversed(state.get("snapshots", []))
                    if str(entry.get("source_set_hash", "")) == latest_hash
                ),
                None,
            )
            return item or {}

    def latest_snapshot_for_grounding_request(self, request_id: str) -> dict[str, Any]:
        """Return the newest durable lifecycle snapshot containing one GR1 request.

        Source sets are cumulative, so the same completed grounding request may
        appear in more than one later snapshot.  This read-only helper makes that
        fact explicit rather than pretending the first/latest global snapshot is
        exact identity.
        """

        identity = str(request_id or "").strip()
        if not identity:
            raise ResidentLearnedCapabilityLifecycleError(
                "HD12A_GROUNDING_REQUEST_ID_REQUIRED"
            )
        with self._lock:
            state = self._load_state()
            matches = [
                deepcopy(dict(item))
                for item in state.get("snapshots", [])
                if identity
                in {
                    str(value or "")
                    for value in list(item.get("source_grounding_request_ids", []) or [])
                }
            ]
        matches.sort(
            key=lambda item: (
                int(item.get("completed_at_ms", 0) or 0),
                int(item.get("created_at_ms", 0) or 0),
                str(item.get("source_set_hash", "") or ""),
            ),
            reverse=True,
        )
        return {
            "request_id": identity,
            "found": bool(matches),
            "matching_snapshot_count": len(matches),
            "latest_snapshot": matches[0] if matches else {},
            "source_set_hashes": [
                str(item.get("source_set_hash", "") or "") for item in matches
            ],
            "read_only": True,
            "cumulative_source_sets_possible": True,
            "semantic_truth_authority": False,
            "capability_promotion_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }


    def projection(
        self,
        stage: str,
        *,
        source_set_hash: str | None = None,
    ) -> dict[str, Any]:
        stage = str(stage or "").lower()
        if stage not in STAGES:
            raise ResidentLearnedCapabilityLifecycleError("HD12A_STAGE_UNSUPPORTED")
        with self._lock:
            state = self._load_state()
            resolved_hash = str(source_set_hash or state.get("latest_source_set_hash", "") or "")
            if not resolved_hash:
                raise ResidentLearnedCapabilityLifecycleError("HD12A_SNAPSHOT_NOT_AVAILABLE")
            snapshot = next(
                (
                    deepcopy(dict(item))
                    for item in reversed(state.get("snapshots", []))
                    if str(item.get("source_set_hash", "")) == resolved_hash
                ),
                None,
            )
        if snapshot is None or snapshot.get("state") != STATE_READY:
            raise ResidentLearnedCapabilityLifecycleError("HD12A_READY_SNAPSHOT_NOT_AVAILABLE")
        stage_ref = snapshot.get("stage_artifacts", {}).get(stage)
        if not isinstance(stage_ref, Mapping):
            raise ResidentLearnedCapabilityLifecycleError("HD12A_STAGE_ARTIFACT_REFERENCE_MISSING")
        path = Path(str(stage_ref.get("artifact_path", "") or "")).expanduser().resolve(strict=False)
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise ResidentLearnedCapabilityLifecycleError("HD12A_STAGE_ARTIFACT_PATH_ESCAPE") from exc
        payload = _read_json(path, code=f"HD12A_STAGE_READ_FAILED:{stage}")
        validated = _stage_validator(stage)(payload)
        if str(validated.get("projection_hash", "")) != str(stage_ref.get("projection_hash", "")):
            raise ResidentLearnedCapabilityLifecycleError("HD12A_STAGE_ARTIFACT_HASH_MISMATCH")
        return validated

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            snapshots = list(state.get("snapshots", []))
        counts = {key: 0 for key in SNAPSHOT_STATES}
        for item in snapshots:
            value = str(item.get("state", ""))
            if value in counts:
                counts[value] += 1
        latest = self.latest_snapshot()
        return {
            "schema": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SCHEMA,
            "contract": RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT,
            "running": bool(self._thread is not None and self._thread.is_alive()),
            "revision": int(state.get("revision", 0)),
            "latest_source_set_hash": str(state.get("latest_source_set_hash", "") or ""),
            "latest_snapshot_state": str(state.get("latest_snapshot_state", STATE_EMPTY)),
            "observed_completed_receipt_count": int(state.get("observed_completed_receipt_count", 0)),
            "observed_unique_hd9b_projection_count": int(state.get("observed_unique_hd9b_projection_count", 0)),
            "duplicate_exact_hd9b_receipt_count": int(state.get("duplicate_exact_hd9b_receipt_count", 0)),
            "observed_completed_ambient_receipt_count": int(state.get("observed_completed_ambient_receipt_count", 0)),
            "observed_unique_ambient_receipt_count": int(state.get("observed_unique_ambient_receipt_count", 0)),
            "duplicate_exact_ambient_receipt_count": int(state.get("duplicate_exact_ambient_receipt_count", 0)),
            "snapshot_count": len(snapshots),
            "ready_snapshot_count": counts[STATE_READY],
            "failed_snapshot_count": counts[STATE_FAILED],
            "source_limit_blocked_snapshot_count": counts[STATE_SOURCE_LIMIT_BLOCKED],
            "latest_hd10a_capability_candidate_proposal_count": int(
                latest.get("hd10a_capability_candidate_proposal_count", 0)
            ),
            "latest_hd10b_candidate_assessment_count": int(
                latest.get("hd10b_candidate_assessment_count", 0)
            ),
            "last_error": str(state.get("last_error", "") or ""),
            "product_owned_hd9b_to_hd10b_lifecycle": True,
            "ambient_gr2_to_hd10b_lifecycle": self._ambient_grounding_review_bridge is not None,
            "source_aware_grounding_lifecycle": True,
            "ambient_learning_lifecycle_extension_contract": AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT,
            "ambient_provenance_preserved": True,
            "ambient_evidence_rewritten_as_human_demonstration": False,
            "completed_grounding_receipts_are_durable_sources": True,
            "deterministic_derivation_stages_automatic": True,
            "exact_duplicate_hd9b_can_fake_independence": False,
            "restart_safe_reconciliation": True,
            "hd10c_authoritative_grounding_performed": False,
            "hd10d_canonical_execution_evidence_bound": False,
            "hd10e_admission_performed": False,
            "learned_behavior_library_mutated": False,
            "learned_capability_registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "model_authority": False,
        }


__all__ = [
    "DEFAULT_POLL_INTERVAL_MS",
    "AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT",
    "RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT",
    "RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SCHEMA",
    "RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_SNAPSHOT_SCHEMA",
    "ResidentLearnedCapabilityLifecycleError",
    "ResidentLearnedCapabilityLifecycleService",
    "STATE_EMPTY",
    "STATE_FAILED",
    "STATE_READY",
    "STATE_SOURCE_LIMIT_BLOCKED",
    "STAGE_HD9C",
    "STAGE_HD9D",
    "STAGE_HD9E",
    "STAGE_HD9F",
    "STAGE_HD9G",
    "STAGE_HD9H",
    "STAGE_HD9I",
    "STAGE_HD10A",
    "STAGE_HD10B",
]
