from __future__ import annotations

"""Resident-owned explicit grounding and canonical verification evidence ingress.

HD12B attaches the existing HD10C/HD10D contracts to the normal Resident product
lifecycle without creating a learning executor.  Explicit authoring/review facts
arrive only through the authenticated Resident control plane.  Canonical execution
evidence is observed only after a normal ResidentApplicationHost run has already
used the standard compiler and unique Runner.

This service never submits a Saved Blueprint, constructs a RuntimePlan, invokes a
Runner, owns Capture/FrameLease/Input, performs model inference, admits a learned
capability, or mutates LearnedBehaviorLibrary/LearnedCapabilityRegistry.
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

from automation_studio.blueprint_v2 import load_blueprint_v2, project_uid
from automation_studio.human_demonstration_capability_candidate_grounding_resolution import (
    GROUNDING_AUTHORITY_KINDS,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA,
    resolve_human_demonstration_capability_candidate_grounding,
    validate_human_demonstration_capability_candidate_grounding_packet,
    validate_human_demonstration_capability_candidate_grounding_resolution,
)
from automation_studio.human_demonstration_capability_candidate_evidence_binding import (
    EVIDENCE_AUTHORITY_KINDS,
    PRODUCT_EVIDENCE_AUTHORITY,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
    bind_human_demonstration_capability_candidate_verified_evidence,
    validate_human_demonstration_capability_candidate_evidence_packet,
    validate_human_demonstration_capability_candidate_verified_evidence_binding,
)
from automation_studio.learned_capability_manifest import LearnedCapabilityExecutableReference
from automation_studio.resident_learned_capability_lifecycle import (
    ResidentLearnedCapabilityLifecycleService,
    STAGE_HD10B,
)


RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA = (
    "resident_learned_capability_grounding_verification_state_v0_1"
)
RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT = (
    "resident_owned_hd12b_explicit_hd10c_grounding_and_explicit_hd10d_review_ingress_plus_"
    "read_only_canonical_product_run_transition_evidence_collection_from_existing_resident_host_"
    "normal_saved_blueprint_standard_compiler_unique_runner_only_durable_exact_source_binding_"
    "restart_safe_arms_stale_inflight_run_rejected_no_learning_owned_execution_no_hd10e_admission_"
    "no_library_registry_runtimeplan_runner_capture_input_or_model_authority_v0_1"
)
DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT = (
    "explicit_user_requested_integrity_pinned_dr4_approved_normal_saved_blueprint_handoff_to_existing_"
    "hd12b_verification_arm_same_standard_verification_and_canonical_run_evidence_path_no_auto_run_"
    "no_auto_admission_no_new_promotion_service_no_registry_runtimeplan_runner_capture_or_input_authority_v0_1"
)

STATE_FILENAME = "learned_capability_grounding_verification_state_v1.json"
MAX_SOURCES = 256
MAX_ARMS_PER_SOURCE = 512
MAX_PENDING_RUNS = 64
MAX_PACKET_REFS_PER_SOURCE = 16384
MIN_CAUSAL_RUNS = 2

ARMED = "ARMED"
EVIDENCE_COMPLETE = "EVIDENCE_COMPLETE"
DISARMED = "DISARMED"
ARM_STATES = frozenset({ARMED, EVIDENCE_COMPLETE, DISARMED})


class ResidentLearnedCapabilityGroundingVerificationError(RuntimeError):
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
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _stable_text(value: Any, *, code: str) -> str:
    if not isinstance(value, str):
        raise ResidentLearnedCapabilityGroundingVerificationError(code)
    text = value.strip()
    if not text or len(text) > 4096 or any(ord(ch) < 32 for ch in text):
        raise ResidentLearnedCapabilityGroundingVerificationError(code)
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
        raise ResidentLearnedCapabilityGroundingVerificationError(code) from exc
    if not isinstance(payload, Mapping):
        raise ResidentLearnedCapabilityGroundingVerificationError(code)
    return dict(payload)


def _hash_digest(value: str, *, code: str) -> str:
    text = _stable_text(value, code=code)
    if not text.startswith("sha256:") or len(text) != 71:
        raise ResidentLearnedCapabilityGroundingVerificationError(code)
    digest = text[7:]
    if any(ch not in "0123456789abcdef" for ch in digest):
        raise ResidentLearnedCapabilityGroundingVerificationError(code)
    return digest


def _safe_component(value: str) -> str:
    text = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in value)
    return text[:120] or "item"


class ResidentLearnedCapabilityGroundingVerificationService:
    def __init__(
        self,
        root: str | Path,
        *,
        learned_capability_lifecycle: ResidentLearnedCapabilityLifecycleService,
        now_ms: Callable[[], int] | None = None,
        monotonic_ms: Callable[[], int] | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.state_path = self.root / STATE_FILENAME
        self.sources_root = self.root / "sources"
        self._lifecycle = learned_capability_lifecycle
        self._demonstration_realization_review_source: Any | None = None
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._monotonic_ms = monotonic_ms or (lambda: int(time.monotonic_ns() // 1_000_000))
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.sources_root.mkdir(parents=True, exist_ok=True)
        if self.state_path.exists():
            state = self._load_state()
            pending = list(state.get("pending_runs", []))
            if pending:
                state["abandoned_inflight_run_count"] = int(
                    state.get("abandoned_inflight_run_count", 0)
                ) + len(pending)
                state["pending_runs"] = []
                state["revision"] = int(state.get("revision", 0)) + 1
                state["last_error"] = ""
                self._write_state(state)
        else:
            self._write_state(
                {
                    "schema": RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA,
                    "contract": RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT,
                    "revision": 0,
                    "latest_source_set_hash": "",
                    "sources": [],
                    "pending_runs": [],
                    "abandoned_inflight_run_count": 0,
                    "last_error": "",
                }
            )

    def configure_demonstration_realization_review_source(self, review_source: Any | None) -> None:
        """Attach the DR4 provenance source used only for explicit DR5 handoff.

        The review source remains review truth; this HD12B service remains the sole
        owner of verification-arm semantics.  No action is taken merely by wiring
        the source.
        """

        if review_source is not None and not callable(
            getattr(review_source, "approved_verification_handoff", None)
        ):
            raise ResidentLearnedCapabilityGroundingVerificationError(
                "DR5_REVIEW_SOURCE_CONTRACT_UNSUPPORTED"
            )
        self._demonstration_realization_review_source = review_source

    def _load_state(self) -> dict[str, Any]:
        state = _read_json(self.state_path, code="HD12B_STATE_READ_FAILED")
        if state.get("schema") != RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_STATE_SCHEMA_UNSUPPORTED")
        if state.get("contract") != RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_STATE_CONTRACT_UNSUPPORTED")
        if not isinstance(state.get("sources"), list) or not isinstance(state.get("pending_runs"), list):
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_STATE_COLLECTION_INVALID")
        return state

    def _write_state(self, state: Mapping[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    def _source_root(self, source_set_hash: str) -> Path:
        return self.sources_root / _hash_digest(source_set_hash, code="HD12B_SOURCE_SET_HASH_INVALID")

    def _source_entry_locked(
        self,
        state: dict[str, Any],
        source_set_hash: str,
        *,
        create: bool,
    ) -> dict[str, Any] | None:
        for item in state["sources"]:
            if str(item.get("source_set_hash", "")) == source_set_hash:
                return item
        if not create:
            return None
        if len(state["sources"]) >= MAX_SOURCES:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_SOURCE_LIMIT_EXCEEDED")
        entry = {
            "source_set_hash": source_set_hash,
            "hd10b_projection_hash": "",
            "hd10c_projection_hash": "",
            "hd10c_artifact_path": "",
            "hd10d_projection_hash": "",
            "hd10d_artifact_path": "",
            "grounding_packet_refs": [],
            "review_packet_refs": [],
            "product_packet_refs": [],
            "verification_arms": [],
            "created_at_ms": int(self._now_ms()),
            "updated_at_ms": int(self._now_ms()),
            "last_error": "",
        }
        state["sources"].append(entry)
        state["sources"].sort(key=lambda item: str(item.get("source_set_hash", "")))
        return entry

    def _hd10b(self, source_set_hash: str) -> dict[str, Any]:
        source = self._lifecycle.projection(STAGE_HD10B, source_set_hash=source_set_hash)
        projection_hash = str(source.get("projection_hash", "") or "")
        if not projection_hash.startswith("sha256:"):
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_HD10B_PROJECTION_HASH_INVALID")
        return source

    def _artifact_dir(self, source_set_hash: str, kind: str) -> Path:
        path = self._source_root(source_set_hash) / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _persist_packet(
        self,
        *,
        source_set_hash: str,
        kind: str,
        packet: Mapping[str, Any],
        packet_hash_key: str,
        validator: Callable[[Any], dict[str, Any]],
    ) -> dict[str, Any]:
        validated = validator(packet)
        packet_hash = str(validated.get(packet_hash_key, "") or "")
        digest = _hash_digest(packet_hash, code="HD12B_PACKET_HASH_INVALID")
        schema = str(validated.get("schema", "") or "")
        if schema == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA:
            stored = {
                key: deepcopy(validated[key])
                for key in (
                    "schema",
                    "contract",
                    "source_hd10b_projection_hash",
                    "source_capability_candidate_admission_assessment_id",
                    "source_capability_candidate_proposal_id",
                    "authority_kind",
                    "authority_reference",
                    "evidence_refs",
                    "resolutions",
                )
            }
        elif schema == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA:
            stored = {
                key: deepcopy(validated[key])
                for key in (
                    "schema",
                    "contract",
                    "source_hd10c_projection_hash",
                    "source_capability_candidate_grounding_resolution_id",
                    "authority_kind",
                    "authority_reference",
                    "evidence_refs",
                )
            }
            if validated.get("executable_blueprint_ref") is not None:
                stored["executable_blueprint_ref"] = deepcopy(validated["executable_blueprint_ref"])
            if validated.get("verified_transition_runs"):
                stored["verified_transition_runs"] = [
                    {
                        "run_id": str(run["run_id"]),
                        "canonical_receipt": deepcopy(run["canonical_receipt"]),
                        "before_observation_context": deepcopy(dict(run.get("before_observation_context") or {})),
                        "after_observation_context": deepcopy(dict(run.get("after_observation_context") or {})),
                        "pre_scene_state": {
                            key: deepcopy(run["pre_scene_state"][key])
                            for key in ("scene_state_id", "observed_at_monotonic_ms", "state")
                        },
                        "post_scene_state": {
                            key: deepcopy(run["post_scene_state"][key])
                            for key in ("scene_state_id", "observed_at_monotonic_ms", "state")
                        },
                    }
                    for run in validated["verified_transition_runs"]
                ]
            if validated.get("reviews"):
                stored["reviews"] = deepcopy(validated["reviews"])
        else:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_PACKET_SCHEMA_UNSUPPORTED")
        path = self._artifact_dir(source_set_hash, kind) / f"{digest}.json"
        if path.exists():
            existing = validator(_read_json(path, code="HD12B_PACKET_READ_FAILED"))
            if existing != validated:
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_PACKET_HASH_COLLISION_OR_TAMPER")
        else:
            # Persist the normalized *input contract*, not the validator's
            # enriched projection.  HD10C/HD10D validators intentionally reject
            # derived fields on input; storing the raw contract keeps restart
            # validation strict and idempotent.
            _atomic_write_json(path, stored)
        return {
            "packet_hash": packet_hash,
            "artifact_path": str(path),
            "artifact_relative_path": str(path.relative_to(self.root)),
        }

    @staticmethod
    def _load_packet_refs(
        refs: Sequence[Mapping[str, Any]],
        *,
        validator: Callable[[Any], dict[str, Any]],
        hash_key: str,
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for ref in refs:
            path = Path(str(ref.get("artifact_path", "") or ""))
            raw = _read_json(path, code="HD12B_PACKET_READ_FAILED")
            validated = validator(raw)
            packet_hash = str(validated.get(hash_key, "") or "")
            if packet_hash != str(ref.get("packet_hash", "") or ""):
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_PACKET_REFERENCE_HASH_MISMATCH")
            if packet_hash in seen:
                continue
            seen.add(packet_hash)
            # Downstream HD10C/HD10D entrypoints intentionally accept the raw
            # packet contract and derive packet hashes themselves.  Return the
            # validated-on-read raw packet rather than feeding their own
            # enriched validator output back into them.
            result.append(raw)
        result.sort(key=lambda item: str(validator(item).get(hash_key, "")))
        return result

    def _persist_projection(
        self,
        *,
        source_set_hash: str,
        filename: str,
        projection: Mapping[str, Any],
        validator: Callable[[Any], dict[str, Any]],
    ) -> tuple[dict[str, Any], Path]:
        validated = validator(projection)
        path = self._source_root(source_set_hash) / filename
        _atomic_write_json(path, validated)
        return validated, path

    def _recompute_hd10c_locked(
        self,
        state: dict[str, Any],
        entry: dict[str, Any],
    ) -> dict[str, Any]:
        source_set_hash = str(entry["source_set_hash"])
        hd10b = self._hd10b(source_set_hash)
        packets = self._load_packet_refs(
            entry["grounding_packet_refs"],
            validator=validate_human_demonstration_capability_candidate_grounding_packet,
            hash_key="grounding_packet_hash",
        )
        projection = resolve_human_demonstration_capability_candidate_grounding([hd10b], packets)
        projection, path = self._persist_projection(
            source_set_hash=source_set_hash,
            filename="hd10c.json",
            projection=projection,
            validator=validate_human_demonstration_capability_candidate_grounding_resolution,
        )
        entry["hd10b_projection_hash"] = str(hd10b["projection_hash"])
        entry["hd10c_projection_hash"] = str(projection["projection_hash"])
        entry["hd10c_artifact_path"] = str(path)
        entry["updated_at_ms"] = int(self._now_ms())
        entry["last_error"] = ""
        state["latest_source_set_hash"] = source_set_hash
        return projection

    def _current_hd10c_locked(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        path = Path(str(entry.get("hd10c_artifact_path", "") or ""))
        if not path.is_file():
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_HD10C_NOT_AVAILABLE")
        projection = validate_human_demonstration_capability_candidate_grounding_resolution(
            _read_json(path, code="HD12B_HD10C_READ_FAILED")
        )
        if str(projection.get("projection_hash", "")) != str(entry.get("hd10c_projection_hash", "")):
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_HD10C_HASH_MISMATCH")
        return projection

    def _recompute_hd10d_locked(
        self,
        state: dict[str, Any],
        entry: dict[str, Any],
    ) -> dict[str, Any]:
        source_set_hash = str(entry["source_set_hash"])
        hd10c = self._current_hd10c_locked(entry)
        reviews = self._load_packet_refs(
            entry["review_packet_refs"],
            validator=validate_human_demonstration_capability_candidate_evidence_packet,
            hash_key="verified_evidence_packet_hash",
        )
        product = self._load_packet_refs(
            entry["product_packet_refs"],
            validator=validate_human_demonstration_capability_candidate_evidence_packet,
            hash_key="verified_evidence_packet_hash",
        )
        roots = {
            str(arm.get("blueprint_root", "") or "")
            for arm in entry.get("verification_arms", [])
            if str(arm.get("blueprint_root", "") or "")
            and (
                arm.get("state") != DISARMED
                or bool(list(arm.get("captured_successful_run_ids", []) or []))
            )
        }
        if len(roots) > 1:
            raise ResidentLearnedCapabilityGroundingVerificationError(
                "HD12B_MULTIPLE_BLUEPRINT_ROOTS_PER_SOURCE_NOT_SUPPORTED"
            )
        blueprint_root = next(iter(roots), str(self.root))
        projection = bind_human_demonstration_capability_candidate_verified_evidence(
            [hd10c], [*reviews, *product], blueprint_root=blueprint_root
        )
        projection, path = self._persist_projection(
            source_set_hash=source_set_hash,
            filename="hd10d.json",
            projection=projection,
            validator=validate_human_demonstration_capability_candidate_verified_evidence_binding,
        )
        entry["hd10d_projection_hash"] = str(projection["projection_hash"])
        entry["hd10d_artifact_path"] = str(path)
        entry["updated_at_ms"] = int(self._now_ms())
        entry["last_error"] = ""
        state["latest_source_set_hash"] = source_set_hash
        self._refresh_arm_states_locked(entry, projection)
        return projection

    @staticmethod
    def _resolution(hd10c: Mapping[str, Any], resolution_id: str) -> dict[str, Any]:
        for item in hd10c.get("capability_candidate_grounding_resolutions", []):
            if str(item.get("capability_candidate_grounding_resolution_id", "")) == resolution_id:
                return deepcopy(dict(item))
        raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_GROUNDING_RESOLUTION_NOT_FOUND")

    @staticmethod
    def _observation_requirements_from_resolution(resolution: Mapping[str, Any]) -> dict[str, Any]:
        grounded = resolution.get("grounded_manifest_facing_facts")
        if not isinstance(grounded, Mapping):
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_GROUNDED_FACTS_REQUIRED")

        paths: set[str] = set()
        require_fresh = False
        sources = (
            ("precondition", grounded.get("canonical_precondition_semantic_mapping"), "predicate"),
            ("effect", grounded.get("canonical_effect_semantic_mapping"), "effect"),
            ("verification", grounded.get("verification_contract_grounding"), "verification"),
        )
        details: list[dict[str, Any]] = []
        for role, container, leaf_key in sources:
            if not isinstance(container, Mapping):
                continue
            leaf = container.get(leaf_key)
            if not isinstance(leaf, Mapping):
                continue
            path = str(leaf.get("scene_path", "") or "").strip()
            if not path:
                continue
            paths.add(path)
            leaf_require_fresh = leaf.get("require_fresh") is True
            require_fresh = require_fresh or leaf_require_fresh
            details.append({
                "role": role,
                "scene_path": path,
                "require_fresh": leaf_require_fresh,
            })
        return {
            "required_scene_paths": sorted(paths),
            "require_fresh": bool(require_fresh),
            "requirements": details,
        }

    @staticmethod
    def _binding(hd10d: Mapping[str, Any], resolution_id: str) -> dict[str, Any] | None:
        for item in hd10d.get("capability_candidate_verified_evidence_bindings", []):
            if str(item.get("source_capability_candidate_grounding_resolution_id", "")) == resolution_id:
                return deepcopy(dict(item))
        return None

    @staticmethod
    def _refresh_arm_states_locked(entry: dict[str, Any], hd10d: Mapping[str, Any]) -> None:
        for arm in entry.get("verification_arms", []):
            if arm.get("state") == DISARMED:
                continue
            binding = ResidentLearnedCapabilityGroundingVerificationService._binding(
                hd10d, str(arm.get("source_capability_candidate_grounding_resolution_id", ""))
            )
            if binding is not None and int(binding.get("verified_transition_run_count", 0)) >= MIN_CAUSAL_RUNS:
                arm["state"] = EVIDENCE_COMPLETE
            else:
                arm["state"] = ARMED

    def reset_pre_verification_authoring(
        self,
        *,
        source_set_hash: str,
        reason: str,
    ) -> dict[str, Any]:
        """Revision gate for HD10C/HD10D authoring before executable evidence.

        The operation is deliberately narrow: once an arm exists, a product
        evidence packet exists, or a canonical run is pending, the authoring
        contract is immutable.  Old packet/projection files are never deleted;
        their refs are copied into a bounded revision history before the active
        HD10C/HD10D pointers are cleared.
        """
        source_set_hash = _stable_text(source_set_hash, code="HD12B_SOURCE_SET_HASH_INVALID")
        reason_text = _stable_text(reason, code="HD12B_AUTHORING_RESET_REASON_INVALID")
        with self._lock:
            state = self._load_state()
            entry = self._source_entry_locked(state, source_set_hash, create=False)
            if entry is None:
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_SOURCE_NOT_FOUND")
            if entry.get("verification_arms") or entry.get("product_packet_refs"):
                raise ResidentLearnedCapabilityGroundingVerificationError(
                    "HD12B_AUTHORING_RESET_FROZEN_AFTER_VERIFICATION_ARM"
                )
            if any(
                source_set_hash == str(item.get("source_set_hash", "") or "")
                for item in state.get("pending_runs", [])
            ):
                raise ResidentLearnedCapabilityGroundingVerificationError(
                    "HD12B_AUTHORING_RESET_FROZEN_DURING_CANONICAL_RUN"
                )
            history = entry.setdefault("authoring_revision_history", [])
            if not isinstance(history, list):
                raise ResidentLearnedCapabilityGroundingVerificationError(
                    "HD12B_AUTHORING_REVISION_HISTORY_INVALID"
                )
            if len(history) >= 64:
                raise ResidentLearnedCapabilityGroundingVerificationError(
                    "HD12B_AUTHORING_REVISION_HISTORY_LIMIT_EXCEEDED"
                )
            reset_at_ms = int(self._now_ms())
            history_dir = self._artifact_dir(source_set_hash, "authoring_revision_history")
            snapshot_paths: dict[str, str] = {}
            for stage in ("hd10c", "hd10d"):
                active_path = Path(str(entry.get(f"{stage}_artifact_path", "") or ""))
                projection_hash = str(entry.get(f"{stage}_projection_hash", "") or "")
                if active_path.is_file() and projection_hash.startswith("sha256:"):
                    snapshot_path = history_dir / (
                        f"{reset_at_ms}_{stage}_{projection_hash[7:23]}.json"
                    )
                    _atomic_write_json(
                        snapshot_path,
                        _read_json(active_path, code=f"HD12B_{stage.upper()}_READ_FAILED"),
                    )
                    snapshot_paths[stage] = str(snapshot_path)
            history.append(
                {
                    "reset_at_ms": reset_at_ms,
                    "reason": reason_text,
                    "hd10c_projection_hash": str(entry.get("hd10c_projection_hash", "") or ""),
                    "hd10c_artifact_path": str(entry.get("hd10c_artifact_path", "") or ""),
                    "hd10c_snapshot_path": snapshot_paths.get("hd10c", ""),
                    "hd10d_projection_hash": str(entry.get("hd10d_projection_hash", "") or ""),
                    "hd10d_artifact_path": str(entry.get("hd10d_artifact_path", "") or ""),
                    "hd10d_snapshot_path": snapshot_paths.get("hd10d", ""),
                    "grounding_packet_refs": deepcopy(list(entry.get("grounding_packet_refs", []) or [])),
                    "review_packet_refs": deepcopy(list(entry.get("review_packet_refs", []) or [])),
                }
            )
            entry["grounding_packet_refs"] = []
            entry["review_packet_refs"] = []
            entry["hd10c_projection_hash"] = ""
            entry["hd10c_artifact_path"] = ""
            entry["hd10d_projection_hash"] = ""
            entry["hd10d_artifact_path"] = ""
            entry["updated_at_ms"] = int(self._now_ms())
            entry["last_error"] = ""
            state["latest_source_set_hash"] = source_set_hash
            state["revision"] = int(state.get("revision", 0)) + 1
            state["last_error"] = ""
            self._write_state(state)
        return {
            "ok": True,
            "source_set_hash": source_set_hash,
            "authoring_reset": True,
            "raw_learning_evidence_preserved": True,
            "candidate_identity_preserved": True,
            "historical_authoring_artifacts_preserved": True,
            "verification_or_product_evidence_removed": False,
            "hd10e_admission_performed": False,
        }

    def submit_grounding(
        self,
        *,
        source_set_hash: str,
        source_capability_candidate_admission_assessment_id: str,
        source_capability_candidate_proposal_id: str,
        authority_kind: str,
        authority_reference: str,
        evidence_refs: Sequence[str],
        resolutions: Mapping[str, Any],
    ) -> dict[str, Any]:
        source_set_hash = _stable_text(source_set_hash, code="HD12B_SOURCE_SET_HASH_INVALID")
        hd10b = self._hd10b(source_set_hash)
        packet_raw = {
            "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT,
            "source_hd10b_projection_hash": str(hd10b["projection_hash"]),
            "source_capability_candidate_admission_assessment_id": _stable_text(
                source_capability_candidate_admission_assessment_id,
                code="HD12B_ASSESSMENT_ID_INVALID",
            ),
            "source_capability_candidate_proposal_id": _stable_text(
                source_capability_candidate_proposal_id,
                code="HD12B_CANDIDATE_ID_INVALID",
            ),
            "authority_kind": _stable_text(authority_kind, code="HD12B_GROUNDING_AUTHORITY_INVALID"),
            "authority_reference": _stable_text(
                authority_reference, code="HD12B_GROUNDING_AUTHORITY_REFERENCE_INVALID"
            ),
            "evidence_refs": list(evidence_refs),
            "resolutions": deepcopy(dict(resolutions)),
        }
        packet = validate_human_demonstration_capability_candidate_grounding_packet(packet_raw)
        if packet["authority_kind"] not in GROUNDING_AUTHORITY_KINDS:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_GROUNDING_AUTHORITY_INVALID")
        with self._lock:
            state = self._load_state()
            entry = self._source_entry_locked(state, source_set_hash, create=True)
            assert entry is not None
            if entry.get("verification_arms") or entry.get("product_packet_refs") or entry.get("review_packet_refs"):
                raise ResidentLearnedCapabilityGroundingVerificationError(
                    "HD12B_GROUNDING_FROZEN_AFTER_VERIFICATION_OR_REVIEW"
                )
            ref = self._persist_packet(
                source_set_hash=source_set_hash,
                kind="grounding_packets",
                packet=packet_raw,
                packet_hash_key="grounding_packet_hash",
                validator=validate_human_demonstration_capability_candidate_grounding_packet,
            )
            if ref["packet_hash"] not in {
                str(item.get("packet_hash", "")) for item in entry["grounding_packet_refs"]
            }:
                if len(entry["grounding_packet_refs"]) >= MAX_PACKET_REFS_PER_SOURCE:
                    raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_GROUNDING_PACKET_LIMIT_EXCEEDED")
                entry["grounding_packet_refs"].append(ref)
            hd10c = self._recompute_hd10c_locked(state, entry)
            state["revision"] = int(state.get("revision", 0)) + 1
            state["last_error"] = ""
            self._write_state(state)
        return {
            "ok": True,
            "source_set_hash": source_set_hash,
            "grounding_packet_hash": packet["grounding_packet_hash"],
            "hd10c_projection_hash": hd10c["projection_hash"],
            "grounding_resolution_count": int(hd10c.get("capability_candidate_grounding_resolution_count", 0)),
            "grounding_residual_count": int(hd10c.get("capability_candidate_grounding_resolution_residual_count", 0)),
            "hd10c_authoritative_grounding_performed": True,
            "hd10d_canonical_execution_evidence_bound": False,
            "hd10e_admission_performed": False,
            "direct_execution_authority": False,
        }

    def submit_review(
        self,
        *,
        source_set_hash: str,
        source_capability_candidate_grounding_resolution_id: str,
        authority_kind: str,
        authority_reference: str,
        evidence_refs: Sequence[str],
        reviews: Mapping[str, Any],
    ) -> dict[str, Any]:
        source_set_hash = _stable_text(source_set_hash, code="HD12B_SOURCE_SET_HASH_INVALID")
        resolution_id = _stable_text(
            source_capability_candidate_grounding_resolution_id,
            code="HD12B_GROUNDING_RESOLUTION_ID_INVALID",
        )
        with self._lock:
            state = self._load_state()
            entry = self._source_entry_locked(state, source_set_hash, create=False)
            if entry is None:
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_SOURCE_NOT_GROUNDED")
            hd10c = self._current_hd10c_locked(entry)
            self._resolution(hd10c, resolution_id)
            packet_raw = {
                "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
                "source_hd10c_projection_hash": str(hd10c["projection_hash"]),
                "source_capability_candidate_grounding_resolution_id": resolution_id,
                "authority_kind": _stable_text(authority_kind, code="HD12B_REVIEW_AUTHORITY_INVALID"),
                "authority_reference": _stable_text(
                    authority_reference, code="HD12B_REVIEW_AUTHORITY_REFERENCE_INVALID"
                ),
                "evidence_refs": list(evidence_refs),
                "reviews": deepcopy(dict(reviews)),
            }
            packet = validate_human_demonstration_capability_candidate_evidence_packet(packet_raw)
            if packet["authority_kind"] == PRODUCT_EVIDENCE_AUTHORITY:
                raise ResidentLearnedCapabilityGroundingVerificationError(
                    "HD12B_EXPLICIT_REVIEW_CANNOT_USE_PRODUCT_AUTHORITY"
                )
            ref = self._persist_packet(
                source_set_hash=source_set_hash,
                kind="review_packets",
                packet=packet_raw,
                packet_hash_key="verified_evidence_packet_hash",
                validator=validate_human_demonstration_capability_candidate_evidence_packet,
            )
            if ref["packet_hash"] not in {
                str(item.get("packet_hash", "")) for item in entry["review_packet_refs"]
            }:
                if len(entry["review_packet_refs"]) >= MAX_PACKET_REFS_PER_SOURCE:
                    raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_REVIEW_PACKET_LIMIT_EXCEEDED")
                entry["review_packet_refs"].append(ref)
            hd10d = self._recompute_hd10d_locked(state, entry)
            state["revision"] = int(state.get("revision", 0)) + 1
            self._write_state(state)
        binding = self._binding(hd10d, resolution_id)
        return {
            "ok": True,
            "source_set_hash": source_set_hash,
            "verified_evidence_packet_hash": packet["verified_evidence_packet_hash"],
            "hd10d_projection_hash": hd10d["projection_hash"],
            "binding": binding or {},
            "explicit_review_performed": True,
            "review_is_admission_decision": False,
            "hd10e_admission_performed": False,
            "direct_execution_authority": False,
        }

    def _build_executable_reference(
        self,
        *,
        hd10c: Mapping[str, Any],
        resolution_id: str,
        blueprint_root: Path,
        blueprint_path: Path,
    ) -> dict[str, Any]:
        resolution = self._resolution(hd10c, resolution_id)
        grounded = resolution.get("grounded_manifest_facing_facts")
        if not isinstance(grounded, Mapping):
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_GROUNDED_FACTS_REQUIRED")
        identity = grounded.get("stable_capability_identity_assignment")
        if not isinstance(identity, Mapping):
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_STABLE_CAPABILITY_IDENTITY_REQUIRED")
        capability_id = _stable_text(identity.get("capability_id"), code="HD12B_CAPABILITY_ID_INVALID")
        if not blueprint_path.is_file():
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_BLUEPRINT_NOT_FOUND")
        try:
            locator = blueprint_path.relative_to(blueprint_root).as_posix()
        except ValueError as exc:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_BLUEPRINT_OUTSIDE_ROOT") from exc
        project = load_blueprint_v2(blueprint_path)
        exports = [
            item
            for item in project.project_capability_exports
            if bool(item.enabled) and str(item.capability_id).strip() == capability_id
        ]
        if len(exports) != 1:
            raise ResidentLearnedCapabilityGroundingVerificationError(
                "HD12B_BLUEPRINT_EXPORT_REQUIRED_OR_AMBIGUOUS"
            )
        interface = project.blueprint_interface
        if interface is None:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_BLUEPRINT_INTERFACE_REQUIRED")
        export = exports[0]
        return LearnedCapabilityExecutableReference(
            blueprint_sha256=_file_sha256(blueprint_path),
            project_uid=project_uid(project),
            definition_document_id=str(interface.definition_document_id or ""),
            capability_export_id=str(export.capability_id),
            capability_export_revision=str(export.capability_revision_or_hash),
            interface_id=str(interface.interface_id),
            interface_revision=str(interface.revision_or_hash),
            relative_locator=locator,
        ).to_dict()

    def arm_verification(
        self,
        *,
        source_set_hash: str,
        source_capability_candidate_grounding_resolution_id: str,
        blueprint_path: str | Path,
        blueprint_root: str | Path | None = None,
        expected_blueprint_sha256: str | None = None,
    ) -> dict[str, Any]:
        source_set_hash = _stable_text(source_set_hash, code="HD12B_SOURCE_SET_HASH_INVALID")
        resolution_id = _stable_text(
            source_capability_candidate_grounding_resolution_id,
            code="HD12B_GROUNDING_RESOLUTION_ID_INVALID",
        )
        path = Path(blueprint_path).expanduser().resolve(strict=False)
        root = (
            Path(blueprint_root).expanduser().resolve(strict=False)
            if blueprint_root not in (None, "")
            else path.parent
        )
        with self._lock:
            state = self._load_state()
            entry = self._source_entry_locked(state, source_set_hash, create=False)
            if entry is None:
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_SOURCE_NOT_GROUNDED")
            hd10c = self._current_hd10c_locked(entry)
            executable_ref = self._build_executable_reference(
                hd10c=hd10c,
                resolution_id=resolution_id,
                blueprint_root=root,
                blueprint_path=path,
            )
            expected_sha = str(expected_blueprint_sha256 or "").strip()
            if expected_sha and executable_ref["blueprint_sha256"] != expected_sha:
                raise ResidentLearnedCapabilityGroundingVerificationError(
                    "DR5_APPROVED_BLUEPRINT_HASH_CHANGED_BEFORE_HD12B_ARM"
                )
            arm_identity = _sha256(
                {
                    "source_set_hash": source_set_hash,
                    "hd10c_projection_hash": hd10c["projection_hash"],
                    "resolution_id": resolution_id,
                    "executable_blueprint_ref": executable_ref,
                    "blueprint_root": str(root),
                }
            )
            arm_id = "hd12b.arm." + arm_identity[7:31]
            existing = next(
                (item for item in entry["verification_arms"] if str(item.get("arm_id", "")) == arm_id),
                None,
            )
            if existing is not None:
                return deepcopy(dict(existing))
            if len(entry["verification_arms"]) >= MAX_ARMS_PER_SOURCE:
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_VERIFICATION_ARM_LIMIT_EXCEEDED")

            # Product-authority evidence may establish the exact executable artifact
            # before any run occurs.  HD10D itself validates the export/interface/hash
            # against the already explicit HD10C grounding; no execution is performed.
            packet_raw = {
                "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
                "source_hd10c_projection_hash": str(hd10c["projection_hash"]),
                "source_capability_candidate_grounding_resolution_id": resolution_id,
                "authority_kind": PRODUCT_EVIDENCE_AUTHORITY,
                "authority_reference": f"resident.verification.arm:{arm_id}",
                "evidence_refs": [f"verification-arm:{arm_id}", f"blueprint:{executable_ref['blueprint_sha256']}"],
                "executable_blueprint_ref": executable_ref,
            }
            packet = validate_human_demonstration_capability_candidate_evidence_packet(packet_raw)
            ref = self._persist_packet(
                source_set_hash=source_set_hash,
                kind="product_packets",
                packet=packet_raw,
                packet_hash_key="verified_evidence_packet_hash",
                validator=validate_human_demonstration_capability_candidate_evidence_packet,
            )
            if ref["packet_hash"] not in {
                str(item.get("packet_hash", "")) for item in entry["product_packet_refs"]
            }:
                entry["product_packet_refs"].append(ref)

            observation_requirements = self._observation_requirements_from_resolution(
                self._resolution(hd10c, resolution_id)
            )
            arm = {
                "arm_id": arm_id,
                "state": ARMED,
                "source_set_hash": source_set_hash,
                "source_hd10c_projection_hash": str(hd10c["projection_hash"]),
                "source_capability_candidate_grounding_resolution_id": resolution_id,
                "blueprint_root": str(root),
                "blueprint_path": str(path),
                "blueprint_sha256": executable_ref["blueprint_sha256"],
                "executable_blueprint_ref": deepcopy(executable_ref),
                "required_semantic_scene_paths": list(observation_requirements["required_scene_paths"]),
                "require_fresh_scene_state": bool(observation_requirements["require_fresh"]),
                "captured_successful_run_ids": [],
                "rejected_run_count": 0,
                "last_evidence_error": "",
                "created_at_ms": int(self._now_ms()),
                "updated_at_ms": int(self._now_ms()),
            }
            entry["verification_arms"].append(arm)
            entry["verification_arms"].sort(key=lambda item: str(item.get("arm_id", "")))
            hd10d = self._recompute_hd10d_locked(state, entry)
            state["revision"] = int(state.get("revision", 0)) + 1
            self._write_state(state)
        binding = self._binding(hd10d, resolution_id)
        result = deepcopy(arm)
        result["binding"] = binding or {}
        result["normal_canonical_run_required"] = True
        result["learning_service_will_execute_blueprint"] = False
        result["hd10e_admission_performed"] = False
        return result

    def arm_reviewed_demonstration_realization(
        self,
        *,
        review_id: str,
        blueprint_root: str | Path | None = None,
    ) -> dict[str, Any]:
        """Explicitly hand one approved DR4 normal draft to the existing HD12B arm.

        This is an integration convenience, not a new verification or promotion
        path.  The DR4 source proves immutable human approval and exact artifact
        hash; ``arm_verification`` still performs the existing HD10C executable
        reference checks and creates the ordinary HD12B verification arm.
        """

        source = self._demonstration_realization_review_source
        if source is None:
            raise ResidentLearnedCapabilityGroundingVerificationError(
                "DR5_DEMONSTRATION_REALIZATION_REVIEW_SOURCE_UNAVAILABLE"
            )
        identity = _stable_text(review_id, code="DR5_REVIEW_ID_INVALID")
        try:
            handoff = source.approved_verification_handoff(review_id=identity)
        except Exception as exc:
            raise ResidentLearnedCapabilityGroundingVerificationError(
                f"DR5_APPROVED_REVIEW_HANDOFF_REJECTED:{type(exc).__name__}:{exc}"
            ) from exc
        if not isinstance(handoff, Mapping) or handoff.get("ok") is not True:
            raise ResidentLearnedCapabilityGroundingVerificationError(
                "DR5_APPROVED_REVIEW_HANDOFF_INVALID"
            )
        target_path = _stable_text(
            handoff.get("target_path"), code="DR5_REVIEWED_BLUEPRINT_PATH_INVALID"
        )
        expected_sha = _stable_text(
            handoff.get("final_blueprint_sha256"), code="DR5_REVIEWED_BLUEPRINT_HASH_INVALID"
        )
        result = self.arm_verification(
            source_set_hash=_stable_text(
                handoff.get("source_set_hash"), code="DR5_SOURCE_SET_HASH_INVALID"
            ),
            source_capability_candidate_grounding_resolution_id=_stable_text(
                handoff.get("source_capability_candidate_grounding_resolution_id"),
                code="DR5_GROUNDING_RESOLUTION_ID_INVALID",
            ),
            blueprint_path=target_path,
            blueprint_root=blueprint_root,
            expected_blueprint_sha256=expected_sha,
        )
        result.update(
            {
                "contract": DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT,
                "dr5_reviewed_realization_handoff": True,
                "source_dr4_review_id": identity,
                "source_dr4_final_blueprint_sha256": expected_sha,
                "source_dr4_corrections_detected": bool(
                    handoff.get("corrections_detected", False)
                ),
                "existing_hd12b_verification_arm_used": True,
                "normal_canonical_run_required": True,
                "automatic_run_submission": False,
                "automatic_admission": False,
                "new_promotion_path_created": False,
                "hd10e_admission_performed": False,
                "registry_mutated": False,
                "runtime_plan_constructed_here": False,
                "runner_invoked_here": False,
                "capture_authority": False,
                "input_authority": False,
            }
        )
        return result

    def disarm_verification(self, *, arm_id: str) -> dict[str, Any]:
        """Disarm one verification arm without fabricating or deleting evidence.

        A pre-success Arm creates a product-authority packet that pins the exact
        Saved Blueprint hash.  If authoring discovers a compile/configuration
        defect after Arm, merely marking the arm DISARMED would leave that stale
        executable-reference packet active forever and make a corrected Blueprint
        fail HD10D integrity checks.

        Therefore an arm with *zero* accepted canonical transition runs is
        reversible: its arm-owned executable-reference packet is removed from the
        active packet set, the immutable packet artifact is retained in bounded
        arm history, HD10D is recomputed from the remaining evidence, and the arm
        leaves the active set so the same or a corrected Blueprint can be armed
        again.  Once any successful transition evidence exists, disarm remains
        non-destructive and only stops future collection.
        """
        arm_id = _stable_text(arm_id, code="HD12B_ARM_ID_INVALID")
        with self._lock:
            state = self._load_state()
            target_entry: dict[str, Any] | None = None
            target: dict[str, Any] | None = None
            for entry in state["sources"]:
                for arm in entry.get("verification_arms", []):
                    if str(arm.get("arm_id", "")) == arm_id:
                        target_entry = entry
                        target = arm
                        break
                if target is not None:
                    break
            if target is None or target_entry is None:
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_ARM_NOT_FOUND")

            now_ms = int(self._now_ms())
            target["state"] = DISARMED
            target["updated_at_ms"] = now_ms
            state["pending_runs"] = [
                item
                for item in state["pending_runs"]
                if arm_id not in list(item.get("arm_ids", []) or [])
            ]

            successful_run_ids = sorted(
                set(str(item) for item in target.get("captured_successful_run_ids", []) if str(item).strip())
            )
            revoked_refs: list[dict[str, Any]] = []
            active_arm_removed = False
            hd10d: dict[str, Any] | None = None

            if not successful_run_ids:
                authority_reference = f"resident.verification.arm:{arm_id}"
                kept_refs: list[dict[str, Any]] = []
                for ref in list(target_entry.get("product_packet_refs", []) or []):
                    path = Path(str(ref.get("artifact_path", "") or ""))
                    raw = _read_json(path, code="HD12B_PACKET_READ_FAILED")
                    validated = validate_human_demonstration_capability_candidate_evidence_packet(raw)
                    if (
                        str(validated.get("authority_kind", "")) == PRODUCT_EVIDENCE_AUTHORITY
                        and str(validated.get("authority_reference", "")) == authority_reference
                        and not list(validated.get("verified_transition_runs", []) or [])
                    ):
                        revoked_refs.append(deepcopy(dict(ref)))
                        continue
                    kept_refs.append(deepcopy(dict(ref)))
                target_entry["product_packet_refs"] = kept_refs

                history = target_entry.setdefault("verification_arm_history", [])
                if not isinstance(history, list):
                    raise ResidentLearnedCapabilityGroundingVerificationError(
                        "HD12B_VERIFICATION_ARM_HISTORY_INVALID"
                    )
                if len(history) >= 512:
                    raise ResidentLearnedCapabilityGroundingVerificationError(
                        "HD12B_VERIFICATION_ARM_HISTORY_LIMIT_EXCEEDED"
                    )
                history.append(
                    {
                        "arm": deepcopy(dict(target)),
                        "disarmed_at_ms": now_ms,
                        "reason": "pre_success_disarm",
                        "revoked_product_packet_refs": deepcopy(revoked_refs),
                        "immutable_packet_artifacts_preserved": True,
                    }
                )
                target_entry["verification_arms"] = [
                    arm
                    for arm in target_entry.get("verification_arms", [])
                    if str(arm.get("arm_id", "")) != arm_id
                ]
                active_arm_removed = True
                hd10d = self._recompute_hd10d_locked(state, target_entry)

            target_entry["updated_at_ms"] = now_ms
            target_entry["last_error"] = ""
            state["revision"] = int(state.get("revision", 0)) + 1
            state["last_error"] = ""
            self._write_state(state)

            result = deepcopy(dict(target))
            result.update(
                {
                    "pre_success_disarm": not successful_run_ids,
                    "active_arm_removed": active_arm_removed,
                    "revoked_product_packet_count": len(revoked_refs),
                    "immutable_packet_artifacts_preserved": True,
                    "rearm_allowed": not successful_run_ids,
                }
            )
            if hd10d is not None:
                result["hd10d_projection_hash_after_disarm"] = str(hd10d.get("projection_hash", "") or "")
                result["binding_after_disarm"] = self._binding(
                    hd10d,
                    str(target.get("source_capability_candidate_grounding_resolution_id", "")),
                ) or {}
            return result

    def _interested_arms_locked(self, state: Mapping[str, Any], source_path: Path) -> list[dict[str, Any]]:
        normalized = source_path.resolve(strict=False)
        result: list[dict[str, Any]] = []
        for entry in state.get("sources", []):
            for arm in entry.get("verification_arms", []):
                if arm.get("state") != ARMED:
                    continue
                if Path(str(arm.get("blueprint_path", "") or "")).resolve(strict=False) != normalized:
                    continue
                if len(set(str(item) for item in arm.get("captured_successful_run_ids", []))) >= MIN_CAUSAL_RUNS:
                    continue
                result.append(arm)
        return result

    def canonical_run_observation_requirements(
        self, source_blueprint_path: str | Path
    ) -> dict[str, Any]:
        """Return read-only semantic observation requirements for exact active arms.

        The service does not choose or materialize an observation source.  The
        Resident host compares these declarative requirements with its currently
        configured normal Saved Blueprint observation source before any real run.
        """

        path = Path(source_blueprint_path).expanduser().resolve(strict=False)
        with self._lock:
            state = self._load_state()
            required_paths: set[str] = set()
            arm_ids: list[str] = []
            source_set_hashes: set[str] = set()
            details: list[dict[str, Any]] = []
            require_fresh = False
            for entry in state.get("sources", []):
                interested = [
                    arm
                    for arm in entry.get("verification_arms", [])
                    if arm.get("state") == ARMED
                    and Path(str(arm.get("blueprint_path", "") or "")).resolve(strict=False) == path
                    and len(set(str(item) for item in arm.get("captured_successful_run_ids", []))) < MIN_CAUSAL_RUNS
                ]
                if not interested:
                    continue
                hd10c = self._current_hd10c_locked(entry)
                source_set_hashes.add(str(entry.get("source_set_hash", "") or ""))
                for arm in interested:
                    arm_id = str(arm.get("arm_id", "") or "")
                    resolution_id = str(
                        arm.get("source_capability_candidate_grounding_resolution_id", "") or ""
                    )
                    derived = self._observation_requirements_from_resolution(
                        self._resolution(hd10c, resolution_id)
                    )
                    # Old durable arms created before this contract remain valid;
                    # requirements are re-derived from their immutable HD10C identity.
                    paths = list(derived["required_scene_paths"])
                    required_paths.update(paths)
                    require_fresh = require_fresh or bool(derived["require_fresh"])
                    arm_ids.append(arm_id)
                    details.append({
                        "arm_id": arm_id,
                        "source_set_hash": str(entry.get("source_set_hash", "") or ""),
                        "resolution_id": resolution_id,
                        "required_scene_paths": paths,
                        "require_fresh": bool(derived["require_fresh"]),
                    })
            return {
                "armed": bool(arm_ids),
                "source_blueprint_path": str(path),
                "arm_ids": sorted(arm_ids),
                "source_set_hashes": sorted(item for item in source_set_hashes if item),
                "required_scene_paths": sorted(required_paths),
                "require_fresh": bool(require_fresh),
                "requirements_by_arm": details,
                "execution_authority": False,
                "capture_authority": False,
            }

    def wants_canonical_run(self, source_blueprint_path: str | Path) -> bool:
        path = Path(source_blueprint_path).expanduser().resolve(strict=False)
        with self._lock:
            state = self._load_state()
            return bool(self._interested_arms_locked(state, path))

    def has_pending_canonical_run(self, run_id: str) -> bool:
        run_id = str(run_id or "").strip()
        if not run_id:
            return False
        with self._lock:
            state = self._load_state()
            return any(str(item.get("run_id", "")) == run_id for item in state["pending_runs"])

    def _scene_snapshot(self, *, run_id: str, phase: str, scene_state: Mapping[str, Any], after_ms: int = -1) -> dict[str, Any]:
        if not isinstance(scene_state, Mapping) or not scene_state:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_FRESH_SCENE_STATE_REQUIRED")
        canonical_state = json.loads(_canonical_json(dict(scene_state)).decode("utf-8"))
        from automation_studio.scene_state_source import project_scene_state_age_validity
        if not project_scene_state_age_validity(canonical_state, now_ms=self._monotonic_ms()).is_current:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_SCENE_STATE_NOT_CURRENT")
        # A receipt timestamp is not a producer observation timestamp. Never make
        # a cached SceneState newer by stamping it at the verification callback.
        observed = int(canonical_state.get("observed_at_ms", 0) or 0)
        scene_id = "hd12b.scene." + _sha256(
            {
                "run_id": run_id,
                "phase": phase,
                "observed_at_monotonic_ms": observed,
                "state": canonical_state,
            }
        )[7:31]
        return {
            "scene_state_id": scene_id,
            "observed_at_monotonic_ms": observed,
            "state": canonical_state,
        }

    def begin_canonical_run(
        self,
        *,
        run_id: str,
        source_blueprint_path: str | Path,
        pre_scene_state: Mapping[str, Any],
        before_observation_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        run_id = _stable_text(run_id, code="HD12B_RUN_ID_INVALID")
        path = Path(source_blueprint_path).expanduser().resolve(strict=False)
        with self._lock:
            state = self._load_state()
            if any(str(item.get("run_id", "")) == run_id for item in state["pending_runs"]):
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_RUN_ALREADY_PENDING")
            arms = self._interested_arms_locked(state, path)
            if not arms:
                return {"accepted": False, "reason": "HD12B_RUN_NOT_ARMED", "run_id": run_id}
            if len(state["pending_runs"]) >= MAX_PENDING_RUNS:
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_PENDING_RUN_LIMIT_EXCEEDED")
            pre = self._scene_snapshot(run_id=run_id, phase="pre", scene_state=pre_scene_state)
            pending = {
                "run_id": run_id,
                "source_blueprint_path": str(path),
                "arm_ids": sorted(str(item["arm_id"]) for item in arms),
                "pre_scene_state": pre,
                "before_observation_context": deepcopy(dict(before_observation_context or {})),
                "created_at_ms": int(self._now_ms()),
            }
            state["pending_runs"].append(pending)
            state["pending_runs"].sort(key=lambda item: str(item.get("run_id", "")))
            state["revision"] = int(state.get("revision", 0)) + 1
            self._write_state(state)
            return {
                "accepted": True,
                "run_id": run_id,
                "arm_count": len(arms),
                "pre_scene_state_id": pre["scene_state_id"],
                "read_only_evidence_collection": True,
                "execution_authority": False,
            }

    def abandon_canonical_run(self, *, run_id: str, reason: str) -> dict[str, Any]:
        run_id = str(run_id or "").strip()
        with self._lock:
            state = self._load_state()
            before = len(state["pending_runs"])
            state["pending_runs"] = [
                item for item in state["pending_runs"] if str(item.get("run_id", "")) != run_id
            ]
            removed = before - len(state["pending_runs"])
            if removed:
                state["revision"] = int(state.get("revision", 0)) + 1
                state["last_error"] = str(reason or "HD12B_RUN_ABANDONED")[:4096]
                self._write_state(state)
            return {"run_id": run_id, "abandoned": bool(removed), "reason": str(reason or "")}

    def complete_canonical_run(
        self,
        *,
        run_id: str,
        source_blueprint_path: str | Path,
        canonical_receipt: Mapping[str, Any],
        post_scene_state: Mapping[str, Any],
        after_observation_context: Mapping[str, Any] | None = None,
        application_run_owner: Any = None,
    ) -> dict[str, Any]:
        run_id = _stable_text(run_id, code="HD12B_RUN_ID_INVALID")
        revalidate = getattr(application_run_owner, "revalidate_terminal_evidence", None)
        if not callable(revalidate):
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_APPLICATION_RUN_OWNER_REQUIRED")
        canonical_receipt = revalidate(run_id, expected_receipt=canonical_receipt)
        from automation_studio.action_effect_verification import terminal_receipt_truth
        truth = terminal_receipt_truth(canonical_receipt)
        if not truth["execution_succeeded"] or not truth["body_clean"]:
            return self.abandon_canonical_run(run_id=run_id, reason="HD12B_TERMINAL_RELEASE_NOT_VERIFIED")
        path = Path(source_blueprint_path).expanduser().resolve(strict=False)
        with self._lock:
            state = self._load_state()
            pending = next(
                (item for item in state["pending_runs"] if str(item.get("run_id", "")) == run_id),
                None,
            )
            if pending is None:
                return {"accepted": False, "reason": "HD12B_PENDING_RUN_NOT_FOUND", "run_id": run_id}
            state["pending_runs"] = [
                item for item in state["pending_runs"] if str(item.get("run_id", "")) != run_id
            ]
            if Path(str(pending.get("source_blueprint_path", "") or "")).resolve(strict=False) != path:
                state["revision"] = int(state.get("revision", 0)) + 1
                self._write_state(state)
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_RUN_BLUEPRINT_PATH_CHANGED")
            pre = dict(pending["pre_scene_state"])
            post = self._scene_snapshot(
                run_id=run_id,
                phase="post",
                scene_state=post_scene_state,
                after_ms=int(pre["observed_at_monotonic_ms"]),
            )
            accepted_arm_ids: list[str] = []
            rejected: dict[str, str] = {}
            touched_entries: set[str] = set()
            for entry in state["sources"]:
                arms_by_id = {str(item.get("arm_id", "")): item for item in entry.get("verification_arms", [])}
                for arm_id in list(pending.get("arm_ids", []) or []):
                    arm = arms_by_id.get(str(arm_id))
                    if arm is None or arm.get("state") != ARMED:
                        continue
                    if Path(str(arm.get("blueprint_path", "") or "")).resolve(strict=False) != path:
                        continue
                    if run_id in list(arm.get("captured_successful_run_ids", []) or []):
                        accepted_arm_ids.append(str(arm_id))
                        continue
                    packet_raw = {
                        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
                        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
                        "source_hd10c_projection_hash": str(arm["source_hd10c_projection_hash"]),
                        "source_capability_candidate_grounding_resolution_id": str(
                            arm["source_capability_candidate_grounding_resolution_id"]
                        ),
                        "authority_kind": PRODUCT_EVIDENCE_AUTHORITY,
                        "authority_reference": f"resident.canonical.run:{run_id}",
                        "evidence_refs": [
                            f"canonical-run:{run_id}",
                            f"scene:{pre['scene_state_id']}",
                            f"scene:{post['scene_state_id']}",
                        ],
                        "executable_blueprint_ref": deepcopy(arm["executable_blueprint_ref"]),
                        "verified_transition_runs": [
                            {
                                "run_id": run_id,
                                "canonical_receipt": deepcopy(dict(canonical_receipt)),
                                "pre_scene_state": pre,
                                "post_scene_state": post,
                                "before_observation_context": deepcopy(dict(pending.get("before_observation_context") or {})),
                                "after_observation_context": deepcopy(dict(after_observation_context or {})),
                            }
                        ],
                    }
                    try:
                        packet = validate_human_demonstration_capability_candidate_evidence_packet(packet_raw)
                        ref = self._persist_packet(
                            source_set_hash=str(entry["source_set_hash"]),
                            kind="product_packets",
                            packet=packet_raw,
                            packet_hash_key="verified_evidence_packet_hash",
                            validator=validate_human_demonstration_capability_candidate_evidence_packet,
                        )
                        already_present = ref["packet_hash"] in {
                            str(item.get("packet_hash", "")) for item in entry["product_packet_refs"]
                        }
                        if not already_present:
                            entry["product_packet_refs"].append(ref)
                        try:
                            # Recompute immediately so semantic pre/effect verification is
                            # performed by the already-sealed HD10D contract, not by this ingress.
                            # A run that fails those semantics must not become durable evidence:
                            # roll the just-added reference back before exposing the rejection.
                            hd10d = self._recompute_hd10d_locked(state, entry)
                        except Exception:
                            if not already_present:
                                entry["product_packet_refs"] = [
                                    item
                                    for item in entry["product_packet_refs"]
                                    if str(item.get("packet_hash", "")) != str(ref["packet_hash"])
                                ]
                            raise
                        binding = self._binding(
                            hd10d,
                            str(arm["source_capability_candidate_grounding_resolution_id"]),
                        )
                        arm["captured_successful_run_ids"] = sorted(
                            set([*list(arm.get("captured_successful_run_ids", [])), run_id])
                        )
                        arm["last_evidence_error"] = ""
                        arm["updated_at_ms"] = int(self._now_ms())
                        if binding is not None and int(binding.get("verified_transition_run_count", 0)) >= MIN_CAUSAL_RUNS:
                            arm["state"] = EVIDENCE_COMPLETE
                        accepted_arm_ids.append(str(arm_id))
                        touched_entries.add(str(entry["source_set_hash"]))
                    except Exception as exc:
                        arm["rejected_run_count"] = int(arm.get("rejected_run_count", 0)) + 1
                        arm["last_evidence_error"] = f"{type(exc).__name__}:{exc}"
                        arm["updated_at_ms"] = int(self._now_ms())
                        rejected[str(arm_id)] = arm["last_evidence_error"]
                        # A semantically invalid run is evidence rejection, not a
                        # canonical product failure and not a reason to quarantine Host.
                        continue
            state["revision"] = int(state.get("revision", 0)) + 1
            state["last_error"] = "" if accepted_arm_ids else (next(iter(rejected.values()), ""))
            self._write_state(state)
            return {
                "accepted": bool(accepted_arm_ids),
                "run_id": run_id,
                "accepted_arm_ids": sorted(set(accepted_arm_ids)),
                "rejected_arms": rejected,
                "touched_source_set_hashes": sorted(touched_entries),
                "post_scene_state_id": post["scene_state_id"],
                "canonical_receipt_observed_not_created": True,
                "normal_saved_blueprint_execution_only": True,
                "learning_service_executed_blueprint": False,
                "hd10e_admission_performed": False,
            }

    def projection(self, stage: str, *, source_set_hash: str | None = None) -> dict[str, Any]:
        normalized = str(stage or "").strip().lower()
        if normalized not in {"hd10c", "hd10d"}:
            raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_STAGE_UNSUPPORTED")
        with self._lock:
            state = self._load_state()
            resolved = str(source_set_hash or state.get("latest_source_set_hash", "") or "")
            entry = self._source_entry_locked(state, resolved, create=False) if resolved else None
            if entry is None:
                raise ResidentLearnedCapabilityGroundingVerificationError("HD12B_SOURCE_NOT_FOUND")
            path = Path(str(entry.get(f"{normalized}_artifact_path", "") or ""))
            expected_hash = str(entry.get(f"{normalized}_projection_hash", "") or "")
        if not path.is_file():
            raise ResidentLearnedCapabilityGroundingVerificationError(f"HD12B_{normalized.upper()}_NOT_AVAILABLE")
        validator = (
            validate_human_demonstration_capability_candidate_grounding_resolution
            if normalized == "hd10c"
            else validate_human_demonstration_capability_candidate_verified_evidence_binding
        )
        payload = validator(_read_json(path, code=f"HD12B_{normalized.upper()}_READ_FAILED"))
        if str(payload.get("projection_hash", "")) != expected_hash:
            raise ResidentLearnedCapabilityGroundingVerificationError(f"HD12B_{normalized.upper()}_HASH_MISMATCH")
        return payload

    def pending_grounding(self, *, source_set_hash: str | None = None) -> dict[str, Any]:
        resolved = str(source_set_hash or "").strip()
        if not resolved:
            latest = self._lifecycle.latest_snapshot()
            resolved = str(latest.get("source_set_hash", "") or "")
        if not resolved:
            return {"source_set_hash": "", "candidate_count": 0, "candidates": []}
        hd10b = self._hd10b(resolved)
        with self._lock:
            state = self._load_state()
            entry = self._source_entry_locked(state, resolved, create=False)
            hd10c = self._current_hd10c_locked(entry) if entry is not None and entry.get("hd10c_artifact_path") else None
        grounded_by_assessment: dict[str, dict[str, Any]] = {}
        if hd10c is not None:
            for item in hd10c.get("capability_candidate_grounding_resolutions", []):
                grounded_by_assessment[str(item.get("source_capability_candidate_admission_assessment_id", ""))] = item

        # Human product surfaces need enough *read-only* context to author the
        # already-required HD10C/HD10D explicit decisions without reaching into
        # durable artifacts or importing the learning service directly.  Keep
        # this projection narrow: ids/signatures/flags only; no new authority.
        proposals_by_id: dict[str, dict[str, Any]] = {}
        for hd10a in list(hd10b.get("source_hd10a_projections", []) or []):
            if not isinstance(hd10a, Mapping):
                continue
            for proposal in list(hd10a.get("capability_candidate_proposals", []) or []):
                if not isinstance(proposal, Mapping):
                    continue
                proposal_id = str(proposal.get("capability_candidate_proposal_id", "") or "")
                if proposal_id:
                    proposals_by_id[proposal_id] = dict(proposal)

        candidates = []
        for assessment in hd10b.get("capability_candidate_admission_assessments", []):
            assessment_id = str(assessment.get("capability_candidate_admission_assessment_id", ""))
            proposal_id = str(assessment.get("source_capability_candidate_proposal_id", "") or "")
            proposal = proposals_by_id.get(proposal_id, {})
            resolution = grounded_by_assessment.get(assessment_id)
            supporting_source_kinds = sorted({
                str(subject.get("source_kind", "") or "").strip()
                for subject in list(proposal.get("supporting_grounded_source_subjects", []) or [])
                if isinstance(subject, Mapping) and str(subject.get("source_kind", "") or "").strip()
            })
            candidates.append(
                {
                    "source_capability_candidate_admission_assessment_id": assessment_id,
                    "source_capability_candidate_proposal_id": proposal_id,
                    "candidate_precondition_state_predicate_proposal_id": str(
                        proposal.get("candidate_precondition_state_predicate_proposal_id", "") or ""
                    ),
                    "candidate_post_effect_state_predicate_proposal_id": str(
                        proposal.get("candidate_post_effect_state_predicate_proposal_id", "") or ""
                    ),
                    "candidate_precondition_normalized_human_literal": str(
                        proposal.get("candidate_precondition_normalized_human_literal", "") or ""
                    ),
                    "candidate_post_effect_normalized_human_literal": str(
                        proposal.get("candidate_post_effect_normalized_human_literal", "") or ""
                    ),
                    "human_semantic_labels": [
                        str(item) for item in list(proposal.get("human_semantic_labels", []) or []) if str(item).strip()
                    ],
                    # Preserve the already-authoritative HD9I/HD10A source provenance so
                    # normal workflow projection can classify a candidate before HD10C
                    # exists.  This is read-only provenance, not semantic inference.
                    "supporting_grounded_source_kinds": supporting_source_kinds,
                    "supporting_grounded_source_subject_count": int(
                        proposal.get("supporting_grounded_source_subject_count", 0) or 0
                    ),
                    "semantic_precondition_effect_signature_hash": str(
                        (resolution or {}).get("semantic_precondition_effect_signature_hash", "") or ""
                    ),
                    "behavior_correspondence_variant_count": int(
                        (resolution or {}).get("behavior_correspondence_variant_count", 0) or 0
                    ),
                    "counterevidence_present": bool((resolution or {}).get("counterevidence_present", False)),
                    "source_identity_ambiguity_present": bool(
                        (resolution or {}).get("source_identity_ambiguity_present", False)
                    ),
                    "hd10b_blocking_requirement_ids": list(assessment.get("blocking_requirement_ids", [])),
                    # HD10C intentionally materializes one resolution record per
                    # assessment, including candidates with zero grounding packets.
                    # Presence of that record is therefore not equivalent to explicit
                    # human grounding.  Product UI must report grounded only when an
                    # authoritative grounding packet actually contributed evidence.
                    "hd10c_grounded": bool(
                        resolution is not None
                        and int((resolution or {}).get("grounding_evidence_count", 0) or 0) > 0
                    ),
                    "hd10c_resolution_id": (
                        str((resolution or {}).get("capability_candidate_grounding_resolution_id", ""))
                        if resolution is not None
                        and int((resolution or {}).get("grounding_evidence_count", 0) or 0) > 0
                        else ""
                    ),
                    "hd10c_blocking_requirement_ids": list(
                        (resolution or {}).get("blocking_requirement_ids", [])
                    ),
                }
            )
        return {
            "source_set_hash": resolved,
            "hd10b_projection_hash": str(hd10b["projection_hash"]),
            "candidate_count": len(candidates),
            "candidates": candidates,
            "explicit_grounding_required": True,
            "automatic_grounding": False,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            sources = deepcopy(list(state["sources"]))
            pending = deepcopy(list(state["pending_runs"]))
        arm_count = sum(len(item.get("verification_arms", [])) for item in sources)
        armed_count = sum(
            1
            for item in sources
            for arm in item.get("verification_arms", [])
            if arm.get("state") == ARMED
        )
        evidence_complete = sum(
            1
            for item in sources
            for arm in item.get("verification_arms", [])
            if arm.get("state") == EVIDENCE_COMPLETE
        )
        verification_arm_details = sorted(
            [
                {
                    "arm_id": str(arm.get("arm_id", "") or ""),
                    "state": str(arm.get("state", "") or ""),
                    "source_set_hash": str(arm.get("source_set_hash", "") or ""),
                    "source_capability_candidate_grounding_resolution_id": str(
                        arm.get("source_capability_candidate_grounding_resolution_id", "") or ""
                    ),
                    "blueprint_path": str(arm.get("blueprint_path", "") or ""),
                    "blueprint_sha256": str(arm.get("blueprint_sha256", "") or ""),
                    "captured_successful_run_count": len(
                        set(str(item) for item in arm.get("captured_successful_run_ids", []) if str(item).strip())
                    ),
                }
                for item in sources
                for arm in item.get("verification_arms", [])
                if str(arm.get("state", "") or "") in ARM_STATES
            ],
            key=lambda item: (item["blueprint_path"], item["arm_id"]),
        )
        armed_details = [
            dict(item) for item in verification_arm_details if item["state"] == ARMED
        ]
        return {
            "schema": RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA,
            "contract": RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT,
            "revision": int(state.get("revision", 0)),
            "latest_source_set_hash": str(state.get("latest_source_set_hash", "") or ""),
            "source_count": len(sources),
            "verification_arm_count": arm_count,
            "armed_verification_count": armed_count,
            "armed_verifications": armed_details,
            # Read-only all-state arm projection preserves exact terminal lineage after
            # an arm transitions from ARMED to EVIDENCE_COMPLETE.  The historical
            # ``armed_verifications`` surface remains active-only for UI compatibility.
            "verification_arms": verification_arm_details,
            "evidence_complete_arm_count": evidence_complete,
            "pending_canonical_run_count": len(pending),
            "abandoned_inflight_run_count": int(state.get("abandoned_inflight_run_count", 0)),
            "last_error": str(state.get("last_error", "") or ""),
            "hd10c_explicit_product_ingress": True,
            "hd10d_explicit_review_product_ingress": True,
            "hd10d_canonical_run_evidence_observer": True,
            "dr5_reviewed_realization_verification_bridge_available": (
                self._demonstration_realization_review_source is not None
            ),
            "canonical_receipt_created_by_learning_service": False,
            "saved_blueprint_submitted_by_learning_service": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "model_authority": False,
            "hd10e_admission_performed": False,
            "learned_behavior_library_mutated": False,
            "learned_capability_registry_mutated": False,
        }


__all__ = [
    "ARMED",
    "DISARMED",
    "EVIDENCE_COMPLETE",
    "MIN_CAUSAL_RUNS",
    "RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT",
    "DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT",
    "RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA",
    "ResidentLearnedCapabilityGroundingVerificationError",
    "ResidentLearnedCapabilityGroundingVerificationService",
]
