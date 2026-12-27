from __future__ import annotations

"""Host-owned evidence capture for self-authored Behavior learning.

Phase 13A records only terminal, attributable evidence from normal canonical
Saved Blueprint runs.  It does not promote assets, mutate Blueprints, choose a
strategy, create a RuntimePlan, dispatch input, or expose a Runner write path.

A learnable run must execute a normal Blueprint v2 document carrying the
canonical Phase 12 self-authoring provenance.  Success is recorded only when
the existing application owner confirms the exact terminal Receipt, matching
Goal effect proof and physical release. A failure also needs fresh negative
proof and the exact declared self-authoring postcondition failure. Cancellation, timeout, compile failure,
operator interruption and unrelated failures are not learning evidence.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import threading
import time
from typing import Any, Mapping

from automation_studio.blueprint_draft_authoring import BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA
from automation_studio.action_effect_verification import terminal_receipt_truth

BEHAVIOR_LEARNING_EVIDENCE_SCHEMA = "behavior_learning_evidence_v0_1"
BEHAVIOR_LEARNING_SNAPSHOT_SCHEMA = "behavior_learning_snapshot_v0_1"
BEHAVIOR_LEARNING_OBSERVATION_SCHEMA = "behavior_learning_observation_v0_1"
BEHAVIOR_LEARNING_CONTRACT = (
    "host_owned_terminal_self_authored_blueprint_verified_outcome_evidence_"
    "exact_source_hash_goal_environment_proposal_recipe_catalog_provenance_"
    "no_runner_write_no_blueprint_mutation_no_promotion_authority_v0_1"
)

VERIFIED_SUCCESS = "verified_success"
VERIFIED_FAILURE = "verified_failure"
LEARNABLE_OUTCOMES = frozenset({VERIFIED_SUCCESS, VERIFIED_FAILURE})


class BehaviorLearningError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(prefix: str, value: Any, *, length: int = 24) -> str:
    return f"{prefix}.{sha256(_canonical_json(value).encode('utf-8')).hexdigest()[:length]}"


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def behavior_learning_scope_id(goal_id: str, environment_contract_id: str) -> str:
    """Return the stable semantic learning-scope identity used by evidence and reuse.

    The scope deliberately excludes Blueprint revision/path so independently generated
    revisions for the same admitted semantic goal and environment can be compared
    without merging their revision-level reliability records.
    """

    goal = _stable_text(goal_id)
    environment = _stable_text(environment_contract_id)
    if not goal or not environment:
        raise BehaviorLearningError("BEHAVIOR_LEARNING_SCOPE_ID_INPUT_EMPTY")
    return _digest(
        "behavior.learning.scope",
        {"goal_id": goal, "environment_contract_id": environment},
    )


def _receipt_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        return dict(payload) if isinstance(payload, dict) else {}
    return {}


def _same_evidence_fact(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    # Submission wall time is not run identity or durable commit order. Retain
    # exact equality for every source, owner, terminal and verification fact.
    return {k: v for k, v in left.items() if k != "recorded_at_ms"} == {
        k: v for k, v in right.items() if k != "recorded_at_ms"}


@dataclass(frozen=True, slots=True)
class BehaviorLearningEvidence:
    evidence_id: str
    learning_scope_id: str
    behavior_revision_id: str
    goal_id: str
    environment_contract_id: str
    proposal_id: str
    recipe_id: str
    catalog_revision: str
    blueprint_sha256: str
    seed_source_sha256: str
    source_blueprint_path: str
    source_project_name: str
    run_id: str
    outcome: str
    terminal_reason: str
    error: str
    standard_compiler: bool
    unique_runner: bool
    second_runner: bool
    identity_match: bool
    runner_started: bool
    recorded_at_ms: int
    terminal_receipt: Mapping[str, Any] = field(default_factory=dict)
    canonical_owner_revalidated: bool = False
    schema: str = BEHAVIOR_LEARNING_EVIDENCE_SCHEMA
    contract: str = BEHAVIOR_LEARNING_CONTRACT

    def __post_init__(self) -> None:
        for label, value in (
            ("evidence_id", self.evidence_id),
            ("learning_scope_id", self.learning_scope_id),
            ("behavior_revision_id", self.behavior_revision_id),
            ("goal_id", self.goal_id),
            ("environment_contract_id", self.environment_contract_id),
            ("proposal_id", self.proposal_id),
            ("recipe_id", self.recipe_id),
            ("catalog_revision", self.catalog_revision),
            ("blueprint_sha256", self.blueprint_sha256),
            ("source_blueprint_path", self.source_blueprint_path),
            ("run_id", self.run_id),
        ):
            if not _stable_text(value):
                raise BehaviorLearningError(f"BEHAVIOR_LEARNING_{label.upper()}_EMPTY")
        if self.outcome not in LEARNABLE_OUTCOMES:
            raise BehaviorLearningError(f"BEHAVIOR_LEARNING_OUTCOME_INVALID: {self.outcome!r}")
        if not self.standard_compiler or not self.unique_runner or self.second_runner or not self.identity_match or not self.runner_started:
            raise BehaviorLearningError("BEHAVIOR_LEARNING_EXECUTION_PROVENANCE_INVALID")
        if int(self.recorded_at_ms) < 0:
            raise BehaviorLearningError("BEHAVIOR_LEARNING_RECORDED_AT_INVALID")

    @classmethod
    def from_dict(cls, payload: Any) -> "BehaviorLearningEvidence":
        if not isinstance(payload, dict):
            raise BehaviorLearningError("BEHAVIOR_LEARNING_EVIDENCE_OBJECT_REQUIRED")
        if _stable_text(payload.get("schema")) != BEHAVIOR_LEARNING_EVIDENCE_SCHEMA:
            raise BehaviorLearningError("BEHAVIOR_LEARNING_EVIDENCE_SCHEMA_UNSUPPORTED")
        if _stable_text(payload.get("contract")) != BEHAVIOR_LEARNING_CONTRACT:
            raise BehaviorLearningError("BEHAVIOR_LEARNING_EVIDENCE_CONTRACT_UNSUPPORTED")
        return cls(
            evidence_id=_stable_text(payload.get("evidence_id")),
            learning_scope_id=_stable_text(payload.get("learning_scope_id")),
            behavior_revision_id=_stable_text(payload.get("behavior_revision_id")),
            goal_id=_stable_text(payload.get("goal_id")),
            environment_contract_id=_stable_text(payload.get("environment_contract_id")),
            proposal_id=_stable_text(payload.get("proposal_id")),
            recipe_id=_stable_text(payload.get("recipe_id")),
            catalog_revision=_stable_text(payload.get("catalog_revision")),
            blueprint_sha256=_stable_text(payload.get("blueprint_sha256")),
            seed_source_sha256=_stable_text(payload.get("seed_source_sha256")),
            source_blueprint_path=_stable_text(payload.get("source_blueprint_path")),
            source_project_name=_stable_text(payload.get("source_project_name")),
            run_id=_stable_text(payload.get("run_id")),
            outcome=_stable_text(payload.get("outcome")),
            terminal_reason=_stable_text(payload.get("terminal_reason")),
            error=_stable_text(payload.get("error")),
            standard_compiler=bool(payload.get("standard_compiler", False)),
            unique_runner=bool(payload.get("unique_runner", False)),
            second_runner=bool(payload.get("second_runner", False)),
            identity_match=bool(payload.get("identity_match", False)),
            runner_started=bool(payload.get("runner_started", False)),
            recorded_at_ms=int(payload.get("recorded_at_ms", 0) or 0),
            terminal_receipt=deepcopy(dict(payload.get("terminal_receipt") or {})),
            canonical_owner_revalidated=payload.get("canonical_owner_revalidated") is True,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "evidence_id": self.evidence_id,
            "learning_scope_id": self.learning_scope_id,
            "behavior_revision_id": self.behavior_revision_id,
            "goal_id": self.goal_id,
            "environment_contract_id": self.environment_contract_id,
            "proposal_id": self.proposal_id,
            "recipe_id": self.recipe_id,
            "catalog_revision": self.catalog_revision,
            "blueprint_sha256": self.blueprint_sha256,
            "seed_source_sha256": self.seed_source_sha256,
            "source_blueprint_path": self.source_blueprint_path,
            "source_project_name": self.source_project_name,
            "run_id": self.run_id,
            "outcome": self.outcome,
            "terminal_reason": self.terminal_reason,
            "error": self.error,
            "standard_compiler": self.standard_compiler,
            "unique_runner": self.unique_runner,
            "second_runner": self.second_runner,
            "identity_match": self.identity_match,
            "runner_started": self.runner_started,
            "recorded_at_ms": int(self.recorded_at_ms),
            "terminal_receipt": deepcopy(dict(self.terminal_receipt)),
            "canonical_owner_revalidated": self.canonical_owner_revalidated,
            "terminal_verified_evidence": True,
            "runner_write_authority": False,
            "blueprint_mutation_authority": False,
            "promotion_authority": False,
            "strategy_memory_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BehaviorLearningObservationResult:
    observed: bool
    learnable: bool
    committed: bool
    reason: str
    evidence: BehaviorLearningEvidence | None = None
    repository_result: Mapping[str, Any] | None = None
    schema: str = BEHAVIOR_LEARNING_OBSERVATION_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "observed": bool(self.observed),
            "learnable": bool(self.learnable),
            "committed": bool(self.committed),
            "reason": self.reason,
            "evidence": self.evidence.to_dict() if self.evidence is not None else {},
            "repository_result": deepcopy(dict(self.repository_result or {})),
            "promotion_performed": False,
            "blueprint_mutated": False,
            "runner_write": False,
        }


def extract_behavior_learning_evidence(
    source_blueprint_path: str | Path,
    receipt_value: Any,
    *,
    clock_ms: Any | None = None,
) -> tuple[BehaviorLearningEvidence | None, str]:
    """Extract one attributable learning record from an already-terminal run.

    Returns ``(None, reason)`` for every non-learnable run.  This function never
    changes the source Blueprint and never infers success from input dispatch
    alone: the canonical terminal receipt plus the authored verification failure
    contract are the only accepted outcome sources.
    """

    receipt = _receipt_dict(receipt_value)
    if not receipt:
        return None, "receipt_missing"
    source = Path(source_blueprint_path).expanduser().resolve(strict=False)
    if not source.is_file():
        return None, "source_blueprint_missing"
    try:
        project = load_blueprint_v2(source)
    except Exception:
        return None, "source_blueprint_invalid"

    meta = dict(project.meta or {})
    draft = meta.get("self_authoring_draft")
    environment = meta.get("self_authoring_environment_contract")
    if not isinstance(draft, dict) or not isinstance(environment, dict):
        return None, "not_self_authored"
    if _stable_text(draft.get("schema")) != BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA:
        return None, "self_authoring_draft_schema_mismatch"
    if _stable_text(environment.get("schema")) != SELF_AUTHORING_ENVIRONMENT_SCHEMA:
        return None, "self_authoring_environment_schema_mismatch"
    if bool(meta.get("self_authoring_environment_seed_only", False)):
        return None, "environment_seed_not_learnable"
    if not bool(meta.get("contains_goal_behavior", False)):
        return None, "goal_behavior_marker_missing"

    goal_id = _stable_text(draft.get("goal_id"))
    proposal_id = _stable_text(draft.get("proposal_id"))
    recipe_id = _stable_text(draft.get("recipe_id"))
    catalog_revision = _stable_text(draft.get("catalog_revision"))
    environment_contract_id = _stable_text(environment.get("contract_id"))
    seed_source_sha256 = _stable_text(draft.get("seed_source_sha256"))
    if not all((goal_id, proposal_id, recipe_id, catalog_revision, environment_contract_id)):
        return None, "self_authoring_provenance_incomplete"

    standard_compiler = bool(receipt.get("standard_compiler", False))
    unique_runner = bool(receipt.get("unique_runner", False))
    second_runner = bool(receipt.get("second_runner", False))
    identity_match = bool(receipt.get("identity_match", False))
    runner_started = bool(receipt.get("runner_started", False))
    if not (standard_compiler and unique_runner and not second_runner and identity_match and runner_started):
        return None, "canonical_execution_provenance_incomplete"

    run_state = _stable_text(receipt.get("run_state")).lower()
    error = _stable_text(receipt.get("error"))
    terminal_reason = _stable_text(receipt.get("terminal_reason"))
    truth = terminal_receipt_truth(receipt)
    if not truth["canonical_terminal"] or truth["interrupted"] or not truth["body_clean"]:
        return None, "canonical_terminal_cleanup_unproved"
    verification = receipt.get("semantic_verification")
    if not isinstance(verification, Mapping) or verification.get("goal_id") != goal_id:
        return None, "causal_effect_goal_mismatch"
    if bool(receipt.get("ok", False)) and run_state == "completed" and not error:
        if not truth["verified_learning_eligible"]:
            return None, "causally_verified_success_required"
        outcome = VERIFIED_SUCCESS
    else:
        declared_failure = _stable_text(environment.get("failure_reason"))
        if not declared_failure:
            return None, "terminal_outcome_not_attributable"
        if error != declared_failure:
            # The canonical terminal-fail node retains the authored failure
            # separately from an exact preceding failure's diagnostic cause.
            # Compare the entire Runner-produced error and its provenance;
            # matching an error prefix alone would admit unrelated failures.
            provenance = receipt.get("failure_provenance")
            provenance = dict(provenance) if isinstance(provenance, Mapping) else {}
            cause_node = _stable_text(provenance.get("cause_node_id"))
            cause_outcome = _stable_text(provenance.get("cause_outcome"))
            cause_reason = _stable_text(provenance.get("cause_reason"))
            attributed = bool(
                provenance.get("authored_reason") == declared_failure
                and _stable_text(provenance.get("terminal_node_id"))
                and cause_node and cause_reason
                and cause_outcome in {"failure", "timeout", "cancelled_before_issue", "false"}
                and error == (
                    f"{declared_failure}; cause[{cause_node}/{cause_outcome}]: {cause_reason}"
                )
            )
            if not attributed:
                return None, "terminal_outcome_not_attributable"
        if run_state in {"cancelled", "stopped", "timed_out", "timeout"}:
            return None, "interrupted_run_not_learnable"
        if truth["effect_state"] != "REJECTED":
            return None, "causally_verified_failure_required"
        outcome = VERIFIED_FAILURE

    blueprint_sha = _file_sha256(source)
    if receipt.get("source_blueprint_sha256") != blueprint_sha:
        return None, "terminal_source_blueprint_hash_drift"
    learning_scope_id = behavior_learning_scope_id(goal_id, environment_contract_id)
    behavior_revision_id = _digest(
        "behavior.revision",
        {
            "learning_scope_id": learning_scope_id,
            "blueprint_sha256": blueprint_sha,
            "proposal_id": proposal_id,
            "recipe_id": recipe_id,
            "catalog_revision": catalog_revision,
        },
    )
    run_id = _stable_text(receipt.get("run_id"))
    if not run_id:
        return None, "run_id_missing"
    evidence_id = _digest(
        "behavior.evidence",
        {
            "run_id": run_id,
            "behavior_revision_id": behavior_revision_id,
            "outcome": outcome,
        },
        length=32,
    )
    now_ms = int((clock_ms or (lambda: int(time.time() * 1000)))())
    return BehaviorLearningEvidence(
        evidence_id=evidence_id,
        learning_scope_id=learning_scope_id,
        behavior_revision_id=behavior_revision_id,
        goal_id=goal_id,
        environment_contract_id=environment_contract_id,
        proposal_id=proposal_id,
        recipe_id=recipe_id,
        catalog_revision=catalog_revision,
        blueprint_sha256=blueprint_sha,
        seed_source_sha256=seed_source_sha256,
        source_blueprint_path=source.as_posix(),
        source_project_name=_stable_text(receipt.get("project_name")) or _stable_text(project.name),
        run_id=run_id,
        outcome=outcome,
        terminal_reason=terminal_reason,
        error=error,
        standard_compiler=standard_compiler,
        unique_runner=unique_runner,
        second_runner=second_runner,
        identity_match=identity_match,
        runner_started=runner_started,
        recorded_at_ms=now_ms,
        terminal_receipt=deepcopy(receipt),
    ), "learnable_terminal_evidence"


class BehaviorLearningEvidenceStore:
    """Process-local snapshot with optional host-owned durable repository."""

    def __init__(self, *, durable_repository: Any | None = None) -> None:
        self._lock = threading.RLock()
        self._repository = durable_repository
        self._revision = 0
        self._evidence: dict[str, BehaviorLearningEvidence] = {}
        self._commit_sequence: dict[str, int] = {}
        self._repository_status: dict[str, Any] = {
            "enabled": durable_repository is not None,
            "load_ok": True,
            "found": False,
            "blocked": False,
            "revision": 0,
            "error_code": "",
            "detail": "",
            "path": "",
            "location": {},
            "terminal_evidence_only": True,
        }
        self._last_observation: BehaviorLearningObservationResult | None = None
        if durable_repository is not None:
            self._restore()

    def _restore(self) -> None:
        load = self._repository.load()
        payload = load.to_dict() if hasattr(load, "to_dict") else dict(load or {})
        self._repository_status.update(
            {
                "load_ok": bool(payload.get("ok", False)),
                "found": bool(payload.get("found", False)),
                "blocked": bool(payload.get("blocked", False)),
                "error_code": _stable_text(payload.get("error_code")),
                "detail": _stable_text(payload.get("detail")),
                "path": _stable_text(payload.get("path")),
                "location": deepcopy(self._repository.location_diagnostics())
                if hasattr(self._repository, "location_diagnostics") else {},
            }
        )
        if not bool(payload.get("ok", False)):
            return
        state = payload.get("state")
        if not isinstance(state, dict) or not state:
            return
        revision = int(state.get("revision", 0) or 0)
        records = state.get("evidence", [])
        if not isinstance(records, list):
            self._repository_status.update({"load_ok": False, "blocked": True, "error_code": "BEHAVIOR_LEARNING_STATE_EVIDENCE_INVALID"})
            return
        restored: dict[str, BehaviorLearningEvidence] = {}
        restored_commit_sequence: dict[str, int] = {}
        try:
            for commit_sequence, item in enumerate(records, start=1):
                evidence = BehaviorLearningEvidence.from_dict(item)
                restored[evidence.evidence_id] = evidence
                restored_commit_sequence[evidence.evidence_id] = commit_sequence
        except Exception as exc:
            self._repository_status.update({"load_ok": False, "blocked": True, "error_code": "BEHAVIOR_LEARNING_STATE_EVIDENCE_INVALID", "detail": str(exc)})
            return
        self._revision = revision
        self._evidence = restored
        self._commit_sequence = restored_commit_sequence
        self._repository_status["revision"] = revision

    def resolve_integrity_source_path(self, evidence: BehaviorLearningEvidence) -> Path:
        """Resolve an immutable durable source archive when one exists.

        Evidence keeps the exact executed source path for provenance, even when Qt
        used an ephemeral canonical-run snapshot.  Reliability/promotion must not
        depend on that temporary path remaining alive, so a durable repository may
        provide a content-addressed copy of the exact executed Blueprint bytes.
        """
        original = Path(evidence.source_blueprint_path).expanduser().resolve(strict=False)
        if original.is_file():
            return original
        repository = self._repository
        resolver = getattr(repository, "resolve_blueprint_source", None) if repository is not None else None
        if callable(resolver):
            try:
                resolved = resolver(evidence.blueprint_sha256)
            except Exception:
                resolved = None
            if resolved is not None:
                return Path(resolved).expanduser().resolve(strict=False)
        return original

    def ensure_durable_source_archive(self, source_blueprint_path: str | Path) -> dict[str, Any]:
        """Backfill a durable exact-source archive for already-recorded evidence.

        This is intentionally evidence-driven: the supplied Blueprint is archived
        only when its exact SHA-256 matches at least one existing verified revision.
        It creates no evidence and grants no promotion/reuse/runtime authority.
        """
        source = Path(source_blueprint_path).expanduser().resolve(strict=False)
        if not source.is_file():
            return {
                "ok": False,
                "matched": False,
                "archived": False,
                "source_path": str(source),
                "error_code": "BEHAVIOR_LEARNING_SOURCE_BLUEPRINT_MISSING",
            }
        try:
            source_sha = _file_sha256(source)
        except OSError as exc:
            return {
                "ok": False,
                "matched": False,
                "archived": False,
                "source_path": str(source),
                "error_code": "BEHAVIOR_LEARNING_SOURCE_BLUEPRINT_UNREADABLE",
                "detail": str(exc),
            }
        with self._lock:
            matching = tuple(item for item in self._evidence.values() if item.blueprint_sha256 == source_sha)
        if not matching:
            return {
                "ok": True,
                "matched": False,
                "archived": False,
                "source_path": str(source),
                "blueprint_sha256": source_sha,
                "matching_revision_ids": [],
                "runtime_authority": False,
                "promotion_performed": False,
            }
        repository = self._repository
        archiver = getattr(repository, "archive_blueprint_source", None) if repository is not None else None
        if not callable(archiver):
            return {
                "ok": False,
                "matched": True,
                "archived": False,
                "source_path": str(source),
                "blueprint_sha256": source_sha,
                "matching_revision_ids": sorted({item.behavior_revision_id for item in matching}),
                "error_code": "BEHAVIOR_LEARNING_DURABLE_SOURCE_ARCHIVE_UNAVAILABLE",
            }
        try:
            result = archiver(source, source_sha)
            payload = result.to_dict() if hasattr(result, "to_dict") else dict(result or {})
        except Exception as exc:
            return {
                "ok": False,
                "matched": True,
                "archived": False,
                "source_path": str(source),
                "blueprint_sha256": source_sha,
                "matching_revision_ids": sorted({item.behavior_revision_id for item in matching}),
                "error_code": "BEHAVIOR_LEARNING_DURABLE_SOURCE_ARCHIVE_FAILED",
                "detail": str(exc),
            }
        payload.update(
            {
                "matched": True,
                "matching_revision_ids": sorted({item.behavior_revision_id for item in matching}),
                "runtime_authority": False,
                "promotion_performed": False,
            }
        )
        return payload

    def observe_terminal_receipt(
        self,
        source_blueprint_path: str | Path,
        receipt_value: Any,
        *,
        application_run_owner: Any = None,
    ) -> BehaviorLearningObservationResult:
        evidence, reason = extract_behavior_learning_evidence(source_blueprint_path, receipt_value)
        if evidence is None:
            result = BehaviorLearningObservationResult(
                observed=True, learnable=False, committed=False, reason=reason
            )
            with self._lock:
                self._last_observation = result
            return result

        resolver = getattr(application_run_owner, "revalidate_terminal_evidence", None)
        if not callable(resolver):
            return BehaviorLearningObservationResult(True, False, False, "canonical_application_owner_required")
        try:
            resolver(evidence.run_id, expected_receipt=receipt_value)
        except Exception as exc:
            return BehaviorLearningObservationResult(True, False, False, f"canonical_owner_revalidation_failed:{exc}")
        from dataclasses import replace
        evidence = replace(evidence, canonical_owner_revalidated=True)

        repository_result: dict[str, Any] = {}
        repository = self._repository
        archiver = getattr(repository, "archive_blueprint_source", None) if repository is not None else None
        if callable(archiver):
            try:
                archive_result = archiver(source_blueprint_path, evidence.blueprint_sha256)
                archive_payload = (
                    archive_result.to_dict()
                    if hasattr(archive_result, "to_dict")
                    else dict(archive_result or {})
                )
            except Exception as exc:
                archive_payload = {
                    "ok": False,
                    "error_code": "BEHAVIOR_LEARNING_SOURCE_ARCHIVE_FAILED",
                    "detail": str(exc),
                }
            repository_result["source_archive"] = archive_payload
            if not bool(archive_payload.get("ok", False)):
                result = BehaviorLearningObservationResult(
                    observed=True,
                    learnable=True,
                    committed=False,
                    reason=_stable_text(archive_payload.get("error_code")) or "durable_source_archive_failed",
                    evidence=evidence,
                    repository_result=repository_result,
                )
                with self._lock:
                    self._last_observation = result
                return result

        with self._lock:
            existing = self._evidence.get(evidence.evidence_id)
            if existing is not None:
                if not _same_evidence_fact(existing.to_dict(), evidence.to_dict()):
                    result = BehaviorLearningObservationResult(True, True, False,
                        "evidence_identity_conflict", evidence=evidence)
                    self._last_observation = result
                    return result
                result = BehaviorLearningObservationResult(
                    observed=True,
                    learnable=True,
                    committed=False,
                    reason="evidence_already_recorded",
                    evidence=existing,
                )
                self._last_observation = result
                return result

            if self._repository is not None:
                try:
                    commit = self._repository.append_evidence(evidence.to_dict())
                except Exception as exc:
                    result = BehaviorLearningObservationResult(True, True, False,
                        "durable_commit_failed", evidence=evidence,
                        repository_result={"ok": False, "committed": False, "detail": str(exc)})
                    self._last_observation = result
                    return result
                commit_payload = commit.to_dict() if hasattr(commit, "to_dict") else dict(commit or {})
                if repository_result:
                    repository_result["evidence_commit"] = commit_payload
                else:
                    repository_result = commit_payload
                authority_payload = commit_payload
                confirmed_duplicate = bool(authority_payload.get("duplicate") is True and any(
                    isinstance(item, dict) and _same_evidence_fact(item, evidence.to_dict())
                    for item in (authority_payload.get("state") or {}).get("evidence", [])))
                if not bool(authority_payload.get("ok", False)) or not (
                    authority_payload.get("committed") is True or confirmed_duplicate):
                    result = BehaviorLearningObservationResult(
                        observed=True,
                        learnable=True,
                        committed=False,
                        reason=_stable_text(authority_payload.get("error_code")) or "durable_commit_failed",
                        evidence=evidence,
                        repository_result=repository_result,
                    )
                    self._last_observation = result
                    return result
                state = authority_payload.get("state") if isinstance(authority_payload.get("state"), dict) else {}
                self._revision = int(state.get("revision", authority_payload.get("committed_revision", self._revision)) or self._revision)
                # Repository append is the cross-process authority.  Refresh the
                # local map from the returned canonical state to avoid lost updates.
                records = state.get("evidence", []) if isinstance(state, dict) else []
                if isinstance(records, list) and records:
                    refreshed: dict[str, BehaviorLearningEvidence] = {}
                    refreshed_commit_sequence: dict[str, int] = {}
                    for commit_sequence, item in enumerate(records, start=1):
                        restored = BehaviorLearningEvidence.from_dict(item)
                        refreshed[restored.evidence_id] = restored
                        refreshed_commit_sequence[restored.evidence_id] = commit_sequence
                    self._evidence = refreshed
                    self._commit_sequence = refreshed_commit_sequence
                else:
                    self._evidence[evidence.evidence_id] = evidence
                    self._commit_sequence[evidence.evidence_id] = max(self._commit_sequence.values(), default=0) + 1
                self._repository_status["revision"] = self._revision
                durable_committed = bool(authority_payload.get("committed", False))
                durable_duplicate = bool(authority_payload.get("duplicate", False))
                if durable_duplicate and not durable_committed:
                    result = BehaviorLearningObservationResult(
                        observed=True,
                        learnable=True,
                        committed=False,
                        reason="evidence_already_recorded_durable",
                        evidence=self._evidence.get(evidence.evidence_id, evidence),
                        repository_result=repository_result,
                    )
                    self._last_observation = result
                    return result
            else:
                self._revision += 1
                self._evidence[evidence.evidence_id] = evidence
                self._commit_sequence[evidence.evidence_id] = self._revision

            result = BehaviorLearningObservationResult(
                observed=True,
                learnable=True,
                committed=True,
                reason="verified_terminal_evidence_recorded",
                evidence=evidence,
                repository_result=repository_result,
            )
            self._last_observation = result
            return result

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            records = list(self._evidence.values())
            success_count = sum(item.outcome == VERIFIED_SUCCESS for item in records)
            failure_count = sum(item.outcome == VERIFIED_FAILURE for item in records)
            scopes = {item.learning_scope_id for item in records}
            revisions = {item.behavior_revision_id for item in records}
            return {
                "schema": BEHAVIOR_LEARNING_SNAPSHOT_SCHEMA,
                "contract": BEHAVIOR_LEARNING_CONTRACT,
                "revision": int(self._revision),
                "evidence_count": len(records),
                "verified_success_count": int(success_count),
                "verified_failure_count": int(failure_count),
                "learning_scope_count": len(scopes),
                "behavior_revision_count": len(revisions),
                "repository": deepcopy(self._repository_status),
                "last_observation": self._last_observation.to_dict() if self._last_observation is not None else {},
                "terminal_evidence_only": True,
                "runner_write_enabled": False,
                "blueprint_mutation_enabled": False,
                "promotion_enabled": False,
                "reuse_enabled": False,
                "strategy_memory_write_enabled": False,
            }

    def evidence(self) -> tuple[BehaviorLearningEvidence, ...]:
        with self._lock:
            # Successful store/repository commit order is the authoritative
            # observation order.  recorded_at_ms is wall-clock metadata only and
            # can collide within one millisecond; evidence_id is content-derived
            # and therefore cannot express submission order.  The private monotonic
            # commit sequence is rebuilt from the durable repository's append-only
            # canonical evidence list on restore/refresh.
            return tuple(
                sorted(
                    self._evidence.values(),
                    key=lambda item: self._commit_sequence[item.evidence_id],
                )
            )


__all__ = [
    "BEHAVIOR_LEARNING_EVIDENCE_SCHEMA",
    "BEHAVIOR_LEARNING_SNAPSHOT_SCHEMA",
    "BEHAVIOR_LEARNING_OBSERVATION_SCHEMA",
    "BEHAVIOR_LEARNING_CONTRACT",
    "behavior_learning_scope_id",
    "VERIFIED_SUCCESS",
    "VERIFIED_FAILURE",
    "BehaviorLearningError",
    "BehaviorLearningEvidence",
    "BehaviorLearningObservationResult",
    "BehaviorLearningEvidenceStore",
    "extract_behavior_learning_evidence",
]
