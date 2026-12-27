from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import (
    CONTROL_UNRESOLVED_WORK_CURRENT,
    CONTROL_UNRESOLVED_WORK_PREPARE,
    ResidentLocalControlServer,
)
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.unresolved_work import (
    NEXT_ACTOR_USER,
    PENDING_KIND_RETRY_AFTER_FAILURE,
    RESUME_ROUTE_USER_DECISION,
    UnresolvedWorkService,
)
from automation_studio.unresolved_work_repository import UnresolvedWorkRepository


class _RA1AlternateResult:
    def __init__(self, *, source_run_id: str, goal_ref: str, candidate_id: str) -> None:
        self._payload = {
            "activation_kind": "RA1_VERIFIED_EXECUTION_FAILURE",
            "ok": True,
            "activated": True,
            "ra1_result": {
                "alternate_intent_candidate": {
                    "intent_candidate_id": candidate_id,
                    "capability_ref": "capability:cap.recovery@test-revision",
                    "candidate_only": True,
                },
                "failure_evidence": {
                    "run_id": source_run_id,
                    "goal_ref": goal_ref,
                    "evidence_refs": [
                        "canonical-receipt:sha256:" + "1" * 64,
                        "canonical-result:sha256:" + "2" * 64,
                        "product-run-trace:sha256:" + "3" * 64,
                    ],
                },
            },
        }

    def to_dict(self):
        return dict(self._payload)


def test_ra1_recovery_metadata_is_restart_safe_but_candidate_is_not_persisted(tmp_path: Path) -> None:
    path = tmp_path / "unresolved.json"
    host = ResidentApplicationHost(
        process_id=1111,
        journal_path=tmp_path / "journal.json",
        unresolved_work_path=path,
    )
    try:
        work_id = host._record_ra1_recovery_unresolved_work(
            ticket=SimpleNamespace(run_id="run.restart-safe.a2"),
            activation_result=_RA1AlternateResult(
                source_run_id="run.restart-safe.a2",
                goal_ref="goal.nl.restart-safe",
                candidate_id="candidate.restart-safe.b",
            ),
        )
        assert work_id.startswith("unresolved.cognition-recovery.")
        current = host.unresolved_work_snapshot()
        assert current["unresolved_count"] == 1
        record = current["records"][0]
        assert record["work_id"] == work_id
        assert record["root_request_id"] == "canonical-run:run.restart-safe.a2"
        assert record["pending_kind"] == PENDING_KIND_RETRY_AFTER_FAILURE
        assert record["required_next_actor"] == NEXT_ACTOR_USER
        assert record["allowed_resume_route"] == RESUME_ROUTE_USER_DECISION
        assert record["current_stage"] == "RA1_RECOVERY_REQUIRES_EXPLICIT_FRESH_CONTINUATION"
        # Candidate/runtime activation state is intentionally not part of CC1 persistence.
        assert "intent_candidate_id" not in record
        assert "capability_ref" not in record
        assert "runtime_plan" not in record
        assert "runner" not in record
        assert "input_ownership" not in record
    finally:
        host.shutdown(timeout=0.1)

    restarted = ResidentApplicationHost(
        process_id=2222,
        journal_path=tmp_path / "restart-journal.json",
        unresolved_work_path=path,
    )
    try:
        startup = restarted.unresolved_work_startup_snapshot()
        assert startup["available"] is True
        assert startup["unresolved_count"] == 1
        assert startup["records"][0]["work_id"] == work_id
        assert startup["old_request_resumed"] is False
        assert startup["old_run_resumed"] is False
        assert startup["runtime_state_restored"] is False
        assert restarted.health().active_run_id == ""
    finally:
        restarted.shutdown(timeout=0.1)


def test_unresolved_work_control_surface_only_lists_and_prepares_fresh_proposal(tmp_path: Path) -> None:
    path = tmp_path / "control-unresolved.json"
    service = UnresolvedWorkService(UnresolvedWorkRepository(path), now_ms=lambda: 1000)
    record = service.create_unresolved(
        work_id="unresolved.control.test",
        root_request_id="canonical-run:run.control.failed",
        goal_ref="goal.nl.control",
        goal_sha256="sha256:" + "a" * 64,
        current_stage="RA1_RECOVERY_REQUIRES_EXPLICIT_FRESH_CONTINUATION",
        reason="VERIFIED_FAILURE_HAS_ALTERNATE_RECOVERY_PROPOSAL",
        pending_kind=PENDING_KIND_RETRY_AFTER_FAILURE,
        required_next_actor=NEXT_ACTOR_USER,
        allowed_resume_route=RESUME_ROUTE_USER_DECISION,
    )

    host = ResidentApplicationHost(
        process_id=3333,
        journal_path=tmp_path / "control-journal.json",
        unresolved_work_path=path,
    )
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path / "control",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
    )
    try:
        current = server._dispatch(CONTROL_UNRESOLVED_WORK_CURRENT, {})
        assert current["unresolved_count"] == 1
        assert current["records"][0]["work_id"] == record.work_id
        assert current["execution_authority"] is False
        assert current["automatic_resume"] is False

        prepared = server._dispatch(
            CONTROL_UNRESOLVED_WORK_PREPARE,
            {"work_id": record.work_id},
        )
        assert prepared["work_id"] == record.work_id
        assert prepared["fresh_request_required"] is True
        assert prepared["explicit_user_or_policy_decision_required"] is True
        assert prepared["old_request_resumed"] is False
        assert prepared["old_run_resumed"] is False
        assert prepared["runtime_plan_restored"] is False
        assert prepared["runner_restored"] is False
        assert prepared["execution_authority"] is False
        assert host.health().active_run_id == ""
    finally:
        host.shutdown(timeout=0.1)


def test_exact_recovery_terminalization_does_not_touch_nonmatching_work(tmp_path: Path) -> None:
    host = ResidentApplicationHost(
        process_id=4444,
        journal_path=tmp_path / "resolve-journal.json",
        unresolved_work_path=tmp_path / "resolve-unresolved.json",
    )
    try:
        result = _RA1AlternateResult(
            source_run_id="run.resolve.a2",
            goal_ref="goal.nl.resolve",
            candidate_id="candidate.resolve.b",
        )
        work_id = host._record_ra1_recovery_unresolved_work(
            ticket=SimpleNamespace(run_id="run.resolve.a2"),
            activation_result=result,
        )
        wrong = host.resolve_cognition_recovery_unresolved_work(
            source_run_id="run.resolve.a2",
            intent_candidate_id="candidate.resolve.other",
        )
        assert wrong["terminalized"] is False
        assert host.unresolved_work_snapshot()["unresolved_count"] == 1

        exact = host.resolve_cognition_recovery_unresolved_work(
            source_run_id="run.resolve.a2",
            intent_candidate_id="candidate.resolve.b",
        )
        assert exact["work_id"] == work_id
        assert exact["terminalized"] is True
        assert exact["terminal_state"] == "RESOLVED"
        assert exact["execution_authority"] is False
        assert exact["automatic_resume"] is False
        assert host.unresolved_work_snapshot()["unresolved_count"] == 0
    finally:
        host.shutdown(timeout=0.1)
