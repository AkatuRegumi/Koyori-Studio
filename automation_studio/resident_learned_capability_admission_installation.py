from __future__ import annotations

"""Resident-owned explicit HD10E admission and durable Library installation.

HD12C closes the final product-owned Human Demonstration learning lifecycle edge.
It consumes an exact, already-verified HD10D projection from the HD12B service,
accepts only an explicit human or approved-project-policy admission decision, reuses
the sealed HD10E materializer, then reuses the sealed HD11A Library ingestion path.

This service does not synchronize or mutate LearnedCapabilityRegistry/SemanticIndex,
does not author/compile/execute Blueprints, and has no RuntimePlan/Runner/Capture/
FrameLease/input/model authority.  Registry/SemanticIndex remain derived caches and
refresh through their existing normal query path after Library membership changes.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from automation_studio.human_demonstration_capability_candidate_admission_materialization import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_CONTRACT,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA,
    admit_and_materialize_human_demonstration_capability_candidates,
    validate_human_demonstration_capability_candidate_admission_decision,
    validate_human_demonstration_capability_candidate_admission_materialization,
)
from automation_studio.human_demonstration_capability_candidate_evidence_binding import (
    validate_human_demonstration_capability_candidate_verified_evidence_binding,
)
from automation_studio.human_demonstration_learned_capability_library_ingestion import (
    ingest_human_demonstration_learned_capability_library_membership,
    validate_human_demonstration_learned_capability_library_ingestion,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.resident_learned_capability_grounding_verification import (
    ResidentLearnedCapabilityGroundingVerificationError,
    ResidentLearnedCapabilityGroundingVerificationService,
)


RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_SCHEMA = (
    "resident_learned_capability_admission_installation_state_v0_1"
)
RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT = (
    "resident_owned_hd12c_exact_hd10d_source_bound_explicit_hd10e_human_or_approved_project_policy_"
    "admission_existing_lc1_manifest_materialization_existing_hd11a_exact_byte_learnedbehaviorlibrary_"
    "membership_installation_restart_safe_idempotent_terminal_decision_per_exact_binding_no_direct_"
    "registry_or_semantic_index_sync_no_blueprint_authoring_runtimeplan_runner_capture_input_or_model_"
    "authority_v0_1"
)

STATE_FILENAME = "learned_capability_admission_installation_state_v1.json"
MAX_ADMISSIONS = 4096
MAX_PENDING_TRANSACTIONS = 128
MAX_EVIDENCE_REFS = 256

TX_PHASE_DECISION_DURABLE = "DECISION_DURABLE"
TX_PHASE_HD10E_DURABLE = "HD10E_DURABLE"
TX_PHASE_LIBRARY_OBSERVED = "LIBRARY_OBSERVED"
TX_PHASE_HD11A_DURABLE = "HD11A_DURABLE"


class ResidentLearnedCapabilityAdmissionInstallationError(RuntimeError):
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


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _stable_text(value: Any, *, code: str) -> str:
    if not isinstance(value, str):
        raise ResidentLearnedCapabilityAdmissionInstallationError(code)
    text = value.strip()
    if not text or len(text) > 4096 or any(ord(ch) < 32 for ch in text):
        raise ResidentLearnedCapabilityAdmissionInstallationError(code)
    return text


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
        raise ResidentLearnedCapabilityAdmissionInstallationError(code) from exc
    if not isinstance(payload, Mapping):
        raise ResidentLearnedCapabilityAdmissionInstallationError(code)
    return dict(payload)


def _safe_digest(value: str, *, code: str) -> str:
    text = _stable_text(value, code=code)
    if not text.startswith("sha256:") or len(text) != 71:
        raise ResidentLearnedCapabilityAdmissionInstallationError(code)
    digest = text[7:]
    if any(ch not in "0123456789abcdef" for ch in digest):
        raise ResidentLearnedCapabilityAdmissionInstallationError(code)
    return digest


def _admission_identity(source_hash: str, binding_id: str) -> str:
    return "hd12c.admission." + _sha256(
        {
            "source_hd10d_projection_hash": source_hash,
            "source_binding_id": binding_id,
            "contract": RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT,
        }
    )[7:39]


class ResidentLearnedCapabilityAdmissionInstallationService:
    def __init__(
        self,
        root: str | Path,
        *,
        grounding_verification: ResidentLearnedCapabilityGroundingVerificationService,
        project_root: str | Path,
        library_root: str | Path,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.state_path = self.root / STATE_FILENAME
        self.artifacts_root = self.root / "admissions"
        self._grounding_verification = grounding_verification
        self._project_root = Path(project_root).expanduser().resolve(strict=False)
        self._library_root = Path(library_root).expanduser().resolve(strict=False)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.artifacts_root.mkdir(parents=True, exist_ok=True)
        if not self.state_path.exists():
            self._write_state(
                {
                    "schema": RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_SCHEMA,
                    "contract": RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT,
                    "revision": 0,
                    "admissions": [],
                    "pending_transactions": [],
                    "latest_admission_id": "",
                    "last_error": "",
                }
            )
        else:
            self._validate_durable_state(self._load_state())
        self._recover_pending_transactions_best_effort()

    def _load_state(self) -> dict[str, Any]:
        state = _read_json(self.state_path, code="HD12C_STATE_READ_FAILED")
        if state.get("schema") != RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_SCHEMA:
            raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_STATE_SCHEMA_UNSUPPORTED")
        if state.get("contract") != RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT:
            raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_STATE_CONTRACT_UNSUPPORTED")
        if not isinstance(state.get("admissions"), list):
            raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_STATE_ADMISSIONS_INVALID")
        if len(state["admissions"]) > MAX_ADMISSIONS:
            raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_ADMISSION_LIMIT_EXCEEDED")
        state.setdefault("pending_transactions", [])
        if not isinstance(state.get("pending_transactions"), list):
            raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_PENDING_TRANSACTIONS_INVALID")
        if len(state["pending_transactions"]) > MAX_PENDING_TRANSACTIONS:
            raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_PENDING_TRANSACTION_LIMIT_EXCEEDED")
        return state

    def _write_state(self, state: Mapping[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    def _entry_artifact_root(self, admission_id: str) -> Path:
        return self.artifacts_root / admission_id

    def _validate_durable_state(self, state: Mapping[str, Any]) -> None:
        seen: set[str] = set()
        for raw in list(state.get("admissions", []) or []):
            entry = dict(raw)
            admission_id = _stable_text(entry.get("admission_id"), code="HD12C_ADMISSION_ID_INVALID")
            if admission_id in seen:
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_DUPLICATE_ADMISSION_ID")
            seen.add(admission_id)
            decision_path = Path(_stable_text(entry.get("decision_packet_path"), code="HD12C_DECISION_PATH_INVALID"))
            hd10e_path = Path(_stable_text(entry.get("hd10e_projection_path"), code="HD12C_HD10E_PATH_INVALID"))
            hd11a_path = Path(_stable_text(entry.get("hd11a_projection_path"), code="HD12C_HD11A_PATH_INVALID"))
            decision = validate_human_demonstration_capability_candidate_admission_decision(
                _read_json(decision_path, code="HD12C_DECISION_READ_FAILED")
            )
            hd10e = validate_human_demonstration_capability_candidate_admission_materialization(
                _read_json(hd10e_path, code="HD12C_HD10E_READ_FAILED")
            )
            hd11a = validate_human_demonstration_learned_capability_library_ingestion(
                _read_json(hd11a_path, code="HD12C_HD11A_READ_FAILED")
            )
            if str(decision.get("admission_decision_packet_hash", "")) != str(entry.get("decision_packet_hash", "")):
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_DECISION_HASH_MISMATCH")
            if str(hd10e.get("projection_hash", "")) != str(entry.get("hd10e_projection_hash", "")):
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_HD10E_HASH_MISMATCH")
            if str(hd11a.get("projection_hash", "")) != str(entry.get("hd11a_projection_hash", "")):
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_HD11A_HASH_MISMATCH")
            if _file_sha256(decision_path) != str(entry.get("decision_file_sha256", "")):
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_DECISION_FILE_HASH_MISMATCH")
            if _file_sha256(hd10e_path) != str(entry.get("hd10e_file_sha256", "")):
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_HD10E_FILE_HASH_MISMATCH")
            if _file_sha256(hd11a_path) != str(entry.get("hd11a_file_sha256", "")):
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_HD11A_FILE_HASH_MISMATCH")

    def _current_hd10d(self, source_set_hash: str) -> dict[str, Any]:
        projection = self._grounding_verification.projection("hd10d", source_set_hash=source_set_hash)
        return validate_human_demonstration_capability_candidate_verified_evidence_binding(projection)

    @staticmethod
    def _binding(hd10d: Mapping[str, Any], binding_id: str) -> dict[str, Any]:
        matches = [
            dict(item)
            for item in list(hd10d.get("capability_candidate_verified_evidence_bindings", []) or [])
            if str(item.get("capability_candidate_verified_evidence_binding_id", "")) == binding_id
        ]
        if len(matches) != 1:
            raise ResidentLearnedCapabilityAdmissionInstallationError(
                "HD12C_SOURCE_BINDING_REQUIRED_OR_AMBIGUOUS"
            )
        return matches[0]

    @staticmethod
    def _decision_equivalent(existing: Mapping[str, Any], requested: Mapping[str, Any]) -> bool:
        keys = (
            "source_hd10d_projection_hash",
            "source_capability_candidate_verified_evidence_binding_id",
            "decision",
            "authority_kind",
            "authority_reference",
            "evidence_refs",
            "policy_id",
            "policy_revision_or_hash",
            "note",
        )
        return all(existing.get(key) == requested.get(key) for key in keys)

    @staticmethod
    def _pending_transaction_match(
        state: Mapping[str, Any], source_hash: str, binding_id: str
    ) -> dict[str, Any] | None:
        matches = [
            dict(item)
            for item in list(state.get("pending_transactions", []) or [])
            if str(item.get("source_hd10d_projection_hash", "")) == str(source_hash)
            and str(item.get("source_binding_id", "")) == str(binding_id)
        ]
        if len(matches) > 1:
            raise ResidentLearnedCapabilityAdmissionInstallationError(
                "HD12C_DUPLICATE_PENDING_TRANSACTION"
            )
        return matches[0] if matches else None

    def _replace_pending_transaction(
        self, state: dict[str, Any], transaction: Mapping[str, Any]
    ) -> None:
        transaction_id = str(transaction.get("transaction_id", "") or "")
        pending = list(state.get("pending_transactions", []) or [])
        replaced = False
        for index, raw in enumerate(pending):
            if str(raw.get("transaction_id", "") or "") == transaction_id:
                pending[index] = deepcopy(dict(transaction))
                replaced = True
                break
        if not replaced:
            pending.append(deepcopy(dict(transaction)))
        pending.sort(key=lambda item: str(item.get("transaction_id", "")))
        state["pending_transactions"] = pending
        self._write_state(state)

    def _build_terminal_entry(
        self,
        *,
        transaction: Mapping[str, Any],
        normalized: Mapping[str, Any],
        hd10e: Mapping[str, Any],
        hd11a: Mapping[str, Any],
    ) -> dict[str, Any]:
        binding_id = str(transaction["source_binding_id"])
        matching_records = [
            item
            for item in list(hd10e.get("capability_candidate_admission_records", []) or [])
            if str(item.get("source_capability_candidate_verified_evidence_binding_id", ""))
            == binding_id
        ]
        if len(matching_records) != 1:
            raise ResidentLearnedCapabilityAdmissionInstallationError(
                "HD12C_HD10E_TARGET_RECORD_MISSING"
            )
        target_record = dict(matching_records[0])
        approved = bool(target_record.get("capability_candidate_admitted", False))
        library_records = [
            item
            for item in list(hd11a.get("library_membership_records", []) or [])
            if str(item.get("source_hd10e_admission_record_id", ""))
            == str(target_record.get("capability_candidate_admission_record_id", ""))
        ]
        installed = bool(
            approved
            and len(library_records) == 1
            and library_records[0].get("library_membership_registered")
        )
        if approved and not installed:
            raise ResidentLearnedCapabilityAdmissionInstallationError(
                "HD12C_APPROVED_MANIFEST_NOT_INSTALLED_IN_LIBRARY"
            )
        if not approved and any(
            bool(item.get("library_membership_registered")) for item in library_records
        ):
            raise ResidentLearnedCapabilityAdmissionInstallationError(
                "HD12C_REJECTED_CANDIDATE_MUST_NOT_INSTALL_LIBRARY_MEMBERSHIP"
            )

        decision_path = Path(str(transaction["decision_packet_path"]))
        hd10e_path = Path(str(transaction["hd10e_projection_path"]))
        hd11a_path = Path(str(transaction["hd11a_projection_path"]))
        return {
            "admission_id": str(transaction["admission_id"]),
            "source_set_hash": str(transaction["source_set_hash"]),
            "source_hd10d_projection_hash": str(transaction["source_hd10d_projection_hash"]),
            "source_binding_id": binding_id,
            "decision": str(target_record.get("admission_decision", "")),
            "authority_kind": str(target_record.get("admission_authority_kind", "")),
            "authority_reference": str(target_record.get("admission_authority_reference", "")),
            "decision_packet_id": str(normalized.get("admission_decision_packet_id", "")),
            "decision_packet_hash": str(normalized.get("admission_decision_packet_hash", "")),
            "decision_packet_path": str(decision_path),
            "decision_file_sha256": _file_sha256(decision_path),
            "hd10e_projection_hash": str(hd10e["projection_hash"]),
            "hd10e_projection_path": str(hd10e_path),
            "hd10e_file_sha256": _file_sha256(hd10e_path),
            "hd11a_projection_hash": str(hd11a["projection_hash"]),
            "hd11a_projection_path": str(hd11a_path),
            "hd11a_file_sha256": _file_sha256(hd11a_path),
            "capability_candidate_admitted": approved,
            "learned_capability_manifest_materialized": bool(
                target_record.get("learned_capability_manifest_materialized", False)
            ),
            "capability_id": str(
                (target_record.get("learned_capability_manifest", {}) or {}).get(
                    "capability_id", ""
                )
            ),
            "learned_capability_revision": str(
                target_record.get("learned_capability_revision", "")
            ),
            "library_membership_installed": installed,
            "library_revision_after": int(hd11a.get("library_revision_after", 0) or 0),
            "created_at_ms": int(transaction.get("created_at_ms", self._now_ms()) or 0),
            "registry_direct_mutation": False,
            "semantic_index_direct_mutation": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "model_authority": False,
        }

    def _resume_pending_transaction(
        self,
        state: dict[str, Any],
        transaction: Mapping[str, Any],
        hd10d: Mapping[str, Any],
        *,
        resumed: bool,
    ) -> dict[str, Any]:
        tx = deepcopy(dict(transaction))
        source_hash = str(tx.get("source_hd10d_projection_hash", ""))
        if str(hd10d.get("projection_hash", "")) != source_hash:
            raise ResidentLearnedCapabilityAdmissionInstallationError(
                "HD12C_PENDING_TRANSACTION_SOURCE_DRIFT"
            )
        binding_id = str(tx.get("source_binding_id", ""))
        self._binding(hd10d, binding_id)
        decision_path = Path(str(tx.get("decision_packet_path", "")))
        decision_payload = _read_json(decision_path, code="HD12C_DECISION_READ_FAILED")
        normalized = validate_human_demonstration_capability_candidate_admission_decision(
            decision_payload
        )
        if str(normalized.get("admission_decision_packet_hash", "")) != str(
            tx.get("decision_packet_hash", "")
        ):
            raise ResidentLearnedCapabilityAdmissionInstallationError(
                "HD12C_PENDING_DECISION_HASH_MISMATCH"
            )

        artifact_root = self._entry_artifact_root(str(tx["admission_id"]))
        hd10e_path = Path(str(tx.get("hd10e_projection_path", artifact_root / "hd10e_projection.json")))
        tx["hd10e_projection_path"] = str(hd10e_path)
        if hd10e_path.exists():
            hd10e = validate_human_demonstration_capability_candidate_admission_materialization(
                _read_json(hd10e_path, code="HD12C_HD10E_READ_FAILED")
            )
        else:
            hd10e = admit_and_materialize_human_demonstration_capability_candidates(
                [dict(hd10d)],
                [dict(decision_payload)],
                project_root=self._project_root,
                artifact_root=artifact_root / "hd10e",
            )
            hd10e = validate_human_demonstration_capability_candidate_admission_materialization(
                hd10e
            )
            _atomic_write_json(hd10e_path, hd10e)
        tx["hd10e_projection_hash"] = str(hd10e["projection_hash"])
        tx["phase"] = TX_PHASE_HD10E_DURABLE
        tx["updated_at_ms"] = int(self._now_ms())
        self._replace_pending_transaction(state, tx)
        state = self._load_state()

        hd11a_path = Path(str(tx.get("hd11a_projection_path", artifact_root / "hd11a_library_ingestion.json")))
        tx["hd11a_projection_path"] = str(hd11a_path)
        if hd11a_path.exists():
            hd11a = validate_human_demonstration_learned_capability_library_ingestion(
                _read_json(hd11a_path, code="HD12C_HD11A_READ_FAILED")
            )
        else:
            hd11a = ingest_human_demonstration_learned_capability_library_membership(
                [hd10e],
                project_root=self._project_root,
                artifact_roots=[artifact_root / "hd10e"],
                library_root=self._library_root,
            )
            hd11a = validate_human_demonstration_learned_capability_library_ingestion(hd11a)
            tx["phase"] = TX_PHASE_LIBRARY_OBSERVED
            tx["library_revision_after"] = int(hd11a.get("library_revision_after", 0) or 0)
            tx["updated_at_ms"] = int(self._now_ms())
            self._replace_pending_transaction(state, tx)
            state = self._load_state()
            _atomic_write_json(hd11a_path, hd11a)
        tx["hd11a_projection_hash"] = str(hd11a["projection_hash"])
        tx["phase"] = TX_PHASE_HD11A_DURABLE
        tx["updated_at_ms"] = int(self._now_ms())
        self._replace_pending_transaction(state, tx)
        state = self._load_state()

        entry = self._build_terminal_entry(
            transaction=tx,
            normalized=normalized,
            hd10e=hd10e,
            hd11a=hd11a,
        )
        existing = next(
            (
                item
                for item in state["admissions"]
                if str(item.get("admission_id", "")) == str(entry["admission_id"])
            ),
            None,
        )
        if existing is None:
            state["admissions"].append(entry)
            state["admissions"].sort(key=lambda item: str(item.get("admission_id", "")))
            state["revision"] = int(state.get("revision", 0)) + 1
        else:
            entry = deepcopy(dict(existing))
        state["pending_transactions"] = [
            item
            for item in list(state.get("pending_transactions", []) or [])
            if str(item.get("transaction_id", "")) != str(tx["transaction_id"])
        ]
        state["latest_admission_id"] = str(entry["admission_id"])
        state["last_error"] = ""
        self._write_state(state)
        return {
            "accepted": True,
            "idempotent": bool(resumed),
            "admission": deepcopy(entry),
            "hd10e_explicit_admission_performed": True,
            "learned_behavior_library_membership_installed": bool(
                entry.get("library_membership_installed", False)
            ),
            "learned_capability_registry_directly_mutated": False,
            "semantic_index_directly_mutated": False,
            "normal_derived_registry_semantic_index_refresh_remains_query_owned": True,
            "blueprint_authored": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "recovered_pending_transaction": bool(resumed),
        }

    def _recover_pending_transactions_best_effort(self) -> None:
        with self._lock:
            while True:
                state = self._load_state()
                pending = list(state.get("pending_transactions", []) or [])
                if not pending:
                    return
                tx = deepcopy(dict(sorted(pending, key=lambda item: str(item.get("transaction_id", "")))[0]))
                try:
                    hd10d = self._current_hd10d(str(tx.get("source_set_hash", "")))
                    self._resume_pending_transaction(state, tx, hd10d, resumed=True)
                except Exception as exc:
                    state = self._load_state()
                    for item in list(state.get("pending_transactions", []) or []):
                        if str(item.get("transaction_id", "")) == str(tx.get("transaction_id", "")):
                            item["recovery_error"] = f"{type(exc).__name__}:{exc}"
                            item["updated_at_ms"] = int(self._now_ms())
                    state["last_error"] = f"HD12C_PENDING_RECOVERY_BLOCKED:{type(exc).__name__}:{exc}"
                    self._write_state(state)
                    return

    def pending_admission(self, *, source_set_hash: str | None = None) -> dict[str, Any]:
        source = str(source_set_hash or "").strip()
        if not source:
            status = self._grounding_verification.status()
            source = str(status.get("latest_source_set_hash", "") or "")
        if not source:
            return {
                "source_set_hash": "",
                "hd10d_projection_hash": "",
                "candidate_count": 0,
                "admission_ready_count": 0,
                "undecided_admission_ready_count": 0,
                "candidates": [],
                "explicit_admission_required": True,
                "automatic_admission": False,
                "lifecycle_ready": False,
                "reason": "NO_SOURCE_SET",
            }
        try:
            hd10d = self._current_hd10d(source)
        except ResidentLearnedCapabilityGroundingVerificationError as exc:
            # HD10D absence is a normal pre-verification lifecycle state, not an
            # admission-service failure.  The product UI must remain usable so the
            # user can bind/arm a Saved Blueprint and create the missing HD10D
            # product evidence through the normal canonical path.  All other HD12B
            # failures (hash mismatch, tamper, read failure, etc.) stay fail-closed.
            if str(exc) != "HD12B_HD10D_NOT_AVAILABLE":
                raise
            return {
                "source_set_hash": source,
                "hd10d_projection_hash": "",
                "candidate_count": 0,
                "admission_ready_count": 0,
                "undecided_admission_ready_count": 0,
                "candidates": [],
                "explicit_admission_required": True,
                "automatic_admission": False,
                "lifecycle_ready": False,
                "reason": "HD10D_NOT_AVAILABLE_YET",
            }
        source_hash = str(hd10d["projection_hash"])
        with self._lock:
            state = self._load_state()
            decided = {
                (str(item.get("source_hd10d_projection_hash", "")), str(item.get("source_binding_id", ""))): item
                for item in state["admissions"]
            }
        candidates: list[dict[str, Any]] = []
        for binding in list(hd10d.get("capability_candidate_verified_evidence_bindings", []) or []):
            binding_id = str(binding.get("capability_candidate_verified_evidence_binding_id", ""))
            prior = decided.get((source_hash, binding_id))
            candidates.append(
                {
                    "source_capability_candidate_verified_evidence_binding_id": binding_id,
                    "source_capability_candidate_grounding_resolution_id": str(
                        binding.get("source_capability_candidate_grounding_resolution_id", "")
                    ),
                    "source_capability_candidate_proposal_id": str(
                        binding.get("source_capability_candidate_proposal_id", "")
                    ),
                    "admission_ready": bool(binding.get("admission_ready", False)),
                    "evidence_scope_complete": bool(binding.get("evidence_scope_complete", False)),
                    # LWX1 consumes exact evidence identity/progress from the existing
                    # HD10D binding.  These are read-only projections, not completion
                    # counters used as identity or mutation triggers.
                    "verified_transition_run_count": int(
                        binding.get("verified_transition_run_count", 0) or 0
                    ),
                    "minimum_causal_run_count": int(
                        binding.get("minimum_causal_run_count", 0) or 0
                    ),
                    "blocking_requirement_ids": list(binding.get("blocking_requirement_ids", []) or []),
                    "review_blocked_candidate": bool(binding.get("review_blocked_candidate", False)),
                    "explicit_admission_decided": prior is not None,
                    "admission_id": str((prior or {}).get("admission_id", "")),
                    "admission_decision": str((prior or {}).get("decision", "")),
                    "library_membership_installed": bool((prior or {}).get("library_membership_installed", False)),
                }
            )
        return {
            "source_set_hash": source,
            "hd10d_projection_hash": source_hash,
            "candidate_count": len(candidates),
            "admission_ready_count": sum(1 for item in candidates if item["admission_ready"]),
            "undecided_admission_ready_count": sum(
                1 for item in candidates if item["admission_ready"] and not item["explicit_admission_decided"]
            ),
            "candidates": candidates,
            "explicit_admission_required": True,
            "automatic_admission": False,
            "lifecycle_ready": True,
            "reason": "HD10D_AVAILABLE",
        }

    def submit_admission(
        self,
        *,
        source_set_hash: str,
        source_hd10d_projection_hash: str,
        source_capability_candidate_verified_evidence_binding_id: str,
        decision: str,
        authority_kind: str,
        authority_reference: str,
        evidence_refs: Sequence[str] = (),
        policy_id: str = "",
        policy_revision_or_hash: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        source_set_hash = _stable_text(source_set_hash, code="HD12C_SOURCE_SET_HASH_INVALID")
        expected_source_hash = _stable_text(
            source_hd10d_projection_hash, code="HD12C_SOURCE_HD10D_HASH_INVALID"
        )
        _safe_digest(expected_source_hash, code="HD12C_SOURCE_HD10D_HASH_INVALID")
        binding_id = _stable_text(
            source_capability_candidate_verified_evidence_binding_id,
            code="HD12C_BINDING_ID_INVALID",
        )
        if not isinstance(evidence_refs, Sequence) or isinstance(evidence_refs, (str, bytes)):
            raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_EVIDENCE_REFS_SEQUENCE_REQUIRED")
        refs = [str(item).strip() for item in evidence_refs if str(item).strip()]
        if len(refs) > MAX_EVIDENCE_REFS or len(refs) != len(set(refs)):
            raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_EVIDENCE_REFS_INVALID")

        with self._lock:
            hd10d = self._current_hd10d(source_set_hash)
            actual_source_hash = str(hd10d["projection_hash"])
            if actual_source_hash != expected_source_hash:
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_HD10D_SOURCE_DRIFT")
            binding = self._binding(hd10d, binding_id)
            if str(decision).strip() == "approve":
                if not bool(binding.get("admission_ready", False)) or not bool(binding.get("evidence_scope_complete", False)):
                    raise ResidentLearnedCapabilityAdmissionInstallationError(
                        "HD12C_APPROVAL_REQUIRES_ADMISSION_READY_VERIFIED_BINDING"
                    )
                if list(binding.get("blocking_requirement_ids", []) or []) or bool(
                    binding.get("review_blocked_candidate", False)
                ):
                    raise ResidentLearnedCapabilityAdmissionInstallationError(
                        "HD12C_APPROVAL_BLOCKED_BY_HD10D"
                    )

            packet: dict[str, Any] = {
                "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_CONTRACT,
                "source_hd10d_projection_hash": actual_source_hash,
                "source_capability_candidate_verified_evidence_binding_id": binding_id,
                "decision": str(decision).strip(),
                "authority_kind": str(authority_kind).strip(),
                "authority_reference": str(authority_reference).strip(),
                "decided_at_ms": int(self._now_ms()),
                "evidence_refs": sorted(refs),
            }
            if str(policy_id).strip():
                packet["policy_id"] = str(policy_id).strip()
            if str(policy_revision_or_hash).strip():
                packet["policy_revision_or_hash"] = str(policy_revision_or_hash).strip()
            if str(note).strip():
                packet["note"] = str(note).strip()
            normalized = validate_human_demonstration_capability_candidate_admission_decision(packet)

            state = self._load_state()
            existing = next(
                (
                    item
                    for item in state["admissions"]
                    if str(item.get("source_hd10d_projection_hash", "")) == actual_source_hash
                    and str(item.get("source_binding_id", "")) == binding_id
                ),
                None,
            )
            if existing is not None:
                existing_packet = validate_human_demonstration_capability_candidate_admission_decision(
                    _read_json(Path(str(existing["decision_packet_path"])), code="HD12C_DECISION_READ_FAILED")
                )
                if not self._decision_equivalent(existing_packet, normalized):
                    raise ResidentLearnedCapabilityAdmissionInstallationError(
                        "HD12C_BINDING_ALREADY_HAS_DIFFERENT_TERMINAL_DECISION"
                    )
                return {
                    "accepted": True,
                    "idempotent": True,
                    "admission": deepcopy(dict(existing)),
                    "hd10e_explicit_admission_performed": True,
                    "learned_behavior_library_membership_installed": bool(
                        existing.get("library_membership_installed", False)
                    ),
                    "learned_capability_registry_directly_mutated": False,
                    "semantic_index_directly_mutated": False,
                }

            pending = self._pending_transaction_match(state, actual_source_hash, binding_id)
            if pending is not None:
                pending_packet = validate_human_demonstration_capability_candidate_admission_decision(
                    _read_json(
                        Path(str(pending.get("decision_packet_path", ""))),
                        code="HD12C_DECISION_READ_FAILED",
                    )
                )
                if not self._decision_equivalent(pending_packet, normalized):
                    raise ResidentLearnedCapabilityAdmissionInstallationError(
                        "HD12C_BINDING_HAS_DIFFERENT_PENDING_DECISION"
                    )
                return self._resume_pending_transaction(
                    state,
                    pending,
                    hd10d,
                    resumed=True,
                )

            if len(state["admissions"]) >= MAX_ADMISSIONS:
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_ADMISSION_LIMIT_EXCEEDED")
            if len(state.get("pending_transactions", []) or []) >= MAX_PENDING_TRANSACTIONS:
                raise ResidentLearnedCapabilityAdmissionInstallationError(
                    "HD12C_PENDING_TRANSACTION_LIMIT_EXCEEDED"
                )

            admission_id = _admission_identity(actual_source_hash, binding_id)
            artifact_root = self._entry_artifact_root(admission_id)
            artifact_root.mkdir(parents=True, exist_ok=True)
            decision_path = artifact_root / "hd10e_admission_decision.json"
            _atomic_write_json(decision_path, packet)

            transaction = {
                "transaction_id": "hd12c.tx." + admission_id,
                "admission_id": admission_id,
                "source_set_hash": source_set_hash,
                "source_hd10d_projection_hash": actual_source_hash,
                "source_binding_id": binding_id,
                "decision_packet_id": str(normalized.get("admission_decision_packet_id", "")),
                "decision_packet_hash": str(normalized.get("admission_decision_packet_hash", "")),
                "decision_packet_path": str(decision_path),
                "decision_file_sha256": _file_sha256(decision_path),
                "hd10e_projection_path": str(artifact_root / "hd10e_projection.json"),
                "hd11a_projection_path": str(artifact_root / "hd11a_library_ingestion.json"),
                "phase": TX_PHASE_DECISION_DURABLE,
                "created_at_ms": int(self._now_ms()),
                "updated_at_ms": int(self._now_ms()),
                "recovery_error": "",
                "explicit_decision_durable": True,
                "automatic_admission": False,
            }
            self._replace_pending_transaction(state, transaction)
            state = self._load_state()
            return self._resume_pending_transaction(
                state,
                transaction,
                hd10d,
                resumed=False,
            )

    def admission_projection(self, admission_id: str) -> dict[str, Any]:
        target = _stable_text(admission_id, code="HD12C_ADMISSION_ID_INVALID")
        with self._lock:
            state = self._load_state()
            entry = next((item for item in state["admissions"] if str(item.get("admission_id", "")) == target), None)
            if entry is None:
                raise ResidentLearnedCapabilityAdmissionInstallationError("HD12C_ADMISSION_NOT_FOUND")
            result = deepcopy(dict(entry))
        result["hd10e_projection"] = validate_human_demonstration_capability_candidate_admission_materialization(
            _read_json(Path(result["hd10e_projection_path"]), code="HD12C_HD10E_READ_FAILED")
        )
        result["hd11a_projection"] = validate_human_demonstration_learned_capability_library_ingestion(
            _read_json(Path(result["hd11a_projection_path"]), code="HD12C_HD11A_READ_FAILED")
        )
        return result

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            admissions = deepcopy(list(state["admissions"]))
        library = LearnedBehaviorLibraryRepository(self._library_root).load()
        library_revision = int((library.state or {}).get("revision", 0) or 0) if library.ok else -1
        return {
            "schema": RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_SCHEMA,
            "contract": RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT,
            "revision": int(state.get("revision", 0)),
            "admission_count": len(admissions),
            "approved_admission_count": sum(1 for item in admissions if item.get("capability_candidate_admitted")),
            "rejected_admission_count": sum(1 for item in admissions if item.get("decision") == "reject"),
            "library_membership_install_count": sum(1 for item in admissions if item.get("library_membership_installed")),
            "latest_admission_id": str(state.get("latest_admission_id", "") or ""),
            "library_revision": library_revision,
            "last_error": str(state.get("last_error", "") or ""),
            "hd10e_explicit_product_ingress": True,
            "hd11a_library_install_product_ingress": True,
            "automatic_admission": False,
            "learned_behavior_library_mutation_authority": True,
            "learned_capability_registry_direct_mutation": False,
            "semantic_index_direct_mutation": False,
            "blueprint_authoring_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "model_authority": False,
        }


__all__ = [
    "RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT",
    "RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_SCHEMA",
    "ResidentLearnedCapabilityAdmissionInstallationError",
    "ResidentLearnedCapabilityAdmissionInstallationService",
]
