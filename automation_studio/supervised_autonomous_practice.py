from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work
from automation_studio.action_effect_verification import causal_verdict_matches, scene_age_evidence

"""AP1 bounded supervised autonomous practice orchestration.

The service is deliberately *orchestration only*.  It may keep one bounded
process-local PracticeSession alive after the user leaves, but every actionable
iteration still goes through the already-existing product path:

fresh SceneState -> product-owned Goal context -> SA1 proposal -> fresh SA2
admission/materialization -> normal Resident Saved Blueprint submission ->
canonical application service -> unique Runner.

This module never constructs RuntimePlan, imports/invokes Runner, sends input,
owns InputOwnership, mutates capability truth, or restores a session after
Resident restart.  Standing permission is re-evaluated before planning and
again immediately before each canonical run.  Pause cancels the current run and
resumes only as a *new* freshly admitted action; takeover/emergency-stop/cancel
immediately request canonical cancellation and terminalize the PracticeSession.
"""

from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
import math
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence

if TYPE_CHECKING:
    from automation_studio.practice_learning_feedback import _ScoringEvidence

from automation_studio.unified_perception import SceneFactDemand, resident_fact_demand
from automation_studio.cognition_semantic_composition_final_admission import (
    SA2_GOAL_ALREADY_SATISFIED,
    SA2_REPLAN_REQUIRED,
)
from automation_studio.activity_ledger import (
    file_sha256,
    overlap_observation_writes,
    safe_sha256_payload,
    safe_typed_ref,
    use_observation_writer,
)
from automation_studio.runtime_plan.headless_screen_capture import reuse_region_capture
from automation_studio.resident_environment_context import (
    practice_observation_session,
    use_practice_observation_session,
)
from automation_studio.autonomous_practice_episode import (
    AutonomousPracticeEpisodeProjectionService,
    OUTCOME_CANCELLED,
    OUTCOME_EMERGENCY_STOPPED,
    OUTCOME_FAILURE,
    OUTCOME_OBSERVATION_UNCERTAIN,
    OUTCOME_NO_ACTION,
    OUTCOME_SUCCESS,
    OUTCOME_TAKEN_OVER,
)
from automation_studio.environment_goal_contract import REQUEST_SIDE_EFFECT_CLASSES
from automation_studio.practice_permission import (
    PracticeBudget,
    PracticePermissionAdmissionRequest,
    PracticePermissionService,
)
from automation_studio.product_run_viewmodel import LIFECYCLE_CANCELLED, LIFECYCLE_FAILED, LIFECYCLE_SUCCEEDED, thaw_value
from automation_studio.product_window_target_binding import STATUS_BOUND_RESOLVED
from automation_studio.scene_state_source import compare_scene_state_recency
from automation_studio.scene_state_postcondition_verification import (
    SceneStatePostconditionVerifier,
    is_scene_transition_operator,
    normalize_scene_state_postcondition_contract,
    read_scene_path,
    scene_state_predicate_satisfied,
)
from automation_studio.canonical_application_run_service import _PreparedObservationAdmission
from automation_studio.canonical_product_run_service import _AtomicCompileHandoff, _SessionAtomicSource
from automation_studio.resident_request_inbox import (
    REQUEST_RUN_ACCEPTED,
    ResidentRequestInbox,
    ResidentRunOptions,
    ResidentRunSavedBlueprintRequest,
)


PRACTICE_SESSION_SCHEMA = "supervised_autonomous_practice_session_v0_2"
PRACTICE_SESSION_CONTRACT = (
    "single_bounded_process_local_practice_session_fresh_permission_target_scene_sa1_sa2_sc4_"
    "normal_saved_blueprint_canonical_product_submission_unique_runner_then_fresh_lineage_safe_"
    "post_action_scenestate_goal_verification_human_takeover_cancel_budget_terminal_no_runtimeplan_"
    "no_runner_no_inputownership_no_direct_input_no_autoresume_v0_2"
)
PRACTICE_SESSION_REQUEST_SCHEMA = "supervised_autonomous_practice_session_request_v0_1"
PRACTICE_GOAL_SPEC_SCHEMA = "supervised_autonomous_practice_goal_spec_v0_1"

SESSION_IDLE = "IDLE"
SESSION_RUNNING = "RUNNING"
SESSION_PAUSED = "PAUSED"
SESSION_STOPPING = "STOPPING"
SESSION_COMPLETED = "COMPLETED"
SESSION_FAILED = "FAILED"
SESSION_OBSERVATION_UNCERTAIN = "OBSERVATION_UNCERTAIN"
SESSION_CANCELLED = "CANCELLED"
SESSION_TAKEN_OVER = "TAKEN_OVER"
SESSION_EMERGENCY_STOPPED = "EMERGENCY_STOPPED"
SESSION_TERMINAL_STATES = frozenset(
    {
        SESSION_COMPLETED,
        SESSION_FAILED,
        SESSION_OBSERVATION_UNCERTAIN,
        SESSION_CANCELLED,
        SESSION_TAKEN_OVER,
        SESSION_EMERGENCY_STOPPED,
    }
)

PRACTICE_SESSION_STARTED = "PRACTICE_SESSION_STARTED"
PRACTICE_SESSION_BUSY = "PRACTICE_SESSION_BUSY"
PRACTICE_SESSION_INVALID = "PRACTICE_SESSION_INVALID"
PRACTICE_SESSION_PERMISSION_REJECTED = "PRACTICE_SESSION_PERMISSION_REJECTED"
PRACTICE_SESSION_TARGET_NOT_RESOLVED = "PRACTICE_SESSION_TARGET_NOT_RESOLVED"
PRACTICE_SESSION_BINDING_GENERATION_CHANGED = "PRACTICE_SESSION_BINDING_GENERATION_CHANGED"
PRACTICE_SESSION_WINDOW_GENERATION_CHANGED = "PRACTICE_SESSION_WINDOW_GENERATION_CHANGED"
PRACTICE_SESSION_SCENE_UNAVAILABLE = "PRACTICE_SESSION_SCENE_UNAVAILABLE"
PRACTICE_SESSION_GOAL_CONTEXT_UNAVAILABLE = "PRACTICE_SESSION_GOAL_CONTEXT_UNAVAILABLE"
PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_PATH_REQUIRED = "PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_PATH_REQUIRED"
PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_NUMERIC_REQUIRED = "PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_NUMERIC_REQUIRED"
PRACTICE_SESSION_PROPOSAL_OUT_OF_SCOPE = "PRACTICE_SESSION_PROPOSAL_OUT_OF_SCOPE"
PRACTICE_SESSION_SKILL_BINDING_INVALID = "PRACTICE_SESSION_SKILL_BINDING_INVALID"
PRACTICE_SESSION_PROPOSAL_CLAIM_FAILED = "PRACTICE_SESSION_PROPOSAL_CLAIM_FAILED"
PRACTICE_SESSION_MATERIALIZATION_REJECTED = "PRACTICE_SESSION_MATERIALIZATION_REJECTED"
PRACTICE_SESSION_CANONICAL_SUBMISSION_REJECTED = "PRACTICE_SESSION_CANONICAL_SUBMISSION_REJECTED"
PRACTICE_SESSION_CANONICAL_RUN_FAILED = "PRACTICE_SESSION_CANONICAL_RUN_FAILED"
PRACTICE_SESSION_CANONICAL_CLEANUP_UNCONFIRMED = "PRACTICE_SESSION_CANONICAL_CLEANUP_UNCONFIRMED"
PRACTICE_SESSION_POSTCONDITION_OBSERVED = "PRACTICE_SESSION_POSTCONDITION_OBSERVED"
PRACTICE_SESSION_POSTCONDITION_NOT_OBSERVED = "PRACTICE_SESSION_POSTCONDITION_NOT_OBSERVED"
PRACTICE_SESSION_POSTCONDITION_VERIFIER_FAILED = "PRACTICE_SESSION_POSTCONDITION_VERIFIER_FAILED"
PRACTICE_SESSION_BASELINE_NOT_CURRENT_AT_ADMISSION = "PRACTICE_SESSION_BASELINE_NOT_CURRENT_AT_ADMISSION"
PRACTICE_SESSION_CAUSAL_BASELINE_INPUT_REJECTED = "PRACTICE_SESSION_CAUSAL_BASELINE_INPUT_REJECTED"
PRACTICE_SESSION_ALL_GOALS_SATISFIED = "PRACTICE_SESSION_ALL_GOALS_SATISFIED"
PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED = "PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED"
PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED = "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED"
PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED = "PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED"
PRACTICE_SESSION_PAUSE_REQUESTED = "PRACTICE_SESSION_PAUSE_REQUESTED"
PRACTICE_SESSION_CANCEL_REQUESTED = "PRACTICE_SESSION_CANCEL_REQUESTED"
PRACTICE_SESSION_HUMAN_TAKEOVER = "PRACTICE_SESSION_HUMAN_TAKEOVER"
PRACTICE_SESSION_EMERGENCY_STOP = "PRACTICE_SESSION_EMERGENCY_STOP"
PRACTICE_SESSION_INTERNAL_ERROR = "PRACTICE_SESSION_INTERNAL_ERROR"
PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS = "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"

PRACTICE_COMPLETION_BUDGET_BOUND = "budget_bound"
PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS = "first_observed_success"
PRACTICE_COMPLETION_STEPWISE = "stepwise_verified_goal"
PRACTICE_COMPLETION_POLICIES = frozenset(
    {
        PRACTICE_COMPLETION_BUDGET_BOUND,
        PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS,
        PRACTICE_COMPLETION_STEPWISE,
    }
)

MAX_PRACTICE_GOAL_SPECS = 32
MAX_GOAL_CAPABILITIES = 64
MAX_INTER_GOAL_DELAY_MS = 15_000
DEFAULT_POLL_INTERVAL_S = 0.05


class PracticeSessionError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _is_semantic_navigation_predicate(predicate: Mapping[str, Any] | None) -> bool:
    return isinstance(predicate, Mapping) and _stable_text(predicate.get("kind")) == "semantic_navigation_target"


def _is_semantic_navigation_goal(goal: "PracticeGoalSpec") -> bool:
    return _is_semantic_navigation_predicate(goal.goal_predicate)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _can_replan_after_miss(snapshot) -> bool:
    receipt = thaw_value(snapshot.receipt_summary)
    failure = receipt.get("failure_provenance", {})
    cleanup = receipt.get("terminal_cleanup_receipt", {})
    control = receipt.get("terminal_control", {})
    return (
        receipt.get("identity_match") is True and receipt.get("run_state") == "failed"
        and failure.get("runner_owned") is True and failure.get("evaluated_recognition_miss") is True
        and failure.get("reason") == receipt["error"]
        and not control.get("cancel_requested") and not control.get("stop_requested")
        and cleanup.get("cleanup_complete") is True and cleanup.get("terminal_input_release_confirmed") is True
    )


def _exact_strings(value: Any, *, field_name: str, maximum: int) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise PracticeSessionError(PRACTICE_SESSION_INVALID, f"{field_name} must be a list")
    items = tuple(dict.fromkeys(_stable_text(item) for item in value if _stable_text(item)))
    if not items:
        raise PracticeSessionError(PRACTICE_SESSION_INVALID, f"{field_name} must not be empty")
    if len(items) > maximum:
        raise PracticeSessionError(PRACTICE_SESSION_INVALID, f"{field_name} exceeds {maximum}")
    if any(item in {"*", "any", "ANY"} for item in items):
        raise PracticeSessionError(PRACTICE_SESSION_INVALID, f"{field_name} wildcards are forbidden")
    return items


@dataclass(frozen=True, slots=True)
class PracticeGoalSpec:
    goal_spec_id: str
    goal_predicate: Mapping[str, Any]
    goal_intent: str
    composition_family: str
    side_effect_policy: str
    capability_ids: tuple[str, ...]
    schema: str = PRACTICE_GOAL_SPEC_SCHEMA
    required_capability_revisions: Mapping[str, str] = field(default_factory=dict)
    required_terminal_entry_key: str = ""
    verification_policy: Mapping[str, Any] = field(default_factory=dict)
    remaining_path: str = ""
    item_id_path: str = ""
    watch_priority: int = 0
    urgent_path: str = ""
    watch_deadline_ms: int = 0
    watch_max_deferrals: int = 0
    scout: Mapping[str, Any] = field(default_factory=dict)
    watch_preempt: bool = False

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PracticeGoalSpec":
        if not isinstance(raw, Mapping):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "goal spec must be an object")
        data = dict(raw)
        goal_spec_id = _stable_text(data.get("goal_spec_id"))
        if not goal_spec_id or goal_spec_id in {"*", "any", "ANY"}:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "exact goal_spec_id is required")
        predicate = data.get("goal_predicate")
        if not isinstance(predicate, Mapping):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "goal_predicate must be an object")
        if _is_semantic_navigation_predicate(predicate):
            from automation_studio.semantic_navigation_target import (
                SemanticNavigationTargetError,
                SemanticNavigationTargetQuery,
            )
            try:
                SemanticNavigationTargetQuery.from_dict(predicate)
            except (SemanticNavigationTargetError, ValueError, TypeError) as exc:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, f"semantic_navigation_target invalid: {exc}") from exc
        if data.get("schema", PRACTICE_GOAL_SPEC_SCHEMA) != PRACTICE_GOAL_SPEC_SCHEMA:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "goal spec schema mismatch")
        goal_intent = _stable_text(data.get("goal_intent"))
        composition_family = _stable_text(data.get("composition_family"))
        side_effect_policy = _stable_text(data.get("side_effect_policy"))
        if not goal_intent or not composition_family:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "goal_intent/composition_family required")
        if side_effect_policy not in REQUEST_SIDE_EFFECT_CLASSES:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "unsupported side_effect_policy")
        capabilities = _exact_strings(
            data.get("capability_ids", []), field_name="capability_ids", maximum=MAX_GOAL_CAPABILITIES
        )
        raw_revisions = data.get("required_capability_revisions", {})
        if not isinstance(raw_revisions, Mapping):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "required_capability_revisions must be an object")
        required_revisions: dict[str, str] = {}
        for cap_id, rev in raw_revisions.items():
            cid = _stable_text(cap_id)
            crev = _stable_text(rev)
            if not cid or not crev or cid in {"*", "any", "ANY"} or crev in {"*", "any", "ANY"}:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "required_capability_revisions must be exact")
            if cid not in capabilities:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, f"pinned capability not in capability_ids: {cid}")
            required_revisions[cid] = crev
        required_terminal_key = _stable_text(data.get("required_terminal_entry_key"))
        if required_terminal_key:
            if "@" not in required_terminal_key:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "required_terminal_entry_key must be capability_id@revision")
            term_cid, term_rev = required_terminal_key.rsplit("@", 1)
            if not term_cid or not term_rev or term_cid not in capabilities:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "required_terminal_entry_key capability not allowed")
            if term_cid in required_revisions and required_revisions[term_cid] != term_rev:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "required_terminal_entry_key revision mismatch")
            required_revisions[term_cid] = term_rev
        policy = data.get("verification_policy", {})
        priority = data.get("watch_priority", 0)
        preempt = data.get("watch_preempt", False)
        if type(preempt) is not bool or (preempt and not priority):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "preemption requires a watch")
        urgent = _stable_text(data.get("urgent_path"))
        deadline = data.get("watch_deadline_ms", 0)
        deferrals = data.get("watch_max_deferrals", 0)
        if type(deferrals) is not int or not 0 <= deferrals <= 32 or (deferrals and not priority):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "invalid watch deferral budget")
        scout = data.get("scout", {})
        if not isinstance(scout, Mapping):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "scout must be an object")
        if "scout" in data:
            if not priority or set(scout) != {"reveals", "until_path", "prior", "cost"}:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "invalid scout watch")
            for name in ("reveals", "until_path"):
                if not isinstance(scout[name], str) or not scout[name].strip():
                    raise PracticeSessionError(PRACTICE_SESSION_INVALID, "invalid scout " + name)
                normalize_scene_state_postcondition_contract(dict(scene_path=scout[name], operator="truthy"))
            if type(scout["prior"]) not in (int, float) or not 0 < scout["prior"] < 1:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "invalid scout prior")
            if type(scout["cost"]) not in (int, float) or not 0.001 <= scout["cost"] <= 1_000_000:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "invalid scout cost")
        if type(deadline) is not int or deadline < 0 or (deadline and not priority):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "invalid watch deadline")
        if type(priority) is not int or not 0 <= priority <= 100 or (urgent and not priority):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "invalid watch priority")
        if priority:
            if (_is_semantic_navigation_predicate(predicate) or data.get("remaining_path")
                    or predicate.get("operator") != "eq" or type(predicate.get("expected")) is not bool):
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "watch requires a boolean state goal")
            normalize_scene_state_postcondition_contract(dict(predicate))
            if urgent:
                normalize_scene_state_postcondition_contract(dict(scene_path=urgent, operator="truthy"))
        remaining = _stable_text(data.get("remaining_path"))
        item_id_path = _stable_text(data.get("item_id_path"))
        if item_id_path:
            if not remaining:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "item_id_path requires remaining_path")
            normalize_scene_state_postcondition_contract(dict(scene_path=item_id_path, operator="truthy"))
        if remaining:
            if _is_semantic_navigation_predicate(predicate) and not predicate.get("arrival_effect_predicate"):
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "navigation remaining_path requires arrival_effect_predicate")
            normalize_scene_state_postcondition_contract(dict(scene_path=remaining, operator="delta_lt", expected=0))
        if not isinstance(policy, Mapping):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "verification_policy must be an object")
        if policy:
            if _is_semantic_navigation_predicate(predicate):
                base_for_policy = dict(predicate.get("arrival_effect_predicate") or {
                    "scene_path": "player.position", "operator": "truthy", "expected": True, "require_fresh": True,
                })
                normalized = normalize_scene_state_postcondition_contract({**base_for_policy, "verification_policy": dict(policy)})
            else:
                normalized = normalize_scene_state_postcondition_contract({**dict(predicate), "verification_policy": dict(policy)})
            policy = normalized["verification_policy"]
        return cls(
            goal_spec_id=goal_spec_id,
            goal_predicate=deepcopy(dict(predicate)),
            goal_intent=goal_intent,
            composition_family=composition_family,
            side_effect_policy=side_effect_policy,
            capability_ids=capabilities,
            required_capability_revisions=required_revisions,
            required_terminal_entry_key=required_terminal_key,
            verification_policy=deepcopy(dict(policy)),
            remaining_path=remaining,
            item_id_path=item_id_path,
            watch_priority=priority,
            watch_preempt=preempt,
            urgent_path=urgent,
            watch_deadline_ms=deadline,
            watch_max_deferrals=deferrals,
            scout=dict(scout),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "goal_spec_id": self.goal_spec_id,
            "goal_predicate": deepcopy(dict(self.goal_predicate)),
            "goal_intent": self.goal_intent,
            "composition_family": self.composition_family,
            "side_effect_policy": self.side_effect_policy,
            "capability_ids": list(self.capability_ids),
            **({"required_capability_revisions": dict(self.required_capability_revisions)}
               if self.required_capability_revisions else {}),
            **({"required_terminal_entry_key": self.required_terminal_entry_key}
               if self.required_terminal_entry_key else {}),
            **({"verification_policy": deepcopy(dict(self.verification_policy))} if self.verification_policy else {}),
            **({"remaining_path": self.remaining_path} if self.remaining_path else {}),
            **({"item_id_path": self.item_id_path} if self.item_id_path else {}),
            **({"watch_priority": self.watch_priority} if self.watch_priority else {}),
            **({"watch_preempt": True} if self.watch_preempt else {}),
            **({"urgent_path": self.urgent_path} if self.urgent_path else {}),
            **({"watch_deadline_ms": self.watch_deadline_ms} if self.watch_deadline_ms else {}),
            **({"watch_max_deferrals": self.watch_max_deferrals} if self.watch_max_deferrals else {}),
            **({"scout": dict(self.scout)} if self.scout else {}),
        }


@dataclass(frozen=True, slots=True)
class PracticeSessionRequest:
    permission_profile_id: str
    expected_permission_revision: int
    expected_permission_content_hash: str
    requested_budget: PracticeBudget
    goals: tuple[PracticeGoalSpec, ...]
    session_name: str = "Supervised Autonomous Practice"
    inter_goal_delay_ms: int = 0
    completion_policy: str = PRACTICE_COMPLETION_BUDGET_BOUND
    schema: str = PRACTICE_SESSION_REQUEST_SCHEMA
    observer_ids: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PracticeSessionRequest":
        if not isinstance(raw, Mapping):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "session request must be an object")
        data = dict(raw)
        if data.get("schema", PRACTICE_SESSION_REQUEST_SCHEMA) != PRACTICE_SESSION_REQUEST_SCHEMA:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "session request schema mismatch")
        profile_id = _stable_text(data.get("permission_profile_id"))
        if not profile_id or profile_id in {"*", "any", "ANY"}:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "exact permission_profile_id required")
        revision = data.get("expected_permission_revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "expected_permission_revision must be >= 1")
        raw_goals = data.get("goals")
        if not isinstance(raw_goals, (list, tuple)) or not raw_goals:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "at least one goal spec is required")
        if len(raw_goals) > MAX_PRACTICE_GOAL_SPECS:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "too many goal specs")
        goals = tuple(PracticeGoalSpec.from_dict(item) for item in raw_goals)
        ids = [item.goal_spec_id for item in goals]
        if len(set(ids)) != len(ids):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "duplicate goal_spec_id")
        delay = data.get("inter_goal_delay_ms", 0)
        if isinstance(delay, bool) or not isinstance(delay, int) or delay < 0 or delay > MAX_INTER_GOAL_DELAY_MS:
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "inter_goal_delay_ms out of range")
        completion_policy = _stable_text(
            data.get("completion_policy", PRACTICE_COMPLETION_BUDGET_BOUND)
        ) or PRACTICE_COMPLETION_BUDGET_BOUND
        if completion_policy not in PRACTICE_COMPLETION_POLICIES:
            raise PracticeSessionError(
                PRACTICE_SESSION_INVALID,
                "unsupported completion_policy",
            )
        observers = ()
        if "observer_ids" in data:
            if completion_policy != PRACTICE_COMPLETION_STEPWISE:
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "observer_ids requires stepwise practice")
            observers = _exact_strings(data["observer_ids"], field_name="observer_ids", maximum=16)
        if completion_policy != PRACTICE_COMPLETION_STEPWISE and any(g.remaining_path for g in goals):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "remaining_path requires stepwise practice")
        if completion_policy != PRACTICE_COMPLETION_STEPWISE and any(g.watch_priority for g in goals):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "watch requires stepwise practice")
        if completion_policy == PRACTICE_COMPLETION_STEPWISE:
            if goals[0].watch_priority or any(not g.watch_priority for g in goals[1:]):
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "stepwise practice requires exactly one goal plus optional watches")
            if any(g.verification_policy.get("alternatives") for g in goals):
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "stepwise practice requires the exact planned effect")
            # SC4 checks the exact approved asset shape. Family labels alone
            # cannot prove that a reviewed window action is a recognition click.
            if any(g.side_effect_policy != "SEND_INPUT" for g in goals):
                raise PracticeSessionError(PRACTICE_SESSION_INVALID, "stepwise practice requires verified input skills")
        budget = PracticeBudget.from_dict(data.get("requested_budget", {}))
        if any(g.watch_deadline_ms > budget.max_session_duration_ms for g in goals):
            raise PracticeSessionError(PRACTICE_SESSION_INVALID, "watch deadline exceeds session budget")
        return cls(
            permission_profile_id=profile_id,
            expected_permission_revision=int(revision),
            expected_permission_content_hash=_stable_text(data.get("expected_permission_content_hash")),
            requested_budget=budget,
            goals=goals,
            session_name=_stable_text(data.get("session_name")) or "Supervised Autonomous Practice",
            inter_goal_delay_ms=int(delay),
            completion_policy=completion_policy,
            observer_ids=observers,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "permission_profile_id": self.permission_profile_id,
            "expected_permission_revision": self.expected_permission_revision,
            "expected_permission_content_hash": self.expected_permission_content_hash,
            "requested_budget": self.requested_budget.to_dict(),
            "goals": [item.to_dict() for item in self.goals],
            "session_name": self.session_name,
            "inter_goal_delay_ms": self.inter_goal_delay_ms,
            "completion_policy": self.completion_policy,
            **({"observer_ids": list(self.observer_ids)} if self.observer_ids else {}),
        }


def _scout_gain(goal, scene, now_ms):
    """One independent binary question. The hypothesis is never a scene fact."""
    from automation_studio.cognitive_state import (
        ScoutQuestionSpec, WorldHypothesisSpec, create_cognitive_state, update_belief_state,
    )
    path, prior = goal.scout["reveals"], goal.scout["prior"]
    result = update_belief_state(
        create_cognitive_state(goal_ref="practice.scout", now_ms=now_ms),
        scene_state=scene, now_ms=now_ms,
        hypotheses=(WorldHypothesisSpec("present", path, prior, {path: True}),
                    WorldHypothesisSpec("absent", path, 1 - prior, {path: False})),
        scout_questions=(ScoutQuestionSpec("inspect", path, (path,), goal.goal_predicate, goal.scout["cost"]),),
    )
    return result.information_gains["inspect"]


def _watch_selection(goals: tuple[PracticeGoalSpec, ...], scene: Mapping[str, Any],
                     since: Mapping[str, int], now_ms: int, *, deferred=None, attention=None):
    """Rebuild pending intents from one shared frame. A cleared alarm withdraws its intent."""
    from automation_studio.intent_arbiter import BehaviorIntentCandidate, arbitrate_intent_candidates

    candidates = []
    unresolved = set()
    if scene.get("fresh") is not True:
        return None, "STEPWISE_GOAL_FACT_MISSING:scene.fresh", ()
    if any(g.scout for g in goals) and not scene_age_evidence(scene, now_monotonic=now_ms / 1000)["is_current"]:
        return None, "STEPWISE_SCOUT_SCENE_NOT_CURRENT", ()
    for goal in goals[1:]:
        if goal.scout:
            until = goal.scout["until_path"]
            ready = read_scene_path(scene, until)[1]
            if type(ready) is not bool:
                return None, "STEPWISE_GOAL_FACT_MISSING:" + until, ()
            if ready:
                continue
            unresolved.add(until)
        path = goal.goal_predicate["scene_path"]
        value = read_scene_path(scene, path)[1]
        if type(value) is not bool:
            return None, "STEPWISE_GOAL_FACT_MISSING:" + path, ()
        if value == goal.goal_predicate["expected"]:
            if goal.scout and type(read_scene_path(scene, goal.scout["reveals"])[1]) is not bool:
                return None, "STEPWISE_GOAL_FACT_MISSING:" + goal.scout["reveals"], ()
            continue
        urgent = False
        if goal.urgent_path:
            urgent = read_scene_path(scene, goal.urgent_path)[1]
            if type(urgent) is not bool:
                return None, "STEPWISE_GOAL_FACT_MISSING:" + goal.urgent_path, ()
        first_seen = since.get(goal.goal_spec_id, now_ms)
        deadline = first_seen + goal.watch_deadline_ms if goal.watch_deadline_ms else 0
        if deadline and now_ms >= deadline:
            return None, "STEPWISE_WATCH_DEADLINE_EXCEEDED:" + goal.goal_spec_id, ()
        utility = 0
        if goal.scout:
            gain = _scout_gain(goal, scene, now_ms)
            if attention is not None:
                attention[goal.goal_spec_id] = dict(bits=gain, cost=goal.scout["cost"], path=goal.scout["reveals"])
            if gain <= 0:
                continue
            utility = round(1_000_000 * gain / goal.scout["cost"])
        due = goal.watch_max_deferrals and (deferred or {}).get(goal.goal_spec_id, 0) >= goal.watch_max_deferrals
        # Urgent > overdue ordinary > ordinary. Only verified actions age requests.
        priority = 101 + goal.watch_priority if urgent else 101 if due else goal.watch_priority
        candidates.append(BehaviorIntentCandidate(
            goal.goal_spec_id, "practice_watch", priority, utility=utility,
            created_at_ms=first_seen, deadline_at_monotonic_ms=deadline))
    if not candidates:
        if unresolved:
            return None, "STEPWISE_SCOUT_EXHAUSTED:" + ",".join(sorted(unresolved)), ()
        return goals[0], "", ()
    decision = arbitrate_intent_candidates(candidates, now_ms=now_ms)
    for goal in goals[1:]:
        if goal.goal_spec_id == decision.selected_candidate_id:
            return goal, "", tuple(c.candidate_id for c in candidates)
    return None, "STEPWISE_WATCH_NOT_ADMITTED", ()


@dataclass(frozen=True, slots=True)
class PracticeSessionStartResult:
    accepted: bool
    reason: str
    session: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "supervised_autonomous_practice_session_start_result_v0_1",
            "accepted": bool(self.accepted),
            "reason": self.reason,
            "session": deepcopy(dict(self.session or {})),
            "background_orchestration_only": True,
            "saved_blueprint_required_each_action": True,
            "canonical_product_submission_required_each_action": True,
            "unique_runner_preserved": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "direct_input_authority": False,
            "input_ownership_authority": False,
            "automatic_restart_resume": False,
        }


class SupervisedAutonomousPracticeSessionService:
    """Own at most one bounded process-local practice orchestration thread."""

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    direct_input_authority = False
    input_ownership_authority = False
    automatic_restart_resume = False

    def __init__(
        self,
        *,
        permission_service: PracticePermissionService,
        host: Any,
        semantic_activation: Any,
        semantic_final_admission: Any,
        request_inbox: ResidentRequestInbox,
        materialization_root: str | Path,
        now_ms: Callable[[], int] | None = None,
        sleep: Callable[[float], None] | None = None,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        practice_episode_projection: AutonomousPracticeEpisodeProjectionService | None = None,
        postcondition_verifier: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None,
        strategy_memory_snapshot_provider: Callable[[], Mapping[str, Any]] | None = None,
        experience_max_age_ms: int | None = None,
        transient_failure_reexplore_ms: int | None = None,
    ) -> None:
        self._permission = permission_service
        self._host = host
        self._activation = semantic_activation
        self._final_admission = semantic_final_admission
        self._inbox = request_inbox
        self._root = Path(materialization_root).expanduser().resolve(strict=False)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._sleep = sleep or time.sleep
        self._poll_interval_s = max(0.01, min(0.25, float(poll_interval_s)))
        self._practice_episode_projection = practice_episode_projection
        self._episode_submit = None
        self._obs_scope = None
        self._obs_writer = None
        self._saved_atoms: dict[tuple[str, str, str, str], tuple[str, Any, Any]] = {}
        self._saved_atoms_lock = threading.Lock()
        self._prewarm_lock = threading.Lock()
        self._prewarm_worker_lock = threading.Lock()
        self._prewarm_thread: threading.Thread | None = None
        self._prewarm_pending: list[str] = []
        self._prewarm_limit = 32
        self._strategy_memory_snapshot_provider = strategy_memory_snapshot_provider
        self._experience_max_age_ms = experience_max_age_ms
        self._transient_failure_reexplore_ms = transient_failure_reexplore_ms
        self._demand: SceneFactDemand | None = None
        self._postcondition_verifier = postcondition_verifier or SceneStatePostconditionVerifier(
            host,
            now_ms=self._now_ms,
            sleep_fn=self._sleep,
            cancel_requested=lambda: self._terminal_signal() is not None or self._pause_requested,
            on_confirmed_scene=self._notify_watches,
        ).verify
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._gap = None
        self._request: PracticeSessionRequest | None = None
        self._session_id = ""
        self._state = SESSION_IDLE
        self._reason = ""
        self._started_at_ms = 0
        self._updated_at_ms = 0
        self._terminal_at_ms = 0
        self._action_count = 0
        self._failure_count = 0
        self._no_op_count = 0
        self._current_goal_spec_id = ""
        self._watch_snapshot = {}
        self._watch_planning_scene = None
        self._current_run_id = ""
        self._current_blueprint_path = ""
        self._pinned_binding_generation = 0
        self._pinned_window_generation = 0
        self._pinned_target_profile_id = ""
        self._episode_sequence = 0
        self._last_practice_episode_id = ""
        self._last_practice_episode_projection_error = ""
        self._last_postcondition_verification: dict[str, Any] = {}
        self._pause_requested = False
        self._cancel_requested = False
        self._takeover_requested = False
        self._emergency_stop_requested = False
        self._closed = False

    def _snapshot_locked(self) -> dict[str, Any]:
        request = self._request
        return {
            "schema": PRACTICE_SESSION_SCHEMA,
            "contract": PRACTICE_SESSION_CONTRACT,
            "session_id": self._session_id,
            **({"exploration_request": deepcopy(self._gap)} if self._gap else {}),
            "state": self._state,
            "reason": self._reason,
            "terminal": self._state in SESSION_TERMINAL_STATES,
            "started_at_ms": int(self._started_at_ms),
            "updated_at_ms": int(self._updated_at_ms),
            "terminal_at_ms": int(self._terminal_at_ms),
            "action_count": int(self._action_count),
            "failure_count": int(self._failure_count),
            "no_op_count": int(self._no_op_count),
            "current_goal_spec_id": self._current_goal_spec_id,
            **({"watch": deepcopy(self._watch_snapshot)} if self._watch_snapshot else {}),
            "current_run_id": self._current_run_id,
            "current_blueprint_path": self._current_blueprint_path,
            "permission_profile_id": request.permission_profile_id if request else "",
            "expected_permission_revision": request.expected_permission_revision if request else 0,
            "expected_permission_content_hash": request.expected_permission_content_hash if request else "",
            "requested_budget": request.requested_budget.to_dict() if request else {},
            "goal_spec_ids": [item.goal_spec_id for item in request.goals] if request else [],
            "completion_policy": (
                request.completion_policy
                if request is not None
                else PRACTICE_COMPLETION_BUDGET_BOUND
            ),
            "inter_goal_delay_ms": (
                int(request.inter_goal_delay_ms) if request is not None else 0
            ),
            "pinned_binding_generation": int(self._pinned_binding_generation),
            "pinned_window_generation": int(self._pinned_window_generation),
            "pinned_target_profile_id": self._pinned_target_profile_id,
            "practice_episode_sequence": int(self._episode_sequence),
            "last_practice_episode_id": self._last_practice_episode_id,
            "last_practice_episode_projection_error": self._last_practice_episode_projection_error,
            "last_postcondition_verification": deepcopy(self._last_postcondition_verification),
            "practice_episode_source_class": "AutonomousPracticeEpisode",
            "practice_episode_projection_fail_soft": True,
            "pause_requested": bool(self._pause_requested),
            "background_thread_alive": bool(self._worker and self._worker.is_alive()),
            "process_local_only": True,
            "restart_resume_enabled": False,
            "fresh_permission_before_each_action": True,
            "fresh_target_before_each_action": True,
            "fresh_scene_before_each_action": True,
            "fresh_post_action_scene_required_for_success": True,
            "exact_source_run_lineage_required_for_success": True,
            "runner_success_is_not_gameplay_success": True,
            "sa1_sa2_sc4_reused": True,
            "saved_blueprint_required_each_action": True,
            "canonical_product_submission_required_each_action": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "direct_input_authority": False,
            "input_ownership_authority": False,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            payload = self._snapshot_locked()
            payload["available"] = True
            return payload

    def _set_state(self, state: str, reason: str = "") -> None:
        if state in SESSION_TERMINAL_STATES and self._episode_submit is not None:
            self._practice_episode_projection.store.flush()
        with self._lock:
            self._state = str(state)
            self._reason = str(reason)
            self._updated_at_ms = int(self._now_ms())
            if self._state in SESSION_TERMINAL_STATES:
                self._terminal_at_ms = int(self._updated_at_ms)
                self._current_run_id = ""
                self._watch_planning_scene = None

    def _verify_pinned_skill_bindings(self, goal: PracticeGoalSpec) -> str:
        """Reprove every exact pinned (capability_id, revision) against live Registry truth."""
        revisions = dict(goal.required_capability_revisions or {})
        if goal.required_terminal_entry_key and "@" in goal.required_terminal_entry_key:
            term_cid, term_rev = goal.required_terminal_entry_key.rsplit("@", 1)
            revisions.setdefault(term_cid, term_rev)
        if not revisions:
            return ""
        registry = getattr(self._final_admission, "_registry", None)
        if registry is None or not hasattr(registry, "synchronize"):
            return f"{PRACTICE_SESSION_SKILL_BINDING_INVALID}:REGISTRY_UNAVAILABLE"
        try:
            from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
            state = registry.synchronize(persist=True)
            entries_by_key = {
                _stable_text(raw.get("entry_key")): raw
                for raw in list(state.get("entries", []) or [])
                if isinstance(raw, Mapping)
            }
            reg_rev = _stable_text(state.get("registry_revision"))
            for cap_id, rev in sorted(revisions.items()):
                entry_key = f"{cap_id}@{rev}"
                raw = entries_by_key.get(entry_key)
                if raw is None:
                    return f"{PRACTICE_SESSION_SKILL_BINDING_INVALID}:EXACT_REVISION_MISSING:{entry_key}"
                if _stable_text(raw.get("admission_state")) != "approved" or not bool(raw.get("enabled", True)):
                    return f"{PRACTICE_SESSION_SKILL_BINDING_INVALID}:EXACT_REVISION_NOT_APPROVED:{entry_key}"
                entry = LearnedCapabilityRegistryEntry.from_dict(raw)
                registry.resolve_exact_entry(
                    entry,
                    expected_registry_revision=reg_rev,
                    expected_root=registry.root,
                    persist=False,
                )
        except Exception as exc:
            return f"{PRACTICE_SESSION_SKILL_BINDING_INVALID}:{exc}"
        return ""

    @staticmethod
    def _proposal_respects_skill_bindings(goal: PracticeGoalSpec, proposal: Mapping[str, Any]) -> bool:
        revisions = dict(goal.required_capability_revisions or {})
        if goal.required_terminal_entry_key and "@" in goal.required_terminal_entry_key:
            term_cid, term_rev = goal.required_terminal_entry_key.rsplit("@", 1)
            revisions.setdefault(term_cid, term_rev)
        if not revisions and not goal.required_terminal_entry_key:
            return True
        route = list(proposal.get("planned_route") or proposal.get("steps") or ())
        steps = list(proposal.get("steps") or ())
        if not steps:
            return False
        for item in (*steps, *route):
            if not isinstance(item, Mapping):
                continue
            cid = _stable_text(item.get("capability_id"))
            rev = _stable_text(item.get("revision"))
            if cid in revisions and rev != revisions[cid]:
                return False
        if goal.required_terminal_entry_key:
            terminal = route[-1] if route else steps[-1]
            if not isinstance(terminal, Mapping):
                return False
            term_key = _stable_text(terminal.get("entry_key")) or (
                f"{_stable_text(terminal.get('capability_id'))}@{_stable_text(terminal.get('revision'))}"
            )
            if term_key != goal.required_terminal_entry_key:
                return False
        return True

    @observe_background_work("execution_prepare.practice._permission_check")
    def _permission_check(self, request: PracticeSessionRequest, goal: PracticeGoalSpec, *, pinned=False) -> str:
        result = self._permission.evaluate(
            PracticePermissionAdmissionRequest(
                profile_id=request.permission_profile_id,
                expected_profile_revision=request.expected_permission_revision,
                expected_profile_content_hash=request.expected_permission_content_hash,
                capability_id=goal.capability_ids[0],
                side_effect_policy=goal.side_effect_policy,
                requested_budget=request.requested_budget,
            ),
            additional_capability_ids=goal.capability_ids[1:],
        )
        if not result.admitted:
            return f"{PRACTICE_SESSION_PERMISSION_REJECTED}:{result.reason}"
        if not pinned:
            return ""
        if isinstance(self._permission, PracticePermissionService) and self._permission.resolves_with(
                self._host.reresolve_window_target):
            return self._check_generations(result.binding_generation, result.window_generation)
        return self._check_pinned_target()

    def _reresolve_and_pin_target(self) -> str:
        snapshot = dict(self._host.reresolve_window_target(reason="practice_session_start") or {})
        if _stable_text(snapshot.get("status")) != STATUS_BOUND_RESOLVED:
            return PRACTICE_SESSION_TARGET_NOT_RESOLVED
        binding_generation = int(snapshot.get("binding_generation", 0) or 0)
        window_generation = int(snapshot.get("window_generation", 0) or 0)
        if binding_generation < 1 or window_generation < 1:
            return PRACTICE_SESSION_TARGET_NOT_RESOLVED
        with self._lock:
            self._pinned_binding_generation = binding_generation
            self._pinned_window_generation = window_generation
            self._pinned_target_profile_id = _stable_text(snapshot.get("active_profile_id"))
        return ""

    def _check_pinned_target(self) -> str:
        snapshot = dict(self._host.reresolve_window_target(reason="practice_session_action_gate") or {})
        if _stable_text(snapshot.get("status")) != STATUS_BOUND_RESOLVED:
            return PRACTICE_SESSION_TARGET_NOT_RESOLVED
        return self._check_generations(int(snapshot.get("binding_generation", 0) or 0),
                                       int(snapshot.get("window_generation", 0) or 0))

    def _check_generations(self, binding: int, window: int) -> str:
        if binding != self._pinned_binding_generation:
            return PRACTICE_SESSION_BINDING_GENERATION_CHANGED
        if window != self._pinned_window_generation:
            return PRACTICE_SESSION_WINDOW_GENERATION_CHANGED
        return ""

    def start(self, request: PracticeSessionRequest | Mapping[str, Any], *,
              expected_target: tuple[str, int, int] | None = None, _experiment=None) -> PracticeSessionStartResult:
        candidate = request if isinstance(request, PracticeSessionRequest) else PracticeSessionRequest.from_dict(request)
        with self._lock:
            if self._closed:
                return PracticeSessionStartResult(False, "PRACTICE_SESSION_SERVICE_CLOSED", self._snapshot_locked())
            if self._worker is not None and self._worker.is_alive():
                return PracticeSessionStartResult(False, PRACTICE_SESSION_BUSY, self._snapshot_locked())
            if self._state not in {SESSION_IDLE, *SESSION_TERMINAL_STATES}:
                return PracticeSessionStartResult(False, PRACTICE_SESSION_BUSY, self._snapshot_locked())

        # Standing permission is checked before any worker exists.  Every goal's
        # exact capability subset and side-effect class must fit the same PP1
        # profile and the full session budget.
        for goal in candidate.goals:
            rejected = self._permission_check(candidate, goal)
            if rejected:
                return PracticeSessionStartResult(False, rejected, self.status())
        target_error = self._reresolve_and_pin_target()
        if expected_target is not None and not target_error and expected_target != (
                self._pinned_target_profile_id, self._pinned_binding_generation, self._pinned_window_generation):
            target_error = PRACTICE_SESSION_TARGET_NOT_RESOLVED
        if target_error:
            return PracticeSessionStartResult(False, target_error, self.status())

        host_health = self._host.health()
        if not bool(getattr(host_health, "accepting_submissions", False)) or _stable_text(
            getattr(host_health, "active_run_id", "")
        ):
            return PracticeSessionStartResult(False, "PRACTICE_SESSION_HOST_NOT_IDLE", self.status())

        with self._lock:
            self._gap = None
            self._request = candidate
            self._session_id = f"practice.session.{uuid.uuid4().hex}"
            self._state = SESSION_RUNNING
            self._reason = PRACTICE_SESSION_STARTED
            self._started_at_ms = int(self._now_ms())
            self._updated_at_ms = int(self._started_at_ms)
            self._terminal_at_ms = 0
            self._action_count = 0
            self._failure_count = 0
            self._no_op_count = 0
            self._current_goal_spec_id = ""
            self._watch_snapshot = {}
            self._watch_planning_scene = None
            self._current_run_id = ""
            self._current_blueprint_path = ""
            self._pause_requested = False
            self._cancel_requested = False
            self._takeover_requested = False
            self._emergency_stop_requested = False
            self._episode_sequence = 0
            self._last_practice_episode_id = ""
            self._last_practice_episode_projection_error = ""
            self._last_postcondition_verification = {}
            worker = threading.Thread(
                target=self._run_session, args=(_experiment,),
                name=f"practice-session-{self._session_id[-12:]}",
                daemon=True,
            )
            self._worker = worker
            snapshot = self._snapshot_locked()
        worker.start()
        return PracticeSessionStartResult(True, PRACTICE_SESSION_STARTED, snapshot)

    def _terminal_signal(self) -> tuple[str, str] | None:
        with self._lock:
            if self._emergency_stop_requested:
                return SESSION_EMERGENCY_STOPPED, PRACTICE_SESSION_EMERGENCY_STOP
            if self._takeover_requested:
                return SESSION_TAKEN_OVER, PRACTICE_SESSION_HUMAN_TAKEOVER
            if self._cancel_requested:
                return SESSION_CANCELLED, PRACTICE_SESSION_CANCEL_REQUESTED
            return None

    def _remaining_ms(self, request: PracticeSessionRequest) -> int:
        elapsed = max(0, int(self._now_ms()) - int(self._started_at_ms))
        return max(0, int(request.requested_budget.max_session_duration_ms) - elapsed)

    def _budget_gate(self, request: PracticeSessionRequest, *, current_run_id: str = "") -> tuple[str, str] | None:
        if self._remaining_ms(request) <= 0:
            return SESSION_COMPLETED, PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED
        with self._lock:
            actions = self._action_count
            failures = self._failure_count
            # An already accepted exact Run owns its counted slot; preparation
            # must not mistake that last legal slot for a request for another.
            counted_current = bool(current_run_id and self._current_run_id == current_run_id
                                   and actions == int(request.requested_budget.max_actions))
        if actions >= int(request.requested_budget.max_actions) and not counted_current:
            return SESSION_COMPLETED, PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED
        if failures > int(request.requested_budget.max_failures):
            return SESSION_FAILED, PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED
        return None

    def _record_failure(self, request: PracticeSessionRequest, reason: str) -> bool:
        with self._lock:
            self._failure_count += 1
            self._reason = str(reason)
            self._updated_at_ms = int(self._now_ms())
            exhausted = self._failure_count > int(
                request.requested_budget.max_failures
            )
        if exhausted:
            self._set_state(SESSION_FAILED, PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED)
            return False
        return True

    def _pace_before_next_attempt(self, request: PracticeSessionRequest) -> bool:
        delay_ms = int(request.inter_goal_delay_ms)
        if delay_ms <= 0:
            return True
        remaining_ms = self._remaining_ms(request)
        if remaining_ms <= 0:
            self._set_state(
                SESSION_COMPLETED,
                PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED,
            )
            return False
        self._sleep(min(delay_ms, remaining_ms) / 1000.0)
        terminal = self._terminal_signal() or self._budget_gate(request)
        if terminal:
            self._set_state(*terminal)
            return False
        return True

    def _wait_pause_boundary(self, request: PracticeSessionRequest) -> bool:
        while True:
            terminal = self._terminal_signal()
            if terminal:
                self._set_state(*terminal)
                return False
            if self._remaining_ms(request) <= 0:
                self._set_state(SESSION_COMPLETED, PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED)
                return False
            with self._lock:
                paused = self._pause_requested
                if paused:
                    self._state = SESSION_PAUSED
                    self._reason = PRACTICE_SESSION_PAUSE_REQUESTED
                    self._updated_at_ms = int(self._now_ms())
                elif self._state == SESSION_PAUSED:
                    self._state = SESSION_RUNNING
                    self._reason = "PRACTICE_SESSION_RESUMED_FRESH_ACTION"
                    self._updated_at_ms = int(self._now_ms())
            if not paused:
                return True
            self._sleep(self._poll_interval_s)

    @contextmanager
    def _observation_scope(self):
        token = resident_fact_demand.set(self._demand)
        try:
            yield
        finally:
            resident_fact_demand.reset(token)

    @observe_background_work("execution_prepare.practice._observe_fresh")
    def _observe_fresh(self) -> tuple[dict[str, Any], str]:
        with self._observation_scope():
            observed = self._host.observe_environment_fresh_once()
        scene = dict(getattr(observed, "scene_state", {}) or {}) if bool(getattr(observed, "ok", False)) else {}
        if not scene or scene.get("fresh") is not True:
            return {}, f"{PRACTICE_SESSION_SCENE_UNAVAILABLE}:{getattr(observed, 'reason', '')}"
        return scene, ""

    def _observe_goal_facts(self, request, goal, scene):
        """Never merge observations across frames or treat an unknown fact as false."""
        policy = goal.verification_policy
        window = min(self._remaining_ms(request), policy.get("verification_window_ms", 2500))
        deadline = time.monotonic() + window / 1000
        is_nav_goal = _is_semantic_navigation_goal(goal)
        path = "" if is_nav_goal else _stable_text(goal.goal_predicate.get("scene_path"))
        delay = policy.get("sample_interval_ms", 200) / 1000
        for sample_index in range(64):
            blocker = self._permission_check(request, goal, pinned=True)
            if blocker:
                raise PracticeSessionError(blocker)
            if self._demand and self._demand.error:
                return scene, self._demand.error
            if is_nav_goal and scene.get("fresh") is not True:
                reason = "STEPWISE_GOAL_FACT_MISSING:scene.fresh"
            elif not is_nav_goal and not read_scene_path(scene, path)[0]:
                reason = "STEPWISE_GOAL_FACT_MISSING:" + path
            elif goal.remaining_path and (type(count := read_scene_path(scene, goal.remaining_path)[1]) is not int or count < 0):
                reason = "STEPWISE_REMAINING_COUNT_UNAVAILABLE:" + goal.remaining_path
            else:
                reason = SceneStatePostconditionVerifier.precondition_error(
                    {"verification_policy": {"availability": policy.get("availability", [])}}, scene)
            if not reason:
                return scene, ""
            if sample_index == 63 or time.monotonic() + delay >= deadline:
                break
            self._sleep(delay)
            if self._terminal_signal() or self._pause_requested:
                return scene, PRACTICE_SESSION_PAUSE_REQUESTED
            error = self._permission_check(request, goal, pinned=True)
            if error:
                raise PracticeSessionError(error)
            scene, error = self._observe_fresh()
            if error:
                blocker = self._permission_check(request, goal, pinned=True)
                if blocker:
                    raise PracticeSessionError(blocker)
                return scene, error
        return scene, reason

    @staticmethod
    def _goal_postcondition_contract(goal: PracticeGoalSpec) -> dict[str, Any]:
        payload = dict(goal.goal_predicate or {})
        if _is_semantic_navigation_predicate(payload):
            arrival = payload.get("arrival_effect_predicate")
            if isinstance(arrival, Mapping) and _stable_text(arrival.get("scene_path")):
                payload = dict(arrival)
            else:
                payload = {"scene_path": "player.position", "operator": "truthy", "expected": True, "require_fresh": True}
        if goal.verification_policy:
            payload["verification_policy"] = dict(goal.verification_policy)
        return normalize_scene_state_postcondition_contract(payload)

    @staticmethod
    def _transition_goal_baseline_error(
        goal: PracticeGoalSpec,
        scene_state: Mapping[str, Any],
    ) -> str:
        """Fail closed before real input when a transition Goal cannot be verified."""

        contract = SupervisedAutonomousPracticeSessionService._goal_postcondition_contract(goal)
        precondition_error = SceneStatePostconditionVerifier.precondition_error(contract, scene_state)
        if precondition_error:
            return precondition_error
        operator = _stable_text(contract.get("operator"))
        if not is_scene_transition_operator(operator):
            return ""
        scene_path = _stable_text(contract.get("scene_path"))
        found, actual = read_scene_path(scene_state, scene_path)
        if not found:
            return (
                PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_PATH_REQUIRED
                + ":"
                + scene_path
            )
        if isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual):
            return (
                PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_NUMERIC_REQUIRED
                + ":"
                + scene_path
            )
        return ""

    @observe_background_work("execution_prepare.practice._verify_post_action_goal")
    def _verify_post_action_goal(
        self,
        *,
        goal: PracticeGoalSpec,
        run_id: str,
        before_scene_state: Mapping[str, Any],
        before_observation_context: Mapping[str, Any] | None = None,
        remaining_verification_budget_ms: int | None = None,
    ) -> tuple[bool, str, dict[str, Any], dict[str, Any]]:
        try:
            expected = self._goal_postcondition_contract(goal)
        except Exception as exc:
            result = {
                "observed": False,
                "fresh_observation": False,
                "source_run_id": str(run_id),
                "reason": f"{PRACTICE_SESSION_POSTCONDITION_VERIFIER_FAILED}:CONTRACT:{type(exc).__name__}:{exc}",
                "verification_contract": {},
                "scene_state": {},
                "evidence_refs": [],
            }
            with self._lock:
                self._last_postcondition_verification = {
                    "observed": False,
                    "reason": str(result["reason"]),
                    "source_run_id": str(run_id),
                    "fresh_observation": False,
                }
            return False, str(result["reason"]), result, {}

        try:
            with self._observation_scope():
                raw = self._postcondition_verifier(
                    {
                        "run": {"run_id": str(run_id)},
                        "expected_postcondition": expected,
                        "before_scene_state": deepcopy(dict(before_scene_state or {})),
                        "before_observation_context": deepcopy(dict(before_observation_context or {})),
                        "remaining_verification_budget_ms": remaining_verification_budget_ms,
                    }
                )
            result = dict(raw or {}) if isinstance(raw, Mapping) else {}
        except Exception as exc:
            result = {
                "observed": False,
                "fresh_observation": False,
                "source_run_id": str(run_id),
                "reason": f"{PRACTICE_SESSION_POSTCONDITION_VERIFIER_FAILED}:{type(exc).__name__}:{exc}",
                "verification_contract": expected,
                "scene_state": {},
                "evidence_refs": [],
            }

        reason = _stable_text(result.get("reason")) or PRACTICE_SESSION_POSTCONDITION_VERIFIER_FAILED
        source_run_id = _stable_text(result.get("source_run_id"))
        verification_contract = dict(result.get("verification_contract") or {}) if isinstance(
            result.get("verification_contract"), Mapping
        ) else {}
        after_scene = dict(result.get("scene_state") or {}) if isinstance(
            result.get("scene_state"), Mapping
        ) else {}
        verifier_reported_observed = result.get("observed") is True
        observed = (
            verifier_reported_observed
            and result.get("fresh_observation") is True
            and source_run_id == str(run_id)
            and verification_contract == expected
            and after_scene.get("fresh") is True
            and causal_verdict_matches(result.get("causal_verification"), run_id=str(run_id), action_id=str(run_id), effect_contract=expected)
            and result.get("causal_verification", {}).get("outcome") == "CONFIRMED"
        )
        if observed:
            try:
                self._host.revalidate_postcondition_evidence(str(run_id), expected_verification=result)
            except Exception as exc:
                observed = False
                reason = f"{PRACTICE_SESSION_POSTCONDITION_VERIFIER_FAILED}:{type(exc).__name__}:{exc}"
        if not observed and reason == "SCENE_POSTCONDITION_OBSERVED":
            reason = PRACTICE_SESSION_POSTCONDITION_VERIFIER_FAILED

        # AP2 persists AP1's effective, fail-closed verification decision rather
        # than trusting a malformed verifier payload that merely claims observed.
        # The reported value remains diagnostic evidence only.
        diagnostics = dict(result.get("diagnostics") or {}) if isinstance(
            result.get("diagnostics"), Mapping
        ) else {}
        diagnostics["verifier_reported_observed"] = bool(verifier_reported_observed)
        diagnostics["ap1_effective_observed"] = bool(observed)
        result["diagnostics"] = diagnostics
        result["observed"] = bool(observed)
        result["reason"] = reason

        summary = {
            "observed": bool(observed),
            "reason": reason,
            "source_run_id": source_run_id,
            "fresh_observation": result.get("fresh_observation") is True,
            "scene_path": _stable_text(result.get("scene_path") or expected.get("scene_path")),
            "operator": _stable_text(result.get("operator") or expected.get("operator")),
            "expected": deepcopy(result.get("expected", expected.get("expected"))),
            "actual": deepcopy(result.get("actual")),
            "before_actual": deepcopy(result.get("before_actual")),
            "after_actual": deepcopy(result.get("after_actual")),
            "transition_delta": deepcopy(result.get("transition_delta")),
            "transition": bool(result.get("transition", False)),
            **{key: deepcopy(result[key]) for key in ("outcome", "usable_sample_count", "confirmation_count",
                  "sample_count", "verification_window_ms", "numeric_deadband", "confirmed_branch", "samples") if key in result},
            "path_found": bool(result.get("path_found", False)),
            "evidence_refs": list(result.get("evidence_refs", []) or [])[:16],
        }
        with self._lock:
            self._last_postcondition_verification = summary
        return bool(observed), reason, result, after_scene

    @staticmethod
    def _proposal_capability_ids(proposal: Mapping[str, Any]) -> tuple[str, ...]:
        values: list[str] = []
        for step in list(proposal.get("steps", []) or []):
            if not isinstance(step, Mapping):
                continue
            value = _stable_text(step.get("capability_id"))
            if value and value not in values:
                values.append(value)
        return tuple(values)

    @staticmethod
    def _proposal_entry_keys(proposal: Mapping[str, Any] | None) -> tuple[str, ...]:
        values: list[str] = []
        for step in list((proposal or {}).get("steps", []) or []):
            if not isinstance(step, Mapping):
                continue
            key = _stable_text(step.get("entry_key"))
            if not key:
                cap_id = _stable_text(step.get("capability_id"))
                rev = _stable_text(step.get("revision"))
                if cap_id and rev:
                    key = f"{cap_id}@{rev}"
            if key and key not in values:
                values.append(key)
        return tuple(values)

    @observe_background_work("execution_prepare.practice._snapshot_experience_sources")
    def _snapshot_experience_sources(self) -> tuple[tuple[_ScoringEvidence | None, ...], Mapping[str, Any] | None]:
        """Read AP2 + StrategyMemory snapshots ONCE at session start (immutable per session)."""
        ap2_records: tuple[_ScoringEvidence | None, ...] = ()
        sink = self._practice_episode_projection
        if sink is not None and hasattr(sink, "store"):
            try:
                ap2_records = sink.store.scoring_snapshot(self._pinned_target_profile_id)
            except (OSError, ValueError):
                ap2_records = ()
        strategy_snapshot: Mapping[str, Any] | None = None
        provider = self._strategy_memory_snapshot_provider or getattr(self._host, "strategy_memory_snapshot", None)
        if callable(provider):
            try:
                raw_snap = provider()
                if isinstance(raw_snap, Mapping):
                    strategy_snapshot = raw_snap
            except (OSError, ValueError):
                strategy_snapshot = None
        return ap2_records, strategy_snapshot

    @observe_background_work("execution_prepare.practice._experience_scores_for_goal")
    def _experience_scores_for_goal(
        self,
        goal: PracticeGoalSpec,
        *,
        scene_state: Mapping[str, Any] | None = None,
        ap2_records: Sequence[_ScoringEvidence | None] | None = None,
        strategy_snapshot: Mapping[str, Any] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Project read-only context-conditioned experience scores from frozen session-start sources."""
        if ap2_records is None and strategy_snapshot is None:
            ap2_records, strategy_snapshot = self._snapshot_experience_sources()
        if not ap2_records and not (strategy_snapshot and strategy_snapshot.get("episodes")):
            return {}
        from automation_studio.practice_learning_feedback import (
            DEFAULT_EXPERIENCE_MAX_AGE_MS,
            DEFAULT_TRANSIENT_FAILURE_REEXPLORE_MS,
            extract_scene_context_features,
            project_capability_experience_scores,
        )

        current_ctx = extract_scene_context_features(scene_state) if scene_state else None
        projection = project_capability_experience_scores(
            practice_episodes=ap2_records or (),
            strategy_memory_snapshot=strategy_snapshot,
            target_profile_id=self._pinned_target_profile_id,
            goal_intent=goal.goal_intent,
            current_context_features=current_ctx,
            now_ms=int(self._now_ms()),
            max_evidence_age_ms=(
                DEFAULT_EXPERIENCE_MAX_AGE_MS
                if self._experience_max_age_ms is None
                else int(self._experience_max_age_ms)
            ),
            transient_failure_reexplore_ms=(
                DEFAULT_TRANSIENT_FAILURE_REEXPLORE_MS
                if self._transient_failure_reexplore_ms is None
                else int(self._transient_failure_reexplore_ms)
            ),
        )
        return dict(projection.get("scores") or {})

    def _canonical_cancel(self, run_id: str, reason: str) -> None:
        if not _stable_text(run_id):
            return
        try:
            self._host.command(str(run_id), "cancel", reason=str(reason))
        except Exception:
            pass

    def _notify_watches(self, scene):
        request = self._request
        if request.completion_policy == PRACTICE_COMPLETION_STEPWISE and len(request.goals) > 1:
            # Notice only. Deferrals and the next planning frame commit after AP1 verification.
            self._observe_watches(request, scene, "post_observation")

    def _observe_watches(self, request, scene, phase, *, verified_watch=None):
        now = int(time.monotonic() * 1000)
        with self._lock:
            since = self._watch_snapshot.get("pending_since_ms", {})
            deferred = dict(self._watch_snapshot.get("deferrals", {}))
            if verified_watch:
                for key, start in verified_watch["pending_since_ms"].items():
                    if key != verified_watch["selected"] and since.get(key) == start:
                        deferred[key] = deferred.get(key, 0) + 1
            attention = {}
            selected, error, pending = _watch_selection(request.goals, scene, since, now,
                                                        deferred=deferred, attention=attention)
            self._watch_snapshot = {
                "phase": phase, "frame_id": scene.get("frame_id"), "error": error,
                "pending": list(pending), "selected": selected.goal_spec_id if selected else "",
                "suspended": request.goals[0].goal_spec_id if pending else "",
                "pending_since_ms": since if error else {key: since.get(key, now) for key in pending},
                "deferrals": {key: deferred.get(key, 0) for key in pending},
                **({"attention": attention} if attention else {}),
                "observed_at_ms": scene.get("observed_at_ms"), "decided_at_ms": now,
            }
        return selected, error

    @observe_background_work("execution_prepare.practice._wait_canonical_terminal")
    def _wait_canonical_terminal(self, request: PracticeSessionRequest, run_id: str, *,
                                 foreground=None, interruption=None) -> tuple[Any | None, str]:
        revision = None
        previous_poll = {}
        interruptible = (foreground is not None and not foreground.watch_priority
                         and any(g.watch_preempt for g in request.goals[1:]))
        while True:
            terminal_signal = self._terminal_signal()
            if terminal_signal:
                self._canonical_cancel(run_id, terminal_signal[1])
            with self._lock:
                paused = self._pause_requested
            if paused:
                self._canonical_cancel(run_id, PRACTICE_SESSION_PAUSE_REQUESTED)
            if self._remaining_ms(request) <= 0:
                self._canonical_cancel(run_id, PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED)
            snapshot = self._host.snapshot(run_id)
            if snapshot is not None and bool(getattr(snapshot, "terminal", False)):
                # Host-active clears only after canonical terminal cleanup and
                # Resident post-observation handoff.  Do not launch a new action
                # until that cleanup boundary is observed.
                # Host-active is intentionally broader than Runner terminal:
                # Resident re-entry may synchronously wait for the LOW_FREQUENCY
                # observation session to rematerialize (the environment context
                # currently allows up to ~3s), and optional post-run evidence
                # projection may run before the host clears active_run_id.  A
                # fixed 2s grace therefore misclassified clean canonical runs as
                # cleanup failures on real games.  Stay fail-closed, but wait for
                # the exact host terminal boundary within the *existing session
                # budget* instead of inventing a shorter second timeout.
                cleanup_remaining_s = max(
                    0.0,
                    self._remaining_ms(request) / 1000.0,
                )
                cleanup_deadline = time.monotonic() + cleanup_remaining_s
                while True:
                    health = self._host.health()
                    active_run_id = _stable_text(
                        getattr(health, "active_run_id", "")
                    )
                    if not active_run_id:
                        return snapshot, ""
                    if active_run_id != str(run_id):
                        return (
                            snapshot,
                            PRACTICE_SESSION_CANONICAL_CLEANUP_UNCONFIRMED
                            + ":ACTIVE_RUN_CHANGED:"
                            + active_run_id,
                        )
                    if time.monotonic() >= cleanup_deadline:
                        return snapshot, PRACTICE_SESSION_CANONICAL_CLEANUP_UNCONFIRMED
                    self._host.wait_run_handoff(run_id, self._poll_interval_s)
            # Only this run's producer can supply in-flight evidence. A watch
            # may cancel the main goal, never dispatch from this frame.
            if (request.completion_policy == PRACTICE_COMPLETION_STEPWISE and len(request.goals) > 1
                    and not terminal_signal and not paused and not interruption and self._remaining_ms(request) > 0):
                publication = self._host.current_committed_scene_state()
                if publication["owner_id"] == run_id and publication["revision"] != revision:
                    revision = publication["revision"]
                    poll_started = time.perf_counter()
                    scene = publication["scene_state"]
                    timing = scene_age_evidence(scene, now_monotonic=time.monotonic())
                    selected, error = None, "STEPWISE_WATCH_SCENE_NOT_CURRENT"
                    if timing["is_current"]:
                        selected, error = self._observe_watches(request, scene, "executing")
                    if interruptible:
                        check_started = time.perf_counter()
                        blocker = self._permission_check(request, foreground, pinned=True) or error
                        if not blocker and timing.get("window_generation") != self._pinned_window_generation:
                            blocker = PRACTICE_SESSION_WINDOW_GENERATION_CHANGED
                        watch = selected.goal_spec_id if selected and selected.watch_preempt else ""
                        if watch and not blocker:
                            blocker = self._permission_check(request, selected, pinned=True)
                        poll = dict(frame_id=scene.get("frame_id"), read_perf_s=poll_started,
                                    permission_ms=(time.perf_counter() - check_started) * 1000)
                        if blocker or watch:
                            reason = blocker or "STEPWISE_WATCH_PREEMPTED:" + watch
                            cancel_requested = time.perf_counter()
                            command = self._host.command(run_id, "cancel", reason=reason)
                            if command.accepted:
                                interruption.update(reason=reason, blocker=blocker, watch=watch,
                                                    frame_id=scene.get("frame_id"), revision=revision,
                                                    previous_poll=previous_poll, poll=poll,
                                                    cancel_requested_perf_s=cancel_requested,
                                                    cancel_accepted_perf_s=time.perf_counter())
                        previous_poll = poll
                if interruptible and not interruption:
                    # The timeout still bounds control checks when the producer is silent.
                    self._host.wait_for_run_scene(run_id, publication["revision"], self._poll_interval_s)
                    continue
            self._host.wait_run_handoff(run_id, self._poll_interval_s)

    @staticmethod
    def _scene_projection(scene_state: Mapping[str, Any] | None) -> tuple[str, str]:
        if not scene_state:
            return "", ""
        digest = safe_sha256_payload(dict(scene_state))
        return safe_typed_ref("scene-state", digest), digest

    @staticmethod
    def _blueprint_projection(path: str) -> tuple[str, str]:
        text = _stable_text(path)
        if not text:
            return "", ""
        try:
            digest = file_sha256(text)
        except (OSError, ValueError):
            digest = ""
        return safe_typed_ref("blueprint", text), digest

    @staticmethod
    def _run_projection(run_snapshot: Any | None) -> tuple[str, str, str, str, str]:
        if run_snapshot is None:
            return "", "", "", "", ""
        lifecycle = _stable_text(getattr(run_snapshot, "lifecycle_state", ""))
        try:
            result_payload = thaw_value(getattr(run_snapshot, "result_summary", ()) or ())
        except (TypeError, ValueError):
            result_payload = {}
        try:
            receipt_payload = thaw_value(getattr(run_snapshot, "receipt_summary", ()) or ())
        except (TypeError, ValueError):
            receipt_payload = {}
        result_hash = safe_sha256_payload(result_payload) if result_payload else ""
        receipt_hash = safe_sha256_payload(receipt_payload) if receipt_payload else ""
        result_ref = safe_typed_ref("result", result_hash) if result_hash else ""
        receipt_ref = safe_typed_ref("receipt", receipt_hash) if receipt_hash else ""
        return lifecycle, result_ref, result_hash, receipt_ref, receipt_hash

    def _next_episode_sequence(self) -> int:
        with self._lock:
            self._episode_sequence += 1
            return int(self._episode_sequence)

    def schedule_prewarm_permitted_atoms(
        self,
        capability_ids: Sequence[str],
        *,
        limit: int = 32,
    ) -> bool:
        """Queue non-blocking static pre-warming so permission/start IPC never blocks."""
        prewarm_fn = getattr(self._final_admission, "prewarm_atomic_capability", None)
        if not callable(prewarm_fn):
            return False
        ordered = [cid for cid in (_stable_text(x) for x in capability_ids) if cid]
        if not ordered:
            return False
        with self._lock:
            if self._closed:
                return False
        with self._prewarm_worker_lock:
            existing = set(self._prewarm_pending)
            for cid in ordered:
                if cid not in existing:
                    existing.add(cid)
                    self._prewarm_pending.append(cid)
            self._prewarm_limit = max(1, int(limit))
            if self._prewarm_thread is not None and self._prewarm_thread.is_alive():
                return True
            worker = threading.Thread(
                target=self._run_prewarm_worker,
                name="practice-atom-prewarm",
                daemon=True,
            )
            self._prewarm_thread = worker
            worker.start()
            return True

    def _run_prewarm_worker(self) -> None:
        while True:
            with self._lock:
                if self._closed:
                    return
            with self._prewarm_worker_lock:
                if not self._prewarm_pending:
                    return
                batch = list(self._prewarm_pending)
                limit = int(self._prewarm_limit)
                self._prewarm_pending.clear()
            self.prewarm_permitted_atoms(batch, limit=limit)

    def prewarm_permitted_atoms(
        self,
        capability_ids: Sequence[str],
        *,
        limit: int = 32,
    ) -> int:
        """Statically pre-materialize and pre-compile single-key atomic skills.

        Pure static preparation: grants no execution, Runner, Capture, or Input
        authority. Every cached entry is re-verified against live registry
        membership and exact file bytes before any Run.
        """
        prewarm_fn = getattr(self._final_admission, "prewarm_atomic_capability", None)
        if not callable(prewarm_fn):
            return 0
        ordered: list[str] = []
        seen: set[str] = set()
        for raw_id in capability_ids:
            cid = _stable_text(raw_id)
            if cid and cid not in seen:
                seen.add(cid)
                ordered.append(cid)
                if len(ordered) >= max(1, int(limit)):
                    break
        if not ordered:
            return 0
        with self._prewarm_lock:
            return self._prewarm_permitted_atoms_locked(prewarm_fn, ordered)

    def _prewarm_permitted_atoms_locked(self, prewarm_fn: Any, ordered: list[str]) -> int:
        semantic_index = getattr(self._final_admission, "_semantic_index", None)
        current_revs: tuple[str, str] | None = None
        if semantic_index is not None:
            sync_fn = getattr(semantic_index, "_synchronize_readonly", getattr(semantic_index, "synchronize", None))
            if callable(sync_fn):
                try:
                    snap = sync_fn()
                    if isinstance(snap, Mapping):
                        current_revs = (
                            _stable_text(snap.get("source_registry_revision")),
                            _stable_text(snap.get("semantic_index_revision")),
                        )
                except (OSError, ValueError, RuntimeError):
                    current_revs = None
        cached_caps: set[str] = set()
        with self._saved_atoms_lock:
            for key, (saved_path, resolved_step, atomic_source) in list(self._saved_atoms.items()):
                if current_revs is not None and (key[0], key[1]) != current_revs:
                    self._saved_atoms.pop(key, None)
                    continue
                if atomic_source.compiled is not None and atomic_source.matches_disk(Path(saved_path)):
                    cached_caps.add(_stable_text(getattr(resolved_step, "capability_id", "")))
        warmed = 0
        atoms_dir = self._root / "_pinned_atoms"
        for cid in ordered:
            with self._lock:
                if self._closed:
                    break
            if cid in cached_caps:
                continue
            try:
                prepared = prewarm_fn(capability_id=cid, target_dir=atoms_dir)
                if prepared is None:
                    continue
                atom_key, saved_path, resolved_step = prepared
                saved_file = Path(saved_path).resolve()
                files = _AtomicCompileHandoff.fingerprint(saved_file)
                if not files:
                    continue
                atomic_source = _SessionAtomicSource(files)
                handoff = _AtomicCompileHandoff(atomic_source)
                compiled, _ = handoff.probe(saved_file)
                from automation_studio.canonical_application_run_service import (
                    _effective_saved_blueprint_resources,
                    _hierarchical_saved_step_requirement,
                )
                atomic_source.resources(
                    saved_file,
                    lambda c=compiled, p=saved_file: _effective_saved_blueprint_resources(c.project, p),
                    verified=True,
                )
                def _calc_bounds(c=compiled, p=saved_file):
                    settings = dict(c.project.settings or {})
                    computed = (
                        _hierarchical_saved_step_requirement(c.project, p)
                        if "max_steps" not in settings and settings.get("run_budget_mode") != "continuous"
                        else None
                    )
                    return settings, computed
                atomic_source.bounds(saved_file, _calc_bounds, verified=True)
                with self._saved_atoms_lock:
                    if len(self._saved_atoms) >= 64:
                        oldest = next(iter(self._saved_atoms))
                        self._saved_atoms.pop(oldest, None)
                    self._saved_atoms[atom_key] = (saved_path, resolved_step, atomic_source)
                warmed += 1
            except (OSError, ValueError, RuntimeError):
                continue
        return warmed

    @observe_background_work("execution_prepare.practice._record_practice_episode")
    def _record_practice_episode(self, **fields):
        if self._practice_episode_projection is None:
            return
        fields["terminal_at_ms"] = int(self._now_ms())
        blueprint_path = fields.pop("blueprint_path", "")
        if self._episode_submit is None:
            fields["blueprint_projection"] = self._blueprint_projection(blueprint_path)
            self._project_episode(**fields)
        else:
            # The Run snapshot is immutable. Freeze mutable scene and proposal data before advancing.
            for key in ("before_scene", "decision_scene", "after_scene", "proposal", "postcondition_verification"):
                if key in fields:
                    fields[key] = deepcopy(fields[key])
            fields["blueprint_path"] = str(blueprint_path or "")
            self._episode_submit(self._project_episode, **fields)

    def _project_episode(
        self,
        *,
        request: PracticeSessionRequest,
        goal: PracticeGoalSpec,
        attempt_sequence: int,
        attempt_started_at_ms: int,
        outcome_class: str,
        outcome_reason: str,
        before_scene: Mapping[str, Any] | None = None,
        decision_scene: Mapping[str, Any] | None = None,
        proposal: Mapping[str, Any] | None = None,
        capability_ids: Sequence[str] = (),
        blueprint_projection: tuple[str, str] | None = None,
        blueprint_path: str = "",
        terminal_at_ms: int,
        run_id: str = "",
        run_snapshot: Any | None = None,
        after_scene: Mapping[str, Any] | None = None,
        postcondition_verification: Mapping[str, Any] | None = None,
    ) -> None:
        sink = self._practice_episode_projection
        # AP2 is evidence projection only.  Even malformed projection arguments or
        # a broken durable episode store may never turn an already-valid AP1
        # product action into an execution failure.
        try:
            before_ref, before_hash = self._scene_projection(before_scene)
            decision_ref, decision_hash = self._scene_projection(decision_scene)
            after_ref, after_hash = self._scene_projection(after_scene)
            verification_payload = dict(postcondition_verification or {})
            verification_hash = safe_sha256_payload(verification_payload) if verification_payload else ""
            verification_ref = safe_typed_ref("postcondition-verification", verification_hash) if verification_hash else ""
            proposal_payload = dict(proposal or {})
            proposal_id = _stable_text(proposal_payload.get("proposal_id"))
            proposal_ref = safe_typed_ref("semantic-proposal", proposal_id) if proposal_id else ""
            proposal_hash = safe_sha256_payload(proposal_payload) if proposal_payload else ""
            blueprint_ref, blueprint_hash = (
                blueprint_projection
                if blueprint_projection is not None
                else self._blueprint_projection(blueprint_path)
            )
            lifecycle, result_ref, result_hash, receipt_ref, receipt_hash = self._run_projection(run_snapshot)
            from automation_studio.practice_learning_feedback import extract_scene_context_features

            context_features = extract_scene_context_features(decision_scene or before_scene)
            result = sink.record(
                episode_key=f"{self._session_id}:attempt:{attempt_sequence}",
                session_id=self._session_id,
                attempt_sequence=attempt_sequence,
                goal_spec_id=goal.goal_spec_id,
                goal_spec_hash=safe_sha256_payload(goal.to_dict()),
                goal_intent=goal.goal_intent,
                composition_family=goal.composition_family,
                side_effect_policy=goal.side_effect_policy,
                permission_profile_id=request.permission_profile_id,
                permission_revision=request.expected_permission_revision,
                permission_content_hash=request.expected_permission_content_hash,
                target_profile_id=self._pinned_target_profile_id,
                binding_generation=int(self._pinned_binding_generation),
                window_generation=int(self._pinned_window_generation),
                started_at_ms=int(attempt_started_at_ms),
                terminal_at_ms=terminal_at_ms,
                outcome_class=outcome_class,
                outcome_reason=outcome_reason,
                before_scene_ref=before_ref,
                before_scene_hash=before_hash,
                decision_scene_ref=decision_ref,
                decision_scene_hash=decision_hash,
                after_scene_ref=after_ref,
                after_scene_hash=after_hash,
                postcondition_verification_ref=verification_ref,
                postcondition_verification_hash=verification_hash,
                postcondition_observed=bool(verification_payload.get("observed", False)),
                postcondition_fresh_observation=bool(verification_payload.get("fresh_observation", False)),
                postcondition_source_run_id=_stable_text(verification_payload.get("source_run_id")),
                postcondition_evidence_refs=tuple(
                    _stable_text(item)
                    for item in list(verification_payload.get("evidence_refs", []) or [])[:16]
                    if _stable_text(item)
                ),
                proposal_ref=proposal_ref,
                proposal_hash=proposal_hash,
                capability_ids=tuple(capability_ids),
                capability_entry_keys=self._proposal_entry_keys(proposal_payload),
                blueprint_ref=blueprint_ref,
                blueprint_hash=blueprint_hash,
                canonical_run_id=_stable_text(run_id),
                canonical_lifecycle_state=lifecycle,
                result_ref=result_ref,
                result_hash=result_hash,
                receipt_ref=receipt_ref,
                receipt_hash=receipt_hash,
                canonical_terminal_receipt=(thaw_value(run_snapshot.receipt_summary)
                    if run_snapshot is not None else None),
                postcondition_verification=verification_payload,
                context_features=context_features or None,
                decision_trace=(
                    dict(proposal_payload["decision_trace"])
                    if isinstance(proposal_payload.get("decision_trace"), Mapping)
                    else None
                ),
            )
            with self._lock:
                if bool(result.get("ok", False)):
                    self._last_practice_episode_id = _stable_text(result.get("episode_id"))
                    self._last_practice_episode_projection_error = ""
                else:
                    self._last_practice_episode_projection_error = _stable_text(result.get("error") or result.get("reason"))
        except Exception as exc:
            with self._lock:
                self._last_practice_episode_projection_error = f"{type(exc).__name__}:{exc}"

    def _submit_action(self, saved_path, requested_run_id, attempt_sequence, remaining_ms,
                       admit_request, prepared_admission, admit_baseline_at_input):
        return self._inbox.submit(
            ResidentRunSavedBlueprintRequest(
                project_path=saved_path,
                request_id=f"{self._session_id}.action.{self._action_count + 1}.attempt.{attempt_sequence}",
                request_admission_check=admit_request,
                execution_admission_check=prepared_admission,
                input_dispatch_admission_check=admit_baseline_at_input,
                run=ResidentRunOptions(
                    run_timeout_ms=max(1, remaining_ms),
                    execution_mode="live_auto",
                    operator_confirmed_real_input=True,
                    operator_confirmed_target_preparation=True,
                    emergency_stop_armed=True,
                    human_takeover_priority=True,
                    requested_run_id=requested_run_id,
                    source_surface="resident_supervised_autonomous_practice",
                ),
            )
        )

    def _input_check(self, request, goal, requested_run_id, baseline_admission, baseline):
        def admit_baseline_at_input(input_request: Any, moment: float) -> dict[str, Any]:
            # This callback is composed by the existing InputService at
            # preflight AND the transport's last pre-issue boundary.
            # Never latch a successful preflight as permission to issue.
            terminal = self._terminal_signal()
            if terminal or self._pause_requested:
                return {"ok": False, "admitted": False, "outcome": "cancelled_before_issue",
                        "reason": terminal[1] if terminal else PRACTICE_SESSION_PAUSE_REQUESTED}
            blocker = self._permission_check(request, goal, pinned=True)
            if blocker:
                baseline_admission.update(rejected_phase="input_dispatch", rejection_reason=blocker,
                                          permission_block=blocker)
                return {"ok": False, "admitted": False, "outcome": "cancelled_before_issue",
                        "reason": blocker}
            metadata = dict(input_request.metadata or {})
            run_refs = [metadata[key] for key in ("run_id", "atomic_input_run_id") if metadata.get(key)]
            checked_at = max(float(moment), time.monotonic())
            timing = scene_age_evidence(baseline(), now_monotonic=checked_at)
            exact_run = bool(run_refs) and all(ref == requested_run_id for ref in run_refs)
            admitted = exact_run and timing["is_current"] and not baseline_admission.get("rejected_phase")
            detail = timing["reason"] if exact_run else "input_run_identity_mismatch"
            fact = {"admitted": bool(admitted), "detail": detail, "timing": timing,
                    **baseline_admission["binding"], "issue_boundary_monotonic": float(moment),
                    "checked_at_monotonic": checked_at}
            checks = baseline_admission.setdefault("input_dispatch", {"check_count": 0})
            checks["check_count"] += 1
            checks.setdefault("first_check", fact)
            checks["last_check"] = fact
            if not admitted:
                baseline_admission["rejected_phase"] = "input_dispatch"
                baseline_admission["rejection_reason"] = PRACTICE_SESSION_CAUSAL_BASELINE_INPUT_REJECTED
            # These are admission observations, not proof of OS delivery.
            return {"ok": bool(admitted), "admitted": bool(admitted),
                    "outcome": "success" if admitted else "cancelled_before_issue",
                    "reason": "PRACTICE_SESSION_CAUSAL_BASELINE_CURRENT_AT_INPUT" if admitted else PRACTICE_SESSION_CAUSAL_BASELINE_INPUT_REJECTED,
                    **fact}

        return admit_baseline_at_input

    def _run_exploration(self, request, experiment):
        """Run only reviewed atoms. The agenda owns final goal confirmation."""
        from automation_studio.self_authoring_behavior import discover_interaction
        from automation_studio.observation_barrier import frame_identity_from_scene_state, identity_is_complete

        goal, = request.goals
        controls = experiment["controls"]
        choices = experiment["candidates"]
        target = goal.goal_predicate["scene_path"]
        atoms = {}
        identity = None
        previous = None
        boundary = SceneStatePostconditionVerifier.application_boundary(self._host)
        lineage = SceneStatePostconditionVerifier.observation_context(self._host)

        def check():
            terminal = self._terminal_signal() or self._budget_gate(request, current_run_id=self._current_run_id)
            if terminal or self._pause_requested:
                raise PracticeSessionError(terminal[1] if terminal else PRACTICE_SESSION_PAUSE_REQUESTED)
            error = self._permission_check(request, goal, pinned=True)
            if error:
                raise PracticeSessionError(error)
            SceneStatePostconditionVerifier.revalidate_application_boundary(self._host, boundary)
            if SceneStatePostconditionVerifier.observation_context(self._host) != lineage:
                raise PracticeSessionError("SCENE_POSTCONDITION_PRODUCT_CONTEXT_LINEAGE_CHANGED")

        def observe():
            nonlocal identity, previous
            check()
            scene, error = self._observe_fresh()
            if error:
                raise PracticeSessionError(error)
            current = frame_identity_from_scene_state(scene)
            if (not identity_is_complete(current) or identity is not None and current != identity
                    or previous and not compare_scene_state_recency(previous, scene).is_newer
                    or not scene_age_evidence(scene, now_monotonic=time.monotonic())["is_current"]):
                raise PracticeSessionError("EXPLORATION_OBSERVATION_STALE")
            identity, previous = current, scene
            view = scene.get("perception", {}).get("survey")
            if view is not None and not controls:
                raise PracticeSessionError("SURVEY_APPROVED_DIRECTIONS_REQUIRED")
            if controls:
                present, value = read_scene_path(scene, target)
                if (not view or view["controls"] != controls or not present or type(value) is not bool
                        or view["frame_id"] != str(scene["frame_id"])):
                    raise PracticeSessionError("SURVEY_FRESH_FACTS_REQUIRED")
                return dict(view, goal=value)
            values = {cid: read_scene_path(scene, row["path"])[1] for cid, row in choices.items()}
            values[target] = read_scene_path(scene, target)[1]
            if not all(type(value) is bool for value in values.values()):
                raise PracticeSessionError("EXPLORATION_MISSING_FACT")
            return values

        for cid, row in choices.items():
            check()
            prepared = self._final_admission.prewarm_atomic_capability(
                capability_id=cid, target_dir=self._root / self._session_id)
            if not prepared or prepared[2].exact_ref() != row["ref"]:
                raise PracticeSessionError("EXPLORATION_ATOM_CHANGED")
            _, path, _ = prepared
            atoms[cid] = path, _SessionAtomicSource(_AtomicCompileHandoff.fingerprint(Path(path)))
        context = self._host.begin_fresh_cognition_applicability_context()
        if not context or any(row["environment"] != context.environment_contract_id or
                              row["scope"] and row["scope"] != context.learning_scope_id
                              for row in choices.values()):
            raise PracticeSessionError("EXPLORATION_SCOPE_MISMATCH")
        if controls:
            from automation_studio.self_authoring_behavior import explore_viewport
            movement = {cid for cid,row in choices.items() if row["key"] in controls.values()}

            def center(view):
                return {(tuple(e["signature"]), tuple(e["center"])) for e in view["entities"]
                        if e["motion"] == "stationary" and max(abs(c-s/2) for c,s in
                            zip(e["center"], view["size"])) < min(view["size"])/6}

            experiment["survey"] = {}
            trials = explore_viewport(choices, controls, experiment["survey"])
        else:
            trials = discover_interaction(candidates=choices, switch_goal=target, authorized=True)
        atom = next(trials)
        while True:
            rid = ""
            if atom is not None:
                check()
                path, source = atoms[atom]
                rid = f"practice-{self._session_id[-12:]}-{self._action_count + 1:06d}"
                started = self._now_ms()
                binding = {"binding": {"run_id": rid}}
                def validate():
                    check()
                    if not scene_age_evidence(before, now_monotonic=time.monotonic())["is_current"]:
                        raise PracticeSessionError(PRACTICE_SESSION_BASELINE_NOT_CURRENT_AT_ADMISSION)

                def acquire(actual):
                    nonlocal before
                    if actual != rid or self._verify_pinned_skill_bindings(goal):
                        raise PracticeSessionError("EXPLORATION_ATOM_CHANGED")
                    fresh = observe()
                    if controls:
                        flow = fresh["flow"]
                        if (fresh["goal"] or not flow or flow["x"] or flow["y"]
                                or flow["from"] != settled[-1]["frame_id"]):
                            raise PracticeSessionError("SURVEY_BASELINE_CHANGED")
                        if atom not in movement and center(fresh) != center(settled[-1]):
                            raise PracticeSessionError("SURVEY_SUBJECT_CHANGED")
                    elif fresh != settled:
                        raise PracticeSessionError("EXPLORATION_AMBIENT_CHANGE")
                    before = previous
                    return before

                before = {}
                if not source.matches_disk(Path(path)):
                    raise PracticeSessionError("EXPLORATION_SOURCE_CHANGED")
                submission = self._submit_action(
                    path, rid, self._action_count + 1, self._remaining_ms(request), check,
                    _PreparedObservationAdmission(acquire, validate, atomic_source=source),
                    self._input_check(request, goal, rid, binding, lambda: before))
                if not submission.accepted:
                    raise PracticeSessionError(submission.reason)
                with self._lock:
                    self._current_run_id = rid
                    self._action_count += 1
                snap, error = self._wait_canonical_terminal(request, rid)
                receipt = thaw_value(snap.receipt_summary) if snap else {}
                cleanup = receipt.get("terminal_cleanup_receipt", {})
                released = cleanup.get("cleanup_complete") is True and cleanup.get("terminal_input_release_confirmed") is True
                boundary["last_terminal_run_id"] = rid
                experiment["released"] = released
                experiment["run_ids"].append(rid)
                self._record_practice_episode(request=request, goal=goal, attempt_sequence=self._action_count,
                    attempt_started_at_ms=started, outcome_class=OUTCOME_OBSERVATION_UNCERTAIN,
                    outcome_reason="EXPLORATION_REVIEW_REQUIRED", before_scene=before, run_id=rid,
                    run_snapshot=snap, capability_ids=[atom], blueprint_path=path)
                if error or not released or snap.lifecycle_state != LIFECYCLE_SUCCEEDED or not receipt.get("identity_match"):
                    raise PracticeSessionError(error or receipt.get("terminal_reason") or "EXPLORATION_RUN_FAILED")
            settle_frames = 5 if (controls and rid and atom not in movement) else 3
            settled = [observe() for _ in range(settle_frames)] if controls else observe()
            if controls and rid:
                flow = settled[0]["flow"]
                if not flow or flow["from"] != str(before["frame_id"]):
                    raise PracticeSessionError("SURVEY_ODOMETRY_UNCERTAIN")
            if not controls and observe() != settled:
                raise PracticeSessionError("EXPLORATION_AMBIENT_CHANGE")
            with self._lock:
                self._current_run_id = ""
            try:
                atom = trials.send((settled, rid))
            except StopIteration as done:
                if controls:
                    self._set_state(SESSION_COMPLETED, "SURVEY_TARGET_OBSERVED")
                    return
                experiment["discovery"] = dict(done.value, observation=lineage)
                self._set_state(SESSION_COMPLETED, "EXPLORATION_REVIEW_REQUIRED")
                return

    def _run_session(self, experiment=None) -> None:
        request = self._request
        if experiment is not None:
            try:
                self._run_exploration(request, experiment)
            except (ValueError, RuntimeError, OSError) as exc:
                self._set_state(*(self._terminal_signal() or (SESSION_FAILED, str(exc))))
            return
        if request and request.completion_policy == PRACTICE_COMPLETION_STEPWISE and len(request.goals) > 1:
            sink = self._practice_episode_projection
            writer = sink.store.session_writer() if isinstance(sink, AutonomousPracticeEpisodeProjectionService) else nullcontext()
            with (
                reuse_region_capture(),
                practice_observation_session() as obs_scope,
                overlap_observation_writes() as obs_writer,
                writer as submit,
            ):
                self._episode_submit = submit
                self._obs_scope = obs_scope
                self._obs_writer = obs_writer
                try:
                    self._run_attempts()
                finally:
                    self._episode_submit = None
                    self._obs_scope = None
                    self._obs_writer = None
            return
        self._run_attempts()

    def _run_attempts(self) -> None:
        request = self._request
        if request is None:
            self._set_state(SESSION_FAILED, PRACTICE_SESSION_INTERNAL_ERROR)
            return
        goal_index = 0
        no_op_cycle: set[str] = set()
        failed_chains: dict[str, set[tuple[str, ...]]] = {}
        committed_routes: dict[str, tuple[str, ...]] = {}
        exhausted_goals: set[str] = set()
        observed_sectors: dict[str, list[str]] = {}
        previous_selections: dict[str, dict[str, Any]] = {}
        reobserve_counts: dict[str, int] = {}
        search_steps_used: dict[str, int] = {}
        stepwise = request.completion_policy == PRACTICE_COMPLETION_STEPWISE
        watching = stepwise and len(request.goals) > 1
        main_goals = request.goals[:1] if stepwise else request.goals
        active_id = ""
        last_remaining = None
        processed_items = set()
        session_ap2_records, session_strategy_snapshot = self._snapshot_experience_sources()
        self._demand = None
        if request.observer_ids:
            goal = request.goals[0]
            if _is_semantic_navigation_goal(goal):
                arrival = goal.goal_predicate.get("arrival_effect_predicate")
                arrival_path = _stable_text(arrival.get("scene_path")) if isinstance(arrival, Mapping) else ""
                paths = {"player.position", arrival_path, goal.remaining_path, goal.item_id_path}
            else:
                paths = {goal.goal_predicate["scene_path"], goal.remaining_path, goal.item_id_path}
            for group in ("availability", "preconditions"):
                paths.update(p["scene_path"] for p in goal.verification_policy.get(group, ()))

            def stop_reason():
                if self._terminal_signal() or self._pause_requested or not self._remaining_ms(request):
                    return "STEPWISE_OBSERVATION_INTERRUPTED"
                return self._permission_check(request, goal, pinned=True)

            for watch in request.goals[1:]:
                paths.update((watch.goal_predicate["scene_path"], watch.urgent_path))
                if watch.scout:
                    paths.update((watch.scout["until_path"], watch.scout["reveals"]))
            required_paths = paths - {""}
            self._demand = SceneFactDemand(request.observer_ids, required_paths, stop_reason)
        try:
            while True:
                terminal = self._terminal_signal() or self._budget_gate(request)
                if terminal:
                    self._set_state(*terminal)
                    return
                if not self._wait_pause_boundary(request):
                    return

                if exhausted_goals and len(exhausted_goals | no_op_cycle) == len(request.goals):
                    self._set_state(SESSION_FAILED, "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT")
                    return
                goal = main_goals[goal_index % len(main_goals)]
                if goal.goal_spec_id in exhausted_goals:
                    goal_index += 1
                    continue
                attempt_sequence = self._next_episode_sequence()
                attempt_started_at_ms = int(self._now_ms())
                scene_state: dict[str, Any] = {}
                decision_scene_state: dict[str, Any] = {}
                proposal: dict[str, Any] = {}
                proposed_capabilities: tuple[str, ...] = ()
                saved_path = ""
                with self._lock:
                    if not watching:
                        self._current_goal_spec_id = goal.goal_spec_id
                    self._updated_at_ms = int(self._now_ms())

                permission_error = self._permission_check(request, goal, pinned=True)
                if permission_error:
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=permission_error)
                    self._set_state(SESSION_FAILED, permission_error)
                    return
                if self._demand:
                    self._demand.paths = required_paths
                with self._lock:
                    handoff, self._watch_planning_scene = self._watch_planning_scene, None
                # A planning frame can never serve as the final SA2 baseline.
                reused = handoff is not None and scene_age_evidence(
                    handoff, now_monotonic=time.monotonic())["is_current"]
                # Count only fresh acquisition as sampling. Lock and age checks
                # remain in the queue interval, including on a clock tick.
                planning_started = time.monotonic()
                if reused:
                    scene_state, scene_error = handoff, ""
                    planning_observed = planning_started
                else:
                    scene_state, scene_error = self._observe_fresh()
                    planning_observed = time.monotonic()
                if scene_error and not self._demand:
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=scene_error)
                    if not self._record_failure(request, scene_error):
                        return
                    goal_index += 1
                    if not self._pace_before_next_attempt(request):
                        return
                    continue
                if stepwise:
                    if watching:
                        goal, missing = self._observe_watches(request, scene_state, "planning")
                        if missing:
                            self._set_state(SESSION_OBSERVATION_UNCERTAIN, missing)
                            return
                        if goal.goal_spec_id != active_id:
                            # No suspended route or stale target survives a change of focus.
                            committed_routes.pop(active_id, None)
                            previous_selections.pop(active_id, None)
                            active_id = goal.goal_spec_id
                            with self._lock:
                                self._current_goal_spec_id = active_id
                    try:
                        scene_state, missing = self._observe_goal_facts(request, goal, scene_state)
                    except PracticeSessionError as exc:
                        self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence,
                            attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE,
                            outcome_reason=str(exc), before_scene=scene_state)
                        self._set_state(SESSION_FAILED, str(exc))
                        return
                    if missing:
                        if self._pause_requested and not self._terminal_signal():
                            continue
                        self._set_state(*(self._terminal_signal() or (SESSION_OBSERVATION_UNCERTAIN, missing)))
                        return
                excluded = failed_chains.setdefault(goal.goal_spec_id, set())
                remaining = read_scene_path(scene_state, goal.remaining_path)[1] if goal.remaining_path else None
                if remaining is not None:
                    predicate = self._goal_postcondition_contract(goal)
                    found, actual = read_scene_path(scene_state, predicate["scene_path"])
                    if not found:
                        self._set_state(SESSION_OBSERVATION_UNCERTAIN, "STEPWISE_GOAL_FACT_MISSING:" + predicate["scene_path"])
                        return
                    satisfied = scene_state_predicate_satisfied(predicate["operator"], actual, predicate.get("expected"))
                    if satisfied != (remaining == 0):
                        self._set_state(SESSION_OBSERVATION_UNCERTAIN, "STEPWISE_REMAINING_GOAL_CONFLICT")
                        return
                    if watching and remaining == 0:
                        self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence,
                            attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_NO_ACTION,
                            outcome_reason="GOAL_ALREADY_SATISFIED", before_scene=scene_state)
                        self._set_state(SESSION_COMPLETED, PRACTICE_SESSION_ALL_GOALS_SATISFIED)
                        return
                if remaining is not None and last_remaining is not None and remaining > last_remaining:
                    self._set_state(SESSION_OBSERVATION_UNCERTAIN, "STEPWISE_REMAINING_INCREASED")
                    return
                precondition_error = SceneStatePostconditionVerifier.precondition_error(self._goal_postcondition_contract(goal), scene_state)
                if precondition_error:
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms,
                                                  outcome_class=OUTCOME_NO_ACTION, outcome_reason=precondition_error, before_scene=scene_state)
                    self._set_state(SESSION_FAILED, precondition_error)
                    return
                begin_context = getattr(self._host, "begin_fresh_cognition_applicability_context", None)
                if not callable(begin_context):
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=PRACTICE_SESSION_GOAL_CONTEXT_UNAVAILABLE, before_scene=scene_state)
                    self._set_state(SESSION_FAILED, PRACTICE_SESSION_GOAL_CONTEXT_UNAVAILABLE)
                    return
                product_context = begin_context()
                goal_ref = _stable_text(getattr(product_context, "goal_id", ""))
                if product_context is None or not goal_ref:
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=PRACTICE_SESSION_GOAL_CONTEXT_UNAVAILABLE, before_scene=scene_state)
                    self._set_state(SESSION_FAILED, PRACTICE_SESSION_GOAL_CONTEXT_UNAVAILABLE)
                    return

                experience_scores = self._experience_scores_for_goal(
                    goal,
                    scene_state=scene_state,
                    ap2_records=session_ap2_records,
                    strategy_snapshot=session_strategy_snapshot,
                )
                effective_goal_predicate = deepcopy(dict(goal.goal_predicate))
                if _is_semantic_navigation_goal(goal):
                    if observed_sectors.get(goal.goal_spec_id):
                        effective_goal_predicate["observed_sectors"] = list(dict.fromkeys([
                            *(effective_goal_predicate.get("observed_sectors") or ()),
                            *observed_sectors[goal.goal_spec_id],
                        ]))
                    if goal.goal_spec_id in previous_selections:
                        effective_goal_predicate["previous_selection"] = deepcopy(previous_selections[goal.goal_spec_id])
                binding_error = self._verify_pinned_skill_bindings(goal)
                if binding_error:
                    self._record_practice_episode(
                        request=request, goal=goal, attempt_sequence=attempt_sequence,
                        attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE,
                        outcome_reason=binding_error, before_scene=scene_state,
                    )
                    self._set_state(SESSION_FAILED, binding_error)
                    return
                activation = self._activation.activate(
                    scene_state=scene_state,
                    product_context=product_context,
                    goal_ref=goal_ref,
                    goal_predicate=effective_goal_predicate,
                    goal_intent=goal.goal_intent,
                    composition_family=goal.composition_family,
                    side_effect_policy=goal.side_effect_policy,
                    root_request_id=self._session_id,
                    permitted_ids=goal.capability_ids,
                    required_capability_revisions=goal.required_capability_revisions,
                    required_terminal_entry_key=goal.required_terminal_entry_key,
                    failed_chains=frozenset(excluded),
                    experience_scores=experience_scores,
                    preferred_route_keys=committed_routes.get(goal.goal_spec_id, ()),
                    stepwise=stepwise,
                    cancel_requested=lambda: self._terminal_signal() is not None or self._pause_requested,
                )
                if _is_semantic_navigation_goal(goal):
                    planning_payload = getattr(activation, "planning_result", None)
                    target_resolution = (
                        planning_payload.get("target_resolution")
                        if isinstance(planning_payload, Mapping)
                        else None
                    )
                    if isinstance(target_resolution, Mapping) and isinstance(target_resolution.get("selected"), Mapping):
                        previous_selections[goal.goal_spec_id] = deepcopy(dict(target_resolution["selected"]))
                if not bool(getattr(activation, "activated", False)):
                    reason = _stable_text(getattr(activation, "reason", ""))
                    if reason == "NAVIGATION_TARGET_REOBSERVE_IN_PLACE":
                        max_occ = int(effective_goal_predicate.get("max_occlusion_frames", 4) or 4)
                        used_occ = reobserve_counts.get(goal.goal_spec_id, 0)
                        if used_occ < max(1, max_occ):
                            reobserve_counts[goal.goal_spec_id] = used_occ + 1
                            if not self._pace_before_next_attempt(request):
                                return
                            continue
                        reason = "NAVIGATION_TARGET_TARGET_OCCLUDED"
                    if self._demand:
                        paths = {d.split(":", 1)[1] for d in activation.planning_result.get("diagnostics", ())
                                 if d.startswith("MISSING_SCENE_PATH:")}
                        pending = paths - self._demand.paths - self._demand.candidates - self._demand.unavailable.keys()
                        if pending:
                            # Ask one new question, then let SC3 reconsider all routes.
                            self._demand.candidates.add(min(pending))
                            continue
                        blocked = paths & self._demand.unavailable.keys()
                        if blocked:
                            self._set_state(SESSION_OBSERVATION_UNCERTAIN, self._demand.help_required(blocked))
                            return
                    if reason == "GOAL_ALREADY_SATISFIED":
                        self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_NO_ACTION, outcome_reason=reason, before_scene=scene_state)
                        with self._lock:
                            self._no_op_count += 1
                        no_op_cycle.add(goal.goal_spec_id)
                        goal_index += 1
                        if len(no_op_cycle) >= len(main_goals) and not goal.watch_priority:
                            self._set_state(SESSION_COMPLETED, PRACTICE_SESSION_ALL_GOALS_SATISFIED)
                            return
                        continue
                    failure_reason = reason or "PRACTICE_SESSION_NO_PROPOSAL"
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=failure_reason, before_scene=scene_state)
                    if reason == "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS":
                        self._gap = dict(predicate=goal.goal_predicate, permitted_ids=list(goal.capability_ids),
                                         max_actions=min(86, request.requested_budget.max_actions - self._action_count),
                                         max_ms=min(120000, self._remaining_ms(request)),
                                         excluded_paths=[list(k) for k in sorted(excluded)[:32]], execution_authorized=False)
                    if goal.watch_preempt or reason in {
                        "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS", "NAVIGATION_APPROACH_SKILL_REQUIRED", "NAVIGATION_TARGET_SEARCH_EXHAUSTED", "STEPWISE_STATE_CYCLE"
                    }:
                        self._set_state(SESSION_FAILED, failure_reason)
                        return
                    if reason == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT":
                        if watching:
                            self._set_state(SESSION_FAILED, reason)
                            return
                        exhausted_goals.add(goal.goal_spec_id)
                        goal_index += 1
                        continue
                    no_op_cycle.clear()
                    if not self._record_failure(request, failure_reason):
                        return
                    goal_index += 1
                    if not self._pace_before_next_attempt(request):
                        return
                    continue

                proposal = dict(getattr(activation, "proposal", {}) or {})
                proposal_id = _stable_text(proposal.get("proposal_id"))
                proposed_capabilities = self._proposal_capability_ids(proposal)
                if not proposal_id or not proposed_capabilities or not set(proposed_capabilities).issubset(set(goal.capability_ids)):
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=PRACTICE_SESSION_PROPOSAL_OUT_OF_SCOPE, before_scene=scene_state, proposal=proposal, capability_ids=proposed_capabilities)
                    self._set_state(SESSION_FAILED, PRACTICE_SESSION_PROPOSAL_OUT_OF_SCOPE)
                    return
                if not self._proposal_respects_skill_bindings(goal, proposal):
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=PRACTICE_SESSION_SKILL_BINDING_INVALID + ":PROPOSAL_REVISION_MISMATCH", before_scene=scene_state, proposal=proposal, capability_ids=proposed_capabilities)
                    self._set_state(SESSION_FAILED, PRACTICE_SESSION_SKILL_BINDING_INVALID + ":PROPOSAL_REVISION_MISMATCH")
                    return

                # Re-evaluate PP1 for the exact capabilities SA1 actually chose.
                failure_reason = self._permission_check(request, replace(goal, capability_ids=proposed_capabilities))
                if failure_reason:
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=failure_reason, before_scene=scene_state, proposal=proposal, capability_ids=proposed_capabilities)
                    self._set_state(SESSION_FAILED, failure_reason)
                    return

                claim = self._activation.claim_latest_proposal(expected_proposal_id=proposal_id)
                if not bool(getattr(claim, "claimed", False)) or getattr(claim, "envelope", None) is None:
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=PRACTICE_SESSION_PROPOSAL_CLAIM_FAILED, before_scene=scene_state, proposal=proposal, capability_ids=proposed_capabilities)
                    if not self._record_failure(request, PRACTICE_SESSION_PROPOSAL_CLAIM_FAILED):
                        return
                    goal_index += 1
                    if not self._pace_before_next_attempt(request):
                        return
                    continue

                claim_token = _stable_text(getattr(claim, "claim_token", ""))
                envelope = claim.envelope
                search_step_info = dict(getattr(envelope, "search_step", None) or {})
                is_search_step = bool(search_step_info.get("active") is True)
                search_direction = _stable_text(search_step_info.get("direction")) if is_search_step else ""
                approaching = search_step_info.get("phase") == "RESOLVED"
                if is_search_step and not approaching:
                    max_search_steps = min(4, int(request.requested_budget.max_actions))
                    if search_steps_used.get(goal.goal_spec_id, 0) >= max_search_steps:
                        self._activation.release_latest_proposal_claim(claim_token)
                        self._record_practice_episode(
                            request=request, goal=goal, attempt_sequence=attempt_sequence,
                            attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE,
                            outcome_reason="NAVIGATION_TARGET_SEARCH_BUDGET_EXHAUSTED",
                            before_scene=scene_state, proposal=proposal, capability_ids=proposed_capabilities,
                        )
                        self._set_state(SESSION_FAILED, "NAVIGATION_TARGET_SEARCH_BUDGET_EXHAUSTED")
                        return
                intermediate = (not is_search_step) and stepwise and len(envelope.proposal.planned_route) > 1
                item_id = None
                if goal.item_id_path and not intermediate and not is_search_step:
                    item_id = read_scene_path(scene_state, goal.item_id_path)[1]
                    if type(item_id) not in (str, int) or not str(item_id).strip() or item_id in processed_items:
                        self._activation.release_latest_proposal_claim(claim_token)
                        self._set_state(SESSION_OBSERVATION_UNCERTAIN, "STEPWISE_ITEM_ID_MISSING_OR_REPEATED")
                        return
                progressing = remaining is not None and remaining > 1 and not intermediate and not is_search_step
                action_goal = goal
                if is_search_step:
                    effect = envelope.goal_predicate.to_dict()
                    if approaching:
                        # Prove this stride against its own fresh pre-input position.
                        axis = "x" if search_direction in ("left", "right") else "y"
                        operator = "delta_gt" if search_direction in ("right", "down") else "delta_lt"
                        effect = dict(scene_path=f"player.position.{axis}", operator=operator,
                                      expected=0, require_fresh=True)
                    action_goal = replace(
                        goal,
                        goal_spec_id=f"{goal.goal_spec_id}.{'approach' if approaching else 'search'}.{search_direction}",
                        goal_predicate=effect,
                    )
                elif progressing:
                    # Prove a decrease against this action's own baseline, never
                    # claim that a smaller backlog proves the final goal.
                    action_goal = replace(goal, goal_spec_id=goal.goal_spec_id + ".progress",
                        goal_predicate=dict(scene_path=goal.remaining_path, operator="delta_lt",
                                            expected=0, require_fresh=True))
                elif intermediate:
                    # AP2 must not attribute a prerequisite success to the final goal.
                    step = envelope.proposal.steps[0]
                    action_goal = replace(goal, goal_spec_id=f"{goal.goal_spec_id}.{step.establishes_fact_key}",
                                          goal_predicate=envelope.proposal.goal_predicate)
                elif _is_semantic_navigation_goal(goal):
                    # Verify against the exact resolved target / arrival predicate.
                    action_goal = replace(goal, goal_predicate=envelope.goal_predicate.to_dict())
                if self._demand:
                    # The chosen step's effect must have a real baseline and
                    # postcondition even if it began as a candidate prerequisite.
                    effect_path = action_goal.goal_predicate["scene_path"]
                    self._demand.paths = required_paths | {effect_path}
                    self._demand.candidates.discard(effect_path)
                    self._demand.unavailable.clear()
                before_application_boundary = SceneStatePostconditionVerifier.application_boundary(self._host)
                prepared_observation_context = SceneStatePostconditionVerifier.observation_context(self._host)
                decision_started = time.monotonic()
                plan = envelope.proposal if watching else None
                # The semantic index revision covers its source dependency graph.
                atom_key = ((plan.source_registry_revision, plan.source_semantic_index_revision,
                             plan.steps[0].entry_key, plan.steps[0].exact_ref())
                            if watching and len(plan.steps) == 1 else None)
                with self._saved_atoms_lock:
                    cached = self._saved_atoms.get(atom_key) if atom_key else None
                if cached is not None and not Path(cached[0]).is_file():
                    with self._saved_atoms_lock:
                        self._saved_atoms.pop(atom_key, None)
                    cached = None
                scene_state2, scene_error2 = (scene_state, "") if cached else self._observe_fresh()
                decision_scene_state = scene_state2
                if scene_error2:
                    self._activation.release_latest_proposal_claim(claim_token)
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=scene_error2, before_scene=scene_state, proposal=proposal, capability_ids=proposed_capabilities)
                    if not self._record_failure(request, scene_error2):
                        return
                    goal_index += 1
                    if not self._pace_before_next_attempt(request):
                        return
                    continue
                if watching and not cached:
                    selected, missing = self._observe_watches(request, scene_state2, "before_admission")
                    if selected != goal:
                        self._activation.release_latest_proposal_claim(claim_token)
                        self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence,
                            attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_NO_ACTION,
                            outcome_reason=missing or "STEPWISE_FOCUS_CHANGED", before_scene=scene_state,
                            decision_scene=scene_state2, proposal=proposal, capability_ids=proposed_capabilities)
                        if missing:
                            self._set_state(SESSION_OBSERVATION_UNCERTAIN, missing)
                            return
                        continue
                transition_baseline_error = self._transition_goal_baseline_error(
                    action_goal,
                    decision_scene_state,
                )
                if transition_baseline_error:
                    self._activation.release_latest_proposal_claim(claim_token)
                    self._record_practice_episode(
                        request=request,
                        goal=goal,
                        attempt_sequence=attempt_sequence,
                        attempt_started_at_ms=attempt_started_at_ms,
                        outcome_class=OUTCOME_FAILURE,
                        outcome_reason=transition_baseline_error,
                        before_scene=scene_state,
                        decision_scene=decision_scene_state,
                        proposal=proposal,
                        capability_ids=proposed_capabilities,
                    )
                    if not self._record_failure(request, transition_baseline_error):
                        return
                    goal_index += 1
                    if not self._pace_before_next_attempt(request):
                        return
                    continue

                preparation_timing = {"started_monotonic": time.monotonic()}
                if watching:
                    preparation_timing.update(
                        planning_started_monotonic=planning_started,
                        planning_observed_monotonic=planning_observed,
                        decision_started_monotonic=decision_started,
                        verified_frame_reused=reused,
                        saved_atom_reused=bool(cached),
                    )
                atomic_source = None
                action_cost = 1
                if cached:
                    saved_path, resolved, atomic_source = cached
                    self._activation.retire_latest_proposal(proposal_id=proposal_id, claim_token=claim_token)
                    self._final_admission.verify_saved_atom(plan, resolved)
                else:
                    target_dir = self._root / self._session_id
                    target_dir.mkdir(parents=True, exist_ok=True)
                    target_path = (
                        target_dir
                        / f"action_{self._action_count + 1:06d}_attempt_{attempt_sequence:06d}_{goal.goal_spec_id}.blueprint_v2.json"
                    )
                    admitted = self._final_admission.admit_and_materialize(
                        envelope=envelope,
                        current_scene_state=scene_state2,
                        current_applicability_context=self._host.current_cognition_applicability_context(),
                        target_path=target_path,
                        now_ms=int(self._now_ms()),
                    )
                    if bool(getattr(admitted, "retire_candidate", False)):
                        self._activation.retire_latest_proposal(
                            proposal_id=proposal_id, claim_token=claim_token
                        )
                    else:
                        self._activation.release_latest_proposal_claim(claim_token)

                def navigation_replan(reason):
                    if reason == "STEPWISE_FOCUS_CHANGED":
                        return reason
                    if not search_step_info:
                        return ""
                    if reason == SA2_GOAL_ALREADY_SATISFIED and is_search_step:
                        return "NAVIGATION_STEP_ALREADY_SATISFIED"
                    if reason == SA2_REPLAN_REQUIRED:
                        return ("NAVIGATION_TARGET_CHANGED" if search_step_info.get("selected")
                                else "NAVIGATION_TARGET_APPEARED_BEFORE_SEARCH")
                    return ""

                if not cached:
                    replan = navigation_replan(admitted.reason)
                    if replan:
                        committed_routes.pop(goal.goal_spec_id, None)
                        self._record_practice_episode(
                            request=request, goal=action_goal, attempt_sequence=attempt_sequence,
                            attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_NO_ACTION,
                            outcome_reason=replan, before_scene=scene_state, decision_scene=decision_scene_state,
                            proposal=proposal, capability_ids=proposed_capabilities,
                        )
                        if not self._pace_before_next_attempt(request):
                            return
                        continue
                    if _stable_text(getattr(admitted, "reason", "")) == SA2_GOAL_ALREADY_SATISFIED:
                        self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_NO_ACTION, outcome_reason=SA2_GOAL_ALREADY_SATISFIED, before_scene=scene_state, decision_scene=decision_scene_state, proposal=proposal, capability_ids=proposed_capabilities)
                        with self._lock:
                            self._no_op_count += 1
                        no_op_cycle.add(goal.goal_spec_id)
                        goal_index += 1
                        if len(no_op_cycle) >= len(main_goals) and not goal.watch_priority:
                            self._set_state(SESSION_COMPLETED, PRACTICE_SESSION_ALL_GOALS_SATISFIED)
                            return
                        continue
                    if not bool(getattr(admitted, "materialized", False)) or getattr(admitted, "materialization", None) is None:
                        no_op_cycle.clear()
                        committed_routes.pop(goal.goal_spec_id, None)
                        admitted_reason = _stable_text(getattr(admitted, "reason", ""))
                        failure_reason = f"{PRACTICE_SESSION_MATERIALIZATION_REJECTED}:{admitted_reason}"
                        rejected_asset = stepwise and admitted.materialization is not None
                        if rejected_asset:
                            failure_reason += f":{admitted.materialization.error_code}"
                        self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=failure_reason, before_scene=scene_state, decision_scene=decision_scene_state, proposal=proposal, capability_ids=proposed_capabilities)
                        if rejected_asset:
                            self._set_state(SESSION_FAILED, failure_reason)
                            return
                        if not self._record_failure(request, failure_reason):
                            return
                        goal_index += 1
                        if not self._pace_before_next_attempt(request):
                            return
                        continue

                    materialization = admitted.materialization
                    if stepwise:
                        step = materialization.resolved_steps[0]
                        if step.sequence_presses:
                            action_cost = step.sequence_presses
                            if self._action_count + action_cost > request.requested_budget.max_actions:
                                self._set_state(SESSION_FAILED, PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED)
                                return
                        if (step.visual_click or step.bounded_dynamic) and not action_goal.verification_policy:
                            action_goal = replace(action_goal, verification_policy={"verification_window_ms": 2500})
                    saved_path = _stable_text(
                        getattr(getattr(materialization, "authoring", None), "saved_path", "")
                    ) or _stable_text(getattr(materialization, "target_blueprint_path", ""))
                    if not saved_path:
                        self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=PRACTICE_SESSION_MATERIALIZATION_REJECTED, before_scene=scene_state, decision_scene=decision_scene_state, proposal=proposal, capability_ids=proposed_capabilities)
                        if not self._record_failure(request, PRACTICE_SESSION_MATERIALIZATION_REJECTED):
                            return
                        goal_index += 1
                        if not self._pace_before_next_attempt(request):
                            return
                        continue
                    if atom_key and not (step.visual_click or step.bounded_dynamic or step.sequence_presses):
                        files = _AtomicCompileHandoff.fingerprint(Path(saved_path))
                        if files:
                            atomic_source = _SessionAtomicSource(files)
                            with self._saved_atoms_lock:
                                if len(self._saved_atoms) >= 64:
                                    oldest = next(iter(self._saved_atoms))
                                    self._saved_atoms.pop(oldest, None)
                                self._saved_atoms[atom_key] = saved_path, materialization.resolved_steps[0], atomic_source

                preparation_timing["blueprint_prepared_monotonic"] = time.monotonic()
                remaining_ms = self._remaining_ms(request)
                requested_run_id = (
                    f"practice-{self._session_id.rsplit('.', 1)[-1][:12]}"
                    f"-{self._action_count + 1:06d}-a{attempt_sequence:04d}"
                )
                # No causal Before exists during static preparation. The original
                # Observation Owner will produce it inside this exact Run's
                # compiled, pre-Runner admission continuation.
                causal_baseline: dict[str, Any] = {}
                before_observation_context: dict[str, Any] = {}
                baseline_admission: dict[str, Any] = {"preparation": preparation_timing,
                    "binding": {"run_id": requested_run_id}}

                session_obs_scope = self._obs_scope
                session_obs_writer = self._obs_writer

                def acquire_final_before(actual_run_id: str) -> Mapping[str, Any]:
                    nonlocal causal_baseline, decision_scene_state, before_observation_context
                    if actual_run_id != requested_run_id or causal_baseline:
                        raise PracticeSessionError("PRACTICE_SESSION_BASELINE_RUN_BINDING_REJECTED")
                    preparation_timing["execution_prepared_monotonic"] = time.monotonic()
                    terminal = self._terminal_signal() or self._budget_gate(request, current_run_id=requested_run_id)
                    if terminal or self._pause_requested:
                        error = terminal[1] if terminal else PRACTICE_SESSION_PAUSE_REQUESTED
                        baseline_admission.update(rejected_phase="prepared_observation", rejection_reason=error)
                        raise PracticeSessionError(error)
                    preparation_timing["before_requested_monotonic"] = time.monotonic()
                    with (
                        use_practice_observation_session(session_obs_scope),
                        use_observation_writer(session_obs_writer),
                    ):
                        sample, error = self._observe_fresh()
                    preparation_timing["before_received_monotonic"] = time.monotonic()
                    context = SceneStatePostconditionVerifier.observation_context(self._host)
                    terminal = self._terminal_signal() or self._budget_gate(request, current_run_id=requested_run_id)
                    if terminal or self._pause_requested:
                        error = terminal[1] if terminal else PRACTICE_SESSION_PAUSE_REQUESTED
                    if not error and any(prepared_observation_context.get(key) != context.get(key)
                            for key in ("source_blueprint_path", "source_identity")):
                        error = "SCENE_POSTCONDITION_PRODUCT_CONTEXT_LINEAGE_CHANGED"
                    if not error:
                        recency = compare_scene_state_recency(scene_state2, sample)
                        if not recency.is_newer:
                            error = f"{PRACTICE_SESSION_SCENE_UNAVAILABLE}:{recency.reason}"
                    if not error:
                        error = self._transition_goal_baseline_error(action_goal, sample)
                        if goal.remaining_path and read_scene_path(sample, goal.remaining_path)[1] != remaining:
                            error = "STEPWISE_REMAINING_CHANGED_BEFORE_ACTION"
                        if item_id is not None and read_scene_path(sample, goal.item_id_path)[1] != item_id:
                            error = "STEPWISE_ITEM_CHANGED_BEFORE_ACTION"
                    if not error:
                        timing = scene_age_evidence(sample, now_monotonic=time.monotonic())
                        baseline_admission["prepared_observation"] = timing
                        if not timing["is_current"]:
                            error = PRACTICE_SESSION_BASELINE_NOT_CURRENT_AT_ADMISSION
                    if not error and watching:
                        selected, error = self._observe_watches(request, sample, "prepared")
                        baseline_admission["watch"] = self._watch_snapshot
                        if not error and selected != goal:
                            error = "STEPWISE_FOCUS_CHANGED"
                    if not error:
                        final_admission = self._final_admission.revalidate(
                            envelope=envelope, current_scene_state=sample,
                            current_applicability_context=self._host.current_cognition_applicability_context(),
                            now_ms=int(self._now_ms()))
                        preparation_timing["sa2_revalidated_monotonic"] = time.monotonic()
                        if not final_admission.admitted:
                            error = final_admission.reason
                    if not error:
                        error = self._permission_check(request, goal, pinned=True)
                        preparation_timing["permission_checked_monotonic"] = time.monotonic()
                    if error:
                        if error == SA2_GOAL_ALREADY_SATISFIED:
                            decision_scene_state = sample
                        baseline_admission.update(
                            rejected_phase="prepared_observation",
                            rejection_reason=error,
                            no_action=error == SA2_GOAL_ALREADY_SATISFIED,
                            replan_search=navigation_replan(error),
                        )
                        raise PracticeSessionError(error)
                    decision_scene_state = sample
                    before_observation_context = context
                    causal_baseline = deepcopy(sample)
                    baseline_admission["binding"]["baseline_scene_hash"] = safe_sha256_payload(causal_baseline)
                    preparation_timing["final_observation_ms"] = 1000 * (
                        preparation_timing["before_received_monotonic"] - preparation_timing["before_requested_monotonic"])
                    return causal_baseline

                def revalidate_action_baseline(phase: str) -> None:
                    # Preserve the existing application boundary. Recheck the
                    # exact decision evidence after queue/compile delays, before
                    # input authorization is materialized by Application Owner.
                    # Never refresh here: replacement requires full SA2 admission.
                    SceneStatePostconditionVerifier.revalidate_application_boundary(
                        self._host, before_application_boundary
                    )
                    terminal = self._terminal_signal() or self._budget_gate(request, current_run_id=requested_run_id)
                    error = terminal[1] if terminal else (PRACTICE_SESSION_PAUSE_REQUESTED if self._pause_requested else "")
                    if phase == "request" and not causal_baseline:
                        if error:
                            baseline_admission.update(rejected_phase=phase, rejection_reason=error)
                            raise PracticeSessionError(error)
                        baseline_admission[phase] = {"stage": "PREPARING", "is_current": None,
                                                     "now_ms": time.monotonic() * 1000}
                        return
                    error = error or self._permission_check(request, goal, pinned=True)
                    if error:
                        baseline_admission.update(rejected_phase=phase, rejection_reason=error)
                        raise PracticeSessionError(error)
                    current_observation_context = SceneStatePostconditionVerifier.observation_context(self._host)
                    if not causal_baseline or any(
                            before_observation_context.get(key) != current_observation_context.get(key)
                            for key in ("source_blueprint_path", "source_identity", "target")):
                        baseline_admission.update(rejected_phase=phase,
                            rejection_reason="SCENE_POSTCONDITION_PRODUCT_CONTEXT_LINEAGE_CHANGED")
                        raise PracticeSessionError(baseline_admission["rejection_reason"])
                    timing = scene_age_evidence(causal_baseline, now_monotonic=time.monotonic())
                    baseline_admission[phase] = timing
                    preparation_timing[phase + "_checked_monotonic"] = time.monotonic()
                    if not timing["is_current"]:
                        baseline_admission["rejected_phase"] = phase
                        raise PracticeSessionError(PRACTICE_SESSION_BASELINE_NOT_CURRENT_AT_ADMISSION)

                admit_baseline_at_input = self._input_check(request, goal, requested_run_id, baseline_admission, lambda: causal_baseline)

                def baseline_rejection_result(source_run_id: str = "") -> dict[str, Any]:
                    result = {
                        "observed": False, "outcome": "OBSERVATION_UNCERTAIN",
                        "reason": baseline_admission.get("rejection_reason", PRACTICE_SESSION_BASELINE_NOT_CURRENT_AT_ADMISSION),
                        "source_run_id": source_run_id,
                        "requested_run_id": requested_run_id,
                        "baseline_admission": deepcopy(baseline_admission),
                        "automatic_retry": False,
                    }
                    with self._lock:
                        self._last_postcondition_verification = deepcopy(result)
                    return result

                # Preserve the original PP1/target gate before accepting even
                # static preparation; the final scene is not acquired here.
                initial_error = self._permission_check(request, goal, pinned=True)
                if initial_error:
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence,
                        attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE,
                        outcome_reason=initial_error, before_scene=scene_state, decision_scene=decision_scene_state,
                        proposal=proposal, capability_ids=proposed_capabilities, blueprint_path=saved_path)
                    self._set_state(SESSION_FAILED, initial_error)
                    return
                preparation_timing["submission_started_monotonic"] = time.monotonic()
                preparation_timing["static_preparation_ms"] = 1000 * (
                    preparation_timing["blueprint_prepared_monotonic"] - preparation_timing["started_monotonic"])
                def record_first_watch_sample(scene, timing=preparation_timing):
                    # Diagnostic only. AP1 still decides from the current committed publication.
                    for watch_goal in request.goals[1:]:
                        if not watch_goal.watch_preempt:
                            continue
                        predicate = watch_goal.goal_predicate
                        value = read_scene_path(scene, predicate["scene_path"])[1]
                        if type(value) is bool and value != predicate["expected"]:
                            first = timing.setdefault("first_watch_samples", {})
                            if watch_goal.goal_spec_id not in first:
                                first[watch_goal.goal_spec_id] = dict(
                                    frame_id=scene.get("frame_id"), perf_s=time.perf_counter())

                prepared_admission = _PreparedObservationAdmission(
                    acquire_final_before, lambda: revalidate_action_baseline("compiled_execution"),
                    atomic_source=atomic_source, provenance_writer=session_obs_writer,
                    watch_sample_observer=record_first_watch_sample,
                    watch_during_wait=watching and not goal.watch_priority and any(
                        g.watch_preempt for g in request.goals[1:]))
                submission = self._submit_action(
                    saved_path, requested_run_id, attempt_sequence, remaining_ms,
                    lambda: revalidate_action_baseline("request"), prepared_admission, admit_baseline_at_input)
                if not bool(getattr(submission, "accepted", False)) or _stable_text(
                    getattr(submission, "reason", "")
                ) != REQUEST_RUN_ACCEPTED:
                    if baseline_admission.get("rejected_phase"):
                        verification = baseline_rejection_result()
                        self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_OBSERVATION_UNCERTAIN, outcome_reason=verification["reason"], before_scene=scene_state, decision_scene=decision_scene_state, proposal=proposal, capability_ids=proposed_capabilities, blueprint_path=saved_path, postcondition_verification=verification)
                        self._set_state(SESSION_OBSERVATION_UNCERTAIN, verification["reason"])
                        return
                    failure_reason = f"{PRACTICE_SESSION_CANONICAL_SUBMISSION_REJECTED}:{getattr(submission, 'reason', '')}"
                    self._record_practice_episode(request=request, goal=goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms, outcome_class=OUTCOME_FAILURE, outcome_reason=failure_reason, before_scene=scene_state, decision_scene=decision_scene_state, proposal=proposal, capability_ids=proposed_capabilities, blueprint_path=saved_path)
                    if not self._record_failure(request, failure_reason):
                        return
                    goal_index += 1
                    if not self._pace_before_next_attempt(request):
                        return
                    continue

                run_id = _stable_text(getattr(submission, "run_id", ""))
                with self._lock:
                    self._action_count += action_cost
                    self._current_run_id = run_id
                    self._current_blueprint_path = str(saved_path)
                    self._updated_at_ms = int(self._now_ms())
                no_op_cycle.clear()

                interruption = {}
                run_snapshot, cleanup_error = self._wait_canonical_terminal(
                    request, run_id, foreground=goal, interruption=interruption)
                if prepared_admission.rejection_reason and not baseline_admission.get("rejected_phase"):
                    baseline_admission.update(rejected_phase="prepared_execution",
                                              rejection_reason=prepared_admission.rejection_reason)
                with self._lock:
                    self._current_run_id = ""
                run_lifecycle = _stable_text(getattr(run_snapshot, "lifecycle_state", "")) if run_snapshot is not None else ""
                run_reason = _stable_text(getattr(run_snapshot, "terminal_reason", "")) if run_snapshot is not None else "NO_SNAPSHOT"
                postcondition_ok = False
                postcondition_reason = ""
                postcondition_verification: dict[str, Any] = {}
                after_scene_state: dict[str, Any] = {}
                if (
                    not cleanup_error
                    and run_snapshot is not None
                    and run_lifecycle == LIFECYCLE_SUCCEEDED
                    and self._terminal_signal() is None
                    and not self._pause_requested
                    and not baseline_admission.get("rejected_phase")
                ):
                    (
                        postcondition_ok,
                        postcondition_reason,
                        postcondition_verification,
                        after_scene_state,
                    ) = self._verify_post_action_goal(
                        goal=action_goal,
                        run_id=run_id,
                        before_scene_state=causal_baseline,
                        before_observation_context=before_observation_context,
                        remaining_verification_budget_ms=self._remaining_ms(request),
                    )
                    postcondition_verification["baseline_admission"] = deepcopy(baseline_admission)
                    if (stepwise and not postcondition_ok and
                            (postcondition_reason != "SCENE_POSTCONDITION_NOT_OBSERVED"
                             or postcondition_verification.get("confirmation_count", 0))):
                        postcondition_verification["outcome"] = "OBSERVATION_UNCERTAIN"
                    if self._demand and self._demand.error:
                        postcondition_ok = False
                        postcondition_reason = self._demand.error
                        postcondition_verification.update(observed=False, outcome="OBSERVATION_UNCERTAIN",
                                                          reason=postcondition_reason)
                    elif remaining is not None and not intermediate and not is_search_step:
                        after = read_scene_path(after_scene_state, goal.remaining_path)[1]
                        postcondition_verification["remaining_before"] = remaining
                        postcondition_verification["remaining_after"] = after
                        if (type(after) is not int or not 0 <= after <= remaining
                                or (postcondition_ok and progressing and after >= remaining)
                                or (not progressing and postcondition_ok != (after == 0))
                                or (not postcondition_ok and after != remaining)):
                            postcondition_ok = False
                            postcondition_reason = "STEPWISE_REMAINING_UNCERTAIN"
                            postcondition_verification.update(observed=False, outcome="OBSERVATION_UNCERTAIN",
                                                              reason=postcondition_reason)
                    with self._lock:
                        self._last_postcondition_verification = deepcopy(postcondition_verification)

                observation_block = baseline_admission.get("permission_block", "") or interruption.get("blocker", "")
                preempted = False
                if interruption and run_lifecycle == LIFECYCLE_CANCELLED:
                    receipt = thaw_value(run_snapshot.receipt_summary)
                    cleanup = receipt.get("terminal_cleanup_receipt", {})
                    control = receipt.get("terminal_control", {})
                    if not (cleanup.get("cleanup_complete") is True
                            and cleanup.get("terminal_input_release_confirmed") is True):
                        cleanup_error = PRACTICE_SESSION_CANONICAL_CLEANUP_UNCONFIRMED
                    preempted = (receipt.get("identity_match") is True and receipt.get("run_id") == run_id
                                 and control.get("cancel_requested") is True
                                 and control.get("cancel_reason_sha256") == sha256(interruption["reason"].encode()).hexdigest()
                                 and not control.get("stop_requested"))
                if not observation_block and (self._demand or watching):
                    observation_block = self._permission_check(request, goal, pinned=True)
                terminal_signal_for_episode = self._terminal_signal()
                if terminal_signal_for_episode:
                    if terminal_signal_for_episode[0] == SESSION_TAKEN_OVER:
                        episode_outcome = OUTCOME_TAKEN_OVER
                    elif terminal_signal_for_episode[0] == SESSION_EMERGENCY_STOPPED:
                        episode_outcome = OUTCOME_EMERGENCY_STOPPED
                    else:
                        episode_outcome = OUTCOME_CANCELLED
                    episode_reason = terminal_signal_for_episode[1]
                elif self._pause_requested:
                    episode_outcome = OUTCOME_CANCELLED
                    episode_reason = PRACTICE_SESSION_PAUSE_REQUESTED
                elif cleanup_error or observation_block:
                    episode_outcome = OUTCOME_FAILURE
                    episode_reason = cleanup_error or observation_block
                elif preempted:
                    episode_outcome = OUTCOME_CANCELLED
                    episode_reason = interruption["reason"]
                    postcondition_verification = dict(observed=False, outcome="CANCELLED", reason=episode_reason,
                                                      source_run_id=run_id, interruption=interruption,
                                                      baseline_admission={"preparation": preparation_timing})
                elif baseline_admission.get("replan_search"):
                    episode_outcome = OUTCOME_NO_ACTION
                    episode_reason = baseline_admission["replan_search"]
                    postcondition_verification = {"observed": False, "outcome": "NO_ACTION",
                        "reason": episode_reason, "source_run_id": run_id, "automatic_retry": False,
                        "baseline_admission": deepcopy(baseline_admission)}
                elif baseline_admission.get("no_action"):
                    episode_outcome = OUTCOME_NO_ACTION
                    episode_reason = SA2_GOAL_ALREADY_SATISFIED
                    postcondition_verification = {"observed": False, "outcome": "NO_ACTION",
                        "reason": episode_reason, "source_run_id": run_id, "automatic_retry": False,
                        "baseline_admission": deepcopy(baseline_admission)}
                elif baseline_admission.get("rejected_phase"):
                    postcondition_verification = baseline_rejection_result(run_id)
                    episode_outcome = OUTCOME_OBSERVATION_UNCERTAIN
                    episode_reason = postcondition_verification["reason"]
                elif run_snapshot is not None and run_lifecycle == LIFECYCLE_SUCCEEDED and postcondition_ok:
                    episode_outcome = OUTCOME_SUCCESS
                    episode_reason = PRACTICE_SESSION_POSTCONDITION_OBSERVED
                elif run_snapshot is not None and run_lifecycle == LIFECYCLE_SUCCEEDED:
                    episode_outcome = (OUTCOME_OBSERVATION_UNCERTAIN if postcondition_verification.get("outcome") == "OBSERVATION_UNCERTAIN" else OUTCOME_FAILURE)
                    episode_reason = (
                        f"{PRACTICE_SESSION_POSTCONDITION_NOT_OBSERVED}:"
                        f"{postcondition_reason or PRACTICE_SESSION_POSTCONDITION_VERIFIER_FAILED}"
                    )
                else:
                    episode_outcome = OUTCOME_FAILURE
                    episode_reason = f"{PRACTICE_SESSION_CANONICAL_RUN_FAILED}:{run_reason}"
                if watching and episode_outcome == OUTCOME_SUCCESS:
                    selected, missing = self._observe_watches(
                        request, after_scene_state, "verified", verified_watch=baseline_admission["watch"])
                self._record_practice_episode(
                    request=request, goal=action_goal, attempt_sequence=attempt_sequence, attempt_started_at_ms=attempt_started_at_ms,
                    outcome_class=episode_outcome, outcome_reason=episode_reason, before_scene=scene_state,
                    decision_scene=decision_scene_state, proposal=proposal, capability_ids=proposed_capabilities,
                    blueprint_path=saved_path, run_id=run_id, run_snapshot=run_snapshot,
                    after_scene=after_scene_state, postcondition_verification=postcondition_verification,
                )
                if cleanup_error or observation_block:
                    self._set_state(SESSION_FAILED, cleanup_error or observation_block)
                    return
                if preempted and not terminal_signal_for_episode and not self._pause_requested:
                    committed_routes.pop(goal.goal_spec_id, None)
                    previous_selections.pop(goal.goal_spec_id, None)
                    continue
                if episode_outcome == OUTCOME_OBSERVATION_UNCERTAIN:
                    self._set_state(SESSION_OBSERVATION_UNCERTAIN, episode_reason)
                    return
                if goal.watch_preempt and episode_outcome == OUTCOME_FAILURE:
                    self._set_state(SESSION_FAILED, episode_reason)
                    return
                if episode_outcome == OUTCOME_NO_ACTION and baseline_admission.get("replan_search"):
                    committed_routes.pop(goal.goal_spec_id, None)
                    no_op_cycle.clear()
                    if not self._pace_before_next_attempt(request):
                        return
                    continue
                if watching and episode_outcome == OUTCOME_SUCCESS:
                    if missing:
                        self._set_state(SESSION_OBSERVATION_UNCERTAIN, missing)
                        return
                    if selected.watch_priority and not request.inter_goal_delay_ms:
                        with self._lock:
                            if not self._pause_requested:
                                self._watch_planning_scene = after_scene_state
                if is_search_step and episode_outcome == OUTCOME_SUCCESS:
                    if not approaching:
                        sectors = observed_sectors.setdefault(goal.goal_spec_id, [])
                        if search_direction and search_direction not in sectors:
                            sectors.append(search_direction)
                        search_steps_used[goal.goal_spec_id] = search_steps_used.get(goal.goal_spec_id, 0) + 1
                    reobserve_counts[goal.goal_spec_id] = 0
                    excluded.difference_update({item for item in excluded if item[0] == "cycle"})
                    no_op_cycle.clear()
                    if not self._pace_before_next_attempt(request):
                        return
                    continue
                if progressing and episode_outcome == OUTCOME_SUCCESS:
                    if item_id is not None:
                        processed_items.add(item_id)
                    previous_selections.pop(goal.goal_spec_id, None)
                    observed_sectors.pop(goal.goal_spec_id, None)
                    last_remaining = read_scene_path(after_scene_state, goal.remaining_path)[1]
                    committed_routes.pop(goal.goal_spec_id, None)
                    excluded.difference_update({item for item in excluded if item[0] == "cycle"})
                    if not self._pace_before_next_attempt(request):
                        return
                    continue
                if intermediate and episode_outcome == OUTCOME_SUCCESS:
                    excluded.add(("cycle", envelope.proposal.steps[0].state_key))
                    committed_routes[goal.goal_spec_id] = tuple(
                        step.entry_key for step in envelope.proposal.planned_route[1:]
                    )
                    no_op_cycle.clear()
                    if not self._pace_before_next_attempt(request):
                        return
                    continue
                if episode_outcome in (OUTCOME_SUCCESS, OUTCOME_NO_ACTION):
                    excluded.clear()
                    committed_routes.pop(goal.goal_spec_id, None)
                if episode_outcome == OUTCOME_NO_ACTION:
                    with self._lock:
                        self._no_op_count += 1
                        self._last_postcondition_verification = deepcopy(postcondition_verification)
                    no_op_cycle.add(goal.goal_spec_id)
                    goal_index += 1
                    if len(no_op_cycle) >= len(main_goals) and not goal.watch_priority:
                        self._set_state(SESSION_COMPLETED, PRACTICE_SESSION_ALL_GOALS_SATISFIED)
                        return
                    continue
                if episode_outcome == OUTCOME_SUCCESS and watching and (goal.watch_priority or selected.watch_priority):
                    if not self._pace_before_next_attempt(request):
                        return
                    continue
                if (
                    episode_outcome == OUTCOME_SUCCESS
                    and request.completion_policy in (PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS, PRACTICE_COMPLETION_STEPWISE)
                ):
                    self._set_state(
                        SESSION_COMPLETED,
                        PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS,
                    )
                    return
                terminal_signal = self._terminal_signal()
                if terminal_signal:
                    self._set_state(*terminal_signal)
                    return
                if self._pause_requested:
                    if not self._wait_pause_boundary(request):
                        return
                    goal_index += 1
                    continue
                if self._remaining_ms(request) <= 0:
                    self._set_state(SESSION_COMPLETED, PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED)
                    return
                if run_lifecycle != LIFECYCLE_SUCCEEDED or not postcondition_ok:
                    committed_routes.pop(goal.goal_spec_id, None)
                    if not self._record_failure(request, episode_reason):
                        return
                    if run_lifecycle != LIFECYCLE_SUCCEEDED and not (
                        run_lifecycle == LIFECYCLE_FAILED and _can_replan_after_miss(run_snapshot)
                    ):
                        self._set_state(SESSION_FAILED, episode_reason)
                        return
                    if run_lifecycle == LIFECYCLE_FAILED or postcondition_reason == "SCENE_POSTCONDITION_NOT_OBSERVED":
                        if stepwise:
                            # A failed branch can consume its prerequisite. Allow reacquisition
                            # for a different branch, retaining every proven negative.
                            excluded.difference_update({item for item in excluded if item[0] == "cycle"})
                            excluded.add((envelope.proposal.steps[0].state_key,))
                        else:
                            excluded.add(tuple(step.entry_key for step in envelope.proposal.steps))
                goal_index += 1
                if not self._pace_before_next_attempt(request):
                    return
        except Exception as exc:
            self._set_state(
                SESSION_FAILED,
                f"{PRACTICE_SESSION_INTERNAL_ERROR}:{type(exc).__name__}:{exc}",
            )

    def _signal_and_cancel_active(self, *, signal_name: str, reason: str) -> dict[str, Any]:
        with self._lock:
            if not self._session_id or self._state in SESSION_TERMINAL_STATES:
                return self._snapshot_locked()
            if signal_name == "cancel":
                self._cancel_requested = True
            elif signal_name == "takeover":
                self._takeover_requested = True
            elif signal_name == "emergency_stop":
                self._emergency_stop_requested = True
            self._state = SESSION_STOPPING
            self._reason = str(reason)
            self._updated_at_ms = int(self._now_ms())
            run_id = self._current_run_id
        self._canonical_cancel(run_id, reason)
        return self.status()

    def pause(self, *, session_id: str) -> dict[str, Any]:
        with self._lock:
            if _stable_text(session_id) != self._session_id or self._state in SESSION_TERMINAL_STATES:
                return self._snapshot_locked()
            self._pause_requested = True
            self._watch_planning_scene = None
            self._state = SESSION_PAUSED
            self._reason = PRACTICE_SESSION_PAUSE_REQUESTED
            self._updated_at_ms = int(self._now_ms())
            run_id = self._current_run_id
        # Pause is a safe orchestration boundary, never Runner resume.  Cancel
        # the in-flight canonical run so input cleanup completes, then a future
        # resume starts a completely fresh PP1/target/scene/SA1/SA2 action.
        self._canonical_cancel(run_id, PRACTICE_SESSION_PAUSE_REQUESTED)
        return self.status()

    def resume(self, *, session_id: str) -> dict[str, Any]:
        with self._lock:
            if _stable_text(session_id) != self._session_id or self._state in SESSION_TERMINAL_STATES:
                return self._snapshot_locked()
            self._pause_requested = False
            self._state = SESSION_RUNNING
            self._reason = "PRACTICE_SESSION_RESUME_REQUESTED_FRESH_REVALIDATION"
            self._updated_at_ms = int(self._now_ms())
            return self._snapshot_locked()

    def cancel(self, *, session_id: str) -> dict[str, Any]:
        if _stable_text(session_id) != self._session_id:
            return self.status()
        return self._signal_and_cancel_active(signal_name="cancel", reason=PRACTICE_SESSION_CANCEL_REQUESTED)

    def takeover(self, *, session_id: str) -> dict[str, Any]:
        if _stable_text(session_id) != self._session_id:
            return self.status()
        return self._signal_and_cancel_active(signal_name="takeover", reason=PRACTICE_SESSION_HUMAN_TAKEOVER)

    def emergency_stop(self, *, session_id: str) -> dict[str, Any]:
        if _stable_text(session_id) != self._session_id:
            return self.status()
        return self._signal_and_cancel_active(signal_name="emergency_stop", reason=PRACTICE_SESSION_EMERGENCY_STOP)

    def wait_terminal(self, *, timeout_s: float = 5.0) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        while time.monotonic() < deadline:
            snapshot = self.status()
            if bool(snapshot.get("terminal", False)):
                return snapshot
            self._sleep(min(self._poll_interval_s, max(0.0, deadline - time.monotonic())))
        return self.status()

    def close(self, *, timeout_s: float = 0.5) -> bool:
        with self._lock:
            self._closed = True
            session_id = self._session_id
        if session_id:
            self.cancel(session_id=session_id)
        worker = self._worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=max(0.0, float(timeout_s)))
        with self._prewarm_worker_lock:
            self._prewarm_pending.clear()
            prewarm_worker = self._prewarm_thread
        if prewarm_worker is not None and prewarm_worker.is_alive() and prewarm_worker is not threading.current_thread():
            prewarm_worker.join(timeout=max(0.0, float(timeout_s)))
        if self._episode_submit is not None:
            self._practice_episode_projection.store.flush()
        return not bool(worker and worker.is_alive())


__all__ = [
    "PRACTICE_SESSION_SCHEMA",
    "PRACTICE_SESSION_CONTRACT",
    "PRACTICE_SESSION_REQUEST_SCHEMA",
    "PRACTICE_GOAL_SPEC_SCHEMA",
    "SESSION_IDLE",
    "SESSION_RUNNING",
    "SESSION_PAUSED",
    "SESSION_STOPPING",
    "SESSION_COMPLETED",
    "SESSION_FAILED",
    "SESSION_OBSERVATION_UNCERTAIN",
    "SESSION_CANCELLED",
    "SESSION_TAKEN_OVER",
    "SESSION_EMERGENCY_STOPPED",
    "SESSION_TERMINAL_STATES",
    "PRACTICE_SESSION_STARTED",
    "PRACTICE_SESSION_BUSY",
    "PRACTICE_SESSION_INVALID",
    "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS",
    "PRACTICE_COMPLETION_BUDGET_BOUND",
    "PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS",
    "PRACTICE_COMPLETION_STEPWISE",
    "PRACTICE_COMPLETION_POLICIES",
    "PRACTICE_SESSION_PERMISSION_REJECTED",
    "PRACTICE_SESSION_TARGET_NOT_RESOLVED",
    "PRACTICE_SESSION_BINDING_GENERATION_CHANGED",
    "PRACTICE_SESSION_WINDOW_GENERATION_CHANGED",
    "PRACTICE_SESSION_SCENE_UNAVAILABLE",
    "PRACTICE_SESSION_GOAL_CONTEXT_UNAVAILABLE",
    "PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_PATH_REQUIRED",
    "PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_NUMERIC_REQUIRED",
    "PRACTICE_SESSION_PROPOSAL_OUT_OF_SCOPE",
    "PRACTICE_SESSION_PROPOSAL_CLAIM_FAILED",
    "PRACTICE_SESSION_MATERIALIZATION_REJECTED",
    "PRACTICE_SESSION_CANONICAL_SUBMISSION_REJECTED",
    "PRACTICE_SESSION_CANONICAL_RUN_FAILED",
    "PRACTICE_SESSION_CANONICAL_CLEANUP_UNCONFIRMED",
    "PRACTICE_SESSION_ALL_GOALS_SATISFIED",
    "PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED",
    "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED",
    "PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED",
    "PRACTICE_SESSION_PAUSE_REQUESTED",
    "PRACTICE_SESSION_CANCEL_REQUESTED",
    "PRACTICE_SESSION_HUMAN_TAKEOVER",
    "PRACTICE_SESSION_EMERGENCY_STOP",
    "PracticeSessionError",
    "PracticeGoalSpec",
    "PracticeSessionRequest",
    "PracticeSessionStartResult",
    "SupervisedAutonomousPracticeSessionService",
]
