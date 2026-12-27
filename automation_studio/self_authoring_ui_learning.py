from __future__ import annotations

"""Learning/reliability/promotion projection for the normal Self-Authoring UI.

Phase 14D exposes existing Phase 13 facts to the workbench and provides one
explicit authoring action: promote the *current exact saved behavior revision*
when the sealed reliability policy says ELIGIBLE.  Promotion is written as a
normal reusable Blueprint through Phase 13C and registered in the explicit
Learned Behavior Library index.  This module never runs a Blueprint or owns
runtime/input authority.
"""

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

from automation_studio.behavior_learning import (
    BehaviorLearningEvidenceStore,
    behavior_learning_scope_id,
)
from automation_studio.behavior_learning_repository import (
    DurableBehaviorLearningRepository,
    create_default_durable_behavior_learning_repository,
)
from automation_studio.behavior_promotion import (
    BehaviorPromotionRequest,
    BehaviorPromotionResult,
    BehaviorPromotionService,
)
from automation_studio.behavior_reliability import (
    RELIABILITY_ELIGIBLE,
    BehaviorReliabilityAssessment,
    BehaviorReliabilityEvaluator,
)
from automation_studio.blueprint_v2 import BlueprintV2Project
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.learned_behavior_library import (
    LearnedBehaviorLibraryRepository,
    create_default_learned_behavior_library_repository,
)
from automation_studio.learned_capability_manifest import manifest_path_for_blueprint
from automation_studio.nodes import NodeRegistry


SELF_AUTHORING_UI_LEARNING_SCHEMA = "self_authoring_ui_learning_status_v0_1"
SELF_AUTHORING_UI_PROMOTION_SCHEMA = "self_authoring_ui_explicit_promotion_result_v0_1"
SELF_AUTHORING_UI_LEARNING_CONTRACT = (
    "normal_workbench_readonly_terminal_learning_reliability_projection_plus_explicit_exact_current_"
    "eligible_revision_to_phase13c_promotion_and_indexed_learned_library_no_runtime_no_input_no_auto_promotion_v0_1"
)


class SelfAuthoringUiLearningError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "SELF_AUTHORING_UI_LEARNING_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class SelfAuthoringUiLearningRevision:
    behavior_revision_id: str
    status: str
    blueprint_sha256: str
    evidence_count: int
    verified_success_count: int
    verified_failure_count: int
    success_ratio: float
    source_integrity_ok: bool | None
    catalog_compatible: bool | None
    reasons: tuple[str, ...]
    matches_current_saved_blueprint: bool
    already_promoted: bool
    promotion_ready: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "behavior_revision_id": self.behavior_revision_id,
            "status": self.status,
            "blueprint_sha256": self.blueprint_sha256,
            "evidence_count": self.evidence_count,
            "verified_success_count": self.verified_success_count,
            "verified_failure_count": self.verified_failure_count,
            "success_ratio": self.success_ratio,
            "source_integrity_ok": self.source_integrity_ok,
            "catalog_compatible": self.catalog_compatible,
            "reasons": list(self.reasons),
            "matches_current_saved_blueprint": self.matches_current_saved_blueprint,
            "already_promoted": self.already_promoted,
            "promotion_ready": self.promotion_ready,
        }


@dataclass(frozen=True, slots=True)
class SelfAuthoringUiLearningStatus:
    applicable: bool
    project_path: str
    project_dirty: bool
    current_blueprint_sha256: str
    goal_id: str
    environment_contract_id: str
    learning_scope_id: str
    current_catalog_revision: str
    revisions: tuple[SelfAuthoringUiLearningRevision, ...] = field(default_factory=tuple)
    library: dict[str, Any] = field(default_factory=dict)
    evidence_repository: dict[str, Any] = field(default_factory=dict)
    detail: str = ""
    schema: str = SELF_AUTHORING_UI_LEARNING_SCHEMA
    contract: str = SELF_AUTHORING_UI_LEARNING_CONTRACT

    @property
    def promotion_ready_revision_ids(self) -> tuple[str, ...]:
        return tuple(item.behavior_revision_id for item in self.revisions if item.promotion_ready)

    @property
    def eligible_revision_count(self) -> int:
        return sum(item.status == RELIABILITY_ELIGIBLE for item in self.revisions)

    @property
    def verified_evidence_count(self) -> int:
        return sum(item.evidence_count for item in self.revisions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "applicable": self.applicable,
            "project_path": self.project_path,
            "project_dirty": self.project_dirty,
            "current_blueprint_sha256": self.current_blueprint_sha256,
            "goal_id": self.goal_id,
            "environment_contract_id": self.environment_contract_id,
            "learning_scope_id": self.learning_scope_id,
            "current_catalog_revision": self.current_catalog_revision,
            "revisions": [item.to_dict() for item in self.revisions],
            "eligible_revision_count": self.eligible_revision_count,
            "verified_evidence_count": self.verified_evidence_count,
            "promotion_ready_revision_ids": list(self.promotion_ready_revision_ids),
            "library": dict(self.library or {}),
            "evidence_repository": dict(self.evidence_repository or {}),
            "detail": self.detail,
            "projection_only": True,
            "runtime_plan_execution": False,
            "runner_created": False,
            "input_authority": False,
            "auto_promotion": False,
        }


@dataclass(frozen=True, slots=True)
class SelfAuthoringUiPromotionResult:
    promotion: BehaviorPromotionResult
    library_registration: dict[str, Any]
    library_snapshot: dict[str, Any]
    schema: str = SELF_AUTHORING_UI_PROMOTION_SCHEMA
    contract: str = SELF_AUTHORING_UI_LEARNING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "promotion": self.promotion.to_dict(),
            "library_registration": dict(self.library_registration),
            "library_snapshot": dict(self.library_snapshot),
            "explicit_user_operation": True,
            "auto_promotion": False,
            "runtime_plan_execution": False,
            "runner_created": False,
            "input_authority": False,
        }


def _scope_from_project(project: BlueprintV2Project) -> tuple[str, str, str]:
    meta = dict(getattr(project, "meta", {}) or {})
    draft = meta.get("self_authoring_draft")
    environment = meta.get("self_authoring_environment_contract")
    if not isinstance(draft, dict) or not isinstance(environment, dict):
        return "", "", ""
    goal_id = _stable_text(draft.get("goal_id"))
    environment_id = _stable_text(environment.get("contract_id"))
    if not goal_id or not environment_id:
        return "", "", ""
    return goal_id, environment_id, behavior_learning_scope_id(goal_id, environment_id)


def _store_from_repository(repository: DurableBehaviorLearningRepository) -> BehaviorLearningEvidenceStore:
    return BehaviorLearningEvidenceStore(durable_repository=repository)


def inspect_self_authoring_ui_learning_status(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    project_path: str | Path | None,
    dirty: bool,
    learning_repository: DurableBehaviorLearningRepository | None = None,
    library_repository: LearnedBehaviorLibraryRepository | None = None,
) -> SelfAuthoringUiLearningStatus:
    learning_repo = learning_repository or create_default_durable_behavior_learning_repository()
    library_repo = library_repository or create_default_learned_behavior_library_repository()
    library_snapshot = library_repo.snapshot(validate_assets=True)
    store = _store_from_repository(learning_repo)
    store_snapshot = store.snapshot()
    goal_id, environment_id, scope_id = _scope_from_project(project)
    source = Path(project_path).expanduser().resolve(strict=False) if project_path else None
    current_sha = ""
    if source is not None and source.is_file() and not dirty:
        try:
            current_sha = _file_sha256(source)
        except OSError:
            current_sha = ""
    catalog_revision = build_capability_catalog_snapshot(registry).catalog_revision
    if not scope_id:
        return SelfAuthoringUiLearningStatus(
            applicable=False,
            project_path=source.as_posix() if source is not None else "",
            project_dirty=bool(dirty),
            current_blueprint_sha256=current_sha,
            goal_id="",
            environment_contract_id="",
            learning_scope_id="",
            current_catalog_revision=catalog_revision,
            revisions=(),
            library=library_snapshot,
            evidence_repository=dict(store_snapshot.get("repository", {}) or {}),
            detail="active Blueprint is not a self-authored goal behavior",
        )

    evaluator = BehaviorReliabilityEvaluator(store)
    reliability = evaluator.snapshot(
        current_catalog_revision=catalog_revision,
        verify_source_integrity=True,
    )
    promoted_ids = {
        _stable_text(item.get("behavior_revision_id"))
        for item in list(library_snapshot.get("entries", []) or [])
        if _stable_text(item.get("behavior_revision_id")) and item.get("integrity_ok") is True
    }
    revisions: list[SelfAuthoringUiLearningRevision] = []
    for raw in list(reliability.get("assessments", []) or []):
        if _stable_text(raw.get("learning_scope_id")) != scope_id:
            continue
        revision_id = _stable_text(raw.get("behavior_revision_id"))
        matches_current = bool(current_sha and _stable_text(raw.get("blueprint_sha256")) == current_sha)
        already_promoted = revision_id in promoted_ids
        promotion_ready = bool(
            not dirty
            and matches_current
            and _stable_text(raw.get("status")) == RELIABILITY_ELIGIBLE
            and bool(raw.get("promotion_eligible", False))
            and not already_promoted
        )
        revisions.append(
            SelfAuthoringUiLearningRevision(
                behavior_revision_id=revision_id,
                status=_stable_text(raw.get("status")),
                blueprint_sha256=_stable_text(raw.get("blueprint_sha256")),
                evidence_count=int(raw.get("evidence_count", 0) or 0),
                verified_success_count=int(raw.get("verified_success_count", 0) or 0),
                verified_failure_count=int(raw.get("verified_failure_count", 0) or 0),
                success_ratio=float(raw.get("success_ratio", 0.0) or 0.0),
                source_integrity_ok=raw.get("source_integrity_ok"),
                catalog_compatible=raw.get("catalog_compatible"),
                reasons=tuple(str(item) for item in list(raw.get("reasons", []) or [])),
                matches_current_saved_blueprint=matches_current,
                already_promoted=already_promoted,
                promotion_ready=promotion_ready,
            )
        )
    revisions.sort(key=lambda item: (not item.matches_current_saved_blueprint, item.behavior_revision_id))
    return SelfAuthoringUiLearningStatus(
        applicable=True,
        project_path=source.as_posix() if source is not None else "",
        project_dirty=bool(dirty),
        current_blueprint_sha256=current_sha,
        goal_id=goal_id,
        environment_contract_id=environment_id,
        learning_scope_id=scope_id,
        current_catalog_revision=catalog_revision,
        revisions=tuple(revisions),
        library=library_snapshot,
        evidence_repository=dict(store_snapshot.get("repository", {}) or {}),
        detail="terminal verified evidence + Phase 13B reliability projected for the active semantic learning scope",
    )


def promote_current_self_authored_behavior_to_library(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    project_path: str | Path | None,
    dirty: bool,
    behavior_revision_id: str,
    learning_repository: DurableBehaviorLearningRepository | None = None,
    library_repository: LearnedBehaviorLibraryRepository | None = None,
) -> SelfAuthoringUiPromotionResult:
    revision_id = _stable_text(behavior_revision_id)
    if not revision_id:
        raise SelfAuthoringUiLearningError("SELF_AUTHORING_UI_PROMOTION_REVISION_REQUIRED")
    learning_repo = learning_repository or create_default_durable_behavior_learning_repository()
    library_repo = library_repository or create_default_learned_behavior_library_repository()
    status = inspect_self_authoring_ui_learning_status(
        project,
        registry,
        project_path=project_path,
        dirty=dirty,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    revision = next((item for item in status.revisions if item.behavior_revision_id == revision_id), None)
    if revision is None:
        raise SelfAuthoringUiLearningError("SELF_AUTHORING_UI_PROMOTION_REVISION_NOT_IN_ACTIVE_SCOPE", revision_id)
    if not revision.promotion_ready:
        raise SelfAuthoringUiLearningError(
            "SELF_AUTHORING_UI_PROMOTION_NOT_READY",
            f"status={revision.status}; matches_current={revision.matches_current_saved_blueprint}; already_promoted={revision.already_promoted}; dirty={dirty}",
        )

    store = _store_from_repository(learning_repo)
    evaluator = BehaviorReliabilityEvaluator(store)
    destination = library_repo.destination_for_revision(revision_id)
    if destination.exists():
        raise SelfAuthoringUiLearningError("SELF_AUTHORING_UI_PROMOTION_DESTINATION_EXISTS", destination.as_posix())
    destination.parent.mkdir(parents=True, exist_ok=True)
    promotion: BehaviorPromotionResult | None = None
    try:
        promotion = BehaviorPromotionService(evaluator, registry).promote(
            BehaviorPromotionRequest(
                behavior_revision_id=revision_id,
                destination_path=destination,
                explicit_promotion_requested=True,
                request_id=f"self_authoring_ui_promotion:{revision_id}",
            ),
            current_catalog_revision=status.current_catalog_revision,
        )
        registration = library_repo.register_promotion(promotion)
        registration_payload = registration.to_dict()
        if not registration.ok:
            raise SelfAuthoringUiLearningError(
                registration.error_code or "SELF_AUTHORING_UI_LIBRARY_REGISTRATION_FAILED",
                registration.detail,
            )
    except Exception:
        if promotion is not None:
            manifest_path = manifest_path_for_blueprint(destination)
            for artifact in (manifest_path, destination):
                if artifact.is_file():
                    try:
                        artifact.unlink()
                    except OSError:
                        pass
        raise
    return SelfAuthoringUiPromotionResult(
        promotion=promotion,
        library_registration=registration_payload,
        library_snapshot=library_repo.snapshot(validate_assets=True),
    )


def learned_behavior_paths_for_goal_authoring(
    library_repository: LearnedBehaviorLibraryRepository | None = None,
) -> tuple[Path, ...]:
    repository = library_repository or create_default_learned_behavior_library_repository()
    return repository.discoverable_asset_paths()


__all__ = [
    "SELF_AUTHORING_UI_LEARNING_SCHEMA",
    "SELF_AUTHORING_UI_PROMOTION_SCHEMA",
    "SELF_AUTHORING_UI_LEARNING_CONTRACT",
    "SelfAuthoringUiLearningError",
    "SelfAuthoringUiLearningRevision",
    "SelfAuthoringUiLearningStatus",
    "SelfAuthoringUiPromotionResult",
    "inspect_self_authoring_ui_learning_status",
    "promote_current_self_authored_behavior_to_library",
    "learned_behavior_paths_for_goal_authoring",
]
