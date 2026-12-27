from __future__ import annotations

from pathlib import Path

from automation_studio.resident_temporal_wake import ResidentTemporalWakeService
from automation_studio.resident_temporal_wake_reentry import (
    REENTRY_STATUS_BLOCKED,
    REENTRY_STATUS_HANDED_OFF,
    REENTRY_STATUS_SESSION_STARTED,
    ResidentTemporalWakeReentryService,
    resident_temporal_wake_reentry_authority_facts,
)


REGRESSION_META = {
    "tiers": ("focused", "resident_brain_productization"),
    "area": "fresh_wake_reentry_admission_revalidation",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _Context:
    def __init__(self, now: list[int]) -> None:
        self.now = now

    def current(self, *, refresh_observation: bool = False):
        assert refresh_observation is False
        return {
            "sample": {
                "sample_id": "resident.context.v449.fresh",
                "sampled_at_ms": self.now[0],
                "projection": {},
                "environment": {},
                "observation": {},
            }
        }


class _Foreground:
    def snapshot(self, *, refresh: bool = False):
        assert refresh is True
        return {
            "supported": False,
            "target": {},
            "target_reason": "NO_FOREGROUND_TARGET",
        }


class _Brain:
    def __init__(self, *, provider_registered: bool = True) -> None:
        self.provider_registered = provider_registered
        self.started: list[dict] = []
        self.session_id = ""
        self.completed_count = 0

    def wake_reentry_readiness(self):
        return {
            "enabled": True,
            "state": "READY",
            "thread_alive": False,
            "provider_id": "fixture.v449",
            "model_id": "fixture.v449",
            "provider_registered": self.provider_registered,
            "cognitive_reentry_permitted": self.provider_registered,
            "execution_permission_granted": False,
            "old_authorization_reused": False,
        }

    def start_wake_reentry(self, context):
        self.started.append(dict(context))
        self.session_id = "brain.task.v449.fresh"
        return self.session_id

    def health(self):
        return {
            "session_id": self.session_id,
            "provider": {"completed_count": self.completed_count},
        }


def _due_wake(tmp_path: Path, now: list[int], *, unknown_effect: bool = True) -> ResidentTemporalWakeService:
    wake = ResidentTemporalWakeService(tmp_path / "wake", now_ms=lambda: now[0])
    wake.schedule(
        wake_id="wake.v449",
        task_ref="task.v449",
        goal_ref="goal:v449",
        due_at_ms=now[0] - 1,
        checkpoint_ref="checkpoint.v449",
        last_verified_step="saved patch; test result uncertain",
        unknown_effect=unknown_effect,
        continuity_work_id="work.v449",
    )
    wake.reconcile(startup=True)
    return wake


def test_v449_provider_revalidation_block_keeps_event_pending_and_creates_no_session(tmp_path: Path) -> None:
    now = [10_000]
    wake = _due_wake(tmp_path, now)
    brain = _Brain(provider_registered=False)
    service = ResidentTemporalWakeReentryService(
        tmp_path / "reentry",
        temporal_wake=wake,
        brain_lifecycle=brain,
        context_service=_Context(now),
        foreground_context_service=_Foreground(),
        now_ms=lambda: now[0],
    )

    result = service.admit_next_pending()
    assert result["blocked"] is True
    assert result["session_started"] is False
    assert "PROVIDER" in result["reason"]
    assert brain.started == []
    assert wake.snapshot()["pending_event_count"] == 1
    record = service.snapshot()["records"][0]
    assert record["status"] == REENTRY_STATUS_BLOCKED
    assert record["event_acknowledged"] is False
    assert record["revalidation"]["PERMISSIONS"]["old_authorization_reused"] is False
    assert record["revalidation"]["PROVIDER"]["provider_invoked"] is False


def test_v449_success_creates_new_session_but_defers_ack_until_provider_consumes_fresh_context(tmp_path: Path) -> None:
    now = [20_000]
    wake = _due_wake(tmp_path, now, unknown_effect=True)
    brain = _Brain()
    service = ResidentTemporalWakeReentryService(
        tmp_path / "reentry",
        temporal_wake=wake,
        brain_lifecycle=brain,
        context_service=_Context(now),
        foreground_context_service=_Foreground(),
        now_ms=lambda: now[0],
    )

    admitted = service.admit_next_pending()
    assert admitted["session_started"] is True
    assert admitted["event_acknowledged"] is False
    assert wake.snapshot()["pending_event_count"] == 1
    record = service.snapshot()["records"][0]
    assert record["status"] == REENTRY_STATUS_SESSION_STARTED
    assert record["fresh_brain_session_id"] == "brain.task.v449.fresh"
    assert record["unknown_effect"] is True
    assert record["revalidation"]["TARGET"]["target_state"] == "UNBOUND_COGNITIVE_REENTRY_ONLY"
    assert record["revalidation"]["TARGET"]["status"] == "PASS"
    assert brain.started[0]["unknown_effect_must_be_reassessed_before_retry"] is True
    assert brain.started[0]["old_request_resumed"] is False
    assert brain.started[0]["old_run_resumed"] is False

    before = service.reconcile_safe_handoff()
    assert before["handoff_completed"] is False
    assert wake.snapshot()["pending_event_count"] == 1

    brain.completed_count = 1
    now[0] += 50
    handoff = service.reconcile_safe_handoff()
    assert handoff["handoff_completed"] is True
    assert handoff["event_acknowledged"] is True
    assert wake.snapshot()["pending_event_count"] == 0
    final = service.snapshot()["records"][0]
    assert final["status"] == REENTRY_STATUS_HANDED_OFF
    assert final["safe_handoff_at_ms"] == now[0]


def test_v449_stale_environment_and_evidence_block_reentry(tmp_path: Path) -> None:
    now = [50_000]
    wake = _due_wake(tmp_path, now)
    brain = _Brain()

    class _StaleContext:
        def current(self, *, refresh_observation: bool = False):
            return {"sample": {"sample_id": "resident.context.stale", "sampled_at_ms": 1_000}}

    service = ResidentTemporalWakeReentryService(
        tmp_path / "reentry",
        temporal_wake=wake,
        brain_lifecycle=brain,
        context_service=_StaleContext(),
        foreground_context_service=_Foreground(),
        now_ms=lambda: now[0],
        fresh_context_max_age_ms=5_000,
    )
    result = service.admit_next_pending()
    assert result["blocked"] is True
    assert "ENVIRONMENT" in result["reason"]
    assert "EVIDENCE" in result["reason"]
    assert not brain.started
    assert wake.snapshot()["pending_event_count"] == 1


def test_v449_authority_facts_freeze_reentry_as_cognition_only_not_execution_resume() -> None:
    facts = resident_temporal_wake_reentry_authority_facts()
    assert facts["fresh_provider_revalidation_required"] is True
    assert facts["fresh_permission_revalidation_required"] is True
    assert facts["fresh_target_revalidation_required"] is True
    assert facts["fresh_environment_revalidation_required"] is True
    assert facts["fresh_evidence_revalidation_required"] is True
    assert facts["new_bounded_brain_session_required"] is True
    assert facts["unknown_effect_surface_before_retry_required"] is True
    assert facts["safe_handoff_before_event_ack_required"] is True
    assert facts["old_request_resume_present"] is False
    assert facts["old_active_turn_restore_present"] is False
    assert facts["runtime_plan_restore_present"] is False
    assert facts["runner_restore_present"] is False
    assert facts["input_ownership_restore_present"] is False
    assert facts["stale_target_restore_present"] is False
    assert facts["authorization_restore_present"] is False
    assert facts["automatic_execution_resume"] is False
    assert facts["background_thread_present"] is False
    assert facts["hidden_scheduler_present"] is False
    assert facts["execution_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["input_authority"] is False


def test_v449_source_contains_no_second_runner_or_hidden_scheduler() -> None:
    source = (Path(__file__).resolve().parents[1] / "automation_studio" / "resident_temporal_wake_reentry.py").read_text(encoding="utf-8")
    assert "run_minimal_runtime_plan" not in source
    assert "runtime_plan.runner" not in source
    assert "EditRunner" not in source
    assert "BuildRunner" not in source
    assert "threading.Thread(" not in source
    assert "subprocess" not in source
    assert "automatic_execution_resume" in source
