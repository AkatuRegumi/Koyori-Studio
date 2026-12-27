from __future__ import annotations

"""AP2 durable AutonomousPracticeEpisode provenance evidence.

An AutonomousPracticeEpisode is a source record describing one bounded AP1 goal
attempt.  It is evidence only: it never masquerades as HumanDemonstrationEpisode,
never promotes a capability, never creates/executes RuntimePlan, never owns Runner
or InputOwnership, and never resumes a PracticeSession after restart.

Records include terminal and postcondition evidence for causal verification.
AP1 may continue when projection fails; AP2
projection health makes such evidence loss visible without becoming execution
authority.
"""

from contextlib import closing, contextmanager
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import sqlite3
import tempfile
import zlib
from dataclasses import dataclass
from hashlib import sha256
import threading
from pathlib import Path
from typing import Any, Mapping, Sequence

from automation_studio.activity_ledger import (
    AUTHORITY_LEARNING_EVIDENCE,
    EVENT_LEARNING_EVIDENCE_COMMITTED,
    ActivityLedgerService,
    safe_typed_ref,
    safe_sha256_payload,
)
from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    deep_freeze,
    canonical_json,
    sha256_payload,
    stable_text,
    state_hash,
    validate_json_value,
)


AUTONOMOUS_PRACTICE_EPISODE_SCHEMA_V0_1 = "autonomous_practice_episode_v0_1"
AUTONOMOUS_PRACTICE_EPISODE_CONTRACT_V0_1 = (
    "append_only_autonomous_practice_goal_attempt_evidence_reference_only_distinct_from_human_demo_"
    "success_failure_noop_environment_permission_proposal_blueprint_run_result_receipt_traceable_"
    "no_promotion_runtimeplan_runner_inputownership_input_or_restart_resume_authority_v0_1"
)
AUTONOMOUS_PRACTICE_EPISODE_SCHEMA = "autonomous_practice_episode_v0_2"
AUTONOMOUS_PRACTICE_EPISODE_CONTRACT = (
    "append_only_autonomous_practice_goal_attempt_evidence_reference_only_distinct_from_human_demo_"
    "success_requires_fresh_post_action_scenestate_postcondition_evidence_environment_permission_"
    "proposal_blueprint_run_result_receipt_after_scene_verification_traceable_no_promotion_runtimeplan_"
    "runner_inputownership_input_or_restart_resume_authority_v0_2"
)
AUTONOMOUS_PRACTICE_EPISODE_STATE_SCHEMA = "autonomous_practice_episode_state_v0_1"
AUTONOMOUS_PRACTICE_EPISODE_STATE_CONTRACT = (
    "append_only_atomic_cas_durable_autonomous_practice_evidence_store_no_business_or_execution_authority_v0_1"
)
AUTONOMOUS_PRACTICE_EPISODE_FILENAME = "autonomous_practice_episodes_v1.json"
AUTONOMOUS_PRACTICE_SOURCE_CLASS = "AutonomousPracticeEpisode"
AUTONOMOUS_PRACTICE_SOURCE_KIND = "autonomous_practice"

OUTCOME_SUCCESS = "success"
OUTCOME_NO_ACTION = "no_action"
OUTCOME_FAILURE = "failure"
OUTCOME_OBSERVATION_UNCERTAIN = "observation_uncertain"
OUTCOME_CANCELLED = "cancelled"
OUTCOME_TAKEN_OVER = "human_takeover"
OUTCOME_EMERGENCY_STOPPED = "emergency_stopped"
AUTONOMOUS_PRACTICE_OUTCOME_CLASSES = frozenset(
    {
        OUTCOME_SUCCESS,
        OUTCOME_NO_ACTION,
        OUTCOME_FAILURE,
        OUTCOME_OBSERVATION_UNCERTAIN,
        OUTCOME_CANCELLED,
        OUTCOME_TAKEN_OVER,
        OUTCOME_EMERGENCY_STOPPED,
    }
)

DEFAULT_MAX_RECORDS = 50_000
MAX_CAPABILITY_REFS = 128
MAX_TEXT = 1024


class AutonomousPracticeEpisodeError(IdentityMemoryRepositoryError):
    pass


def _bounded_text(value: Any, *, code: str, allow_empty: bool = False, maximum: int = MAX_TEXT) -> str:
    text = stable_text(value)
    if (not allow_empty and not text) or len(text) > maximum or any(ord(ch) < 32 for ch in text):
        raise AutonomousPracticeEpisodeError(code)
    return text


def _sha(value: Any, *, code: str, allow_empty: bool = True) -> str:
    text = stable_text(value).lower()
    if not text and allow_empty:
        return ""
    if not text.startswith("sha256:") or len(text) != 71:
        raise AutonomousPracticeEpisodeError(code)
    try:
        int(text[7:], 16)
    except ValueError as exc:
        raise AutonomousPracticeEpisodeError(code) from exc
    return text


def _string_list(value: Any, *, code: str, maximum: int = MAX_CAPABILITY_REFS) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) > maximum:
        raise AutonomousPracticeEpisodeError(code)
    result: list[str] = []
    for item in value:
        token = _bounded_text(item, code=code, maximum=256)
        if token in {"*", "any", "ANY"}:
            raise AutonomousPracticeEpisodeError(code)
        if token not in result:
            result.append(token)
    return result


def autonomous_practice_episode_id(episode_key: str) -> str:
    key = _bounded_text(episode_key, code="AUTONOMOUS_PRACTICE_EPISODE_KEY_INVALID")
    return "practice.episode." + sha256(key.encode("utf-8")).hexdigest()[:32]


def _semantic_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    data = deepcopy(dict(record))
    data.pop("content_hash", None)
    return data


def compute_autonomous_practice_episode_content_hash(record: Mapping[str, Any]) -> str:
    return sha256_payload(_semantic_payload(record))


def build_autonomous_practice_episode(
    *,
    episode_key: str,
    session_id: str,
    attempt_sequence: int,
    goal_spec_id: str,
    goal_spec_hash: str,
    goal_intent: str,
    composition_family: str,
    side_effect_policy: str,
    permission_profile_id: str,
    permission_revision: int,
    permission_content_hash: str,
    target_profile_id: str,
    binding_generation: int,
    window_generation: int,
    started_at_ms: int,
    terminal_at_ms: int,
    outcome_class: str,
    outcome_reason: str,
    before_scene_ref: str = "",
    before_scene_hash: str = "",
    decision_scene_ref: str = "",
    decision_scene_hash: str = "",
    after_scene_ref: str = "",
    after_scene_hash: str = "",
    postcondition_verification_ref: str = "",
    postcondition_verification_hash: str = "",
    postcondition_observed: bool = False,
    postcondition_fresh_observation: bool = False,
    postcondition_source_run_id: str = "",
    postcondition_evidence_refs: Sequence[str] = (),
    proposal_ref: str = "",
    proposal_hash: str = "",
    capability_ids: Sequence[str] = (),
    capability_entry_keys: Sequence[str] = (),
    blueprint_ref: str = "",
    blueprint_hash: str = "",
    canonical_run_id: str = "",
    canonical_lifecycle_state: str = "",
    result_ref: str = "",
    result_hash: str = "",
    receipt_ref: str = "",
    receipt_hash: str = "",
    canonical_terminal_receipt: Mapping[str, Any] | None = None,
    postcondition_verification: Mapping[str, Any] | None = None,
    context_features: Mapping[str, Any] | None = None,
    decision_trace: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "schema": AUTONOMOUS_PRACTICE_EPISODE_SCHEMA,
        "contract": AUTONOMOUS_PRACTICE_EPISODE_CONTRACT,
        "episode_id": autonomous_practice_episode_id(episode_key),
        "episode_key": episode_key,
        "source_class": AUTONOMOUS_PRACTICE_SOURCE_CLASS,
        "source_kind": AUTONOMOUS_PRACTICE_SOURCE_KIND,
        "session_id": session_id,
        "attempt_sequence": attempt_sequence,
        "goal_spec_id": goal_spec_id,
        "goal_spec_hash": goal_spec_hash,
        "goal_intent": goal_intent,
        "composition_family": composition_family,
        "side_effect_policy": side_effect_policy,
        "permission": {
            "profile_id": permission_profile_id,
            "revision": permission_revision,
            "content_hash": permission_content_hash,
        },
        "environment": {
            "target_profile_id": target_profile_id,
            "binding_generation": binding_generation,
            "window_generation": window_generation,
            "before_scene_ref": before_scene_ref,
            "before_scene_hash": before_scene_hash,
            "decision_scene_ref": decision_scene_ref,
            "decision_scene_hash": decision_scene_hash,
            "after_scene_ref": after_scene_ref,
            "after_scene_hash": after_scene_hash,
        },
        "postcondition": {
            "verification_ref": postcondition_verification_ref,
            "verification_hash": postcondition_verification_hash,
            "observed": bool(postcondition_observed),
            "fresh_observation": bool(postcondition_fresh_observation),
            "source_run_id": postcondition_source_run_id,
            "evidence_refs": list(postcondition_evidence_refs),
        },
        "proposal": {
            "proposal_ref": proposal_ref,
            "proposal_hash": proposal_hash,
            "capability_ids": list(capability_ids),
        },
        "blueprint": {
            "blueprint_ref": blueprint_ref,
            "blueprint_hash": blueprint_hash,
        },
        "canonical_run": {
            "run_id": canonical_run_id,
            "lifecycle_state": canonical_lifecycle_state,
            "result_ref": result_ref,
            "result_hash": result_hash,
            "receipt_ref": receipt_ref,
            "receipt_hash": receipt_hash,
        },
        "outcome": {
            "class": outcome_class,
            "reason": outcome_reason,
        },
        "started_at_ms": started_at_ms,
        "terminal_at_ms": terminal_at_ms,
        "duration_ms": max(0, terminal_at_ms - started_at_ms),
        "human_demonstration_episode": False,
        "ambient_learning_episode": False,
        "capability_truth": False,
        "capability_promotion_authority": False,
        "blueprint_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_ownership_authority": False,
        "direct_input_authority": False,
        "restart_resume_authority": False,
    }
    if context_features:
        payload["environment"]["context_features"] = deepcopy(dict(context_features))
    if capability_entry_keys:
        payload["proposal"]["capability_entry_keys"] = list(capability_entry_keys)
    if decision_trace:
        payload["proposal"]["decision_trace"] = deepcopy(dict(decision_trace))
    if canonical_terminal_receipt is not None:
        payload["canonical_run"]["terminal_receipt"] = deepcopy(dict(canonical_terminal_receipt))
    if postcondition_verification is not None:
        payload["postcondition"]["verification"] = deepcopy(dict(postcondition_verification))
    payload = validate_autonomous_practice_episode(payload, verify_hash=False)
    payload["content_hash"] = compute_autonomous_practice_episode_content_hash(payload)
    return validate_autonomous_practice_episode(payload)


def validate_autonomous_practice_episode(
    payload: Mapping[str, Any], *, verify_hash: bool = True
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_OBJECT_REQUIRED")
    data = validate_json_value(dict(payload), code="AUTONOMOUS_PRACTICE_EPISODE_JSON_INVALID")
    schema = data.get("schema")
    if schema == AUTONOMOUS_PRACTICE_EPISODE_SCHEMA:
        if data.get("contract") != AUTONOMOUS_PRACTICE_EPISODE_CONTRACT:
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_CONTRACT_INVALID")
        current_schema = True
    elif schema == AUTONOMOUS_PRACTICE_EPISODE_SCHEMA_V0_1:
        if data.get("contract") != AUTONOMOUS_PRACTICE_EPISODE_CONTRACT_V0_1:
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_CONTRACT_INVALID")
        current_schema = False
    else:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_SCHEMA_INVALID")
    episode_key = _bounded_text(data.get("episode_key"), code="AUTONOMOUS_PRACTICE_EPISODE_KEY_INVALID")
    data["episode_key"] = episode_key
    expected_id = autonomous_practice_episode_id(episode_key)
    if data.get("episode_id") != expected_id:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_ID_MISMATCH")
    if data.get("source_class") != AUTONOMOUS_PRACTICE_SOURCE_CLASS or data.get("source_kind") != AUTONOMOUS_PRACTICE_SOURCE_KIND:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_SOURCE_CLASS_INVALID")
    for key in ("session_id", "goal_spec_id", "goal_intent", "composition_family", "side_effect_policy"):
        data[key] = _bounded_text(data.get(key), code=f"AUTONOMOUS_PRACTICE_EPISODE_{key.upper()}_INVALID")
    sequence = data.get("attempt_sequence")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_SEQUENCE_INVALID")
    data["goal_spec_hash"] = _sha(data.get("goal_spec_hash"), code="AUTONOMOUS_PRACTICE_EPISODE_GOAL_HASH_INVALID", allow_empty=False)

    permission = data.get("permission")
    if not isinstance(permission, Mapping):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_PERMISSION_INVALID")
    permission = dict(permission)
    permission["profile_id"] = _bounded_text(permission.get("profile_id"), code="AUTONOMOUS_PRACTICE_EPISODE_PERMISSION_PROFILE_INVALID")
    revision = permission.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_PERMISSION_REVISION_INVALID")
    permission["content_hash"] = _sha(permission.get("content_hash"), code="AUTONOMOUS_PRACTICE_EPISODE_PERMISSION_HASH_INVALID", allow_empty=False)
    data["permission"] = permission

    environment = data.get("environment")
    if not isinstance(environment, Mapping):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_ENVIRONMENT_INVALID")
    environment = dict(environment)
    environment["target_profile_id"] = _bounded_text(environment.get("target_profile_id"), code="AUTONOMOUS_PRACTICE_EPISODE_TARGET_PROFILE_INVALID", allow_empty=True)
    for key in ("binding_generation", "window_generation"):
        value = environment.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise AutonomousPracticeEpisodeError(f"AUTONOMOUS_PRACTICE_EPISODE_{key.upper()}_INVALID")
    scene_ref_keys = ["before_scene_ref", "decision_scene_ref"]
    scene_hash_keys = ["before_scene_hash", "decision_scene_hash"]
    if current_schema:
        scene_ref_keys.append("after_scene_ref")
        scene_hash_keys.append("after_scene_hash")
    for key in scene_ref_keys:
        environment[key] = _bounded_text(environment.get(key), code="AUTONOMOUS_PRACTICE_EPISODE_SCENE_REF_INVALID", allow_empty=True)
    for key in scene_hash_keys:
        environment[key] = _sha(environment.get(key), code="AUTONOMOUS_PRACTICE_EPISODE_SCENE_HASH_INVALID")
    if "context_features" in environment:
        raw_ctx = environment.get("context_features")
        if not isinstance(raw_ctx, Mapping) or len(raw_ctx) > 32:
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_CONTEXT_FEATURES_INVALID")
        clean_ctx: dict[str, Any] = {}
        for k, v in raw_ctx.items():
            ck = _bounded_text(k, code="AUTONOMOUS_PRACTICE_EPISODE_CONTEXT_FEATURES_INVALID", maximum=128)
            if isinstance(v, (bool, int)):
                clean_ctx[ck] = v
            elif isinstance(v, float):
                import math
                if not math.isfinite(v):
                    raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_CONTEXT_FEATURES_INVALID")
                clean_ctx[ck] = v
            elif isinstance(v, str):
                clean_ctx[ck] = _bounded_text(v, code="AUTONOMOUS_PRACTICE_EPISODE_CONTEXT_FEATURES_INVALID", allow_empty=True, maximum=128)
            else:
                raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_CONTEXT_FEATURES_INVALID")
        environment["context_features"] = clean_ctx
    data["environment"] = environment

    if current_schema:
        postcondition = data.get("postcondition")
        if not isinstance(postcondition, Mapping):
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_POSTCONDITION_INVALID")
        postcondition = dict(postcondition)
        postcondition["verification_ref"] = _bounded_text(
            postcondition.get("verification_ref"),
            code="AUTONOMOUS_PRACTICE_EPISODE_POSTCONDITION_REF_INVALID",
            allow_empty=True,
        )
        postcondition["verification_hash"] = _sha(
            postcondition.get("verification_hash"),
            code="AUTONOMOUS_PRACTICE_EPISODE_POSTCONDITION_HASH_INVALID",
        )
        if not isinstance(postcondition.get("observed"), bool) or not isinstance(
            postcondition.get("fresh_observation"), bool
        ):
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_POSTCONDITION_BOOL_INVALID")
        postcondition["source_run_id"] = _bounded_text(
            postcondition.get("source_run_id"),
            code="AUTONOMOUS_PRACTICE_EPISODE_POSTCONDITION_RUN_INVALID",
            allow_empty=True,
        )
        postcondition["evidence_refs"] = _string_list(
            postcondition.get("evidence_refs", []),
            code="AUTONOMOUS_PRACTICE_EPISODE_POSTCONDITION_EVIDENCE_REFS_INVALID",
            maximum=64,
        )
        if postcondition["observed"]:
            if (
                not postcondition["fresh_observation"]
                or not postcondition["verification_ref"]
                or not postcondition["verification_hash"]
                or not postcondition["source_run_id"]
                or not environment.get("after_scene_ref")
                or not environment.get("after_scene_hash")
            ):
                raise AutonomousPracticeEpisodeError(
                    "AUTONOMOUS_PRACTICE_EPISODE_SUCCESS_POSTCONDITION_EVIDENCE_INCOMPLETE"
                )
        data["postcondition"] = postcondition

    proposal = data.get("proposal")
    if not isinstance(proposal, Mapping):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_PROPOSAL_INVALID")
    proposal = dict(proposal)
    proposal["proposal_ref"] = _bounded_text(proposal.get("proposal_ref"), code="AUTONOMOUS_PRACTICE_EPISODE_PROPOSAL_REF_INVALID", allow_empty=True)
    proposal["proposal_hash"] = _sha(proposal.get("proposal_hash"), code="AUTONOMOUS_PRACTICE_EPISODE_PROPOSAL_HASH_INVALID")
    proposal["capability_ids"] = _string_list(proposal.get("capability_ids", []), code="AUTONOMOUS_PRACTICE_EPISODE_CAPABILITY_IDS_INVALID")
    if "capability_entry_keys" in proposal:
        proposal["capability_entry_keys"] = _string_list(
            proposal.get("capability_entry_keys", []),
            code="AUTONOMOUS_PRACTICE_EPISODE_CAPABILITY_IDS_INVALID",
        )
    if "decision_trace" in proposal:
        raw_trace = proposal.get("decision_trace")
        if not isinstance(raw_trace, Mapping) or raw_trace.get("schema") != "sc3_decision_trace_v0_1":
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_DECISION_TRACE_INVALID")
        raw_cands = raw_trace.get("candidates", [])
        if not isinstance(raw_cands, list) or len(raw_cands) > 8 or any(not isinstance(c, Mapping) for c in raw_cands):
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_DECISION_TRACE_INVALID")
        proposal["decision_trace"] = dict(raw_trace)
    data["proposal"] = proposal

    blueprint = data.get("blueprint")
    if not isinstance(blueprint, Mapping):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_BLUEPRINT_INVALID")
    blueprint = dict(blueprint)
    blueprint["blueprint_ref"] = _bounded_text(blueprint.get("blueprint_ref"), code="AUTONOMOUS_PRACTICE_EPISODE_BLUEPRINT_REF_INVALID", allow_empty=True)
    blueprint["blueprint_hash"] = _sha(blueprint.get("blueprint_hash"), code="AUTONOMOUS_PRACTICE_EPISODE_BLUEPRINT_HASH_INVALID")
    data["blueprint"] = blueprint

    run = data.get("canonical_run")
    if not isinstance(run, Mapping):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_RUN_INVALID")
    run = dict(run)
    for key in ("run_id", "lifecycle_state", "result_ref", "receipt_ref"):
        run[key] = _bounded_text(run.get(key), code="AUTONOMOUS_PRACTICE_EPISODE_RUN_REF_INVALID", allow_empty=True)
    for key in ("result_hash", "receipt_hash"):
        run[key] = _sha(run.get(key), code="AUTONOMOUS_PRACTICE_EPISODE_RUN_HASH_INVALID")
    data["canonical_run"] = run

    outcome = data.get("outcome")
    if not isinstance(outcome, Mapping):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_OUTCOME_INVALID")
    outcome = dict(outcome)
    if outcome.get("class") not in AUTONOMOUS_PRACTICE_OUTCOME_CLASSES:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_OUTCOME_CLASS_INVALID")
    outcome["reason"] = _bounded_text(outcome.get("reason"), code="AUTONOMOUS_PRACTICE_EPISODE_OUTCOME_REASON_INVALID", allow_empty=True)
    data["outcome"] = outcome

    if current_schema and outcome.get("class") == OUTCOME_SUCCESS:
        postcondition = dict(data.get("postcondition") or {})
        if (
            postcondition.get("observed") is not True
            or postcondition.get("fresh_observation") is not True
            or not stable_text(postcondition.get("verification_ref"))
            or not stable_text(postcondition.get("verification_hash"))
            or not stable_text(postcondition.get("source_run_id"))
            or postcondition.get("source_run_id") != run.get("run_id")
            or stable_text(run.get("lifecycle_state")) != "SUCCEEDED"
            or not stable_text(environment.get("after_scene_ref"))
            or not stable_text(environment.get("after_scene_hash"))
        ):
            raise AutonomousPracticeEpisodeError(
                "AUTONOMOUS_PRACTICE_EPISODE_SUCCESS_REQUIRES_VERIFIED_POSTCONDITION"
            )

    for key in ("started_at_ms", "terminal_at_ms", "duration_ms"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise AutonomousPracticeEpisodeError(f"AUTONOMOUS_PRACTICE_EPISODE_{key.upper()}_INVALID")
    if data["terminal_at_ms"] < data["started_at_ms"] or data["duration_ms"] != data["terminal_at_ms"] - data["started_at_ms"]:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_TIME_INVALID")

    required_false = (
        "human_demonstration_episode",
        "ambient_learning_episode",
        "capability_truth",
        "capability_promotion_authority",
        "blueprint_authority",
        "runtime_plan_authority",
        "runner_authority",
        "input_ownership_authority",
        "direct_input_authority",
        "restart_resume_authority",
    )
    if any(data.get(key) is not False for key in required_false):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_AUTHORITY_BOUNDARY_INVALID")

    if verify_hash:
        content_hash = _sha(data.get("content_hash"), code="AUTONOMOUS_PRACTICE_EPISODE_CONTENT_HASH_INVALID", allow_empty=False)
        if content_hash != compute_autonomous_practice_episode_content_hash(data):
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_CONTENT_HASH_MISMATCH")
        data["content_hash"] = content_hash
    else:
        data.pop("content_hash", None)
    return data


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": AUTONOMOUS_PRACTICE_EPISODE_STATE_SCHEMA,
        "contract": AUTONOMOUS_PRACTICE_EPISODE_STATE_CONTRACT,
        "revision": 0,
        "records": [],
    }
    payload["state_hash"] = state_hash(payload)
    return payload


def validate_autonomous_practice_episode_state(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_STATE_OBJECT_REQUIRED")
    data = validate_json_value(dict(payload), code="AUTONOMOUS_PRACTICE_EPISODE_STATE_JSON_INVALID")
    if data.get("schema") != AUTONOMOUS_PRACTICE_EPISODE_STATE_SCHEMA or data.get("contract") != AUTONOMOUS_PRACTICE_EPISODE_STATE_CONTRACT:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_STATE_CONTRACT_INVALID")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_STATE_REVISION_INVALID")
    if not isinstance(data.get("records"), list):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_STATE_RECORDS_INVALID")
    records = [validate_autonomous_practice_episode(item) for item in data["records"]]
    ids = [item["episode_id"] for item in records]
    keys = [item["episode_key"] for item in records]
    if len(ids) != len(set(ids)) or len(keys) != len(set(keys)):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_STATE_DUPLICATE")
    data["records"] = records
    if stable_text(data.get("state_hash")) != state_hash(data):
        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_STATE_HASH_MISMATCH")
    return data


@dataclass(frozen=True, slots=True)
class AutonomousPracticeEpisodeSnapshot:
    repository_revision: int
    records: tuple[Mapping[str, Any], ...]
    state_hash: str


class AutonomousPracticeEpisodeEvidenceStore:
    """Durable append-only AP2 evidence source.  No learning/execution authority."""

    def __init__(self, root: str | Path, *, max_records: int = DEFAULT_MAX_RECORDS) -> None:
        if isinstance(max_records, bool) or not isinstance(max_records, int) or max_records <= 0:
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_MAX_RECORDS_INVALID")
        self.root = Path(root).expanduser().resolve(strict=False)
        self.max_records = int(max_records)
        self._score_rows = {}
        self._pending_projection = None
        self.repository = IdentityMemoryAuthorityRepository(
            root=self.root,
            authority_kind="autonomous_practice_episode_evidence",
            filename=AUTONOMOUS_PRACTICE_EPISODE_FILENAME,
            state_schema=AUTONOMOUS_PRACTICE_EPISODE_STATE_SCHEMA,
            state_contract=AUTONOMOUS_PRACTICE_EPISODE_STATE_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=validate_autonomous_practice_episode_state,
        )

    @staticmethod
    def _index_fields(item):
        return (
            item["episode_key"], item["episode_id"], item["session_id"], item["goal_spec_id"],
            item["outcome"]["class"], item["environment"]["target_profile_id"],
            item["content_hash"],
        )

    @classmethod
    def _insert(cls, db, item):
        body = zlib.compress(canonical_json(item).encode("utf-8"), 1)
        db.execute("INSERT INTO episodes VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (*cls._index_fields(item), body))

    def _legacy_digest(self):
        path = self.repository.path
        return sha256(path.read_bytes()).hexdigest() if path.exists() else ""

    @contextmanager
    def _transaction(self, *, write=False):
        # Share the v1 writer lock. Publish the indexed store only after the
        # validated import and first append commit together. Never rewrite v1.
        repo = self.repository
        path = repo.path.with_suffix(".sqlite3")
        with repo._thread_lock, repo._exclusive_file_lock():
            if not path.exists() and not write:
                state = repo._load_unlocked()
                yield None, state["revision"], len(state["records"]), state["records"]
                return
            creating = not path.exists()
            target = path
            if creating:
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                    target = Path(tmp.name)
            try:
                with closing(sqlite3.connect(target)) as db, db:
                    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    if creating:
                        state = repo._load_unlocked()
                        db.execute("CREATE TABLE metadata (revision INTEGER, total INTEGER, legacy_digest TEXT)")
                        db.execute("INSERT INTO metadata VALUES (?, ?, ?)", (state["revision"], len(state["records"]), self._legacy_digest()))
                        db.execute("""CREATE TABLE episodes (
                            episode_key TEXT UNIQUE, episode_id TEXT UNIQUE, session_id TEXT,
                            goal_spec_id TEXT, outcome TEXT, target TEXT, content_hash TEXT, body BLOB)""")
                        db.execute("CREATE INDEX by_session ON episodes(session_id)")
                        db.execute("CREATE INDEX by_target ON episodes(target)")
                        for item in state["records"]:
                            self._insert(db, item)
                    meta = db.execute("SELECT revision, total, legacy_digest FROM metadata").fetchone()
                    if not meta or meta[1] != db.execute("SELECT count(*) FROM episodes").fetchone()[0]:
                        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_COUNT_MISMATCH")
                    revision, total, digest = meta
                    if digest != self._legacy_digest():
                        raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_LEGACY_CHANGED")
                    yield db, revision, total, None
                if creating:
                    target.replace(path)
            except sqlite3.Error as exc:
                raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_DATABASE_ERROR") from exc
            finally:
                if creating:
                    target.unlink(missing_ok=True)

    @classmethod
    def _decode(cls, row):
        try:
            item = validate_autonomous_practice_episode(json.loads(zlib.decompress(row[-1])))
        except (zlib.error, ValueError) as exc:
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_RECORD_INVALID") from exc
        if row[:-1] != cls._index_fields(item):
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_INDEX_MISMATCH")
        return item

    def flush(self):
        pending = self._pending_projection
        if pending is not None:
            pending.result()

    @contextmanager
    def session_writer(self):
        """AP1 is the sole producer. At most one detached episode is in flight."""
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="ap2-evidence") as pool:
            def submit(project, **fields):
                self.flush()
                self._pending_projection = pool.submit(project, **fields)

            try:
                yield submit
            finally:
                self.flush()
                self._pending_projection = None

    def select(self, *, session_id="", goal_spec_id="", outcome_class="", target="", limit=-1, after_seq=None):
        self.flush()
        with self._transaction() as (db, revision, _, legacy):
            if db is None:
                records = [(seq, item) for seq, item in enumerate(legacy, 1)
                           if (after_seq is None or seq > after_seq)
                           and (not session_id or item["session_id"] == session_id)
                           and (not goal_spec_id or item["goal_spec_id"] == goal_spec_id)
                           and (not outcome_class or item["outcome"]["class"] == outcome_class)
                           and (not target or item["environment"]["target_profile_id"] in ("", target))]
                if after_seq is not None:
                    page = records[:limit]
                    return revision, [item for _, item in page], page[-1][0] if page else after_seq
                return revision, [item for _, item in (records[-limit:] if limit > 0 else records)]
            clauses, args = [], []
            for column, value in (("session_id", session_id), ("goal_spec_id", goal_spec_id), ("outcome", outcome_class)):
                if value:
                    clauses.append(column + " = ?")
                    args.append(value)
            if target:
                clauses.append("target IN ('', ?)")
                args.append(target)
            if after_seq is not None:
                # Append-only global sequence, independent of per-session attempt numbers.
                clauses.append("rowid > ?")
                page = db.execute("SELECT rowid, * FROM episodes WHERE " + " AND ".join(clauses)
                                  + " ORDER BY rowid LIMIT ?", (*args, after_seq, limit)).fetchall()
                return revision, [self._decode(row[1:]) for row in page], page[-1][0] if page else after_seq
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            rows = db.execute("SELECT * FROM episodes" + where + " ORDER BY rowid DESC LIMIT ?", (*args, limit))
            records = [self._decode(row) for row in rows]
            records.reverse()
            return revision, records

    def snapshot(self) -> AutonomousPracticeEpisodeSnapshot:
        revision, records = self.select()
        state = dict(_empty_state(), revision=revision, records=records)
        return AutonomousPracticeEpisodeSnapshot(revision, tuple(map(deep_freeze, records)), state_hash(state))

    def experience_records(self, target):
        _, records = self.select(target=target)
        return tuple(map(deep_freeze, records))

    def scoring_snapshot(self, target):
        self.flush()
        """Reuse only unchanged, validated rows from the last target. Never cache a score."""
        from automation_studio.practice_learning_feedback import _scoring_evidence

        with self._transaction() as (db, _, _, legacy):
            if db is None:
                return tuple(_scoring_evidence(item) for item in legacy
                             if item["environment"]["target_profile_id"] in ("", target))
            current = {}
            for row in db.execute("SELECT * FROM episodes WHERE target IN ('', ?) ORDER BY rowid", (target,)):
                # Compare the index AND actual compressed payload, not the stored hash alone.
                identity = (*row[:-1], sha256(row[-1]).digest())
                current[identity] = (self._score_rows[identity] if identity in self._score_rows
                                     else _scoring_evidence(self._decode(row)))
            self._score_rows = current
            return tuple(current.values())

    def append(self, episode: Mapping[str, Any], *, application_run_owner: Any = None) -> dict[str, Any]:
        normalized = validate_autonomous_practice_episode(episode)
        run = normalized["canonical_run"]
        if run.get("terminal_receipt"):
            from automation_studio.action_effect_verification import terminal_receipt_truth
            revalidate = getattr(application_run_owner, "revalidate_terminal_evidence", None)
            if not callable(revalidate):
                raise AutonomousPracticeEpisodeError("PRACTICE_CANONICAL_OWNER_REQUIRED")
            receipt = revalidate(run["run_id"], expected_receipt=run["terminal_receipt"])
            verification = normalized.get("postcondition", {}).get("verification") or {}
            if (run.get("receipt_hash") != safe_sha256_payload(receipt)
                or (verification and normalized.get("postcondition", {}).get("verification_hash")
                    != safe_sha256_payload(verification))):
                raise AutonomousPracticeEpisodeError("PRACTICE_TERMINAL_EVIDENCE_HASH_MISMATCH")
            truth = terminal_receipt_truth(receipt,
                postcondition_verification=normalized.get("postcondition", {}).get("verification"))
            if normalized["outcome"]["class"] == OUTCOME_SUCCESS and verification:
                producer_receipt = getattr(application_run_owner, "revalidate_postcondition_evidence", None)
                if not callable(producer_receipt):
                    raise AutonomousPracticeEpisodeError("PRACTICE_CAUSAL_PRODUCER_REQUIRED")
                producer_receipt(run["run_id"], expected_verification=verification)
            if normalized["outcome"]["class"] == OUTCOME_SUCCESS and not truth["verified_learning_eligible"]:
                raise AutonomousPracticeEpisodeError("PRACTICE_VERIFIED_TERMINAL_REQUIRED")
        # BEGIN IMMEDIATE serializes the key check and revision increment.
        with self._transaction(write=True) as (db, revision, total, _):
            row = db.execute("SELECT * FROM episodes WHERE episode_key = ?", (normalized["episode_key"],)).fetchone()
            if row is not None:
                if self._decode(row)["content_hash"] != normalized["content_hash"]:
                    raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_KEY_CONFLICT")
            else:
                if total >= self.max_records:
                    raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_REPOSITORY_FULL")
                self._insert(db, normalized)
                db.execute("UPDATE metadata SET revision = revision + 1, total = total + 1")
                revision += 1
        return {
            "schema": "autonomous_practice_episode_append_result_v0_1",
            "ok": True,
            "committed": row is None,
            "idempotent": row is not None,
            "episode_id": normalized["episode_id"],
            "content_hash": normalized["content_hash"],
            "repository_revision": revision,
        }

    def diagnostics(self) -> dict[str, Any]:
        with self._transaction() as (_, revision, count, _):
            full = count >= self.max_records
        return {
            "schema": "autonomous_practice_episode_store_diagnostics_v0_1",
            "contract": AUTONOMOUS_PRACTICE_EPISODE_CONTRACT,
            "root": str(self.root),
            "repository_revision": revision,
            "record_count": count,
            "max_records": self.max_records,
            "full": full,
            "append_only": True,
            "source_class": AUTONOMOUS_PRACTICE_SOURCE_CLASS,
            "human_demonstration_episode": False,
            "capability_truth": False,
            "capability_promotion_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_ownership_authority": False,
            "direct_input_authority": False,
            "restart_resume_authority": False,
        }


def _episode_summary(record: Mapping[str, Any]) -> dict[str, Any]:
    """Keep action linkage, cleanup and timing without embedding the full run and scene."""
    run = record["canonical_run"]
    receipt = run.get("terminal_receipt", {})
    post = record["postcondition"]
    baseline = post.get("verification", {}).get("baseline_admission", {})
    dispatch = baseline.get("input_dispatch", {}).get("last_check", {})
    compact = {key: receipt[key] for key in (
        "run_id", "ok", "runner_started", "identity_match", "unique_runner", "key_delivery") if key in receipt}
    cleanup = receipt.get("terminal_cleanup_receipt")
    if isinstance(cleanup, Mapping):
        compact["terminal_cleanup_receipt"] = {
            key: cleanup.get(key) for key in ("cleanup_complete", "terminal_input_release_confirmed")}
    admission = {key: baseline[key] for key in (
        "watch", "rejected_phase", "rejection_reason", "preparation") if key in baseline}
    if "issue_boundary_monotonic" in dispatch:
        admission["input_dispatch"] = {
            key: {"issue_boundary_monotonic": check["issue_boundary_monotonic"]}
            for key, check in baseline["input_dispatch"].items()
            if key in ("first_check", "last_check") and "issue_boundary_monotonic" in check}
    return {
        **{key: record[key] for key in ("session_id", "goal_spec_id", "attempt_sequence", "outcome")},
        "canonical_run": {"run_id": run["run_id"], "terminal_receipt": compact},
        "proposal": {"capability_ids": record["proposal"]["capability_ids"]},
        "postcondition": {**{key: post[key] for key in ("observed", "fresh_observation", "source_run_id")},
                          "verification": {"baseline_admission": admission}},
    }


class AutonomousPracticeEpisodeProjectionService:
    """Fail-soft AP1 -> AP2 persistence/provenance sink."""

    execution_authority = False
    capability_promotion_authority = False
    runtime_plan_authority = False
    runner_authority = False
    input_ownership_authority = False
    direct_input_authority = False
    restart_resume_authority = False

    def __init__(
        self,
        root: str | Path,
        *,
        activity_ledger_service: ActivityLedgerService | None = None,
        application_run_owner: Any = None,
    ) -> None:
        self._store = AutonomousPracticeEpisodeEvidenceStore(root)
        self._activity = activity_ledger_service
        self._application_run_owner = application_run_owner
        self._lock = threading.RLock()
        self._last_error = ""
        self._projection_failure_count = 0

    @property
    def store(self) -> AutonomousPracticeEpisodeEvidenceStore:
        return self._store

    def record(self, **episode_fields: Any) -> dict[str, Any]:
        try:
            episode = build_autonomous_practice_episode(**episode_fields)
            result = self._store.append(episode, application_run_owner=self._application_run_owner)
            with self._lock:
                self._last_error = ""
            if self._activity is not None:
                self._activity.append_best_effort(
                    event_key=f"practice-episode:{episode['episode_id']}:{episode['content_hash']}",
                    event_type=EVENT_LEARNING_EVIDENCE_COMMITTED,
                    subject_ref=safe_typed_ref("practice-episode", episode["episode_id"]),
                    subject_hash=episode["content_hash"],
                    parent_refs=(safe_typed_ref("practice-session", episode["session_id"]),),
                    source_refs=tuple(
                        ref
                        for ref in (
                            safe_typed_ref("run", episode["canonical_run"]["run_id"]) if episode["canonical_run"]["run_id"] else "",
                            episode["canonical_run"]["receipt_ref"],
                            episode["environment"]["before_scene_ref"],
                            episode["environment"]["decision_scene_ref"],
                            episode["environment"].get("after_scene_ref", ""),
                            episode.get("postcondition", {}).get("verification_ref", ""),
                            *tuple(episode.get("postcondition", {}).get("evidence_refs", []) or []),
                        )
                        if ref
                    ),
                    outcome=episode["outcome"]["class"],
                    authority_class=AUTHORITY_LEARNING_EVIDENCE,
                )
            return {**result, "episode": deepcopy(episode)}
        except Exception as exc:
            with self._lock:
                self._projection_failure_count += 1
                self._last_error = f"{type(exc).__name__}:{exc}"
            return {
                "schema": "autonomous_practice_episode_projection_result_v0_1",
                "ok": False,
                "committed": False,
                "reason": "AUTONOMOUS_PRACTICE_EPISODE_PROJECTION_FAILED",
                "error": self._last_error,
            }

    def status(self) -> dict[str, Any]:
        try:
            diagnostics = self._store.diagnostics()
            available = True
            store_error = ""
        except Exception as exc:
            diagnostics = {}
            available = False
            store_error = f"{type(exc).__name__}:{exc}"
        with self._lock:
            return {
                "schema": "autonomous_practice_episode_projection_status_v0_1",
                "available": available,
                "source_class": AUTONOMOUS_PRACTICE_SOURCE_CLASS,
                "source_kind": AUTONOMOUS_PRACTICE_SOURCE_KIND,
                "store": diagnostics,
                "projection_failure_count": int(self._projection_failure_count),
                "last_error": self._last_error or store_error,
                "fail_soft_projection": True,
                "read_only_queries": True,
                "human_demonstration_episode": False,
                "capability_truth": False,
                "capability_promotion_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_ownership_authority": False,
                "direct_input_authority": False,
                "restart_resume_authority": False,
            }

    def recent(self, *, limit: int = 50) -> dict[str, Any]:
        bounded = max(1, min(500, int(limit)))
        revision, records = self._store.select(limit=bounded)
        return {
            "schema": "autonomous_practice_episode_recent_v0_1",
            "repository_revision": revision,
            "records": records,
            "record_count": len(records),
            "read_only": True,
        }

    def query(
        self,
        *,
        session_id: str = "",
        goal_spec_id: str = "",
        outcome_class: str = "",
        limit: int = 200,
        summary_only: bool = False,
        after_seq: int | None = None,
    ) -> dict[str, Any]:
        bounded = max(1, min(1000, int(limit)))
        if outcome_class and outcome_class not in AUTONOMOUS_PRACTICE_OUTCOME_CLASSES:
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_QUERY_OUTCOME_INVALID")
        if after_seq is not None and (type(after_seq) is not int or not 0 <= after_seq < 2**63):
            raise AutonomousPracticeEpisodeError("AUTONOMOUS_PRACTICE_EPISODE_CURSOR_INVALID")
        revision, records, *cursor = self._store.select(
            session_id=stable_text(session_id), goal_spec_id=stable_text(goal_spec_id),
            outcome_class=outcome_class, limit=bounded, after_seq=after_seq)
        return {
            "schema": "autonomous_practice_episode_query_v0_1",
            **({"next_seq": cursor[0]} if cursor else {}),
            "repository_revision": revision,
            "records": [_episode_summary(r) for r in records] if summary_only else records,
            **({"summary_only": True} if summary_only else {}),
            "record_count": len(records),
            "read_only": True,
        }


__all__ = [
    "AUTONOMOUS_PRACTICE_EPISODE_SCHEMA",
    "AUTONOMOUS_PRACTICE_EPISODE_CONTRACT",
    "AUTONOMOUS_PRACTICE_EPISODE_SCHEMA_V0_1",
    "AUTONOMOUS_PRACTICE_EPISODE_CONTRACT_V0_1",
    "AUTONOMOUS_PRACTICE_EPISODE_STATE_SCHEMA",
    "AUTONOMOUS_PRACTICE_EPISODE_STATE_CONTRACT",
    "AUTONOMOUS_PRACTICE_EPISODE_FILENAME",
    "AUTONOMOUS_PRACTICE_SOURCE_CLASS",
    "AUTONOMOUS_PRACTICE_SOURCE_KIND",
    "AUTONOMOUS_PRACTICE_OUTCOME_CLASSES",
    "OUTCOME_SUCCESS",
    "OUTCOME_NO_ACTION",
    "OUTCOME_FAILURE",
    "OUTCOME_OBSERVATION_UNCERTAIN",
    "OUTCOME_CANCELLED",
    "OUTCOME_TAKEN_OVER",
    "OUTCOME_EMERGENCY_STOPPED",
    "AutonomousPracticeEpisodeError",
    "AutonomousPracticeEpisodeEvidenceStore",
    "AutonomousPracticeEpisodeProjectionService",
    "AutonomousPracticeEpisodeSnapshot",
    "autonomous_practice_episode_id",
    "build_autonomous_practice_episode",
    "compute_autonomous_practice_episode_content_hash",
    "validate_autonomous_practice_episode",
    "validate_autonomous_practice_episode_state",
]
