from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any, Mapping

from automation_studio.learning_session_provenance import (
    LEARNING_PURPOSE_VALIDATION,
    LearningSessionService,
    LearningTargetIdentity,
)
from automation_studio.resident_learning_orchestration import (
    AmbientLearningObservationRepository,
    ResidentLearningOrchestrationService,
)
from automation_studio.resident_local_control import (
    CONTROL_LEARNING_MANUAL_BEGIN,
    CONTROL_LEARNING_STATUS,
    CONTROL_LEARNING_STOP,
    ResidentLocalControlServer,
)


class _Clock:
    def __init__(self, value: int = 1_000_000) -> None:
        self.value = value

    def __call__(self) -> int:
        return int(self.value)

    def advance(self, delta_ms: int) -> None:
        self.value += int(delta_ms)


class _Idle:
    def __init__(self, value: int | None) -> None:
        self.value = value

    def __call__(self) -> int | None:
        return self.value


class _Foreground:
    def __init__(self, *, hwnd: int = 4242, pid: int = 77, exe: str = r"C:\Games\demo.exe", title: str = "Demo") -> None:
        self.set(hwnd=hwnd, pid=pid, exe=exe, title=title)

    def set(self, *, hwnd: int, pid: int, exe: str, title: str = "") -> None:
        self.current = {
            "hwnd": int(hwnd),
            "process_id": int(pid),
            "process_executable": str(exe),
            "title": str(title),
        }

    def __call__(self) -> dict[str, Any]:
        return {"current": dict(self.current)}

    def snapshot(self, *, refresh: bool = True) -> dict[str, Any]:
        return self()


class _FakeRecording:
    def __init__(self) -> None:
        self.active = False
        self.begin_calls: list[dict[str, Any]] = []
        self.end_calls = 0
        self.abort_calls: list[str] = []
        self.input_event_count = 2

    def begin(self, **kwargs: Any) -> dict[str, Any]:
        assert not self.active
        self.active = True
        self.begin_calls.append(dict(kwargs))
        return {"active": True, "session_id": kwargs["session_id"], "episode_id": kwargs["episode_id"]}

    def status(self) -> dict[str, Any]:
        return {
            "active": bool(self.active),
            "input_event_count": int(self.input_event_count if self.active else 0),
            "scene_anchor_count": 2 if self.active else 0,
        }

    def end(self, *, timeout_s: float = 2.0) -> dict[str, Any]:
        assert self.active
        self.end_calls += 1
        self.active = False
        return {"ok": True, "committed": True, "input_dispatched": False}

    def abort(self, *, reason: str, timeout_s: float = 2.0) -> dict[str, Any]:
        was_active = self.active
        self.active = False
        self.abort_calls.append(str(reason))
        return {"ok": True, "aborted": was_active, "committed": False, "reason": reason}


class _AmbientProvider:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls = 0

    def __call__(self) -> dict[str, Any]:
        self.calls += 1
        payload = f"ambient-{self.calls}".encode("utf-8")
        path = self.root / f"ephemeral-{self.calls}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        digest = sha256(payload).hexdigest()
        return {
            "ok": True,
            "reason": "READY",
            "scene_state": {
                "fresh": True,
                "observation_id": f"scene.{self.calls}",
                "frame_id": f"frame.{self.calls}",
                "observed_at_ms": 1_000 + self.calls,
            },
            "artifacts": [
                {
                    "path": str(path),
                    "sha256": digest,
                    "mime_type": "image/png",
                    "width": 10,
                    "height": 10,
                    "byte_size": len(payload),
                    "role": "foreground_window",
                    "source_frame_manifest": {"frame_id": f"frame.{self.calls}"},
                }
            ],
            "single_detached_source_frame": True,
            "second_capture_producer": False,
            "execution_authority": False,
            "input_authority": False,
        }


def _manual_learning(foreground: _Foreground, clock: _Clock) -> LearningSessionService:
    learning = LearningSessionService(foreground_provider=foreground, now_ms=clock)
    learning.begin_manual(
        session_id="learning.manual.product.1",
        target=LearningTargetIdentity(
            hwnd=4242,
            process_id=77,
            process_executable=r"C:\Games\demo.exe",
            window_binding_ref="window.demo.exact",
        ),
        demonstration_intent="teach inventory",
    )
    return learning


def _orchestrator(
    tmp_path: Path,
    *,
    learning: LearningSessionService,
    foreground: _Foreground,
    clock: _Clock,
    recording: _FakeRecording | None = None,
    provider: _AmbientProvider | None = None,
) -> tuple[ResidentLearningOrchestrationService, _FakeRecording, _AmbientProvider]:
    recording = recording or _FakeRecording()
    provider = provider or _AmbientProvider(tmp_path / "ephemeral")
    service = ResidentLearningOrchestrationService(
        learning_session_service=learning,
        human_demonstration_recording=recording,
        ambient_evidence_provider=provider,
        foreground_provider=foreground,
        ambient_repository=AmbientLearningObservationRepository(tmp_path / "ambient-repo"),
        now_ms=clock,
        poll_interval_ms=50,
        ambient_sample_interval_ms=500,
        manual_scene_sample_interval_ms=250,
    )
    return service, recording, provider


def test_manual_orchestration_autostarts_existing_hd2_once_and_alt_tab_only_pauses_gate(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground()
    learning = _manual_learning(foreground, clock)
    service, recording, _provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)

    service.reconcile_once()
    assert recording.active is True
    assert len(recording.begin_calls) == 1
    begin = recording.begin_calls[0]
    assert begin["target_hwnd"] == 4242
    assert begin["window_binding_ref"] == "window.demo.exact"
    assert begin["record_visual_evidence"] is True
    assert begin["scene_sample_interval_ms"] == 250
    assert begin["suppress_manual_completion_control_suffix"] is True

    foreground.set(hwnd=9001, pid=88, exe=r"C:\Chat\chat.exe", title="Demo")
    service.reconcile_once()
    status = service.status()
    assert recording.active is True
    assert len(recording.begin_calls) == 1
    assert status["last_reason"] == "MANUAL_RECORDING_HELD_PAUSED_BY_LS1_GATE"
    assert status["learning_session"]["eligibility"]["evidence_acceptance_allowed"] is False

    foreground.set(hwnd=4242, pid=77, exe=r"C:\Games\demo.exe", title="Changed title")
    service.reconcile_once()
    assert recording.active is True
    assert len(recording.begin_calls) == 1
    assert service.status()["last_reason"] == "MANUAL_EXISTING_HD2_RECORDING_ACTIVE"


def test_manual_orchestration_waits_for_exact_bound_target_before_starting(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground(hwnd=9001, pid=88, exe=r"C:\Chat\chat.exe")
    learning = LearningSessionService(foreground_provider=foreground, now_ms=clock)
    learning.begin_manual(
        session_id="learning.manual.wait",
        target=LearningTargetIdentity(hwnd=4242, process_id=77, process_executable=r"C:\Games\demo.exe"),
    )
    service, recording, _provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)
    service.reconcile_once()
    assert recording.active is False
    assert recording.begin_calls == []
    assert service.status()["last_reason"] == "MANUAL_WAITING_FOR_EXACT_TARGET_FOREGROUND"

    foreground.set(hwnd=4242, pid=77, exe=r"C:\Games\demo.exe")
    service.reconcile_once()
    assert recording.active is True
    assert len(recording.begin_calls) == 1



def test_manual_orchestration_recovers_if_its_owned_recording_ended_externally(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground()
    learning = _manual_learning(foreground, clock)
    service, recording, _provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)
    service.reconcile_once()
    assert len(recording.begin_calls) == 1
    recording.active = False
    clock.advance(100)
    service.reconcile_once()
    assert recording.active is True
    assert len(recording.begin_calls) == 2
    assert service.status()["manual_recording_start_count"] == 2


def test_manual_terminal_stop_fences_reconcile_restart_race(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground()
    learning = _manual_learning(foreground, clock)
    service, recording, _provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)
    service.reconcile_once()
    assert len(recording.begin_calls) == 1

    def end_with_concurrent_reconcile(*, timeout_s: float = 2.0) -> dict[str, Any]:
        assert recording.active
        recording.end_calls += 1
        recording.active = False
        # Deterministically reproduce the production stop window: HD2 is already
        # ended while LS1 still reports the manual learning session as ACTIVE.
        service.reconcile_once()
        return {"ok": True, "committed": True, "input_dispatched": False}

    recording.end = end_with_concurrent_reconcile  # type: ignore[method-assign]
    terminal = service.prepare_learning_stop(reason="done")
    assert terminal["manual_recording_terminal_action"] == "committed"
    assert recording.end_calls == 1
    assert recording.active is False
    assert len(recording.begin_calls) == 1
    assert service.status()["manual_terminal_stop_in_progress"] is True

    learning.stop(reason="done")
    service.reconcile_once()
    assert service.status()["manual_terminal_stop_in_progress"] is False
    assert len(recording.begin_calls) == 1

def test_manual_stop_commits_only_while_exact_target_is_eligible(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground()
    learning = _manual_learning(foreground, clock)
    service, recording, _provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)
    service.reconcile_once()
    terminal = service.prepare_learning_stop(reason="done")
    assert terminal["manual_recording_terminal_action"] == "committed"
    assert recording.end_calls == 1
    assert recording.abort_calls == []


def test_manual_stop_while_alt_tabbed_aborts_owned_recording_instead_of_capturing_foreign_after_scene(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground()
    learning = _manual_learning(foreground, clock)
    service, recording, _provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)
    service.reconcile_once()
    foreground.set(hwnd=9001, pid=88, exe=r"C:\Chat\chat.exe")
    terminal = service.prepare_learning_stop(reason="done")
    assert terminal["manual_recording_terminal_action"] == "aborted_out_of_scope_final_boundary_forbidden"
    assert recording.end_calls == 0
    assert recording.abort_calls == ["ls2_learning_stopped_while_manual_target_not_eligible"]


def test_ambient_orchestration_starts_durable_existing_visual_observation_only_after_idle_and_allowlist(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground()
    idle = _Idle(30_000)
    learning = LearningSessionService(foreground_provider=foreground, idle_probe=idle, now_ms=clock)
    learning.begin_ambient(
        session_id="learning.ambient.product.1",
        allowed_process_executables=[r"C:\Games\demo.exe"],
        idle_threshold_ms=60_000,
    )
    service, recording, provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)

    service.reconcile_once()
    assert provider.calls == 0
    assert recording.begin_calls == []
    assert service.status()["ambient_sample_count"] == 0

    idle.value = 90_000
    clock.advance(1_000)
    service.reconcile_once()
    status = service.status()
    assert provider.calls == 1
    assert recording.begin_calls == []
    assert status["ambient_sample_count"] == 1
    assert status["ambient_human_demonstration_claimed"] is False
    receipt = status["recent_ambient_receipts"][0]
    assert receipt["source_foreground_hwnd"] == 4242
    assert receipt["semantic_review_eligible"] is True
    assert status["ambient_repository"]["sample_count"] == 1
    assert status["ambient_repository"]["artifact_count"] == 1
    sample_files = list((tmp_path / "ambient-repo" / "samples").glob("*.json"))
    assert len(sample_files) == 1
    sample_text = sample_files[0].read_text(encoding="utf-8")
    assert '"ambient_observation_only": true' in sample_text
    assert '"second_capture_producer": false' in sample_text


def test_ambient_human_activity_or_scope_loss_pauses_new_sampling_without_starting_input_observer(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground()
    idle = _Idle(90_000)
    learning = LearningSessionService(foreground_provider=foreground, idle_probe=idle, now_ms=clock)
    learning.begin_ambient(
        session_id="learning.ambient.pause",
        allowed_process_executables=[r"C:\Games\demo.exe"],
        idle_threshold_ms=60_000,
    )
    service, recording, provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)
    service.reconcile_once()
    assert provider.calls == 1

    idle.value = 0
    clock.advance(1_000)
    service.reconcile_once()
    assert provider.calls == 1
    assert service.status()["last_reason"] == "AMBIENT_SAMPLING_PAUSED_BY_LS1_GATE"

    idle.value = 90_000
    foreground.set(hwnd=9001, pid=88, exe=r"C:\Chat\chat.exe")
    clock.advance(1_000)
    service.reconcile_once()
    assert provider.calls == 1
    assert recording.begin_calls == []


def test_ambient_validation_provenance_remains_not_semantic_review_eligible(tmp_path: Path) -> None:
    clock = _Clock()
    foreground = _Foreground()
    idle = _Idle(90_000)
    learning = LearningSessionService(foreground_provider=foreground, idle_probe=idle, now_ms=clock)
    learning.begin_ambient(
        session_id="learning.ambient.validation",
        allowed_process_executables=[r"C:\Games\demo.exe"],
        idle_threshold_ms=60_000,
        purpose=LEARNING_PURPOSE_VALIDATION,
    )
    service, _recording, _provider = _orchestrator(tmp_path, learning=learning, foreground=foreground, clock=clock)
    service.reconcile_once()
    receipt = service.status()["recent_ambient_receipts"][0]
    assert receipt["semantic_review_eligible"] is False


class _FakeHost:
    pass


class _FakeInbox:
    pass


class _FakeOrchestration:
    def __init__(self) -> None:
        self.reconcile_calls = 0
        self.prepare_calls: list[str] = []

    def reconcile_once(self) -> dict[str, Any]:
        self.reconcile_calls += 1
        return self.status()

    def status(self, *, refresh_learning: bool = False) -> dict[str, Any]:
        return {
            "schema": "resident_learning_orchestration_v0_1",
            "manual_recording_owned": False,
            "ambient_sample_count": 0,
            "second_capture_producer": False,
            "input_dispatch_authority": False,
        }

    def prepare_learning_stop(self, *, reason: str) -> dict[str, Any]:
        self.prepare_calls.append(reason)
        return {"manual_recording_terminal_action": "none"}


def test_resident_control_learning_commands_poke_and_surface_orchestration(tmp_path: Path) -> None:
    foreground = _Foreground()
    learning = LearningSessionService(foreground_provider=foreground)
    orchestration = _FakeOrchestration()
    server = ResidentLocalControlServer(
        _FakeHost(),
        _FakeInbox(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        foreground_context_service=foreground,
        learning_session_service=learning,
        learning_orchestration_service=orchestration,
    )
    result = server._dispatch(
        CONTROL_LEARNING_MANUAL_BEGIN,
        {
            "session_id": "learning.manual.control",
            "target_hwnd": 4242,
            "target_process_id": 77,
            "target_process_executable": r"C:\Games\demo.exe",
        },
    )
    assert orchestration.reconcile_calls == 1
    assert result["orchestration"]["second_capture_producer"] is False

    status = server._dispatch(CONTROL_LEARNING_STATUS, {"refresh": True})
    assert status["orchestration"]["input_dispatch_authority"] is False

    stopped = server._dispatch(CONTROL_LEARNING_STOP, {"reason": "done"})
    assert orchestration.prepare_calls == ["done"]
    assert stopped["orchestration_stop"]["manual_recording_terminal_action"] == "none"


def test_ls2_source_guard_has_no_runner_capture_input_or_model_authority_imports() -> None:
    source = Path("automation_studio/resident_learning_orchestration.py").read_text(encoding="utf-8")
    forbidden_import_fragments = (
        "runtime_plan.runner",
        "capture_backend",
        "input_backend",
        "WindowsBoundHumanInputObserver",
        "CanonicalApplicationRunService",
        "model_provider",
    )
    for fragment in forbidden_import_fragments:
        assert fragment not in source
    assert "human_demonstration_recording: Any" in source
    assert "ambient_evidence_provider" in source
    assert '"second_capture_producer": False' in source
    assert '"input_dispatch_authority": False' in source
