from __future__ import annotations

"""DR4 durable human review/correction workflow for machine-authored realization drafts.

The service owns review workflow/provenance only.  A DR3 machine-authored normal
Saved Blueprint is registered with an immutable machine snapshot.  The user may
open that same normal Blueprint in Blueprint Studio, edit/save/reopen it through
the ordinary authoring surface, then explicitly approve or reject it here.

Approval validates and compile-previews the *current* Saved Blueprint, records an
immutable reviewed snapshot plus correction provenance, and stamps review metadata
into the normal Blueprint.  Rejection preserves evidence without deleting the
file or mutating capability/admission truth.  Neither decision executes, arms
verification, constructs RuntimePlan, invokes Runner, owns Capture/Input, or
mutates Registry/Capability state.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import threading
import time
import uuid
from typing import Any, Callable, Mapping

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_authoring_contract import (
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.nodes import NodeRegistry


RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_SCHEMA = (
    "resident_demonstration_realization_review_state_v0_1"
)
RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_RECORD_SCHEMA = (
    "resident_demonstration_realization_review_record_v0_1"
)
RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_STAMP_SCHEMA = (
    "demonstration_realization_human_review_v0_1"
)
RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT = (
    "durable_human_review_over_normal_dr3_saved_blueprint_immutable_machine_and_reviewed_snapshots_"
    "explicit_approve_or_reject_exact_correction_provenance_standard_validation_compile_on_approval_"
    "reject_preserves_evidence_no_capability_truth_or_verification_runtimeplan_runner_capture_input_registry_"
    "or_admission_authority_v0_1"
)
RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_SCHEMA = (
    "demonstration_realization_verification_handoff_v0_1"
)
RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_CONTRACT = (
    "approved_dr4_normal_saved_blueprint_exact_final_hash_and_grounding_lineage_readonly_handoff_"
    "to_existing_hd12b_verification_only_no_arm_execution_admission_registry_or_capability_truth_authority_v0_1"
)

REVIEW_PENDING = "PENDING_REVIEW"
REVIEW_APPROVED = "APPROVED"
REVIEW_REJECTED = "REJECTED"
REVIEW_DECISION_APPROVE = "approve"
REVIEW_DECISION_REJECT = "reject"
REVIEW_DECISIONS = {REVIEW_DECISION_APPROVE, REVIEW_DECISION_REJECT}
STATE_FILENAME = "state.json"
MAX_RECORDS = 4096


class ResidentDemonstrationRealizationReviewError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _sha256_payload(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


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
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ResidentDemonstrationRealizationReviewError(code) from exc
    if not isinstance(value, Mapping):
        raise ResidentDemonstrationRealizationReviewError(code)
    return dict(value)


def _text(value: Any, *, code: str, allow_empty: bool = False, max_length: int = 4096) -> str:
    if not isinstance(value, str):
        raise ResidentDemonstrationRealizationReviewError(code)
    text = value.strip()
    if (not allow_empty and not text) or len(text) > max_length:
        raise ResidentDemonstrationRealizationReviewError(code)
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in text):
        raise ResidentDemonstrationRealizationReviewError(code)
    return text


def _object_map(rows: Any, *, key: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not isinstance(rows, list):
        return result
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        identity = str(raw.get(key, "") or "").strip()
        if identity:
            result[identity] = deepcopy(dict(raw))
    return result


def _changed_ids(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]) -> list[str]:
    return sorted(
        identity
        for identity in set(before) & set(after)
        if _canonical_json(before[identity]) != _canonical_json(after[identity])
    )


def _correction_summary(machine: Mapping[str, Any], reviewed: Mapping[str, Any]) -> dict[str, Any]:
    """Produce a bounded summary while snapshots retain the exact before/after content."""

    machine_nodes = _object_map(machine.get("nodes"), key="id")
    reviewed_nodes = _object_map(reviewed.get("nodes"), key="id")
    machine_edges = _object_map(machine.get("edges"), key="id")
    reviewed_edges = _object_map(reviewed.get("edges"), key="id")
    machine_resources = _object_map(machine.get("resources"), key="id")
    reviewed_resources = _object_map(reviewed.get("resources"), key="id")

    ignored_meta = {"demonstration_realization_review"}
    machine_meta = {
        key: deepcopy(value)
        for key, value in dict(machine.get("meta", {}) or {}).items()
        if key not in ignored_meta
    }
    reviewed_meta = {
        key: deepcopy(value)
        for key, value in dict(reviewed.get("meta", {}) or {}).items()
        if key not in ignored_meta
    }

    summary = {
        "nodes_added": sorted(set(reviewed_nodes) - set(machine_nodes)),
        "nodes_removed": sorted(set(machine_nodes) - set(reviewed_nodes)),
        "nodes_changed": _changed_ids(machine_nodes, reviewed_nodes),
        "edges_added": sorted(set(reviewed_edges) - set(machine_edges)),
        "edges_removed": sorted(set(machine_edges) - set(reviewed_edges)),
        "edges_changed": _changed_ids(machine_edges, reviewed_edges),
        "resources_added": sorted(set(reviewed_resources) - set(machine_resources)),
        "resources_removed": sorted(set(machine_resources) - set(reviewed_resources)),
        "resources_changed": _changed_ids(machine_resources, reviewed_resources),
        "project_name_changed": machine.get("name") != reviewed.get("name"),
        "entry_node_changed": machine.get("entry_node") != reviewed.get("entry_node"),
        "meta_changed": _canonical_json(machine_meta) != _canonical_json(reviewed_meta),
        "exact_corrections_preserved_by_snapshots": True,
        "coordinate_or_parameter_semantics_inferred_by_review_service": False,
    }
    summary["corrections_detected"] = any(
        bool(value)
        for key, value in summary.items()
        if key
        not in {
            "exact_corrections_preserved_by_snapshots",
            "coordinate_or_parameter_semantics_inferred_by_review_service",
            "corrections_detected",
        }
    )
    return summary


@dataclass(frozen=True, slots=True)
class DemonstrationRealizationReviewRegistration:
    review_id: str
    target_path: str
    machine_blueprint_sha256: str
    machine_snapshot_path: str
    source_candidate_id: str
    source_fragment_id: str
    source_evidence_refs: tuple[str, ...]
    status: str = REVIEW_PENDING

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_RECORD_SCHEMA,
            "contract": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT,
            "review_id": self.review_id,
            "target_path": self.target_path,
            "machine_blueprint_sha256": self.machine_blueprint_sha256,
            "machine_snapshot_path": self.machine_snapshot_path,
            "source_candidate_id": self.source_candidate_id,
            "source_fragment_id": self.source_fragment_id,
            "source_evidence_refs": list(self.source_evidence_refs),
            "status": self.status,
            "human_review_required": True,
            "review_decision": "",
            "corrections_detected": False,
            "automatic_execution": False,
            "verification_armed": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "execution_authority": False,
            "registry_mutated": False,
            "capability_truth_mutated": False,
            "admission_performed": False,
        }


class ResidentDemonstrationRealizationReviewService:
    def __init__(
        self,
        root: str | Path,
        *,
        node_registry: NodeRegistry,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        if not isinstance(node_registry, NodeRegistry):
            raise ResidentDemonstrationRealizationReviewError("DR4_NODE_REGISTRY_REQUIRED")
        self.root = Path(root).expanduser().resolve(strict=False)
        self.state_path = self.root / STATE_FILENAME
        self.artifacts_root = self.root / "reviews"
        self._registry = node_registry
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.artifacts_root.mkdir(parents=True, exist_ok=True)
        if not self.state_path.exists():
            self._write_state(
                {
                    "schema": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_SCHEMA,
                    "contract": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT,
                    "revision": 0,
                    "records": [],
                    "latest_review_id": "",
                    "last_error": "",
                }
            )
        else:
            self._validate_state(self._load_state())

    def _load_state(self) -> dict[str, Any]:
        state = _read_json(self.state_path, code="DR4_STATE_READ_FAILED")
        if state.get("schema") != RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_SCHEMA:
            raise ResidentDemonstrationRealizationReviewError("DR4_STATE_SCHEMA_UNSUPPORTED")
        if state.get("contract") != RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT:
            raise ResidentDemonstrationRealizationReviewError("DR4_STATE_CONTRACT_UNSUPPORTED")
        records = state.get("records")
        if not isinstance(records, list) or len(records) > MAX_RECORDS:
            raise ResidentDemonstrationRealizationReviewError("DR4_STATE_RECORDS_INVALID")
        return state

    def _write_state(self, state: Mapping[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    def _validate_state(self, state: Mapping[str, Any]) -> None:
        seen: set[str] = set()
        for raw in list(state.get("records", []) or []):
            if not isinstance(raw, Mapping):
                raise ResidentDemonstrationRealizationReviewError("DR4_STATE_RECORD_INVALID")
            record = dict(raw)
            review_id = _text(record.get("review_id"), code="DR4_REVIEW_ID_INVALID")
            if review_id in seen:
                raise ResidentDemonstrationRealizationReviewError("DR4_REVIEW_ID_DUPLICATE")
            seen.add(review_id)
            machine_snapshot = Path(
                _text(record.get("machine_snapshot_path"), code="DR4_MACHINE_SNAPSHOT_PATH_INVALID")
            )
            if not machine_snapshot.is_file():
                raise ResidentDemonstrationRealizationReviewError("DR4_MACHINE_SNAPSHOT_MISSING")
            if _file_sha256(machine_snapshot) != str(record.get("machine_blueprint_sha256", "")):
                raise ResidentDemonstrationRealizationReviewError("DR4_MACHINE_SNAPSHOT_HASH_MISMATCH")
            status = str(record.get("status", ""))
            if status not in {REVIEW_PENDING, REVIEW_APPROVED, REVIEW_REJECTED}:
                raise ResidentDemonstrationRealizationReviewError("DR4_REVIEW_STATUS_INVALID")
            if status == REVIEW_APPROVED:
                reviewed_snapshot = Path(
                    _text(record.get("reviewed_snapshot_path"), code="DR4_REVIEWED_SNAPSHOT_PATH_INVALID")
                )
                if not reviewed_snapshot.is_file():
                    raise ResidentDemonstrationRealizationReviewError("DR4_REVIEWED_SNAPSHOT_MISSING")
                if _file_sha256(reviewed_snapshot) != str(record.get("final_blueprint_sha256", "")):
                    raise ResidentDemonstrationRealizationReviewError("DR4_REVIEWED_SNAPSHOT_HASH_MISMATCH")
            elif status == REVIEW_REJECTED and str(record.get("reviewed_snapshot_path", "") or "").strip():
                rejected_snapshot = Path(str(record.get("reviewed_snapshot_path")))
                if not rejected_snapshot.is_file():
                    raise ResidentDemonstrationRealizationReviewError("DR4_REJECTED_SNAPSHOT_MISSING")
                if _file_sha256(rejected_snapshot) != str(record.get("human_content_sha256", "")):
                    raise ResidentDemonstrationRealizationReviewError("DR4_REJECTED_SNAPSHOT_HASH_MISMATCH")

    @staticmethod
    def _dr3_meta(project_payload: Mapping[str, Any]) -> dict[str, Any]:
        meta = project_payload.get("meta")
        if not isinstance(meta, Mapping):
            raise ResidentDemonstrationRealizationReviewError("DR4_DR3_META_REQUIRED")
        dr3 = meta.get("demonstration_realization_draft")
        if not isinstance(dr3, Mapping):
            raise ResidentDemonstrationRealizationReviewError("DR4_DR3_META_REQUIRED")
        payload = dict(dr3)
        if payload.get("human_review_required") is not True:
            raise ResidentDemonstrationRealizationReviewError("DR4_HUMAN_REVIEW_FLAG_REQUIRED")
        return payload

    def _validate_and_compile(self, path: Path) -> tuple[Any, dict[str, Any], Any]:
        try:
            project = load_blueprint_v2(path)
        except Exception as exc:
            raise ResidentDemonstrationRealizationReviewError("DR4_BLUEPRINT_LOAD_FAILED") from exc
        validation = validate_blueprint_authoring_document(project, self._registry, source_path=path)
        if not validation.ok:
            raise ResidentDemonstrationRealizationReviewError(
                "DR4_STANDARD_VALIDATION_FAILED:" + "; ".join(validation.errors[:20])
            )
        try:
            preview = compile_blueprint_authoring_preview(project, self._registry, source_path=path)
        except Exception as exc:
            raise ResidentDemonstrationRealizationReviewError("DR4_STANDARD_COMPILE_FAILED") from exc
        return project, project.to_dict(), preview

    def register_machine_draft(
        self,
        *,
        target_path: str | Path,
        source_set_hash: str,
        resolution_id: str,
    ) -> dict[str, Any]:
        target = Path(target_path).expanduser().resolve(strict=True)
        source_set = _text(source_set_hash, code="DR4_SOURCE_SET_HASH_REQUIRED")
        resolution = _text(resolution_id, code="DR4_RESOLUTION_ID_REQUIRED")
        _project, payload, _preview = self._validate_and_compile(target)
        dr3 = self._dr3_meta(payload)
        machine_sha = _file_sha256(target)
        identity = {
            "target_path": target.as_posix(),
            "machine_blueprint_sha256": machine_sha,
            "source_candidate_id": str(dr3.get("source_candidate_id", "")),
            "source_fragment_id": str(dr3.get("source_fragment_id", "")),
            "contract": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT,
        }
        review_id = "dr4.review." + _sha256_payload(identity)[7:39]
        artifact_root = self.artifacts_root / review_id
        machine_snapshot = artifact_root / "machine.blueprint_v2.json"

        with self._lock:
            state = self._load_state()
            for raw in state["records"]:
                if isinstance(raw, Mapping) and str(raw.get("review_id", "")) == review_id:
                    existing = dict(raw)
                    if (
                        str(existing.get("target_path", "")) != target.as_posix()
                        or str(existing.get("machine_blueprint_sha256", "")) != machine_sha
                    ):
                        raise ResidentDemonstrationRealizationReviewError("DR4_REVIEW_ID_COLLISION")
                    return deepcopy(existing)
            artifact_root.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(target, machine_snapshot)
            if _file_sha256(machine_snapshot) != machine_sha:
                raise ResidentDemonstrationRealizationReviewError("DR4_MACHINE_SNAPSHOT_WRITE_MISMATCH")
            registration = DemonstrationRealizationReviewRegistration(
                review_id=review_id,
                target_path=target.as_posix(),
                machine_blueprint_sha256=machine_sha,
                machine_snapshot_path=machine_snapshot.as_posix(),
                source_candidate_id=_text(
                    str(dr3.get("source_candidate_id", "")), code="DR4_SOURCE_CANDIDATE_ID_REQUIRED"
                ),
                source_fragment_id=_text(
                    str(dr3.get("source_fragment_id", "")), code="DR4_SOURCE_FRAGMENT_ID_REQUIRED"
                ),
                source_evidence_refs=tuple(
                    sorted({str(item) for item in list(dr3.get("source_evidence_refs", []) or []) if str(item).strip()})
                ),
            ).to_dict()
            registration.update(
                {
                    "source_set_hash": source_set,
                    "source_capability_candidate_grounding_resolution_id": resolution,
                    "registered_at_ms": int(self._now_ms()),
                    "human_notes": "",
                    "human_content_sha256": "",
                    "reviewed_snapshot_path": "",
                    "final_blueprint_sha256": "",
                    "correction_summary": {},
                }
            )
            state["records"].append(registration)
            state["revision"] = int(state.get("revision", 0) or 0) + 1
            state["latest_review_id"] = review_id
            state["last_error"] = ""
            self._write_state(state)
            return deepcopy(registration)

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            records = [deepcopy(dict(item)) for item in state["records"] if isinstance(item, Mapping)]
            return {
                "schema": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_SCHEMA,
                "contract": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT,
                "ok": True,
                "revision": int(state.get("revision", 0) or 0),
                "record_count": len(records),
                "pending_count": sum(1 for item in records if item.get("status") == REVIEW_PENDING),
                "approved_count": sum(1 for item in records if item.get("status") == REVIEW_APPROVED),
                "rejected_count": sum(1 for item in records if item.get("status") == REVIEW_REJECTED),
                "latest_review_id": str(state.get("latest_review_id", "") or ""),
                "records": records,
                "automatic_execution": False,
                "verification_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "capture_authority": False,
                "input_authority": False,
                "registry_mutation_authority": False,
                "capability_truth_authority": False,
                "admission_authority": False,
            }

    def pending(self) -> dict[str, Any]:
        status = self.status()
        pending = [item for item in status["records"] if item.get("status") == REVIEW_PENDING]
        return {
            **{key: value for key, value in status.items() if key != "records"},
            "records": pending,
            "record_count": len(pending),
            "pending_count": len(pending),
        }

    def approved_verification_handoff(self, *, review_id: str) -> dict[str, Any]:
        """Return an integrity-pinned read-only handoff for the existing HD12B arm path.

        DR4 remains review/provenance authority only.  This method does not arm
        verification.  It proves that the exact normal Saved Blueprint currently
        on disk is the same artifact explicitly approved by the human reviewer and
        exposes the already-existing HD10C source-set/resolution lineage needed by
        HD12B.  Any post-approval edit fails closed and requires a new review.
        """

        identity = _text(review_id, code="DR5_REVIEW_ID_REQUIRED")
        with self._lock:
            state = self._load_state()
            matches = [
                dict(raw)
                for raw in state["records"]
                if isinstance(raw, Mapping) and str(raw.get("review_id", "")) == identity
            ]
            if len(matches) != 1:
                raise ResidentDemonstrationRealizationReviewError("DR5_REVIEW_NOT_FOUND")
            record = matches[0]
            if record.get("status") != REVIEW_APPROVED or record.get("review_decision") != REVIEW_DECISION_APPROVE:
                raise ResidentDemonstrationRealizationReviewError("DR5_REVIEW_NOT_APPROVED")

            target = Path(_text(record.get("target_path"), code="DR5_TARGET_PATH_INVALID"))
            reviewed_snapshot = Path(
                _text(record.get("reviewed_snapshot_path"), code="DR5_REVIEWED_SNAPSHOT_PATH_INVALID")
            )
            expected_sha = _text(
                record.get("final_blueprint_sha256"), code="DR5_FINAL_BLUEPRINT_SHA256_REQUIRED"
            )
            if not target.is_file():
                raise ResidentDemonstrationRealizationReviewError("DR5_REVIEW_TARGET_MISSING")
            if not reviewed_snapshot.is_file():
                raise ResidentDemonstrationRealizationReviewError("DR5_REVIEWED_SNAPSHOT_MISSING")
            if _file_sha256(reviewed_snapshot) != expected_sha:
                raise ResidentDemonstrationRealizationReviewError("DR5_REVIEWED_SNAPSHOT_HASH_MISMATCH")
            if _file_sha256(target) != expected_sha:
                raise ResidentDemonstrationRealizationReviewError(
                    "DR5_APPROVED_BLUEPRINT_CHANGED_AFTER_REVIEW"
                )

            project, payload, _preview = self._validate_and_compile(target)
            stamp = dict(project.meta.get("demonstration_realization_review", {}) or {})
            if (
                stamp.get("schema") != RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_STAMP_SCHEMA
                or stamp.get("review_id") != identity
                or stamp.get("decision") != REVIEW_DECISION_APPROVE
            ):
                raise ResidentDemonstrationRealizationReviewError("DR5_APPROVED_REVIEW_STAMP_MISMATCH")
            dr3 = self._dr3_meta(payload)
            if str(dr3.get("source_candidate_id", "")) != str(record.get("source_candidate_id", "")):
                raise ResidentDemonstrationRealizationReviewError("DR5_SOURCE_CANDIDATE_ID_MISMATCH")
            if str(dr3.get("source_fragment_id", "")) != str(record.get("source_fragment_id", "")):
                raise ResidentDemonstrationRealizationReviewError("DR5_SOURCE_FRAGMENT_ID_MISMATCH")

            return {
                "schema": RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_SCHEMA,
                "contract": RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_CONTRACT,
                "ok": True,
                "review_id": identity,
                "review_status": REVIEW_APPROVED,
                "target_path": target.as_posix(),
                "reviewed_snapshot_path": reviewed_snapshot.as_posix(),
                "final_blueprint_sha256": expected_sha,
                "source_set_hash": _text(
                    record.get("source_set_hash"), code="DR5_SOURCE_SET_HASH_REQUIRED"
                ),
                "source_capability_candidate_grounding_resolution_id": _text(
                    record.get("source_capability_candidate_grounding_resolution_id"),
                    code="DR5_GROUNDING_RESOLUTION_ID_REQUIRED",
                ),
                "source_candidate_id": str(record.get("source_candidate_id", "")),
                "source_fragment_id": str(record.get("source_fragment_id", "")),
                "source_evidence_refs": list(record.get("source_evidence_refs", []) or []),
                "corrections_detected": bool(record.get("corrections_detected", False)),
                "human_reviewed": True,
                "normal_saved_blueprint": True,
                "verification_armed": False,
                "automatic_run_submission": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "capture_authority": False,
                "input_authority": False,
                "registry_mutation_authority": False,
                "capability_truth_authority": False,
                "admission_authority": False,
            }

    def submit_review(
        self,
        *,
        review_id: str,
        decision: str,
        human_notes: str = "",
    ) -> dict[str, Any]:
        identity = _text(review_id, code="DR4_REVIEW_ID_REQUIRED")
        normalized_decision = _text(decision, code="DR4_REVIEW_DECISION_REQUIRED").lower()
        if normalized_decision not in REVIEW_DECISIONS:
            raise ResidentDemonstrationRealizationReviewError("DR4_REVIEW_DECISION_UNSUPPORTED")
        notes = _text(human_notes, code="DR4_HUMAN_NOTES_INVALID", allow_empty=True, max_length=8192)

        with self._lock:
            state = self._load_state()
            matches = [
                (index, dict(raw))
                for index, raw in enumerate(state["records"])
                if isinstance(raw, Mapping) and str(raw.get("review_id", "")) == identity
            ]
            if len(matches) != 1:
                raise ResidentDemonstrationRealizationReviewError("DR4_REVIEW_NOT_FOUND")
            index, record = matches[0]
            if record.get("status") != REVIEW_PENDING:
                raise ResidentDemonstrationRealizationReviewError("DR4_REVIEW_ALREADY_DECIDED")
            target = Path(_text(record.get("target_path"), code="DR4_TARGET_PATH_INVALID"))
            machine_snapshot = Path(
                _text(record.get("machine_snapshot_path"), code="DR4_MACHINE_SNAPSHOT_PATH_INVALID")
            )
            machine_payload = _read_json(machine_snapshot, code="DR4_MACHINE_SNAPSHOT_READ_FAILED")
            machine_sha = _file_sha256(machine_snapshot)
            if machine_sha != str(record.get("machine_blueprint_sha256", "")):
                raise ResidentDemonstrationRealizationReviewError("DR4_MACHINE_SNAPSHOT_HASH_MISMATCH")

            reviewed_at_ms = int(self._now_ms())
            if normalized_decision == REVIEW_DECISION_REJECT:
                current_sha = _file_sha256(target) if target.is_file() else ""
                rejected_snapshot_path = ""
                if target.is_file():
                    artifact_root = self.artifacts_root / identity
                    artifact_root.mkdir(parents=True, exist_ok=True)
                    rejected_snapshot = artifact_root / "rejected.current_snapshot"
                    shutil.copyfile(target, rejected_snapshot)
                    if _file_sha256(rejected_snapshot) != current_sha:
                        raise ResidentDemonstrationRealizationReviewError(
                            "DR4_REJECTED_SNAPSHOT_WRITE_MISMATCH"
                        )
                    rejected_snapshot_path = rejected_snapshot.as_posix()
                record.update(
                    {
                        "status": REVIEW_REJECTED,
                        "review_decision": REVIEW_DECISION_REJECT,
                        "reviewed_at_ms": reviewed_at_ms,
                        "human_notes": notes,
                        "human_content_sha256": current_sha,
                        "correction_summary": {},
                        "corrections_detected": bool(current_sha and current_sha != machine_sha),
                        "reviewed_snapshot_path": rejected_snapshot_path,
                        "final_blueprint_sha256": "",
                        "reviewed_blueprint_validated": False,
                        "capability_truth_mutated": False,
                        "verification_armed": False,
                        "admission_performed": False,
                    }
                )
                state["records"][index] = record
                state["revision"] = int(state.get("revision", 0) or 0) + 1
                state["latest_review_id"] = identity
                self._write_state(state)
                return deepcopy(record)

            if not target.is_file():
                raise ResidentDemonstrationRealizationReviewError("DR4_REVIEW_TARGET_MISSING")
            project, reviewed_payload, preview = self._validate_and_compile(target)
            reviewed_dr3 = self._dr3_meta(reviewed_payload)
            machine_dr3 = self._dr3_meta(machine_payload)
            for field in ("source_candidate_id", "source_fragment_id", "environment_contract_id"):
                if str(reviewed_dr3.get(field, "")) != str(machine_dr3.get(field, "")):
                    raise ResidentDemonstrationRealizationReviewError(
                        f"DR4_SOURCE_IDENTITY_MISMATCH:{field}"
                    )

            human_content_sha = _file_sha256(target)
            summary = _correction_summary(machine_payload, reviewed_payload)
            project.meta = dict(project.meta or {})
            project.meta["demonstration_realization_review"] = {
                "schema": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_STAMP_SCHEMA,
                "contract": RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT,
                "review_id": identity,
                "decision": REVIEW_DECISION_APPROVE,
                "reviewed_at_ms": reviewed_at_ms,
                "human_notes": notes,
                "machine_blueprint_sha256": machine_sha,
                "human_content_sha256": human_content_sha,
                "correction_summary": deepcopy(summary),
                "source_candidate_id": str(record.get("source_candidate_id", "")),
                "source_fragment_id": str(record.get("source_fragment_id", "")),
                "source_evidence_refs": list(record.get("source_evidence_refs", []) or []),
                "human_review_is_execution_authority": False,
                "automatic_execution": False,
                "verification_armed": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "input_authority": False,
                "registry_mutated": False,
                "capability_truth_mutated": False,
                "admission_performed": False,
            }
            save_blueprint_v2(project, target)
            final_project, _final_payload, final_preview = self._validate_and_compile(target)
            final_review = dict(final_project.meta.get("demonstration_realization_review", {}) or {})
            if final_review.get("review_id") != identity or final_review.get("decision") != REVIEW_DECISION_APPROVE:
                raise ResidentDemonstrationRealizationReviewError("DR4_REVIEW_STAMP_REOPEN_MISMATCH")

            final_sha = _file_sha256(target)
            artifact_root = self.artifacts_root / identity
            reviewed_snapshot = artifact_root / "approved.blueprint_v2.json"
            shutil.copyfile(target, reviewed_snapshot)
            if _file_sha256(reviewed_snapshot) != final_sha:
                raise ResidentDemonstrationRealizationReviewError("DR4_REVIEWED_SNAPSHOT_WRITE_MISMATCH")

            record.update(
                {
                    "status": REVIEW_APPROVED,
                    "review_decision": REVIEW_DECISION_APPROVE,
                    "reviewed_at_ms": reviewed_at_ms,
                    "human_notes": notes,
                    "human_content_sha256": human_content_sha,
                    "correction_summary": deepcopy(summary),
                    "corrections_detected": bool(summary.get("corrections_detected", False)),
                    "reviewed_snapshot_path": reviewed_snapshot.as_posix(),
                    "final_blueprint_sha256": final_sha,
                    "reviewed_blueprint_validated": True,
                    "standard_validation_ok": True,
                    "standard_compile_preview_ok": True,
                    "compile_preview_runtime_node_count": len(final_preview.nodes),
                    "compile_preview_runtime_edge_count": len(final_preview.edges),
                    "capability_truth_mutated": False,
                    "verification_armed": False,
                    "admission_performed": False,
                }
            )
            state["records"][index] = record
            state["revision"] = int(state.get("revision", 0) or 0) + 1
            state["latest_review_id"] = identity
            state["last_error"] = ""
            self._write_state(state)
            return deepcopy(record)


__all__ = [
    "RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_SCHEMA",
    "RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_RECORD_SCHEMA",
    "RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_STAMP_SCHEMA",
    "RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT",
    "RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_SCHEMA",
    "RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_CONTRACT",
    "REVIEW_PENDING",
    "REVIEW_APPROVED",
    "REVIEW_REJECTED",
    "REVIEW_DECISION_APPROVE",
    "REVIEW_DECISION_REJECT",
    "ResidentDemonstrationRealizationReviewError",
    "ResidentDemonstrationRealizationReviewService",
]
