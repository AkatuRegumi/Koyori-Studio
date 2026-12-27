from __future__ import annotations

"""Read-only reliability assessment for self-authored Behavior learning evidence.

Phase 13B turns Phase 13A terminal evidence into a typed promotion-eligibility
assessment.  It does *not* promote or mutate an asset, select a behavior for
execution, create a RuntimePlan, dispatch input, or grant any Runner authority.

Eligibility is revision-scoped.  Evidence from different generated Blueprint
revisions is never pooled simply because it serves the same semantic goal.
Compatibility checks are explicit inputs: the evaluator can verify the exact
source Blueprint hash and compare the evidence's capability-catalog revision to
an independently recomputed current revision.  Missing checks fail closed for
promotion eligibility when the policy requires them.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from automation_studio.behavior_learning import (
    VERIFIED_FAILURE,
    VERIFIED_SUCCESS,
    BehaviorLearningEvidence,
    BehaviorLearningEvidenceStore,
)
from automation_studio.action_effect_verification import terminal_receipt_truth

BEHAVIOR_RELIABILITY_POLICY_SCHEMA = "behavior_reliability_policy_v0_1"
BEHAVIOR_RELIABILITY_ASSESSMENT_SCHEMA = "behavior_reliability_assessment_v0_1"
BEHAVIOR_RELIABILITY_SNAPSHOT_SCHEMA = "behavior_reliability_snapshot_v0_1"
BEHAVIOR_RELIABILITY_CONTRACT = (
    "revision_scoped_terminal_verified_evidence_reliability_explicit_policy_"
    "source_hash_and_capability_catalog_compatibility_failclosed_promotion_"
    "eligibility_only_no_asset_mutation_no_reuse_no_runner_authority_v0_1"
)

RELIABILITY_NOT_READY = "NOT_READY"
RELIABILITY_ELIGIBLE = "ELIGIBLE"
RELIABILITY_BLOCKED = "BLOCKED"
RELIABILITY_STALE = "STALE"
RELIABILITY_STATES = frozenset(
    {
        RELIABILITY_NOT_READY,
        RELIABILITY_ELIGIBLE,
        RELIABILITY_BLOCKED,
        RELIABILITY_STALE,
    }
)


class BehaviorReliabilityError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class BehaviorReliabilityPolicy:
    """Explicit, replaceable promotion-readiness policy.

    The defaults are intentionally conservative but are not embedded in the
    evaluator's algorithm: callers may inject another typed policy.  A policy
    can therefore evolve without changing evidence semantics or the Runner.
    """

    policy_id: str = "behavior.promotion.default.conservative.v1"
    min_verified_successes: int = 3
    max_verified_failures: int = 0
    min_success_ratio: float = 1.0
    require_source_hash_check: bool = True
    require_catalog_revision_check: bool = True
    schema: str = BEHAVIOR_RELIABILITY_POLICY_SCHEMA
    contract: str = BEHAVIOR_RELIABILITY_CONTRACT

    def __post_init__(self) -> None:
        if not _stable_text(self.policy_id):
            raise BehaviorReliabilityError("BEHAVIOR_RELIABILITY_POLICY_ID_EMPTY")
        if isinstance(self.min_verified_successes, bool) or int(self.min_verified_successes) < 1:
            raise BehaviorReliabilityError("BEHAVIOR_RELIABILITY_MIN_SUCCESSES_INVALID")
        if isinstance(self.max_verified_failures, bool) or int(self.max_verified_failures) < 0:
            raise BehaviorReliabilityError("BEHAVIOR_RELIABILITY_MAX_FAILURES_INVALID")
        ratio = float(self.min_success_ratio)
        if ratio < 0.0 or ratio > 1.0:
            raise BehaviorReliabilityError("BEHAVIOR_RELIABILITY_MIN_SUCCESS_RATIO_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "policy_id": self.policy_id,
            "min_verified_successes": int(self.min_verified_successes),
            "max_verified_failures": int(self.max_verified_failures),
            "min_success_ratio": float(self.min_success_ratio),
            "require_source_hash_check": bool(self.require_source_hash_check),
            "require_catalog_revision_check": bool(self.require_catalog_revision_check),
            "promotion_authority": False,
            "asset_mutation_authority": False,
            "reuse_authority": False,
            "runner_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BehaviorReliabilityAssessment:
    behavior_revision_id: str
    learning_scope_id: str
    goal_id: str
    environment_contract_id: str
    blueprint_sha256: str
    catalog_revision: str
    source_blueprint_path: str
    status: str
    reasons: tuple[str, ...]
    evidence_count: int
    verified_success_count: int
    verified_failure_count: int
    distinct_run_count: int
    success_ratio: float
    evidence_ids: tuple[str, ...]
    run_ids: tuple[str, ...]
    first_recorded_at_ms: int
    last_recorded_at_ms: int
    policy_id: str
    source_integrity_checked: bool
    source_integrity_ok: bool | None
    current_source_sha256: str
    catalog_compatibility_checked: bool
    catalog_compatible: bool | None
    current_catalog_revision: str
    schema: str = BEHAVIOR_RELIABILITY_ASSESSMENT_SCHEMA
    contract: str = BEHAVIOR_RELIABILITY_CONTRACT

    def __post_init__(self) -> None:
        if self.status not in RELIABILITY_STATES:
            raise BehaviorReliabilityError(f"BEHAVIOR_RELIABILITY_STATUS_INVALID: {self.status!r}")
        if not _stable_text(self.behavior_revision_id):
            raise BehaviorReliabilityError("BEHAVIOR_RELIABILITY_REVISION_ID_EMPTY")

    @property
    def promotion_eligible(self) -> bool:
        return self.status == RELIABILITY_ELIGIBLE

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "behavior_revision_id": self.behavior_revision_id,
            "learning_scope_id": self.learning_scope_id,
            "goal_id": self.goal_id,
            "environment_contract_id": self.environment_contract_id,
            "blueprint_sha256": self.blueprint_sha256,
            "catalog_revision": self.catalog_revision,
            "source_blueprint_path": self.source_blueprint_path,
            "status": self.status,
            "reasons": list(self.reasons),
            "evidence_count": int(self.evidence_count),
            "verified_success_count": int(self.verified_success_count),
            "verified_failure_count": int(self.verified_failure_count),
            "distinct_run_count": int(self.distinct_run_count),
            "success_ratio": float(self.success_ratio),
            "evidence_ids": list(self.evidence_ids),
            "run_ids": list(self.run_ids),
            "first_recorded_at_ms": int(self.first_recorded_at_ms),
            "last_recorded_at_ms": int(self.last_recorded_at_ms),
            "policy_id": self.policy_id,
            "source_integrity_checked": bool(self.source_integrity_checked),
            "source_integrity_ok": self.source_integrity_ok,
            "current_source_sha256": self.current_source_sha256,
            "catalog_compatibility_checked": bool(self.catalog_compatibility_checked),
            "catalog_compatible": self.catalog_compatible,
            "current_catalog_revision": self.current_catalog_revision,
            "promotion_eligible": bool(self.promotion_eligible),
            "promotion_performed": False,
            "asset_mutated": False,
            "behavior_reused": False,
            "runner_write": False,
            "input_authority": False,
        }


def _consistency_errors(records: Sequence[BehaviorLearningEvidence]) -> tuple[str, ...]:
    if not records:
        return ()
    first = records[0]
    fields = (
        "learning_scope_id",
        "goal_id",
        "environment_contract_id",
        "proposal_id",
        "recipe_id",
        "catalog_revision",
        "blueprint_sha256",
    )
    errors: list[str] = []
    for name in fields:
        expected = getattr(first, name)
        if any(getattr(item, name) != expected for item in records[1:]):
            errors.append(f"inconsistent_{name}")

    by_run: dict[str, set[str]] = {}
    for item in records:
        by_run.setdefault(item.run_id, set()).add(item.outcome)
    if any(len(outcomes) > 1 for outcomes in by_run.values()):
        errors.append("conflicting_terminal_outcomes_for_run")
    return tuple(errors)


class BehaviorReliabilityEvaluator:
    """Read-only evidence aggregator and promotion-eligibility evaluator."""

    def __init__(
        self,
        evidence_source: BehaviorLearningEvidenceStore | Iterable[BehaviorLearningEvidence],
        *,
        policy: BehaviorReliabilityPolicy | None = None,
    ) -> None:
        self._source = evidence_source
        self.policy = policy or BehaviorReliabilityPolicy()

    def _records(self) -> tuple[BehaviorLearningEvidence, ...]:
        if isinstance(self._source, BehaviorLearningEvidenceStore):
            return self._source.evidence()
        return tuple(self._source)

    def assess_revision(
        self,
        behavior_revision_id: str,
        *,
        current_catalog_revision: str = "",
        verify_source_integrity: bool = False,
    ) -> BehaviorReliabilityAssessment:
        revision_id = _stable_text(behavior_revision_id)
        if not revision_id:
            raise BehaviorReliabilityError("BEHAVIOR_RELIABILITY_REVISION_ID_EMPTY")
        records = tuple(item for item in self._records() if item.behavior_revision_id == revision_id
            and item.canonical_owner_revalidated and terminal_receipt_truth(item.terminal_receipt)["body_clean"]
            and terminal_receipt_truth(item.terminal_receipt)["effect_state"] in {"VERIFIED", "REJECTED"})
        if not records:
            return BehaviorReliabilityAssessment(
                behavior_revision_id=revision_id,
                learning_scope_id="",
                goal_id="",
                environment_contract_id="",
                blueprint_sha256="",
                catalog_revision="",
                source_blueprint_path="",
                status=RELIABILITY_NOT_READY,
                reasons=("no_verified_evidence",),
                evidence_count=0,
                verified_success_count=0,
                verified_failure_count=0,
                distinct_run_count=0,
                success_ratio=0.0,
                evidence_ids=(),
                run_ids=(),
                first_recorded_at_ms=0,
                last_recorded_at_ms=0,
                policy_id=self.policy.policy_id,
                source_integrity_checked=bool(verify_source_integrity),
                source_integrity_ok=None,
                current_source_sha256="",
                catalog_compatibility_checked=bool(_stable_text(current_catalog_revision)),
                catalog_compatible=None,
                current_catalog_revision=_stable_text(current_catalog_revision),
            )

        # A BehaviorLearningEvidenceStore returns successful evidence in canonical
        # commit order, which is stronger than millisecond wall-clock ordering.
        # Preserve that order so same-millisecond submissions still have a stable
        # first/latest meaning.  Bare iterables have no store commit authority, so
        # retain the historical deterministic timestamp/evidence-id fallback there.
        if not isinstance(self._source, BehaviorLearningEvidenceStore):
            records = tuple(sorted(records, key=lambda item: (item.recorded_at_ms, item.evidence_id)))
        first = records[0]
        latest = records[-1]
        success_count = sum(item.outcome == VERIFIED_SUCCESS for item in records)
        failure_count = sum(item.outcome == VERIFIED_FAILURE for item in records)
        distinct_runs = tuple(sorted({item.run_id for item in records}))
        total = success_count + failure_count
        success_ratio = float(success_count / total) if total else 0.0
        reasons: list[str] = list(_consistency_errors(records))

        source_checked = bool(verify_source_integrity)
        source_ok: bool | None = None
        current_source_sha = ""
        integrity_source = Path(latest.source_blueprint_path).expanduser().resolve(strict=False)
        if isinstance(self._source, BehaviorLearningEvidenceStore):
            integrity_source = self._source.resolve_integrity_source_path(latest)
        if source_checked:
            try:
                path = integrity_source
                if not path.exists() or not path.is_file():
                    source_ok = False
                    reasons.append("source_blueprint_missing")
                else:
                    current_source_sha = _file_sha256(path)
                    source_ok = current_source_sha == first.blueprint_sha256
                    if not source_ok:
                        reasons.append("source_blueprint_hash_mismatch")
            except OSError:
                source_ok = False
                reasons.append("source_blueprint_unreadable")

        current_catalog = _stable_text(current_catalog_revision)
        catalog_checked = bool(current_catalog)
        catalog_ok: bool | None = None
        if catalog_checked:
            catalog_ok = current_catalog == first.catalog_revision
            if not catalog_ok:
                reasons.append("catalog_revision_mismatch")

        consistency_blocked = bool(_consistency_errors(records))
        stale = bool(source_checked and source_ok is False) or bool(catalog_checked and catalog_ok is False)

        if consistency_blocked:
            status = RELIABILITY_BLOCKED
        elif stale:
            status = RELIABILITY_STALE
        elif failure_count > int(self.policy.max_verified_failures):
            status = RELIABILITY_BLOCKED
            reasons.append("verified_failure_limit_exceeded")
        else:
            readiness_missing = False
            if success_count < int(self.policy.min_verified_successes):
                readiness_missing = True
                reasons.append("minimum_verified_successes_not_met")
            if success_ratio < float(self.policy.min_success_ratio):
                readiness_missing = True
                reasons.append("minimum_success_ratio_not_met")
            if self.policy.require_source_hash_check and not source_checked:
                readiness_missing = True
                reasons.append("source_integrity_not_checked")
            if self.policy.require_catalog_revision_check and not catalog_checked:
                readiness_missing = True
                reasons.append("catalog_compatibility_not_checked")
            if readiness_missing:
                status = RELIABILITY_NOT_READY
            else:
                status = RELIABILITY_ELIGIBLE
                reasons.append("promotion_policy_satisfied")

        return BehaviorReliabilityAssessment(
            behavior_revision_id=revision_id,
            learning_scope_id=first.learning_scope_id,
            goal_id=first.goal_id,
            environment_contract_id=first.environment_contract_id,
            blueprint_sha256=first.blueprint_sha256,
            catalog_revision=first.catalog_revision,
            source_blueprint_path=integrity_source.as_posix(),
            status=status,
            reasons=tuple(dict.fromkeys(reasons)),
            evidence_count=len(records),
            verified_success_count=int(success_count),
            verified_failure_count=int(failure_count),
            distinct_run_count=len(distinct_runs),
            success_ratio=success_ratio,
            evidence_ids=tuple(item.evidence_id for item in records),
            run_ids=distinct_runs,
            first_recorded_at_ms=int(records[0].recorded_at_ms),
            last_recorded_at_ms=int(records[-1].recorded_at_ms),
            policy_id=self.policy.policy_id,
            source_integrity_checked=source_checked,
            source_integrity_ok=source_ok,
            current_source_sha256=current_source_sha,
            catalog_compatibility_checked=catalog_checked,
            catalog_compatible=catalog_ok,
            current_catalog_revision=current_catalog,
        )

    def snapshot(
        self,
        *,
        current_catalog_revision: str = "",
        verify_source_integrity: bool = False,
    ) -> dict[str, Any]:
        records = self._records()
        revision_ids = tuple(sorted({item.behavior_revision_id for item in records}))
        assessments = tuple(
            self.assess_revision(
                revision_id,
                current_catalog_revision=current_catalog_revision,
                verify_source_integrity=verify_source_integrity,
            )
            for revision_id in revision_ids
        )
        counts = {state: 0 for state in sorted(RELIABILITY_STATES)}
        for item in assessments:
            counts[item.status] = counts.get(item.status, 0) + 1
        return {
            "schema": BEHAVIOR_RELIABILITY_SNAPSHOT_SCHEMA,
            "contract": BEHAVIOR_RELIABILITY_CONTRACT,
            "policy": self.policy.to_dict(),
            "behavior_revision_count": len(assessments),
            "state_counts": counts,
            "eligible_revision_count": counts.get(RELIABILITY_ELIGIBLE, 0),
            "assessments": [item.to_dict() for item in assessments],
            "current_catalog_revision": _stable_text(current_catalog_revision),
            "source_integrity_checked": bool(verify_source_integrity),
            "promotion_eligibility_evaluation": True,
            "promotion_performed": False,
            "asset_mutation_enabled": False,
            "reuse_enabled": False,
            "runner_write_enabled": False,
            "input_authority": False,
        }


__all__ = [
    "BEHAVIOR_RELIABILITY_POLICY_SCHEMA",
    "BEHAVIOR_RELIABILITY_ASSESSMENT_SCHEMA",
    "BEHAVIOR_RELIABILITY_SNAPSHOT_SCHEMA",
    "BEHAVIOR_RELIABILITY_CONTRACT",
    "RELIABILITY_NOT_READY",
    "RELIABILITY_ELIGIBLE",
    "RELIABILITY_BLOCKED",
    "RELIABILITY_STALE",
    "BehaviorReliabilityError",
    "BehaviorReliabilityPolicy",
    "BehaviorReliabilityAssessment",
    "BehaviorReliabilityEvaluator",
]
