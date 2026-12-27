from __future__ import annotations

from pathlib import Path
import time

import pytest

from automation_studio.human_demonstration_episode_evidence import HumanDemonstrationEpisodeEvidenceStore
from automation_studio.human_demonstration_recording_session import (
    HumanDemonstrationRecordingError,
    HumanDemonstrationRecordingSessionService,
)
from automation_studio.learning_session_provenance import (
    AMBIENT_REASON_FOREGROUND_APPLICATION_EXCLUDED,
    AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED,
    AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED,
    AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET,
    LEARNING_MODE_AUTONOMOUS_AMBIENT,
    LEARNING_MODE_MANUAL_SUPERVISED,
    LEARNING_PURPOSE_PRODUCT,
    LEARNING_PURPOSE_VALIDATION,
    LEARNING_STATE_ACTIVE,
    LEARNING_STATE_ARMED_PAUSED,
    LearningSessionError,
    LearningSessionPolicy,
    LearningSessionService,
    LearningTargetIdentity,
    MANUAL_REASON_TARGET_FOREGROUND,
    MANUAL_REASON_TARGET_NOT_FOREGROUND,
)
from automation_studio.resident_local_control import (
    CONTROL_LEARNING_AMBIENT_BEGIN,
    CONTROL_LEARNING_MANUAL_BEGIN,
    CONTROL_LEARNING_STATUS,
    CONTROL_LEARNING_STOP,
    ResidentLocalControlServer,
)


class _MutableForeground:
    def __init__(self, *, hwnd: int = 4242, pid: int = 77, exe: str = r"C:\\Games\\demo.exe", title: str = "Demo") -> None:
        self.current = {
            "hwnd": hwnd,
            "process_id": pid,
            "process_executable": exe,
            "title": title,
        }
        self.target = dict(self.current)

    def set(self, *, hwnd: int, pid: int, exe: str, title: str = "") -> None:
        self.current = {
            "hwnd": hwnd,
            "process_id": pid,
            "process_executable": exe,
            "title": title,
        }

    def snapshot(self, *, refresh: bool = True):
        return {"current": dict(self.current), "target": dict(self.target)}

    def __call__(self):
        return self.snapshot(refresh=True)


class _IdleProbe:
    def __init__(self, value: int | None) -> None:
        self.value = value

    def __call__(self) -> int | None:
        return self.value


class _FakeObserver:
    def __init__(self) -> None:
        self.active = False
        self.target_hwnd = 0
        self.callback = None
        self.observed_count = 0

    def start(self, *, target_hwnd: int, callback) -> None:
        self.active = True
        self.target_hwnd = int(target_hwnd)
        self.callback = callback

    def emit(self, **payload) -> None:
        assert self.active and self.callback is not None
        payload.setdefault("monotonic_ns", time.monotonic_ns())
        self.callback(payload)
        self.observed_count += 1

    def stop(self, *, timeout_s: float = 2.0) -> None:
        self.active = False

    def status(self):
        return {
            "active": self.active,
            "target_hwnd": self.target_hwnd,
            "observed_count": self.observed_count,
            "input_dispatch_authority": False,
        }


class _SceneProvider:
    def __init__(self) -> None:
        self.count = 0

    def __call__(self):
        self.count += 1
        return {
            "ok": True,
            "reason": "fresh",
            "observation_session_id": f"ls1.scene.{self.count}",
            "observed_at_ms": 1000 + self.count,
            "scene_state": {
                "fresh": True,
                "observation_id": f"scene.ls1.{self.count}",
                "facts": {"counter": self.count},
            },
        }


def _manual_service(foreground: _MutableForeground, *, purpose: str = LEARNING_PURPOSE_PRODUCT) -> LearningSessionService:
    service = LearningSessionService(foreground_provider=foreground)
    service.begin_manual(
        session_id="learning.manual.1",
        target=LearningTargetIdentity(
            hwnd=4242,
            process_id=77,
            process_executable=r"C:\\Games\\demo.exe",
            window_binding_ref="window.demo",
        ),
        demonstration_intent="teach opening inventory",
        purpose=purpose,
    )
    return service


def test_manual_learning_uses_exact_foreground_identity_and_alt_tab_pause_resume() -> None:
    foreground = _MutableForeground()
    service = _manual_service(foreground)

    active = service.status(refresh=True)
    assert active["state"] == LEARNING_STATE_ACTIVE
    assert active["eligibility"]["reason"] == MANUAL_REASON_TARGET_FOREGROUND
    assert active["eligibility"]["evidence_acceptance_allowed"] is True

    # Same title is irrelevant: a different HWND/process is not the bound target.
    foreground.set(hwnd=9001, pid=88, exe=r"C:\\Chat\\chat.exe", title="Demo")
    paused = service.status(refresh=True)
    assert paused["state"] == LEARNING_STATE_ARMED_PAUSED
    assert paused["eligibility"]["reason"] == MANUAL_REASON_TARGET_NOT_FOREGROUND
    assert paused["eligibility"]["evidence_acceptance_allowed"] is False

    foreground.set(hwnd=4242, pid=77, exe=r"c:\\games\\DEMO.EXE", title="Anything")
    resumed = service.status(refresh=True)
    assert resumed["state"] == LEARNING_STATE_ACTIVE
    assert resumed["eligibility"]["evidence_acceptance_allowed"] is True
    transitions = resumed["transition_trace"]
    assert [item["to_state"] for item in transitions][-3:] == [
        LEARNING_STATE_ACTIVE,
        LEARNING_STATE_ARMED_PAUSED,
        LEARNING_STATE_ACTIVE,
    ]


def test_manual_learning_provenance_preserves_human_intent_without_turning_it_into_truth() -> None:
    service = _manual_service(_MutableForeground())
    provenance = service.provenance()
    assert provenance["mode"] == LEARNING_MODE_MANUAL_SUPERVISED
    assert provenance["demonstration_intent"] == "teach opening inventory"
    assert provenance["human_declared_demonstration_intent"] is True
    assert provenance["human_declared_demonstration_intent_is_semantic_truth"] is False
    assert provenance["semantic_review_eligible"] is True
    assert provenance["manual_target_title_matching"] is False
    assert provenance["manual_automatic_rebind"] is False
    assert provenance["correlation_ref"].startswith("learning-session:learning.manual.1:")


def test_validation_harness_provenance_is_not_product_semantic_review_eligible() -> None:
    service = _manual_service(_MutableForeground(), purpose=LEARNING_PURPOSE_VALIDATION)
    provenance = service.provenance()
    assert provenance["purpose"] == LEARNING_PURPOSE_VALIDATION
    assert provenance["semantic_review_eligible"] is False
    assert provenance["validation_or_test_only"] is True


def test_manual_policy_cannot_disable_foreground_pause_resume_guards() -> None:
    with pytest.raises(LearningSessionError, match="MANUAL_FOREGROUND_GATE_REQUIRED"):
        LearningSessionPolicy(
            policy_id="bad",
            mode=LEARNING_MODE_MANUAL_SUPERVISED,
            require_target_foreground=False,
        )


def test_ambient_learning_requires_idle_threshold_and_explicit_current_application_allowlist() -> None:
    foreground = _MutableForeground(exe=r"C:\\Games\\demo.exe")
    idle = _IdleProbe(30_000)
    service = LearningSessionService(foreground_provider=foreground, idle_probe=idle)
    service.begin_ambient(
        session_id="learning.ambient.1",
        allowed_process_executables=[r"C:\\Games\\demo.exe"],
        idle_threshold_ms=120_000,
    )
    waiting = service.status(refresh=True)
    assert waiting["mode"] == LEARNING_MODE_AUTONOMOUS_AMBIENT
    assert waiting["state"] == LEARNING_STATE_ARMED_PAUSED
    assert waiting["eligibility"]["reason"] == AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET

    idle.value = 180_000
    active = service.status(refresh=True)
    assert active["state"] == LEARNING_STATE_ACTIVE
    assert active["eligibility"]["reason"] == AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED
    assert active["eligibility"]["evidence_acceptance_allowed"] is True

    foreground.set(hwnd=555, pid=99, exe=r"C:\\Chat\\chat.exe")
    blocked = service.status(refresh=True)
    assert blocked["state"] == LEARNING_STATE_ARMED_PAUSED
    assert blocked["eligibility"]["reason"] == AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED


def test_ambient_explicit_exclusion_wins_even_if_application_is_allowlisted() -> None:
    foreground = _MutableForeground(exe=r"C:\\Games\\demo.exe")
    idle = _IdleProbe(600_000)
    service = LearningSessionService(foreground_provider=foreground, idle_probe=idle)
    service.begin_ambient(
        session_id="learning.ambient.excluded",
        allowed_process_executables=[r"C:\\Games\\demo.exe"],
        excluded_process_executables=[r"C:\\Games\\demo.exe"],
        idle_threshold_ms=120_000,
    )
    status = service.status(refresh=True)
    assert status["eligibility"]["reason"] == AMBIENT_REASON_FOREGROUND_APPLICATION_EXCLUDED
    assert status["eligibility"]["evidence_acceptance_allowed"] is False


def test_ambient_requires_nonempty_allowlist_and_never_claims_launch_or_input_authority() -> None:
    service = LearningSessionService(foreground_provider=_MutableForeground(), idle_probe=_IdleProbe(999_999))
    with pytest.raises(LearningSessionError, match="AMBIENT_ALLOWLIST_REQUIRED"):
        service.begin_ambient(session_id="bad.ambient", allowed_process_executables=[])

    service.begin_ambient(
        session_id="good.ambient",
        allowed_process_executables=[r"C:\\Games\\demo.exe"],
        idle_threshold_ms=120_000,
    )
    provenance = service.provenance()
    assert provenance["ambient_automatic_application_launch"] is False
    assert provenance["ambient_automatic_input_dispatch"] is False
    assert provenance["runner_authority"] is False
    assert provenance["capture_authority"] is False


def test_hd2_manual_learning_gate_suppresses_alt_tab_input_and_scene_sampling_and_binds_provenance(tmp_path: Path) -> None:
    foreground = _MutableForeground()
    learning = _manual_service(foreground)
    observer = _FakeObserver()
    scene = _SceneProvider()
    recording = HumanDemonstrationRecordingSessionService(
        evidence_store=HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence"),
        fresh_scene_provider=scene,
        input_observer_factory=lambda: observer,
        learning_session_service=learning,
    )
    recording.begin(
        episode_id="episode.ls1.manual",
        session_id="recording.ls1.manual",
        environment_ref="environment.demo",
        window_binding_ref="window.demo",
        target_hwnd=4242,
        scene_sample_interval_ms=250,
    )

    observer.emit(device="keyboard", action="key_down", control="VK_A")
    foreground.set(hwnd=9001, pid=88, exe=r"C:\\Chat\\chat.exe")
    observer.emit(device="keyboard", action="key_down", control="VK_X")
    time.sleep(0.29)
    foreground.set(hwnd=4242, pid=77, exe=r"C:\\Games\\demo.exe")
    observer.emit(device="keyboard", action="key_down", control="VK_B")

    result = recording.end()
    controls = [item["control"] for item in result["episode"]["input_events"]]
    assert controls == ["VK_A", "VK_B"]
    assert result["learning_session_gate_bound"] is True
    assert result["learning_gate_suppressed_input_event_count"] == 1
    assert result["learning_gate_suppressed_scene_sample_count"] >= 1
    provenance = result["learning_session_provenance"]
    assert provenance["mode"] == LEARNING_MODE_MANUAL_SUPERVISED
    assert provenance["correlation_ref"] in result["episode"]["correlation_refs"]
    assert result["input_dispatched"] is False


def test_hd2_refuses_to_start_bound_recording_while_manual_learning_target_is_not_foreground(tmp_path: Path) -> None:
    foreground = _MutableForeground(hwnd=9001, pid=88, exe=r"C:\\Chat\\chat.exe")
    # Bind a different target while the chat window is foreground.
    learning = LearningSessionService(foreground_provider=foreground)
    learning.begin_manual(
        session_id="learning.manual.paused",
        target=LearningTargetIdentity(hwnd=4242, process_id=77, process_executable=r"C:\\Games\\demo.exe"),
    )
    recording = HumanDemonstrationRecordingSessionService(
        evidence_store=HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence"),
        fresh_scene_provider=_SceneProvider(),
        input_observer_factory=_FakeObserver,
        learning_session_service=learning,
    )
    with pytest.raises(HumanDemonstrationRecordingError, match="LEARNING_SESSION_NOT_ELIGIBLE_AT_BEGIN"):
        recording.begin(
            episode_id="episode.paused",
            session_id="recording.paused",
            environment_ref="environment.demo",
            window_binding_ref="window.demo",
            target_hwnd=4242,
        )


class _FakeHost:
    pass


class _FakeInbox:
    pass


def test_resident_control_exposes_typed_learning_mode_operations_without_runtime_authority(tmp_path: Path) -> None:
    foreground = _MutableForeground()
    idle = _IdleProbe(999_999)
    learning = LearningSessionService(foreground_provider=foreground, idle_probe=idle)
    server = ResidentLocalControlServer(
        _FakeHost(),
        _FakeInbox(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        foreground_context_service=foreground,
        learning_session_service=learning,
    )

    manual = server._dispatch(
        CONTROL_LEARNING_MANUAL_BEGIN,
        {
            "session_id": "manual.control",
            "target_hwnd": 4242,
            "demonstration_intent": "teach inventory",
        },
    )
    assert manual["armed"] is True
    assert manual["state"] == LEARNING_STATE_ACTIVE
    assert manual["provenance"]["target_window_identity"]["process_id"] == 77
    assert server._dispatch(CONTROL_LEARNING_STATUS, {})["state"] == LEARNING_STATE_ACTIVE
    assert server._dispatch(CONTROL_LEARNING_STOP, {"reason": "switch_mode"})["stopped"] is True

    ambient = server._dispatch(
        CONTROL_LEARNING_AMBIENT_BEGIN,
        {
            "session_id": "ambient.control",
            "allowed_process_executables": [r"C:\\Games\\demo.exe"],
            "idle_threshold_ms": 120_000,
        },
    )
    assert ambient["mode"] == LEARNING_MODE_AUTONOMOUS_AMBIENT
    assert ambient["state"] == LEARNING_STATE_ACTIVE
    assert ambient["capture_authority"] is False
    assert ambient["input_dispatch_authority"] is False
    assert ambient["runner_authority"] is False


def test_ls1_source_guard_has_no_second_runtime_capture_or_input_implementation() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "learning_session_provenance.py").read_text(encoding="utf-8")
    forbidden_imports = (
        "from automation_studio.runtime_plan",
        "import automation_studio.runtime_plan",
        "from automation_studio.input_ownership",
        "from automation_studio.wgc_window_capture",
        "from automation_studio.mss_window_capture",
        "from automation_studio.capture_backend_product",
    )
    for token in forbidden_imports:
        assert token not in source
    assert "GetLastInputInfo" in source
    assert "SetWindowsHookEx" not in source
    assert "SendInput" not in source


def test_ambient_application_allowlist_accepts_explicit_basename_against_real_full_process_path() -> None:
    foreground = _MutableForeground(exe=r"C:\\Games\\Example\\game.exe")
    service = LearningSessionService(foreground_provider=foreground, idle_probe=_IdleProbe(70_000))
    service.begin_ambient(
        session_id="ambient.basename",
        allowed_process_executables=["game.exe"],
        idle_threshold_ms=60_000,
    )
    status = service.status(refresh=True)
    assert status["state"] == LEARNING_STATE_ACTIVE
    assert status["eligibility"]["reason"] == AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED


def test_ambient_application_scope_keeps_path_rules_exact_and_basename_exclusions_precise() -> None:
    foreground = _MutableForeground(exe=r"C:\\Games\\Example\\game.exe")
    service = LearningSessionService(foreground_provider=foreground, idle_probe=_IdleProbe(70_000))
    service.begin_ambient(
        session_id="ambient.path.exact",
        allowed_process_executables=[r"D:\\Other\\game.exe", "game.exe"],
        excluded_process_executables=["helper.exe"],
        idle_threshold_ms=60_000,
    )
    assert service.status(refresh=True)["state"] == LEARNING_STATE_ACTIVE
    service.stop(reason="switch")
    service.begin_ambient(
        session_id="ambient.basename.excluded",
        allowed_process_executables=["game.exe"],
        excluded_process_executables=["game.exe"],
        idle_threshold_ms=60_000,
    )
    status = service.status(refresh=True)
    assert status["state"] == LEARNING_STATE_ARMED_PAUSED
    assert status["eligibility"]["reason"] == AMBIENT_REASON_FOREGROUND_APPLICATION_EXCLUDED
