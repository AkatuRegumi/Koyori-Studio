from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_AMBIGUITY,
    CONTROL_UNRESOLVED_WORK_PREPARE,
    ResidentLocalControlServer,
)
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.unresolved_work import (
    NEXT_ACTOR_RESIDENT,
    NEXT_ACTOR_USER,
    PENDING_KIND_OBSERVATION,
    PENDING_KIND_OTHER,
    PENDING_KIND_USER_DECISION,
    RESUME_ROUTE_FRESH_RESIDENT_REQUEST,
    RESUME_ROUTE_USER_DECISION,
)


def _ra2_payload(
    *,
    goal_ref: str = "goal.ra2.restart",
    subject_ref: str = "scene.subject.restart",
    disposition: str = "SUSPEND_UNRESOLVED",
    source_suffix: str = "a",
    terminal_reason: str = "AMBIGUITY_REMAINS_UNRESOLVED",
) -> dict:
    source_ref = f"ra2-scene-source:sha256:{source_suffix * 64}"[:len("ra2-scene-source:sha256:") + 64]
    scene_ref = f"scene-ambiguity:sha256:{source_suffix * 64}"[:len("scene-ambiguity:sha256:") + 64]
    return {
        "activation_kind": "RA2_SCENE_AMBIGUITY",
        "ok": True,
        "activated": True,
        "reason": terminal_reason,
        "source_ref": source_ref,
        "proposal_only": True,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "capture_authority": False,
        "automatic_retry": False,
        "ra2_result": {
            "ok": True,
            "terminal_reason": terminal_reason,
            "disposition": disposition,
            "ambiguity_evidence": {
                "goal_ref": goal_ref,
                "subject_ref": subject_ref,
                "scene_ref": scene_ref,
                "conflict_refs": [f"scene-conflict:sha256:{'c' * 64}"],
                "source_evidence_refs": [f"scene-source:sha256:{'d' * 64}"],
            },
            "final_state": {
                "goal_ref": goal_ref,
                "root_request_id": f"ra2.product:{goal_ref}:{subject_ref}",
                "cognitive_state_id": "must-not-persist",
                "beliefs": [{"proposition": "must-not-persist"}],
            },
            "observation_request_ref": f"ra2-observation-request:sha256:{'e' * 64}",
            "registry_result_ref": f"capability-registry:query@test-{source_suffix}",
            "suspension_ref": f"ra2-suspension:sha256:{'f' * 64}",
            "reasoning_advice": {
                "result_ref": f"reasoning-advice:sha256:{'1' * 64}",
                "summary": "must-not-persist",
                "recommendations": ["must-not-persist"],
            },
            "reasoning_advice_integration": {
                "advice_result_ref": f"reasoning-advice:sha256:{'1' * 64}",
                "cognitive_state_id": "must-not-persist",
            },
        },
        "scene_state": {"raw": "must-not-persist"},
    }


def test_ra2_suspension_persists_only_cc1_metadata_and_survives_restart(tmp_path: Path) -> None:
    unresolved_path = tmp_path / "ra2-unresolved.json"
    host = ResidentApplicationHost(
        process_id=8101,
        journal_path=tmp_path / "journal-a.json",
        unresolved_work_path=unresolved_path,
    )
    try:
        result = host.record_cognition_ambiguity_unresolved_work(_ra2_payload())
        assert result["recorded"] is True
        assert result["terminalized"] is False
        assert result["pending_kind"] == PENDING_KIND_USER_DECISION
        assert result["required_next_actor"] == NEXT_ACTOR_USER
        assert result["allowed_resume_route"] == RESUME_ROUTE_USER_DECISION
        assert result["execution_authority"] is False
        assert result["automatic_resume"] is False
        assert result["cognitive_state_persisted"] is False
        assert result["scene_state_persisted"] is False
        assert result["reasoning_advice_body_persisted"] is False

        current = host.unresolved_work_snapshot()
        assert current["unresolved_count"] == 1
        record = current["records"][0]
        assert record["goal_ref"] == "goal.ra2.restart"
        assert record["current_stage"] == "RA2_AMBIGUITY_SUSPENDED_REQUIRES_EXPLICIT_DECISION"
        assert record["pending_kind"] == PENDING_KIND_USER_DECISION
        assert record["required_next_actor"] == NEXT_ACTOR_USER
        assert record["allowed_resume_route"] == RESUME_ROUTE_USER_DECISION
        assert any(ref.startswith("scene-ambiguity:sha256:") for ref in record["evidence_refs"])
        assert any(ref.startswith("reasoning-advice:sha256:") for ref in record["evidence_refs"])

        persisted = unresolved_path.read_text(encoding="utf-8")
        assert "must-not-persist" not in persisted
        assert "cognitive_state_id" not in persisted
        assert "reasoning_advice" not in persisted
        assert "scene_state" not in persisted
        work_id = record["work_id"]
    finally:
        host.shutdown(timeout=0.1)

    restarted = ResidentApplicationHost(
        process_id=8102,
        journal_path=tmp_path / "journal-b.json",
        unresolved_work_path=unresolved_path,
    )
    try:
        startup = restarted.unresolved_work_startup_snapshot()
        assert startup["available"] is True
        assert startup["unresolved_count"] == 1
        assert startup["records"][0]["work_id"] == work_id
        assert startup["old_request_resumed"] is False
        assert startup["old_run_resumed"] is False
        assert startup["runtime_state_restored"] is False
        proposal = restarted.prepare_unresolved_work_continuation(work_id)
        assert proposal["fresh_request_required"] is True
        assert proposal["explicit_user_or_policy_decision_required"] is True
        assert proposal["old_request_resumed"] is False
        assert proposal["old_run_resumed"] is False
        assert proposal["runtime_plan_restored"] is False
        assert proposal["runner_restored"] is False
        assert proposal["execution_authority"] is False
        assert restarted.health().active_run_id == ""
    finally:
        restarted.shutdown(timeout=0.1)


def test_ra2_same_investigation_updates_one_cc1_item_instead_of_duplication(tmp_path: Path) -> None:
    host = ResidentApplicationHost(
        process_id=8201,
        journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json",
    )
    try:
        first = host.record_cognition_ambiguity_unresolved_work(
            _ra2_payload(disposition="REQUEST_OBSERVATION", source_suffix="2", terminal_reason="OBSERVATION_REQUIRED")
        )
        assert first["recorded"] is True
        assert first["action"] == "CREATED"
        assert first["pending_kind"] == PENDING_KIND_OBSERVATION
        assert first["required_next_actor"] == NEXT_ACTOR_RESIDENT
        assert first["allowed_resume_route"] == RESUME_ROUTE_FRESH_RESIDENT_REQUEST

        second = host.record_cognition_ambiguity_unresolved_work(
            _ra2_payload(
                disposition="REQUEST_MODEL_REASONING",
                source_suffix="3",
                terminal_reason="MODEL_ADVICE_AVAILABLE",
            )
        )
        assert second["recorded"] is True
        assert second["action"] == "UPDATED"
        assert second["work_id"] == first["work_id"]
        assert second["record_revision"] == first["record_revision"] + 1
        assert second["pending_kind"] == PENDING_KIND_OTHER
        assert second["required_next_actor"] == NEXT_ACTOR_RESIDENT
        assert second["allowed_resume_route"] == RESUME_ROUTE_FRESH_RESIDENT_REQUEST

        current = host.unresolved_work_snapshot()
        assert current["unresolved_count"] == 1
        record = current["records"][0]
        assert record["work_id"] == first["work_id"]
        assert record["current_stage"] == "RA2_AMBIGUITY_REQUIRES_FRESH_REASSESSMENT_AFTER_MODEL_ADVICE"
    finally:
        host.shutdown(timeout=0.1)


def test_ra2_no_action_terminalizes_only_exact_goal_subject_investigation(tmp_path: Path) -> None:
    host = ResidentApplicationHost(
        process_id=8301,
        journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json",
    )
    try:
        a = host.record_cognition_ambiguity_unresolved_work(
            _ra2_payload(goal_ref="goal.a", subject_ref="subject.a", source_suffix="4")
        )
        b = host.record_cognition_ambiguity_unresolved_work(
            _ra2_payload(goal_ref="goal.b", subject_ref="subject.b", source_suffix="5")
        )
        assert a["work_id"] != b["work_id"]
        assert host.unresolved_work_snapshot()["unresolved_count"] == 2

        resolved = host.record_cognition_ambiguity_unresolved_work(
            _ra2_payload(
                goal_ref="goal.a",
                subject_ref="subject.a",
                disposition="NO_ACTION",
                source_suffix="6",
                terminal_reason="NO_AMBIGUITY",
            )
        )
        assert resolved["terminalized"] is True
        assert resolved["work_id"] == a["work_id"]
        remaining = host.unresolved_work_snapshot()
        assert remaining["unresolved_count"] == 1
        assert remaining["records"][0]["work_id"] == b["work_id"]
    finally:
        host.shutdown(timeout=0.1)


class _FakeRA2Result:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def to_dict(self) -> dict:
        return dict(self._payload)


class _FakeRA2Mediator:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls = 0

    def activate(self, **_kwargs):
        self.calls += 1
        return _FakeRA2Result(self.payload)


def test_typed_cognition_ambiguity_control_reconciles_cc1_without_auto_resume(tmp_path: Path) -> None:
    host = ResidentApplicationHost(
        process_id=8401,
        journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json",
    )
    # This test is about the typed control → host-owned CC1 boundary.  The
    # observation itself remains a detached fake fact and carries no execution authority.
    host.environment_snapshot = lambda: SimpleNamespace(  # type: ignore[method-assign]
        to_dict=lambda: {"last_observation": {"frame_id": "frame.control", "fresh": True}}
    )
    mediator = _FakeRA2Mediator(_ra2_payload(source_suffix="7"))
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path / "control",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        ra2_observation_activation=mediator,
    )
    try:
        response = server._dispatch(
            CONTROL_COGNITION_AMBIGUITY,
            {
                "goal_ref": "goal.ra2.restart",
                "subject_ref": "scene.subject.restart",
                "refresh_observation": False,
            },
        )
        assert mediator.calls == 1
        assert response["unresolved_work"]["recorded"] is True
        assert response["restart_safe_continuity"] is True
        assert response["automatic_resume"] is False
        assert response["execution_authority"] is False
        assert host.unresolved_work_snapshot()["unresolved_count"] == 1

        work_id = response["unresolved_work"]["work_id"]
        proposal = server._dispatch(CONTROL_UNRESOLVED_WORK_PREPARE, {"work_id": work_id})
        assert proposal["fresh_request_required"] is True
        assert proposal["explicit_user_or_policy_decision_required"] is True
        assert proposal["execution_authority"] is False
        assert host.health().active_run_id == ""
    finally:
        host.shutdown(timeout=0.1)
