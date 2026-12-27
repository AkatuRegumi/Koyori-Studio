from __future__ import annotations

"""Read-only canonical fact projection for Koyori Resident human-facing surfaces.

The Resident State Projection is deliberately *not* a planner and not a free-form
explanation generator.  It reduces already-existing Resident Host, Request Inbox,
Environment Context and ProductRunViewModel facts into a small immutable WHY /
INTENT / ACTION contract suitable for HUD, conversation and diagnostics surfaces.

No text in this module is model-generated and this module owns no Runner,
RuntimePlan, input, shell, provider or execution authority.
"""

from dataclasses import dataclass, field
import hashlib
import json
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

RESIDENT_STATE_PROJECTION_SCHEMA = "resident_state_projection_v0_1"
RESIDENT_STATE_PROJECTION_CONTRACT = (
    "read_only_deterministic_projection_of_existing_resident_host_inbox_environment_"
    "and_canonical_run_facts_into_why_intent_action_no_model_generated_rationale_"
    "no_runner_no_runtimeplan_no_input_no_shell_no_execution_authority_v0_1"
)
RESIDENT_STATE_FACT_SCHEMA = "resident_state_fact_v0_1"

STATE_IDLE = "IDLE"
STATE_OBSERVING = "OBSERVING"
STATE_THINKING = "THINKING"
STATE_RUNNING = "RUNNING"
STATE_PAUSED = "PAUSED"
STATE_STOPPING = "STOPPING"
STATE_QUARANTINED = "QUARANTINED"
STATE_SHUTTING_DOWN = "SHUTTING_DOWN"
STATE_STOPPED = "STOPPED"
RESIDENT_PROJECTED_STATES = {
    STATE_IDLE,
    STATE_OBSERVING,
    STATE_THINKING,
    STATE_RUNNING,
    STATE_PAUSED,
    STATE_STOPPING,
    STATE_QUARANTINED,
    STATE_SHUTTING_DOWN,
    STATE_STOPPED,
}

ROLE_WHY = "WHY"
ROLE_INTENT = "INTENT"
ROLE_ACTION = "ACTION"


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _thaw_frozen(value: Any) -> Any:
    """Thaw ProductRunViewModel's JSON-serialized frozen pair structures."""

    if isinstance(value, Mapping):
        return {str(key): _thaw_frozen(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        items = list(value)
        if all(
            isinstance(item, (list, tuple))
            and len(item) == 2
            and isinstance(item[0], str)
            for item in items
        ):
            return {str(item[0]): _thaw_frozen(item[1]) for item in items}
        return [_thaw_frozen(item) for item in items]
    return value


def _capture_activity_from_run(run: Mapping[str, Any]) -> dict[str, Any]:
    summary = _mapping(run.get("capture_summary"))
    details = _thaw_frozen(summary.get("details", {}))
    details_map = _mapping(details)
    return _mapping(details_map.get("capture_activity"))


def _text(value: Any) -> str:
    return str(value or "").strip()


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _safe_filename(value: str) -> str:
    if not value:
        return ""
    try:
        return Path(value).name
    except (OSError, ValueError):
        return value.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


@dataclass(frozen=True)
class ResidentStateFact:
    role: str
    code: str
    summary: str
    detail: str = ""
    source: str = ""
    facts: Mapping[str, Any] = field(default_factory=dict)
    schema: str = RESIDENT_STATE_FACT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "role": str(self.role),
            "code": str(self.code),
            "summary": str(self.summary),
            "detail": str(self.detail),
            "source": str(self.source),
            "facts": dict(self.facts or {}),
            "model_generated": False,
        }


@dataclass(frozen=True)
class ResidentStateProjection:
    state: str
    why: ResidentStateFact
    intent: ResidentStateFact
    action: ResidentStateFact
    process_id: int
    host_id: str
    host_epoch: str
    active_run_id: str = ""
    active_request_id: str = ""
    active_request_kind: str = ""
    observation_mode: str = "DISABLED"
    observation_count: int = 0
    capture_profile: str = "NONE"
    capture_backend_id: str = ""
    capture_source_kind: str = ""
    capture_coordinate_space: str = ""
    capture_runtime_materialized: bool = False
    canonical_safety_state: str = ""
    quarantined: bool = False
    warnings: tuple[str, ...] = ()
    updated_at_ms: int = 0
    revision_signature: str = ""
    schema: str = RESIDENT_STATE_PROJECTION_SCHEMA
    contract: str = RESIDENT_STATE_PROJECTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": self.schema,
            "contract": self.contract,
            "state": str(self.state),
            "why": self.why.to_dict(),
            "intent": self.intent.to_dict(),
            "action": self.action.to_dict(),
            "process_id": int(self.process_id),
            "host_id": str(self.host_id),
            "host_epoch": str(self.host_epoch),
            "active_run_id": str(self.active_run_id),
            "active_request_id": str(self.active_request_id),
            "active_request_kind": str(self.active_request_kind),
            "observation_mode": str(self.observation_mode),
            "observation_count": int(self.observation_count),
            "capture_profile": str(self.capture_profile),
            "capture_backend_id": str(self.capture_backend_id),
            "capture_source_kind": str(self.capture_source_kind),
            "capture_coordinate_space": str(self.capture_coordinate_space),
            "capture_runtime_materialized": bool(self.capture_runtime_materialized),
            "canonical_safety_state": str(self.canonical_safety_state),
            "quarantined": bool(self.quarantined),
            "warnings": list(self.warnings),
            "updated_at_ms": int(self.updated_at_ms),
            "revision_signature": str(self.revision_signature),
            "projection_only": True,
            "model_generated_explanation": False,
            "direct_runner_authority": False,
            "direct_input_authority": False,
            "runtime_plan_generation_authority": False,
            "shell_authority": False,
        }
        return payload


def _match_active_submission(
    submissions: Sequence[Mapping[str, Any]], active_run_id: str
) -> dict[str, Any]:
    if not active_run_id:
        return {}
    for item in reversed(tuple(submissions)):
        data = _mapping(item)
        if _text(data.get("run_id")) == active_run_id:
            return data
    return {}


def _latest_run_event(run: Mapping[str, Any]) -> dict[str, Any]:
    events = run.get("latest_events", ())
    if not isinstance(events, (list, tuple)):
        return {}
    for item in reversed(events):
        data = _mapping(item)
        if data:
            return data
    return {}


def _run_lifecycle(run: Mapping[str, Any]) -> str:
    return _text(run.get("lifecycle_state")).lower()


def _intent_for_submission(submission: Mapping[str, Any], run: Mapping[str, Any]) -> ResidentStateFact:
    request_id = _text(submission.get("request_id"))
    kind = _text(submission.get("kind"))
    blueprint_path = _text(submission.get("authored_blueprint_path")) or _text(run.get("source_blueprint_path"))
    project_name = _text(run.get("project_name"))
    subject = project_name or _safe_filename(blueprint_path)
    common = {
        "request_id": request_id,
        "request_kind": kind,
        "run_id": _text(run.get("run_id")),
        "blueprint_path": blueprint_path,
        "project_name": project_name,
    }
    if kind == "natural_language_goal":
        return ResidentStateFact(
            ROLE_INTENT,
            "COMPLETE_NATURAL_LANGUAGE_REQUEST",
            "Complete the current natural-language request",
            subject,
            "resident_request_inbox",
            common,
        )
    if kind == "run_saved_blueprint":
        return ResidentStateFact(
            ROLE_INTENT,
            "EXECUTE_SAVED_BLUEPRINT",
            "Execute the submitted Saved Blueprint",
            subject,
            "resident_request_inbox",
            common,
        )
    return ResidentStateFact(
        ROLE_INTENT,
        "COMPLETE_CANONICAL_RUN",
        "Complete the active canonical run",
        subject,
        "resident_application_host",
        common,
    )


def _action_for_run(run: Mapping[str, Any], *, state: str, active_run_id: str) -> ResidentStateFact:
    event = _latest_run_event(run)
    lifecycle = _run_lifecycle(run)
    event_name = _text(event.get("event"))
    phase = _text(event.get("phase"))
    detail = _text(event.get("detail"))
    node_id = _text(event.get("node_id"))
    facts = {
        "run_id": active_run_id,
        "lifecycle_state": lifecycle,
        "event": event_name,
        "phase": phase,
        "event_state": _text(event.get("state")),
        "detail": detail,
        "node_id": node_id,
        "tick_index": _int(event.get("tick_index")),
    }
    if state == STATE_PAUSED:
        return ResidentStateFact(
            ROLE_ACTION,
            "WAITING_WHILE_PAUSED",
            "Wait while the canonical run is paused",
            detail or event_name,
            "product_run_viewmodel",
            facts,
        )
    if state == STATE_STOPPING:
        return ResidentStateFact(
            ROLE_ACTION,
            "CANONICAL_RUN_STOPPING",
            "Finish canonical stop/cancel cleanup",
            detail or event_name,
            "product_run_viewmodel",
            facts,
        )
    if event:
        summary = event_name or phase or "Canonical run is progressing"
        return ResidentStateFact(
            ROLE_ACTION,
            "LATEST_CANONICAL_RUN_FACT",
            summary,
            detail,
            "product_run_viewmodel.latest_events",
            facts,
        )
    return ResidentStateFact(
        ROLE_ACTION,
        "CANONICAL_RUN_ACTIVE",
        "Execute the admitted canonical run",
        lifecycle,
        "product_run_viewmodel",
        facts,
    )


def project_resident_state(
    *,
    host_health: Mapping[str, Any],
    inbox_health: Mapping[str, Any],
    recent_submissions: Sequence[Mapping[str, Any]] = (),
    active_run: Mapping[str, Any] | None = None,
    consultation_health: Mapping[str, Any] | None = None,
    now_ms: int | None = None,
) -> ResidentStateProjection:
    """Project current Resident facts into an immutable human-facing state.

    Precedence is deliberately fail-closed: quarantine/shutdown override request
    authoring, which overrides active canonical execution, which overrides
    background observation, which finally falls back to idle.
    """

    host = _mapping(host_health)
    inbox = _mapping(inbox_health)
    run = _mapping(active_run)
    consultation = _mapping(consultation_health)
    safety = _mapping(host.get("canonical_safety"))
    observation = _mapping(host.get("resident_observation"))

    host_state = _text(host.get("state")).upper()
    active_run_id = _text(host.get("active_run_id"))
    process_id = _int(host.get("process_id"))
    host_id = _text(host.get("host_id"))
    host_epoch = _text(host.get("host_epoch"))
    safety_state = _text(safety.get("state")).upper()
    quarantined = bool(safety.get("quarantined", False)) or host_state == "QUARANTINED"
    observation_mode = _text(observation.get("effective_mode") or observation.get("configured_mode") or "DISABLED").upper()
    observation_count = _int(observation.get("observation_count"))
    processing_request = bool(inbox.get("processing_request", False))
    consultation_active = bool(consultation.get("active", False))

    submission = _match_active_submission(recent_submissions, active_run_id)
    active_request_id = _text(submission.get("request_id"))
    active_request_kind = _text(submission.get("kind"))
    lifecycle = _run_lifecycle(run)

    if active_run_id:
        capture_activity = _capture_activity_from_run(run)
    else:
        capture_activity = _mapping(observation.get("current_capture_activity"))
    capture_profile = _text(capture_activity.get("profile") or "NONE").upper()
    capture_backend_id = _text(capture_activity.get("provider_id"))
    capture_source_kind = _text(capture_activity.get("source_kind"))
    capture_coordinate_space = _text(capture_activity.get("coordinate_space"))
    capture_runtime_materialized = bool(capture_activity.get("runtime_materialized", False))

    warnings: list[str] = []
    last_error = _text(host.get("last_error"))
    if last_error:
        warnings.append(last_error)
    observation_error = _text(observation.get("last_error"))
    if observation_error and observation_error not in warnings:
        warnings.append(observation_error)

    if quarantined:
        state = STATE_QUARANTINED
        reason = _text(safety.get("reason")) or last_error or "Resident safety quarantine is active"
        why = ResidentStateFact(
            ROLE_WHY,
            "CANONICAL_SAFETY_QUARANTINED",
            "Canonical safety quarantine is active",
            reason,
            "canonical_application_run_service",
            {"safety_state": safety_state, "reason": reason, "run_id": _text(safety.get("run_id"))},
        )
        intent = ResidentStateFact(
            ROLE_INTENT,
            "PRESERVE_SAFETY",
            "Preserve safety and reject new execution",
            reason,
            "canonical_application_run_service",
            {"accepting_submissions": bool(host.get("accepting_submissions", False))},
        )
        action = ResidentStateFact(
            ROLE_ACTION,
            "WAIT_FOR_OPERATOR_RECOVERY",
            "Do not issue new execution while quarantined",
            reason,
            "resident_application_host",
            {"active_run_id": active_run_id},
        )
    elif host_state in {"SHUTTING_DOWN", "STOPPED"}:
        state = STATE_STOPPED if host_state == "STOPPED" else STATE_SHUTTING_DOWN
        why = ResidentStateFact(
            ROLE_WHY,
            "HOST_LIFECYCLE_STOP",
            "Resident host lifecycle is stopping or stopped",
            host_state,
            "resident_application_host",
            {"host_state": host_state},
        )
        intent = ResidentStateFact(
            ROLE_INTENT,
            "ORDERLY_SHUTDOWN",
            "Finish orderly Resident shutdown",
            host_state,
            "resident_application_host",
            {"active_run_id": active_run_id},
        )
        action = ResidentStateFact(
            ROLE_ACTION,
            "CANONICAL_CLEANUP",
            "Finish observation/run cleanup and release lifecycle ownership",
            host_state,
            "resident_application_host",
            {"run_thread_alive": bool(host.get("run_thread_alive", False))},
        )
    elif processing_request:
        state = STATE_THINKING
        why = ResidentStateFact(
            ROLE_WHY,
            "REQUEST_MATERIALIZATION_ACTIVE",
            "A typed Resident request is being materialized",
            "The request inbox is processing one request without a hidden queue.",
            "resident_request_inbox",
            {"processing_request": True, "request_queue_enabled": bool(inbox.get("request_queue_enabled", False))},
        )
        intent = ResidentStateFact(
            ROLE_INTENT,
            "MATERIALIZE_TYPED_REQUEST",
            "Turn the current typed request into existing authoring/canonical facts",
            "No RuntimePlan or Runner authority belongs to the inbox.",
            "resident_request_inbox",
            {},
        )
        action = ResidentStateFact(
            ROLE_ACTION,
            "REQUEST_PREFLIGHT_OR_AUTHORING",
            "Validate/materialize the current request through existing product boundaries",
            "",
            "resident_request_inbox",
            {},
        )
    elif active_run_id:
        if lifecycle == "paused":
            state = STATE_PAUSED
        elif host_state == "STOPPING" or lifecycle in {"stopping", "cancelled"}:
            state = STATE_STOPPING
        else:
            state = STATE_RUNNING
        why = ResidentStateFact(
            ROLE_WHY,
            "CANONICAL_RUN_ADMITTED",
            "A canonical application run is active",
            active_run_id,
            "resident_application_host",
            {"active_run_id": active_run_id, "host_state": host_state, "lifecycle_state": lifecycle},
        )
        intent = _intent_for_submission(submission, run)
        action = _action_for_run(run, state=state, active_run_id=active_run_id)
    elif consultation_active:
        state = STATE_THINKING
        provider_id = _text(consultation.get("provider_id"))
        model_id = _text(consultation.get("model_id"))
        stage = _text(consultation.get("stage")) or "CONSULTING"
        request_id = _text(consultation.get("active_request_id"))
        why = ResidentStateFact(
            ROLE_WHY,
            "USER_CONSULTATION_ACTIVE",
            "A bounded user consultation is active",
            _text(consultation.get("active_user_text")),
            "resident_consultation_service",
            {"request_id": request_id, "provider_id": provider_id, "model_id": model_id},
        )
        intent = ResidentStateFact(
            ROLE_INTENT,
            "ANSWER_FROM_FRESH_CONTEXT",
            "Answer the current question from fresh Resident context and visual evidence",
            model_id,
            "resident_consultation_service",
            {"provider_id": provider_id, "model_id": model_id},
        )
        action = ResidentStateFact(
            ROLE_ACTION,
            stage,
            "Prepare context or wait for the bounded consultation provider",
            stage,
            "resident_consultation_service",
            {"request_id": request_id, "stage": stage},
        )
    elif observation_mode in {"LOW_FREQUENCY", "ACTIVE_TASK"} and (
        bool(observation.get("observation_thread_alive", False)) or observation_mode == "ACTIVE_TASK"
    ):
        state = STATE_OBSERVING
        why = ResidentStateFact(
            ROLE_WHY,
            "RESIDENT_OBSERVATION_ACTIVE",
            "Resident environment observation is active",
            observation_mode,
            "resident_environment_context",
            {
                "configured_mode": _text(observation.get("configured_mode")),
                "effective_mode": observation_mode,
                "source_blueprint_path": _text(observation.get("source_blueprint_path")),
                "observation_count": observation_count,
            },
        )
        intent = ResidentStateFact(
            ROLE_INTENT,
            "MAINTAIN_ENVIRONMENT_CONTEXT",
            "Maintain fresh read-only environment context",
            _safe_filename(_text(observation.get("source_blueprint_path"))),
            "resident_environment_context",
            {"observation_generation": _int(observation.get("observation_generation"))},
        )
        action = ResidentStateFact(
            ROLE_ACTION,
            "READ_ONLY_OBSERVATION",
            "Observe without issuing input",
            f"observation_count={observation_count}",
            "resident_environment_context",
            {
                "active_observation_session_id": _text(observation.get("active_observation_session_id")),
                "direct_input_enabled": bool(observation.get("direct_input_enabled", False)),
            },
        )
    else:
        state = STATE_IDLE
        why = ResidentStateFact(
            ROLE_WHY,
            "NO_ACTIVE_REQUEST_OR_RUN",
            "No active Resident request or canonical run",
            host_state or "IDLE",
            "resident_application_host",
            {
                "host_state": host_state,
                "accepting_submissions": bool(host.get("accepting_submissions", False)),
                "history_count": _int(inbox.get("history_count")),
            },
        )
        intent = ResidentStateFact(
            ROLE_INTENT,
            "AWAIT_TYPED_REQUEST",
            "Wait for the next typed Resident request",
            "",
            "resident_request_inbox",
            {"request_queue_enabled": bool(inbox.get("request_queue_enabled", False))},
        )
        action = ResidentStateFact(
            ROLE_ACTION,
            "IDLE_NO_EXECUTION",
            "Remain idle without issuing execution or input",
            observation_mode,
            "resident_application_host",
            {"observation_mode": observation_mode},
        )

    timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
    signature_source = {
        "state": state,
        "why": why.to_dict(),
        "intent": intent.to_dict(),
        "action": action.to_dict(),
        "process_id": process_id,
        "host_id": host_id,
        "host_epoch": host_epoch,
        "active_run_id": active_run_id,
        "active_request_id": active_request_id,
        "consultation_active": consultation_active,
        "consultation_request_id": _text(consultation.get("active_request_id")),
        "consultation_stage": _text(consultation.get("stage")),
        "observation_mode": observation_mode,
        "observation_count": observation_count,
        "capture_profile": capture_profile,
        "capture_backend_id": capture_backend_id,
        "capture_source_kind": capture_source_kind,
        "capture_coordinate_space": capture_coordinate_space,
        "capture_runtime_materialized": capture_runtime_materialized,
        "safety_state": safety_state,
        "quarantined": quarantined,
        "warnings": warnings,
    }
    revision_signature = hashlib.sha256(_canonical_json(signature_source).encode("utf-8")).hexdigest()
    return ResidentStateProjection(
        state=state,
        why=why,
        intent=intent,
        action=action,
        process_id=process_id,
        host_id=host_id,
        host_epoch=host_epoch,
        active_run_id=active_run_id,
        active_request_id=active_request_id,
        active_request_kind=active_request_kind,
        observation_mode=observation_mode,
        observation_count=observation_count,
        capture_profile=capture_profile,
        capture_backend_id=capture_backend_id,
        capture_source_kind=capture_source_kind,
        capture_coordinate_space=capture_coordinate_space,
        capture_runtime_materialized=capture_runtime_materialized,
        canonical_safety_state=safety_state,
        quarantined=quarantined,
        warnings=tuple(warnings),
        updated_at_ms=timestamp,
        revision_signature=revision_signature,
    )


__all__ = [
    "RESIDENT_STATE_PROJECTION_SCHEMA",
    "RESIDENT_STATE_PROJECTION_CONTRACT",
    "RESIDENT_STATE_FACT_SCHEMA",
    "STATE_IDLE",
    "STATE_OBSERVING",
    "STATE_THINKING",
    "STATE_RUNNING",
    "STATE_PAUSED",
    "STATE_STOPPING",
    "STATE_QUARANTINED",
    "STATE_SHUTTING_DOWN",
    "STATE_STOPPED",
    "RESIDENT_PROJECTED_STATES",
    "ROLE_WHY",
    "ROLE_INTENT",
    "ROLE_ACTION",
    "ResidentStateFact",
    "ResidentStateProjection",
    "project_resident_state",
]
