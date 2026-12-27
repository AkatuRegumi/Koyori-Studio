from __future__ import annotations

from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, save_blueprint_v2
from tests.ic5_fixtures import recording_observation_port

import ast
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_local_control import (
    CONTROL_PRACTICE_SESSION_CANCEL,
    CONTROL_PRACTICE_SESSION_EMERGENCY_STOP,
    CONTROL_PRACTICE_SESSION_PAUSE,
    CONTROL_PRACTICE_SESSION_RESUME,
    CONTROL_PRACTICE_SESSION_START,
    CONTROL_PRACTICE_SESSION_STATUS,
    CONTROL_PRACTICE_SESSION_TAKEOVER,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)
from automation_studio.resident_request_inbox import REQUEST_RUN_ACCEPTED
from automation_studio.supervised_autonomous_practice import (
    PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED,
    PRACTICE_SESSION_ALL_GOALS_SATISFIED,
    PRACTICE_SESSION_BINDING_GENERATION_CHANGED,
    PRACTICE_SESSION_HUMAN_TAKEOVER,
    PRACTICE_SESSION_INVALID,
    PRACTICE_SESSION_PERMISSION_REJECTED,
    SESSION_COMPLETED,
    SESSION_FAILED,
    SESSION_TAKEN_OVER,
    PracticeSessionError,
    PracticeSessionRequest,
    SupervisedAutonomousPracticeSessionService,
)


def _goal(goal_id: str = "goal.move", *, capabilities: list[str] | None = None) -> dict[str, Any]:
    return {
        "goal_spec_id": goal_id,
        "goal_predicate": {
            "kind": "scene_state_predicate",
            "scene_path": "ui.target.ready",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        "goal_intent": "activate_target",
        "composition_family": "ui_interaction",
        "side_effect_policy": "SEND_INPUT",
        "capability_ids": capabilities or ["capability.move"],
    }


def _request(*, goals: list[dict[str, Any]] | None = None, actions: int = 1, failures: int = 0) -> dict[str, Any]:
    return {
        "permission_profile_id": "practice.game.basic",
        "expected_permission_revision": 3,
        "expected_permission_content_hash": "sha256:" + "7" * 64,
        "requested_budget": {
            "max_session_duration_ms": 5_000,
            "max_actions": actions,
            "max_failures": failures,
        },
        "goals": goals or [_goal()],
        "session_name": "AP1 focused",
        "inter_goal_delay_ms": 0,
    }


class _Permission:
    def __init__(self, *, reject_on_call: int = 0) -> None:
        self.calls: list[Any] = []
        self.reject_on_call = int(reject_on_call)

    def evaluate(self, request: Any, *, additional_capability_ids=()) -> Any:
        self.calls.append(request)
        if self.reject_on_call and len(self.calls) >= self.reject_on_call:
            return SimpleNamespace(admitted=False, reason="PRACTICE_PERMISSION_STALE_REVISION")
        return SimpleNamespace(admitted=True, reason="PRACTICE_PERMISSION_ADMITTED")


class _Host(ResidentApplicationHost):
    def __init__(self, *, generation_sequence: list[int] | None = None) -> None:
        super().__init__(application_service=CanonicalApplicationRunService())
        recording_observation_port(self, self._observe_sample)
        self._generation_sequence = list(generation_sequence or [1])
        self._reresolve_count = 0
        self.active_run_id = ""
        self.last_terminal_run_id = ""
        self.post_action_ready = False
        self.snapshots: dict[str, Any] = {}
        self.commands: list[tuple[str, str, str]] = []
        self.context_counter = 0
        self.observation_count = 0

    def reresolve_window_target(self, *, reason: str = "") -> dict[str, Any]:
        index = min(self._reresolve_count, len(self._generation_sequence) - 1)
        generation = self._generation_sequence[index]
        self._reresolve_count += 1
        return {
            "status": "BOUND_RESOLVED",
            "active_profile_id": "window.target.game",
            "binding_generation": generation,
            "window_generation": 1,
        }

    def health(self) -> Any:
        return SimpleNamespace(
            accepting_submissions=True,
            active_run_id=self.active_run_id,
            last_terminal_run_id=self.last_terminal_run_id,
        )

    def _observe_sample(self) -> Any:
        self.observation_count += 1
        return SimpleNamespace(
            ok=True,
            reason="",
            observed_at_ms=int(time.monotonic() * 1000),
            observation_session_id="test.ap1",
            source_blueprint_path="test.ap1.observe.blueprint_v2.json",
            scene_state={
                "fresh": True,
                "frame_id": f"frame.ap1.{self.observation_count}",
                "observed_at_ms": int(time.monotonic() * 1000),
                "ui": {"target": {"ready": bool(self.post_action_ready)}},
            },
        )

    def begin_fresh_cognition_applicability_context(self) -> Any:
        self.context_counter += 1
        return SimpleNamespace(goal_id=f"goal.context.{self.context_counter}")

    def current_cognition_applicability_context(self) -> Any:
        return SimpleNamespace(goal_id=f"goal.context.{self.context_counter}")

    def snapshot(self, run_id: str) -> Any:
        return self.snapshots.get(run_id)

    def command(self, run_id: str, command: str, *, reason: str = "") -> None:
        self.commands.append((run_id, command, reason))
        if command == "cancel":
            self.snapshots[run_id] = SimpleNamespace(
                terminal=True,
                lifecycle_state="CANCELLED",
                terminal_reason=reason,
            )
            self.last_terminal_run_id = run_id
            self.active_run_id = ""


class _Activation:
    def __init__(self, modes: list[str] | None = None) -> None:
        self.modes = list(modes or ["proposal"])
        self.activate_calls = 0
        self.claims: list[str] = []

    def activate(self, **kwargs: Any) -> Any:
        index = min(self.activate_calls, len(self.modes) - 1)
        mode = self.modes[index]
        self.activate_calls += 1
        if mode == "noop":
            return SimpleNamespace(activated=False, reason="GOAL_ALREADY_SATISFIED", proposal={})
        return SimpleNamespace(
            activated=True,
            reason="SA1_ACTIVATED",
            proposal={
                "proposal_id": f"proposal.{self.activate_calls}",
                "steps": [{"capability_id": "capability.move"}],
            },
        )

    def claim_latest_proposal(self, *, expected_proposal_id: str) -> Any:
        self.claims.append(expected_proposal_id)
        return SimpleNamespace(claimed=True, envelope=SimpleNamespace(proposal_id=expected_proposal_id), claim_token="claim.1")

    def release_latest_proposal_claim(self, claim_token: str) -> None:
        return None

    def retire_latest_proposal(self, *, proposal_id: str, claim_token: str) -> None:
        return None


class _FinalAdmission:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls = 0

    def revalidate(self, **kwargs: Any) -> Any:
        return SimpleNamespace(admitted=True, reason="SA2_SEMANTIC_COMPOSITION_REVALIDATED")

    def admit_and_materialize(self, *, target_path: Path, **kwargs: Any) -> Any:
        self.calls += 1
        target_path.parent.mkdir(parents=True, exist_ok=True)
        save_blueprint_v2(BlueprintV2Project(name="Practice recording", entry_node="action",
            nodes=[BlueprintV2Node("action", "core.log", params={"message": "recording"})]), target_path)
        materialization = SimpleNamespace(authoring=SimpleNamespace(saved_path=target_path))
        return SimpleNamespace(
            materialized=True,
            reason="SA2_ADMITTED_AND_MATERIALIZED",
            materialization=materialization,
            retire_candidate=True,
        )


def _recorded_preparation(request: Any, run_id: str) -> None:
    """Unit fixture only; real ownership/ordering is tested through the Inbox."""
    from automation_studio.canonical_application_run_service import _PreparedObservationAdmission
    if request.request_admission_check:
        request.request_admission_check()
    check = request.execution_admission_check
    if isinstance(check, _PreparedObservationAdmission):
        check.acquire(run_id)
        check.validate()
    elif check:
        check()


class _Inbox:
    def __init__(self, host: _Host, *, hold_active: bool = False) -> None:
        self.host = host
        self.hold_active = hold_active
        self.calls: list[Any] = []
        self.submitted = threading.Event()

    def submit(self, request: Any) -> Any:
        self.calls.append(request)
        run_id = request.run.requested_run_id
        _recorded_preparation(request, run_id)
        self.host.active_run_id = run_id
        if not self.hold_active:
            self.host.snapshots[run_id] = self.host.run(CanonicalApplicationRunRequest(
                request.project_path, requested_run_id=run_id, execution_mode="dry_run", max_steps=100)).view_model
            self.host.post_action_ready = True
            self.host.last_terminal_run_id = run_id
            self.host.active_run_id = ""
        self.submitted.set()
        return SimpleNamespace(accepted=True, reason=REQUEST_RUN_ACCEPTED, run_id=run_id)


class _DelayedCleanupInbox:
    def __init__(self, host: _Host, *, cleanup_delay_s: float) -> None:
        self.host = host
        self.cleanup_delay_s = float(cleanup_delay_s)
        self.calls: list[Any] = []

    def submit(self, request: Any) -> Any:
        self.calls.append(request)
        run_id = request.run.requested_run_id
        _recorded_preparation(request, run_id)
        self.host.active_run_id = run_id
        self.host.snapshots[run_id] = self.host.run(CanonicalApplicationRunRequest(
            request.project_path, requested_run_id=run_id, execution_mode="dry_run", max_steps=100)).view_model
        self.host.post_action_ready = True
        self.host.last_terminal_run_id = run_id

        def finish_host_terminal_sequence() -> None:
            time.sleep(self.cleanup_delay_s)
            self.host.active_run_id = ""

        threading.Thread(
            target=finish_host_terminal_sequence,
            daemon=True,
        ).start()
        return SimpleNamespace(
            accepted=True,
            reason=REQUEST_RUN_ACCEPTED,
            run_id=run_id,
        )


def _service(tmp_path: Path, *, permission: _Permission | None = None, host: _Host | None = None, activation: _Activation | None = None, hold_active: bool = False):
    permission = permission or _Permission()
    host = host or _Host()
    activation = activation or _Activation()
    inbox = _Inbox(host, hold_active=hold_active)
    service = SupervisedAutonomousPracticeSessionService(
        permission_service=permission,
        host=host,
        semantic_activation=activation,
        semantic_final_admission=_FinalAdmission(tmp_path),
        request_inbox=inbox,
        materialization_root=tmp_path / "practice_sessions",
        poll_interval_s=0.01,
    )
    return service, permission, host, activation, inbox


def test_ap1_request_is_exact_and_rejects_wildcard_or_duplicate_goal_ids() -> None:
    raw = _request(goals=[_goal("*" )])
    with pytest.raises(PracticeSessionError) as exc:
        PracticeSessionRequest.from_dict(raw)
    assert exc.value.code == PRACTICE_SESSION_INVALID

    raw = _request(goals=[_goal("same"), _goal("same")])
    with pytest.raises(PracticeSessionError, match="duplicate goal_spec_id"):
        PracticeSessionRequest.from_dict(raw)


def test_ap1_full_goal_cycle_noop_completes_without_canonical_submission(tmp_path: Path) -> None:
    goals = [_goal("goal.a"), _goal("goal.b")]
    service, _, _, activation, inbox = _service(tmp_path, activation=_Activation(["noop", "noop"]))
    result = service.start(_request(goals=goals, actions=4))
    assert result.accepted is True
    terminal = service.wait_terminal(timeout_s=2.0)
    assert terminal["state"] == SESSION_COMPLETED
    assert terminal["reason"] == PRACTICE_SESSION_ALL_GOALS_SATISFIED
    assert terminal["action_count"] == 0
    assert terminal["no_op_count"] == 2
    assert activation.activate_calls == 2
    assert inbox.calls == []


def test_ap1_one_action_uses_normal_saved_blueprint_inbox_then_budget_terminal(tmp_path: Path) -> None:
    service, _, _, _, inbox = _service(tmp_path)
    result = service.start(_request(actions=1))
    assert result.accepted is True
    terminal = service.wait_terminal(timeout_s=2.0)
    assert terminal["state"] == SESSION_COMPLETED
    assert terminal["reason"] == PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED
    assert terminal["action_count"] == 1
    assert len(inbox.calls) == 1
    submitted = inbox.calls[0]
    assert Path(submitted.project_path).name.endswith("goal.move.blueprint_v2.json")
    assert submitted.run.execution_mode == "live_auto"
    assert submitted.run.operator_confirmed_real_input is True
    assert submitted.run.emergency_stop_armed is True
    assert submitted.run.human_takeover_priority is True
    assert submitted.run.source_surface == "resident_supervised_autonomous_practice"


def test_ap1_permission_is_revalidated_immediately_before_canonical_submission(tmp_path: Path) -> None:
    # start preflight=1, action gate=2, actual SA1 capability=3, final pre-submit=4
    permission = _Permission(reject_on_call=4)
    service, _, _, _, inbox = _service(tmp_path, permission=permission)
    assert service.start(_request(actions=1)).accepted is True
    terminal = service.wait_terminal(timeout_s=2.0)
    assert terminal["state"] == SESSION_FAILED
    assert terminal["reason"].startswith(PRACTICE_SESSION_PERMISSION_REJECTED)
    assert len(permission.calls) >= 4
    assert inbox.calls == []


def test_ap1_pinned_binding_generation_change_fails_closed_before_action(tmp_path: Path) -> None:
    host = _Host(generation_sequence=[1, 2])
    service, _, _, _, inbox = _service(tmp_path, host=host)
    assert service.start(_request(actions=1)).accepted is True
    terminal = service.wait_terminal(timeout_s=2.0)
    assert terminal["state"] == SESSION_FAILED
    assert terminal["reason"] == PRACTICE_SESSION_BINDING_GENERATION_CHANGED
    assert inbox.calls == []


def test_ap1_human_takeover_cancels_active_canonical_run_and_terminalizes(tmp_path: Path) -> None:
    service, _, host, _, inbox = _service(tmp_path, hold_active=True)
    start = service.start(_request(actions=2))
    assert start.accepted is True
    session_id = start.session["session_id"]
    assert inbox.submitted.wait(timeout=2.0)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not service.status()["current_run_id"]:
        time.sleep(0.01)
    assert service.status()["current_run_id"]
    service.takeover(session_id=session_id)
    terminal = service.wait_terminal(timeout_s=2.0)
    assert terminal["state"] == SESSION_TAKEN_OVER
    assert terminal["reason"] == PRACTICE_SESSION_HUMAN_TAKEOVER
    assert any(command == "cancel" for _, command, _ in host.commands)
    assert host.active_run_id == ""



def test_ap1_pause_cancels_inflight_run_and_resume_starts_fresh_action(tmp_path: Path) -> None:
    service, _, host, _, inbox = _service(tmp_path, hold_active=True)
    start = service.start(_request(actions=2, failures=1))
    assert start.accepted is True
    session_id = start.session["session_id"]
    assert inbox.submitted.wait(timeout=2.0)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not service.status()["current_run_id"]:
        time.sleep(0.01)
    first_run_id = service.status()["current_run_id"]
    assert first_run_id

    paused = service.pause(session_id=session_id)
    assert paused["pause_requested"] is True
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        status = service.status()
        if status["state"] == "PAUSED" and not status["current_run_id"]:
            break
        time.sleep(0.01)
    assert service.status()["state"] == "PAUSED"
    assert any(run_id == first_run_id and command == "cancel" for run_id, command, _ in host.commands)

    inbox.hold_active = False
    service.resume(session_id=session_id)
    terminal = service.wait_terminal(timeout_s=2.0)
    assert terminal["state"] == SESSION_COMPLETED
    assert terminal["reason"] == PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED
    assert terminal["action_count"] == 2
    assert len(inbox.calls) == 2
    assert inbox.calls[0].run.requested_run_id != inbox.calls[1].run.requested_run_id


def test_ap1_failure_budget_zero_terminalizes_first_planning_failure(tmp_path: Path) -> None:
    class _FailActivation(_Activation):
        def activate(self, **kwargs: Any) -> Any:
            self.activate_calls += 1
            return SimpleNamespace(activated=False, reason="NO_APPLICABLE_COMPOSITION", proposal={})

    service, _, _, _, inbox = _service(tmp_path, activation=_FailActivation())
    assert service.start(_request(actions=3, failures=0)).accepted is True
    terminal = service.wait_terminal(timeout_s=2.0)
    assert terminal["state"] == SESSION_FAILED
    assert terminal["reason"] == "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED"
    assert terminal["failure_count"] == 1
    assert inbox.calls == []

def test_ap1_local_control_classifies_only_status_readonly_and_routes_mutations(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []

    class _Practice:
        def status(self) -> dict[str, Any]:
            calls.append(("status", "")); return {"available": True, "state": "IDLE"}
        def start(self, request: Any) -> Any:
            calls.append(("start", request.permission_profile_id)); return SimpleNamespace(to_dict=lambda: {"accepted": True, "session": {"session_id": "s1"}})
        def pause(self, *, session_id: str) -> dict[str, Any]: calls.append(("pause", session_id)); return {"session_id": session_id}
        def resume(self, *, session_id: str) -> dict[str, Any]: calls.append(("resume", session_id)); return {"session_id": session_id}
        def takeover(self, *, session_id: str) -> dict[str, Any]: calls.append(("takeover", session_id)); return {"session_id": session_id}
        def cancel(self, *, session_id: str) -> dict[str, Any]: calls.append(("cancel", session_id)); return {"session_id": session_id}
        def emergency_stop(self, *, session_id: str) -> dict[str, Any]: calls.append(("emergency", session_id)); return {"session_id": session_id}

    host = SimpleNamespace()
    inbox = SimpleNamespace()
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        practice_session_service=_Practice(),
    )
    assert CONTROL_PRACTICE_SESSION_STATUS in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    for op in (CONTROL_PRACTICE_SESSION_START, CONTROL_PRACTICE_SESSION_PAUSE, CONTROL_PRACTICE_SESSION_RESUME, CONTROL_PRACTICE_SESSION_TAKEOVER, CONTROL_PRACTICE_SESSION_CANCEL, CONTROL_PRACTICE_SESSION_EMERGENCY_STOP):
        assert op not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert server._dispatch(CONTROL_PRACTICE_SESSION_STATUS, {})["state"] == "IDLE"
    assert server._dispatch(CONTROL_PRACTICE_SESSION_START, {"request": _request()})["accepted"] is True
    for op in (CONTROL_PRACTICE_SESSION_PAUSE, CONTROL_PRACTICE_SESSION_RESUME, CONTROL_PRACTICE_SESSION_TAKEOVER, CONTROL_PRACTICE_SESSION_CANCEL, CONTROL_PRACTICE_SESSION_EMERGENCY_STOP):
        server._dispatch(op, {"session_id": "s1"})
    assert [name for name, _ in calls] == ["status", "start", "pause", "resume", "takeover", "cancel", "emergency"]


def test_ap1_desktop_shell_is_typed_remote_control_surface_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    class _Client:
        timeout_s = 0.35
        def request(self, operation: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
            calls.append((operation, dict(payload or {})))
            return {"ok": True, "reason": "CONTROL_OK", "result": {"ok": True}}
    controller = KoyoriDesktopShellController(state_dir=tmp_path)
    monkeypatch.setattr(controller, "_client", lambda: _Client())
    controller.practice_session_status()
    controller.start_practice_session(request=_request())
    controller.pause_practice_session(session_id="s1")
    controller.resume_practice_session(session_id="s1")
    controller.takeover_practice_session(session_id="s1")
    controller.cancel_practice_session(session_id="s1")
    controller.emergency_stop_practice_session(session_id="s1")
    assert [name for name, _ in calls] == [
        CONTROL_PRACTICE_SESSION_STATUS,
        CONTROL_PRACTICE_SESSION_START,
        CONTROL_PRACTICE_SESSION_PAUSE,
        CONTROL_PRACTICE_SESSION_RESUME,
        CONTROL_PRACTICE_SESSION_TAKEOVER,
        CONTROL_PRACTICE_SESSION_CANCEL,
        CONTROL_PRACTICE_SESSION_EMERGENCY_STOP,
    ]


def test_ap1_source_has_no_second_runner_runtimeplan_or_direct_input_authority() -> None:
    root = Path(__file__).resolve().parents[1]
    path = root / "automation_studio" / "supervised_autonomous_practice.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom): imported.append(node.module or "")
        elif isinstance(node, ast.Import): imported.extend(alias.name for alias in node.names)
    assert not any(name.endswith("runtime_plan.runner") or ".runtime_plan.runner" in name for name in imported)
    assert not any("input_ownership" in name.lower() or "supervised_desktop_io" in name.lower() for name in imported)
    source = path.read_text(encoding="utf-8")
    assert "ResidentRunSavedBlueprintRequest" in source
    assert "self._inbox.submit" in source
    assert "operator_confirmed_real_input=True" in source


def test_ap1_terminal_runner_waits_for_slower_host_reentry_within_existing_budget(
    tmp_path: Path,
) -> None:
    permission = _Permission()
    host = _Host()
    activation = _Activation()
    inbox = _DelayedCleanupInbox(host, cleanup_delay_s=2.2)
    service = SupervisedAutonomousPracticeSessionService(
        permission_service=permission,
        host=host,
        semantic_activation=activation,
        semantic_final_admission=_FinalAdmission(tmp_path),
        request_inbox=inbox,
        materialization_root=tmp_path / "practice_sessions",
        poll_interval_s=0.01,
    )

    started = time.monotonic()
    assert service.start(_request(actions=1)).accepted is True
    terminal = service.wait_terminal(timeout_s=5.0)
    elapsed = time.monotonic() - started

    assert elapsed >= 2.0
    assert terminal["state"] == SESSION_COMPLETED
    assert terminal["reason"] == PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED
    assert "CANONICAL_CLEANUP_UNCONFIRMED" not in terminal["reason"]
    assert terminal["last_postcondition_verification"]["observed"] is True
    assert host.active_run_id == ""
