from __future__ import annotations

"""Activity-ledger and supervised autonomous practice (PP1/AP1/AP2/LF1) IPC handlers."""

import threading
from typing import Any, Mapping

from automation_studio.resident_control.common import UNHANDLED
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.resident_local_control import (
    CONTROL_ACTIVITY_LEDGER_QUERY,
    CONTROL_ACTIVITY_LEDGER_RECENT,
    CONTROL_ACTIVITY_LEDGER_STATUS,
    CONTROL_PRACTICE_EPISODE_QUERY,
    CONTROL_PRACTICE_EPISODE_RECENT,
    CONTROL_PRACTICE_EPISODE_STATUS,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS,
    CONTROL_PRACTICE_PERMISSION_EVALUATE,
    CONTROL_PRACTICE_PERMISSION_PROFILES,
    CONTROL_PRACTICE_PERMISSION_SET_ENABLED,
    CONTROL_PRACTICE_PERMISSION_STATUS,
    CONTROL_PRACTICE_PERMISSION_UPSERT,
    CONTROL_PRACTICE_SESSION_CANCEL,
    CONTROL_PRACTICE_SESSION_EMERGENCY_STOP,
    CONTROL_PRACTICE_SESSION_PAUSE,
    CONTROL_PRACTICE_SESSION_RESUME,
    CONTROL_PRACTICE_SESSION_START,
    CONTROL_PRACTICE_SESSION_STATUS,
    CONTROL_PRACTICE_SESSION_TAKEOVER,
    CONTROL_PRACTICE_TASK_AGENDA_START,
    CONTROL_PRACTICE_TASK_AGENDA_STATUS,
    CONTROL_PRACTICE_TASK_AGENDA_STOP,
    CONTROL_PRACTICE_TASK_AGENDA_TAKEOVER,
    CONTROL_PRACTICE_TASK_AGENDA_EMERGENCY_STOP,
    CONTROL_PRACTICE_TASK_AGENDA_CONFIRM,
    PracticePermissionAdmissionRequest,
    PracticePermissionError,
    PracticeSessionRequest,
    _strict_keys,
)


def _agenda_status(server):
    agenda = server._practice_agenda
    if agenda is None:
        return {"active": False, "agenda_id": "", "read_only": True}
    active = server._agenda_worker.is_alive()
    result = server._agenda_result
    projection = result.get("projection") or agenda.task_status_projection(check_registry=False)
    summary = {k: projection[k] for k in (
        "project_id", "plan_id", "plan_revision", "plan_content_hash", "plan_title", "current_item",
        "verified_count", "total_subtasks", "all_subtasks_verified", "manual_confirmation_required",
        "reconciliation_state", "cleanup_confirmed", "last_effect_state", "last_run_id")}
    for key in ("missing_capabilities", "regressed_items", "unresolved_side_effects", "user_confirmed_subtasks"):
        summary[key] = projection[key][:16]
    return {"active": active, "agenda_id": agenda.session.session_id, "read_only": True,
            "practice_session_id": agenda.practice_session_id, "projection": summary,
            "survey": result.get("survey"), "assistance": result.get("assistance"),
            "exploration_request": result.get("exploration_request"), "proposal_id": result.get("proposal_id", ""),
            "stop_reason": result.get("stop_reason") or projection["stop_reason"],
            "stopped_item": result.get("stopped_item", ""),
            "sessions": result.get("sessions", []), "reopened_items": result.get("reopened_items", []),
            "terminal_input_release_confirmed": result.get("terminal_input_release_confirmed")}


def _advance_agenda(server, agenda, profile, target, exploration):
    try:
        if exploration:
            server._agenda_result = agenda.explore_switches({k: v for k, v in exploration.items() if k != "agenda_id"},
                                                           profile.to_dict(), target, server._state_dir)
            return
        # A first negative frame can precede the UI update. Let the original
        # temporal verifier observe the effect without repeating the action.
        outcome = agenda.advance_with_practice(permission_profile=profile, expected_target=target,
            verification_policy={"verification_window_ms": 2500},
            session_timeout_s=profile.budget.max_session_duration_ms / 1000)
        if outcome.get("exploration_request"):
            outcome["exploration_request"]["agenda_id"] = agenda.session.session_id
        sessions = outcome["sessions"]
        releases = [s["terminal_input_release_confirmed"] for s in sessions if "terminal_input_release_confirmed" in s]
        server._agenda_result = {
            "projection": outcome["projection"], "stopped_item": outcome["stopped_item"],
            "exploration_request": outcome.get("exploration_request"),
            "stop_reason": bounded_failure_summary_text(outcome["stop_reason"]),
            "reopened_items": outcome["reopened_items"],
            "sessions": [{**s, "reason": bounded_failure_summary_text(s["reason"]),
                          "run_ids": s.get("run_ids", [])[-8:]} for s in sessions[-16:]],
            "terminal_input_release_confirmed": all(releases) if releases else None}
    except (OSError, ValueError, RuntimeError) as exc:
        server._agenda_result = {"stop_reason": bounded_failure_summary_text(str(exc))}


def _task_agenda_request(server, operation, payload):
    if operation == CONTROL_PRACTICE_TASK_AGENDA_STATUS:
        _strict_keys(payload, allowed=set())
        return _agenda_status(server)
    commands = {CONTROL_PRACTICE_TASK_AGENDA_STOP: "stop", CONTROL_PRACTICE_TASK_AGENDA_TAKEOVER: "takeover",
                CONTROL_PRACTICE_TASK_AGENDA_EMERGENCY_STOP: "emergency_stop"}
    if operation in commands:
        _strict_keys(payload, allowed={"agenda_id"}, required={"agenda_id"})
        agenda = server._practice_agenda
        if agenda is None or payload["agenda_id"] != agenda.session.session_id:
            raise ValueError("B2_TASK_AGENDA_ID_MISMATCH")
        if server._agenda_worker.is_alive():
            agenda.request_practice_stop(commands[operation])
        return _agenda_status(server)
    confirm = operation == CONTROL_PRACTICE_TASK_AGENDA_CONFIRM
    if not confirm and operation != CONTROL_PRACTICE_TASK_AGENDA_START:
        return UNHANDLED
    fields = {"project_id", "plan_id", "plan_content_hash"} | (
        {"item_id", "run_id", "receipt_hash", "decision", "note", "operator_confirmed_resolution",
         "expected_history_revision"} if confirm else
        {"permission_profile_id", "expected_permission_revision", "expected_permission_content_hash",
         "operator_confirmed_real_input"})
    exploration = None
    if not confirm and "confirmed_reversible_experiment" in payload:
        exploration = server._agenda_result["exploration_request"]
        fields.add("confirmed_reversible_experiment")
    _strict_keys(payload, allowed=fields, required=fields)
    if payload["operator_confirmed_resolution" if confirm else "operator_confirmed_real_input"] is not True:
        raise ValueError("B2_EXPLICIT_USER_CONFIRMATION_REQUIRED")
    practice = server._practice_session_service
    permissions = server._practice_permission_service
    registry = server._learned_capability_registry_repository
    if not confirm and (practice is None or permissions is None or registry is None):
        raise ValueError("B2_PRACTICE_SERVICES_REQUIRED")
    agenda = server._host.open_selected_task_agenda(state_dir=server._state_dir, identity=payload,
                                                    practice_service=practice, registry=registry)
    if confirm:
        pending = agenda.manual_confirmation_items.get(payload["item_id"])
        if (not pending or type(payload["expected_history_revision"]) is not int
                or (pending["run_id"], pending["receipt_hash"]) != (payload["run_id"], payload["receipt_hash"])):
            raise ValueError("B2_UNRESOLVED_ACTION_IDENTITY_MISMATCH")
        agenda.resolve_manual_confirmation(payload["item_id"], decision=payload["decision"], note=payload["note"],
                                           expected_history_revision=payload["expected_history_revision"])
        server._practice_agenda = None
        return {"decision": payload["decision"], "execution_authority": False}
    health = server._host.health()
    state = practice.status()
    if (not health.accepting_submissions or health.active_run_id
            or (state["state"] != "IDLE" and not state["terminal"])):
        raise ValueError("B2_PRACTICE_HOST_BUSY_OR_UNAVAILABLE")
    profile = permissions.get_profile(payload["permission_profile_id"])
    if (type(payload["expected_permission_revision"]) is not int
            or payload["expected_permission_content_hash"] != profile.content_hash):
        raise ValueError("B2_PRACTICE_PERMISSION_CHANGED")
    # Reuse PP1 for expiry, target identity, and the entire reviewed permission scope.
    admitted = permissions.evaluate(PracticePermissionAdmissionRequest(
        profile_id=profile.profile_id, expected_profile_revision=payload["expected_permission_revision"],
        expected_profile_content_hash=profile.content_hash, capability_id=profile.capability_ids[0],
        side_effect_policy=profile.allowed_side_effect_policies[0], requested_budget=profile.budget),
        additional_capability_ids=profile.capability_ids[1:])
    if not admitted.admitted:
        raise ValueError(admitted.reason)
    if min(admitted.binding_generation, admitted.window_generation) < 1:
        raise ValueError("B2_WINDOW_TARGET_NOT_RESOLVED")
    target = (admitted.target_profile_id, admitted.binding_generation, admitted.window_generation)
    worker = threading.Thread(target=_advance_agenda, args=(server, agenda, profile, target, exploration),
                              name="resident-task-agenda", daemon=True)
    with server._lifecycle_condition:
        if not server._accept_mutations:
            raise ValueError("B2_RESIDENT_STOPPING")
        server._agenda_result = {}
        server._agenda_worker = worker
        server._practice_agenda = agenda
        worker.start()
    return {"accepted": True, "active": True, "agenda_id": agenda.session.session_id}


def dispatch_practice_and_ledger_operation(self: Any, operation: str, payload: Mapping[str, Any]) -> Any:
    if not operation.startswith(("activity_ledger_", "practice_")):
        return UNHANDLED
    if operation.startswith("practice_task_agenda_"):
        return _task_agenda_request(self, operation, payload)
    if operation == CONTROL_ACTIVITY_LEDGER_STATUS:
        _strict_keys(payload, allowed={"include_strategy_memory"})
        if self._activity_ledger_service is None:
            return {
                "available": False,
                "reason": "ACTIVITY_LEDGER_UNAVAILABLE",
                "projection_only": True,
                "business_truth_authority": False,
            }
        result = self._activity_ledger_service.health()
        if payload.get("include_strategy_memory") is True:
            memory = self._host.strategy_memory_snapshot()
            result["strategy_memory"] = {
                "revision": memory["revision"], "episode_count": memory["episode_count"],
                "performance_record_count": len(memory["performance"]),
                "commit_receipt_count": len(memory["commit_receipts"]),
            }
        return result

    if operation == CONTROL_ACTIVITY_LEDGER_RECENT:
        _strict_keys(payload, allowed={"limit"})
        if self._activity_ledger_service is None:
            raise RuntimeError("ACTIVITY_LEDGER_UNAVAILABLE")
        return self._activity_ledger_service.recent(limit=int(payload.get("limit", 50) or 50))

    if operation == CONTROL_ACTIVITY_LEDGER_QUERY:
        _strict_keys(
            payload,
            allowed={"query_kind", "subject_ref", "max_depth", "limit"},
            required={"query_kind", "subject_ref"},
        )
        if self._activity_ledger_service is None:
            raise RuntimeError("ACTIVITY_LEDGER_UNAVAILABLE")
        return self._activity_ledger_service.query(
            query_kind=str(payload["query_kind"]),
            subject_ref=str(payload["subject_ref"]),
            max_depth=int(payload.get("max_depth", 8) or 8),
            limit=int(payload.get("limit", 256) or 256),
        )


    if operation == CONTROL_PRACTICE_PERMISSION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._practice_permission_service is None:
            return {
                "available": False,
                "reason": "PRACTICE_PERMISSION_UNAVAILABLE",
                "standing_permission_only": True,
                "execution_authority": False,
            }
        return self._practice_permission_service.status()

    if operation == CONTROL_PRACTICE_PERMISSION_PROFILES:
        _strict_keys(payload, allowed=set())
        if self._practice_permission_service is None:
            raise RuntimeError("PRACTICE_PERMISSION_UNAVAILABLE")
        return self._practice_permission_service.list_profiles()

    if operation == CONTROL_PRACTICE_PERMISSION_UPSERT:
        _strict_keys(
            payload,
            allowed={"profile", "expected_profile_revision"},
            required={"profile", "expected_profile_revision"},
        )
        if self._practice_permission_service is None:
            raise RuntimeError("PRACTICE_PERMISSION_UNAVAILABLE")
        profile = payload.get("profile")
        if not isinstance(profile, Mapping):
            raise PracticePermissionError("PRACTICE_PERMISSION_PROFILE_INVALID", "profile must be an object")
        committed = self._practice_permission_service.upsert_profile(
            profile,
            expected_profile_revision=int(payload.get("expected_profile_revision", -1)),
        )
        if committed.enabled and self._practice_session_service is not None:
            schedule_prewarm = getattr(
                self._practice_session_service,
                "schedule_prewarm_permitted_atoms",
                None,
            )
            if callable(schedule_prewarm):
                schedule_prewarm(committed.capability_ids)
        return {
            "committed": True,
            "profile": committed.to_dict(),
            "execution_authority": False,
        }

    if operation == CONTROL_PRACTICE_PERMISSION_SET_ENABLED:
        _strict_keys(
            payload,
            allowed={"profile_id", "expected_profile_revision", "enabled"},
            required={"profile_id", "expected_profile_revision", "enabled"},
        )
        if self._practice_permission_service is None:
            raise RuntimeError("PRACTICE_PERMISSION_UNAVAILABLE")
        committed = self._practice_permission_service.set_enabled(
            str(payload.get("profile_id", "") or ""),
            expected_profile_revision=int(payload.get("expected_profile_revision", -1)),
            enabled=payload.get("enabled"),
        )
        if committed.enabled and self._practice_session_service is not None:
            schedule_prewarm = getattr(
                self._practice_session_service,
                "schedule_prewarm_permitted_atoms",
                None,
            )
            if callable(schedule_prewarm):
                schedule_prewarm(committed.capability_ids)
        return {
            "committed": True,
            "profile": committed.to_dict(),
            "execution_authority": False,
        }

    if operation == CONTROL_PRACTICE_PERMISSION_EVALUATE:
        _strict_keys(
            payload,
            allowed={
                "profile_id", "expected_profile_revision", "expected_profile_content_hash",
                "capability_id", "side_effect_policy", "requested_budget",
            },
            required={
                "profile_id", "expected_profile_revision", "capability_id",
                "side_effect_policy", "requested_budget",
            },
        )
        if self._practice_permission_service is None:
            raise RuntimeError("PRACTICE_PERMISSION_UNAVAILABLE")
        request = PracticePermissionAdmissionRequest.from_dict(payload)
        return self._practice_permission_service.evaluate(request).to_dict()

    if operation == CONTROL_PRACTICE_SESSION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._practice_session_service is None:
            return {
                "available": False,
                "reason": "PRACTICE_SESSION_UNAVAILABLE",
                "execution_authority": False,
                "runner_authority": False,
                "automatic_restart_resume": False,
            }
        return self._practice_session_service.status()

    if operation == CONTROL_PRACTICE_SESSION_START:
        _strict_keys(payload, allowed={"request"}, required={"request"})
        if self._practice_session_service is None:
            raise RuntimeError("PRACTICE_SESSION_UNAVAILABLE")
        raw_request = payload.get("request")
        if not isinstance(raw_request, Mapping):
            raise ValueError("PRACTICE_SESSION_REQUEST_INVALID")
        request = PracticeSessionRequest.from_dict(raw_request)
        if self._practice_permission_service is not None:
            schedule_prewarm = getattr(
                self._practice_session_service,
                "schedule_prewarm_permitted_atoms",
                None,
            )
            if callable(schedule_prewarm):
                try:
                    profile = self._practice_permission_service.get_profile(request.permission_profile_id)
                except PracticePermissionError:
                    profile = None
                if (
                    profile is not None
                    and profile.enabled
                    and int(profile.profile_revision) == int(request.expected_permission_revision)
                ):
                    schedule_prewarm([cid for g in request.goals for cid in g.capability_ids])
        return self._practice_session_service.start(request).to_dict()

    if operation in {
        CONTROL_PRACTICE_SESSION_PAUSE,
        CONTROL_PRACTICE_SESSION_RESUME,
        CONTROL_PRACTICE_SESSION_TAKEOVER,
        CONTROL_PRACTICE_SESSION_CANCEL,
        CONTROL_PRACTICE_SESSION_EMERGENCY_STOP,
    }:
        _strict_keys(payload, allowed={"session_id"}, required={"session_id"})
        if self._practice_session_service is None:
            raise RuntimeError("PRACTICE_SESSION_UNAVAILABLE")
        session_id = str(payload.get("session_id", "") or "").strip()
        if not session_id:
            raise ValueError("PRACTICE_SESSION_ID_REQUIRED")
        if operation == CONTROL_PRACTICE_SESSION_PAUSE:
            return self._practice_session_service.pause(session_id=session_id)
        if operation == CONTROL_PRACTICE_SESSION_RESUME:
            return self._practice_session_service.resume(session_id=session_id)
        if operation == CONTROL_PRACTICE_SESSION_TAKEOVER:
            return self._practice_session_service.takeover(session_id=session_id)
        if operation == CONTROL_PRACTICE_SESSION_CANCEL:
            return self._practice_session_service.cancel(session_id=session_id)
        return self._practice_session_service.emergency_stop(session_id=session_id)

    if operation == CONTROL_PRACTICE_EPISODE_STATUS:
        _strict_keys(payload, allowed=set())
        if self._practice_episode_service is None:
            return {"available": False, "reason": "PRACTICE_EPISODE_UNAVAILABLE", "read_only": True}
        return self._practice_episode_service.status()

    if operation == CONTROL_PRACTICE_EPISODE_RECENT:
        _strict_keys(payload, allowed={"limit"})
        if self._practice_episode_service is None:
            raise RuntimeError("PRACTICE_EPISODE_UNAVAILABLE")
        return self._practice_episode_service.recent(limit=int(payload.get("limit", 50)))

    if operation == CONTROL_PRACTICE_EPISODE_QUERY:
        _strict_keys(payload, allowed={"session_id", "goal_spec_id", "outcome_class", "limit", "summary_only", "after_seq"})
        if self._practice_episode_service is None:
            raise RuntimeError("PRACTICE_EPISODE_UNAVAILABLE")
        return self._practice_episode_service.query(
            session_id=str(payload.get("session_id", "") or ""),
            goal_spec_id=str(payload.get("goal_spec_id", "") or ""),
            outcome_class=str(payload.get("outcome_class", "") or ""),
            summary_only=payload.get("summary_only") is True,
            **({"after_seq": payload["after_seq"]} if "after_seq" in payload else {}),
            limit=int(payload.get("limit", 200)),
        )

    if operation == CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS:
        _strict_keys(payload, allowed=set())
        if self._practice_learning_feedback_service is None:
            return {"available": False, "reason": "PRACTICE_LEARNING_FEEDBACK_UNAVAILABLE", "read_only": True}
        return self._practice_learning_feedback_service.status()

    if operation == CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT:
        _strict_keys(payload, allowed={"limit"})
        if self._practice_learning_feedback_service is None:
            raise RuntimeError("PRACTICE_LEARNING_FEEDBACK_UNAVAILABLE")
        return self._practice_learning_feedback_service.snapshot(limit=int(payload.get("limit", 200)))

    if operation == CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY:
        _strict_keys(payload, allowed={"feedback_kind", "goal_spec_id", "capability_id", "limit"})
        if self._practice_learning_feedback_service is None:
            raise RuntimeError("PRACTICE_LEARNING_FEEDBACK_UNAVAILABLE")
        return self._practice_learning_feedback_service.query(
            feedback_kind=str(payload.get("feedback_kind", "") or ""),
            goal_spec_id=str(payload.get("goal_spec_id", "") or ""),
            capability_id=str(payload.get("capability_id", "") or ""),
            limit=int(payload.get("limit", 200)),
        )

    return UNHANDLED
