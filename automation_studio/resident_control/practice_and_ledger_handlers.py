from __future__ import annotations

"""Activity-ledger and supervised autonomous practice (PP1/AP1/AP2/LF1) IPC handlers."""

from typing import Any, Mapping

from automation_studio.resident_control.common import UNHANDLED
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
    PracticePermissionAdmissionRequest,
    PracticePermissionError,
    PracticeSessionRequest,
    _strict_keys,
)


def dispatch_practice_and_ledger_operation(self: Any, operation: str, payload: Mapping[str, Any]) -> Any:
    if not operation.startswith(("activity_ledger_", "practice_")):
        return UNHANDLED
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
