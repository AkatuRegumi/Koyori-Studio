from __future__ import annotations

"""P2S4 missing-skill escalation over the sealed P2S3 Player-2 product path.

P2S4 does not add another skill system or execution path.  It delegates an
ordinary turn exactly once to the sealed P2S3 coordinator.  Only the two exact
P2S0 planning terminals that mean "no reusable learned skill is available for
this current grounded need" are converted into a bounded, inert product request:

    P2S3 / P2S0 reuse-first miss
    -> TEACH_OR_AUTHOR_REQUIRED
    -> explicit existing Guided Teaching or Brain Authoring product surface
    -> existing reviewed Learned Capability admission
    -> existing Library truth
    -> derived Registry synchronization
    -> a later explicit fresh P2S3 turn reuses the admitted skill normally.

The bridge never invokes a model/provider, starts Guided Teaching, authors a
Blueprint, admits a Learned Capability, mutates Library/Registry truth, checks
Player-1 ownership, acquires input, retries the turn, or schedules a follow-up.
Those operations remain owned by their already-existing product contracts.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from typing import Any, Mapping

from automation_studio.canonical_application_run_service import ApplicationRunOwner
from automation_studio.brain_authoring_contract import BRAIN_AUTHORING_REQUEST_SCHEMA
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.guided_teaching_operation_contract import OP_START
from automation_studio.player2_input_coexistence import Player2InputCoexistenceCoordinator
from automation_studio.player2_multistep_session import (
    Player2MultistepSessionCoordinator,
    Player2MultistepSessionOutcome,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.resident_learned_skill_dispatch import ResidentLearnedSkillDispatchError
from automation_studio.reviewed_learned_capability_admission import (
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
)


PLAYER2_MISSING_SKILL_ESCALATION_SCHEMA = "player2_missing_skill_escalation_v0_1"
PLAYER2_MISSING_SKILL_REQUEST_SCHEMA = "player2_missing_skill_escalation_request_v0_1"
PLAYER2_MISSING_SKILL_ROUTE_SCHEMA = "player2_missing_skill_escalation_route_v0_1"
PLAYER2_MISSING_SKILL_OUTCOME_SCHEMA = "player2_missing_skill_escalation_outcome_v0_1"
PLAYER2_MISSING_SKILL_ESCALATION_CONTRACT = (
    "sealed_p2s3_reuse_first_exact_missing_skill_terminal_to_inert_explicit_teach_or_author_request_"
    "existing_guided_teaching_or_brain_authoring_then_existing_reviewed_learned_capability_admission_"
    "later_fresh_p2s3_local_reuse_no_provider_invocation_no_hidden_authoring_admission_retry_scheduler_"
    "second_registry_runtime_or_input_authority_v0_1"
)

ISSUE_MISSING_SKILL = "MISSING_SKILL"
STATUS_TEACH_OR_AUTHOR_REQUIRED = "TEACH_OR_AUTHOR_REQUIRED"
ROUTE_GUIDED_TEACHING = "GUIDED_TEACHING"
ROUTE_BRAIN_AUTHORING = "BRAIN_AUTHORING"

_MISSING_SKILL_CODES = frozenset(
    {
        "P2S0_NO_ADMITTED_LEARNED_SKILL",
        "P2S0_NO_APPLICABLE_LEARNED_SKILL",
    }
)


class Player2MissingSkillEscalationError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _stable_id(prefix: str, value: Any) -> str:
    return f"{prefix}." + sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:28]


def _bounded_text(value: Any, *, limit: int = 512) -> str:
    text = " ".join(str(value or "").strip().split())
    return text[:limit]


def _error_code(exc: BaseException) -> str:
    return str(exc).split(":", 1)[0].strip()


@dataclass(frozen=True, slots=True)
class Player2MissingSkillEscalationRoute:
    route_id: str
    entry_contract: str
    reviewed_admission_schema: str = REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA
    explicit_submission_required: bool = True
    automatic_start: bool = False
    automatic_admission: bool = False
    execution_authority: bool = False
    input_authority: bool = False
    registry_mutation_authority: bool = False
    schema: str = PLAYER2_MISSING_SKILL_ROUTE_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "route_id": self.route_id,
            "entry_contract": self.entry_contract,
            "reviewed_admission_schema": self.reviewed_admission_schema,
            "explicit_submission_required": bool(self.explicit_submission_required),
            "automatic_start": bool(self.automatic_start),
            "automatic_admission": bool(self.automatic_admission),
            "execution_authority": bool(self.execution_authority),
            "input_authority": bool(self.input_authority),
            "registry_mutation_authority": bool(self.registry_mutation_authority),
        }


def player2_missing_skill_escalation_routes() -> tuple[Player2MissingSkillEscalationRoute, ...]:
    """Describe the existing product ABIs P2S4 may hand off to explicitly.

    The descriptors are references only.  Calling this function performs no
    downstream operation and grants no authority.
    """

    return (
        Player2MissingSkillEscalationRoute(
            route_id=ROUTE_GUIDED_TEACHING,
            entry_contract=OP_START,
        ),
        Player2MissingSkillEscalationRoute(
            route_id=ROUTE_BRAIN_AUTHORING,
            entry_contract=BRAIN_AUTHORING_REQUEST_SCHEMA,
        ),
    )


@dataclass(frozen=True, slots=True)
class Player2MissingSkillEscalationRequest:
    escalation_id: str
    session_id: str
    work_ref: str
    goal_ref: str
    goal_summary: str
    work_summary: str
    subject_ref: str
    source_scene_ref: str
    source_scene_observed_at_ms: int
    reason_code: str
    routes: tuple[Player2MissingSkillEscalationRoute, ...] = field(default_factory=player2_missing_skill_escalation_routes)
    schema: str = PLAYER2_MISSING_SKILL_REQUEST_SCHEMA
    contract: str = PLAYER2_MISSING_SKILL_ESCALATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "escalation_id": self.escalation_id,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "goal_ref": self.goal_ref,
            "goal_summary": self.goal_summary,
            "work_summary": self.work_summary,
            "subject_ref": self.subject_ref,
            "source_scene_ref": self.source_scene_ref,
            "source_scene_observed_at_ms": int(self.source_scene_observed_at_ms),
            "reason_code": self.reason_code,
            "issue_kind": ISSUE_MISSING_SKILL,
            "status": STATUS_TEACH_OR_AUTHOR_REQUIRED,
            "routes": [item.to_dict() for item in self.routes],
            "explicit_route_selection_required": True,
            "pending_action_consumed": False,
            "scene_continuity_committed": False,
            "player1_fence_checked": False,
            "input_authority_requested": False,
            "provider_invoked": False,
            "brain_authoring_invoked": False,
            "guided_teaching_started": False,
            "learning_admission_performed": False,
            "filesystem_locator_exposed_to_brain": False,
            "registry_identity_exposed_to_brain": False,
            "artifact_hash_exposed_to_brain": False,
        }


@dataclass(frozen=True, slots=True)
class Player2MissingSkillEscalationOutcome:
    session_id: str
    work_ref: str
    status: str
    player2_outcome: Player2MultistepSessionOutcome | None = None
    escalation_request: Player2MissingSkillEscalationRequest | None = None
    schema: str = PLAYER2_MISSING_SKILL_OUTCOME_SCHEMA
    contract: str = PLAYER2_MISSING_SKILL_ESCALATION_CONTRACT

    @property
    def escalation_required(self) -> bool:
        return self.escalation_request is not None

    @property
    def executed(self) -> bool:
        return bool(self.player2_outcome is not None and self.player2_outcome.executed)

    @property
    def ok(self) -> bool:
        if self.escalation_required:
            return self.status == STATUS_TEACH_OR_AUTHOR_REQUIRED
        return bool(self.player2_outcome is not None and self.player2_outcome.ok)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "status": self.status,
            "issue_kind": ISSUE_MISSING_SKILL if self.escalation_required else "",
            "escalation_required": bool(self.escalation_required),
            "executed": bool(self.executed),
            "player2_outcome": self.player2_outcome.safe_dict() if self.player2_outcome is not None else None,
            "escalation_request": self.escalation_request.to_dict() if self.escalation_request is not None else None,
            "provider_calls": 0,
            "brain_reauthoring_calls": 0,
            "hidden_retry": False,
            "automatic_followup": False,
            "background_scheduler": False,
            "second_registry": False,
            "second_runtime": False,
            "direct_input_authority": False,
        }


class Player2MissingSkillEscalationCoordinator:
    """Reuse P2S3 unchanged and surface only its exact reuse-first miss."""

    def __init__(
        self,
        kernel: BrainTaskKernel,
        capability_registry: LearnedCapabilityRegistryRepository,
        input_coexistence: Player2InputCoexistenceCoordinator,
        *,
        max_turns_per_session: int = 64,
        application_run_owner: ApplicationRunOwner,
    ) -> None:
        if application_run_owner is None:
            raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
        if not isinstance(kernel, BrainTaskKernel):
            raise TypeError("P2S4_BRAIN_TASK_KERNEL_REQUIRED")
        if not isinstance(capability_registry, LearnedCapabilityRegistryRepository):
            raise TypeError("P2S4_LEARNED_CAPABILITY_REGISTRY_REQUIRED")
        if not isinstance(input_coexistence, Player2InputCoexistenceCoordinator):
            raise TypeError("P2S4_INPUT_COEXISTENCE_REQUIRED")
        self._kernel = kernel
        self._player2 = Player2MultistepSessionCoordinator(
            kernel,
            capability_registry,
            input_coexistence,
            max_turns_per_session=max_turns_per_session,
            application_run_owner=application_run_owner,
        )

    @property
    def player2_session(self) -> Player2MultistepSessionCoordinator:
        return self._player2

    @property
    def reuse_coordinator(self):
        return self._player2.reuse_coordinator

    @property
    def input_coexistence(self) -> Player2InputCoexistenceCoordinator:
        return self._player2.input_coexistence

    def _request(
        self,
        *,
        session_id: str,
        work_ref: str,
        scene_state: Mapping[str, Any],
        reason_code: str,
    ) -> Player2MissingSkillEscalationRequest:
        session = self._kernel.session(session_id)
        work = session.outstanding_work.get(work_ref)
        if work is None:
            raise Player2MissingSkillEscalationError("P2S4_WORK_NOT_FOUND")
        if work.status != "PENDING" or work.work_kind != "ACTION_PROPOSAL":
            raise Player2MissingSkillEscalationError("P2S4_PENDING_ACTION_PROPOSAL_REQUIRED")

        scene_ref = _bounded_text(scene_state.get("frame_id"), limit=256)
        if not scene_ref:
            perception = scene_state.get("perception")
            frame_manifest = perception.get("frame_manifest") if isinstance(perception, Mapping) else None
            if isinstance(frame_manifest, Mapping):
                scene_ref = _bounded_text(frame_manifest.get("frame_id"), limit=256)
        if not scene_ref:
            scene_ref = _bounded_text(work.evidence_refs[0] if work.evidence_refs else "current_scene", limit=256)

        observed = scene_state.get("observed_at_ms", 0)
        if isinstance(observed, bool):
            observed = 0
        try:
            observed_ms = int(observed)
        except (TypeError, ValueError):
            observed_ms = 0

        payload = {
            "session_id": session.session_id,
            "work_ref": work.work_ref,
            "goal_ref": session.goal_ref,
            "scene_ref": scene_ref,
            "observed_at_ms": observed_ms,
            "reason_code": reason_code,
        }
        return Player2MissingSkillEscalationRequest(
            escalation_id=_stable_id("player2.missing_skill", payload),
            session_id=session.session_id,
            work_ref=work.work_ref,
            goal_ref=_bounded_text(session.goal_ref, limit=256),
            goal_summary=_bounded_text(session.goal_summary, limit=512),
            work_summary=_bounded_text(work.summary, limit=512),
            subject_ref=_bounded_text(work.subject_ref, limit=256),
            source_scene_ref=scene_ref,
            source_scene_observed_at_ms=observed_ms,
            reason_code=reason_code,
        )

    def advance_once(
        self,
        *,
        session_id: str,
        work_ref: str,
        scene_state: Mapping[str, Any],
        services: Any = None,
        execution_settings: Mapping[str, Any] | None = None,
        max_candidates: int = 32,
        max_steps: int = 100,
        run_timeout_ms: int = 60_000,
        now_ms: int | None = None,
    ) -> Player2MissingSkillEscalationOutcome:
        try:
            outcome = self._player2.advance_once(
                session_id=session_id,
                work_ref=work_ref,
                scene_state=scene_state,
                services=services,
                execution_settings=execution_settings,
                max_candidates=max_candidates,
                max_steps=max_steps,
                run_timeout_ms=run_timeout_ms,
                now_ms=now_ms,
            )
        except ResidentLearnedSkillDispatchError as exc:
            code = _error_code(exc)
            if code not in _MISSING_SKILL_CODES:
                raise
            request = self._request(
                session_id=session_id,
                work_ref=work_ref,
                scene_state=scene_state,
                reason_code=code,
            )
            return Player2MissingSkillEscalationOutcome(
                session_id=session_id,
                work_ref=work_ref,
                status=STATUS_TEACH_OR_AUTHOR_REQUIRED,
                escalation_request=request,
            )

        return Player2MissingSkillEscalationOutcome(
            session_id=session_id,
            work_ref=work_ref,
            status=outcome.status,
            player2_outcome=outcome,
        )


def player2_missing_skill_escalation_authority_facts() -> dict[str, Any]:
    routes = player2_missing_skill_escalation_routes()
    return {
        "schema": PLAYER2_MISSING_SKILL_ESCALATION_SCHEMA,
        "contract": PLAYER2_MISSING_SKILL_ESCALATION_CONTRACT,
        "sealed_p2s3_delegated_exactly_once": True,
        "missing_skill_codes": sorted(_MISSING_SKILL_CODES),
        "missing_skill_issue_kind": ISSUE_MISSING_SKILL,
        "missing_skill_is_pre_player1_fence": True,
        "missing_skill_preserves_pending_work": True,
        "missing_skill_preserves_scene_continuity": True,
        "explicit_route_selection_required": True,
        "guided_teaching_entry_operation": OP_START,
        "brain_authoring_request_schema": BRAIN_AUTHORING_REQUEST_SCHEMA,
        "reviewed_learning_admission_schema": REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
        "route_ids": [item.route_id for item in routes],
        "provider_invocation_present": False,
        "brain_authoring_invocation_present": False,
        "guided_teaching_auto_start_present": False,
        "automatic_learning_admission_present": False,
        "hidden_retry_present": False,
        "automatic_followup_present": False,
        "background_scheduler_present": False,
        "directory_crawl_present": False,
        "registry_direct_mutation_present": False,
        "second_registry_present": False,
        "second_runtime_present": False,
        "direct_runner_authority": False,
        "direct_input_authority": False,
        "raw_filesystem_authority": False,
    }


__all__ = [
    "PLAYER2_MISSING_SKILL_ESCALATION_SCHEMA",
    "PLAYER2_MISSING_SKILL_REQUEST_SCHEMA",
    "PLAYER2_MISSING_SKILL_ROUTE_SCHEMA",
    "PLAYER2_MISSING_SKILL_OUTCOME_SCHEMA",
    "PLAYER2_MISSING_SKILL_ESCALATION_CONTRACT",
    "ISSUE_MISSING_SKILL",
    "STATUS_TEACH_OR_AUTHOR_REQUIRED",
    "ROUTE_GUIDED_TEACHING",
    "ROUTE_BRAIN_AUTHORING",
    "Player2MissingSkillEscalationError",
    "Player2MissingSkillEscalationRoute",
    "Player2MissingSkillEscalationRequest",
    "Player2MissingSkillEscalationOutcome",
    "Player2MissingSkillEscalationCoordinator",
    "player2_missing_skill_escalation_routes",
    "player2_missing_skill_escalation_authority_facts",
]
