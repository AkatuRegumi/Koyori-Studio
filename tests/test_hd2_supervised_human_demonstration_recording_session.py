from __future__ import annotations

from pathlib import Path
import time

import pytest

from automation_studio.human_demonstration_episode_evidence import HumanDemonstrationEpisodeEvidenceStore
from automation_studio.human_demonstration_recording_session import (
    HumanDemonstrationRecordingError,
    HumanDemonstrationRecordingSessionService,
)
from automation_studio.resident_local_control import (
    CONTROL_HUMAN_DEMONSTRATION_ABORT,
    CONTROL_HUMAN_DEMONSTRATION_BEGIN,
    CONTROL_HUMAN_DEMONSTRATION_END,
    CONTROL_HUMAN_DEMONSTRATION_STATUS,
    ResidentLocalControlServer,
)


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
            "schema": "fake_hd2_observer",
            "available": True,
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
            "observation_session_id": f"hd2.scene.session.{self.count}",
            "observed_at_ms": 1000 + self.count,
            "scene_state": {
                "fresh": True,
                "observation_id": f"scene.hd2.{self.count}",
                "facts": {"counter": self.count},
            },
        }


def _service(tmp_path: Path):
    observer = _FakeObserver()
    provider = _SceneProvider()
    service = HumanDemonstrationRecordingSessionService(
        evidence_store=HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence"),
        fresh_scene_provider=provider,
        input_observer_factory=lambda: observer,
    )
    return service, observer, provider


def test_hd2_explicit_begin_records_bound_raw_input_and_commits_one_hd1_episode(tmp_path: Path) -> None:
    service, observer, provider = _service(tmp_path)
    status = service.begin(
        episode_id="episode.hd2.1",
        session_id="session.hd2.1",
        environment_ref="environment.demo",
        window_binding_ref="window.binding.demo",
        target_hwnd=4242,
        scene_sample_interval_ms=1000,
    )
    assert status["active"] is True
    assert status["explicitly_armed"] is True
    assert observer.active is True
    assert observer.target_hwnd == 4242
    assert provider.count == 1

    observer.emit(device="keyboard", action="key_down", control="VK_E")
    observer.emit(device="keyboard", action="key_up", control="VK_E")
    observer.emit(device="mouse", action="mouse_down", control="left", x=120, y=80, coordinate_space="bound_client")
    observer.emit(device="mouse", action="mouse_up", control="left", x=120, y=80, coordinate_space="bound_client")

    result = service.end()
    assert result["ok"] is True
    assert result["committed"] is True
    assert result["input_observation_disarmed_before_after_scene"] is True
    assert result["segmentation_performed"] is False
    assert result["capability_induction_performed"] is False
    assert result["registry_mutated"] is False
    assert result["runtime_plan_constructed"] is False
    assert result["runner_invoked"] is False
    assert result["input_dispatched"] is False
    assert provider.count == 2
    episode = result["episode"]
    assert [x["control"] for x in episode["input_events"][:2]] == ["VK_E", "VK_E"]
    assert episode["scene_anchors"][0]["phase"] == "before"
    assert episode["scene_anchors"][-1]["phase"] == "after"


def test_hd2_manual_orchestration_control_chord_is_excluded_before_episode_commit(tmp_path: Path) -> None:
    service, observer, _provider = _service(tmp_path)
    service.begin(
        episode_id="episode.hd2.manual.control-boundary",
        session_id="session.hd2.manual.control-boundary",
        environment_ref="resident.learning.manual",
        window_binding_ref="window.binding.demo",
        target_hwnd=4242,
        suppress_manual_completion_control_suffix=True,
    )
    observer.emit(device="keyboard", action="key_down", control="VK_P")
    observer.emit(device="keyboard", action="key_up", control="VK_P")
    for control in ("VK_CONTROL", "VK_MENU", "VK_SHIFT", "VK_F10"):
        observer.emit(device="keyboard", action="key_down", control=control)

    result = service.end()
    assert [event["control"] for event in result["episode"]["input_events"]] == ["VK_P", "VK_P"]
    assert [event["sequence"] for event in result["episode"]["input_events"]] == [0, 1]
    assert result["manual_completion_control_suffix_exclusion_enabled"] is True
    assert result["manual_completion_control_event_count_excluded"] == 4
    assert result["manual_completion_control_original_sequences_excluded"] == [2, 3, 4, 5]


def test_hd2_reserved_completion_chord_alone_is_not_human_demonstration_input(tmp_path: Path) -> None:
    service, observer, _provider = _service(tmp_path)
    service.begin(
        episode_id="episode.hd2.manual.control-only",
        session_id="session.hd2.manual.control-only",
        environment_ref="resident.learning.manual",
        window_binding_ref="window.binding.demo",
        target_hwnd=4242,
        suppress_manual_completion_control_suffix=True,
    )
    for control in ("VK_CONTROL", "VK_MENU", "VK_SHIFT", "VK_F10"):
        observer.emit(device="keyboard", action="key_down", control=control)
    with pytest.raises(HumanDemonstrationRecordingError, match="NO_HUMAN_INPUT_OBSERVED_AFTER_CONTROL_INPUT_EXCLUSION"):
        service.end()
    assert HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence").snapshot().repository_revision == 0


def test_hd2_periodic_during_scene_sampling_uses_existing_fresh_scene_provider(tmp_path: Path) -> None:
    service, observer, provider = _service(tmp_path)
    service.begin(
        episode_id="episode.hd2.during",
        session_id="session.hd2.during",
        environment_ref="environment.demo",
        window_binding_ref="window.binding.demo",
        target_hwnd=4242,
        scene_sample_interval_ms=250,
    )
    observer.emit(device="keyboard", action="key_down", control="VK_SPACE")
    observer.emit(device="keyboard", action="key_up", control="VK_SPACE")
    time.sleep(0.32)
    result = service.end()
    phases = [x["phase"] for x in result["episode"]["scene_anchors"]]
    assert phases[0] == "before"
    assert "during" in phases
    assert phases[-1] == "after"
    assert provider.count >= 3


def test_hd2_abort_discards_episode_and_disarms_observer(tmp_path: Path) -> None:
    service, observer, _provider = _service(tmp_path)
    service.begin(
        episode_id="episode.hd2.abort",
        session_id="session.hd2.abort",
        environment_ref="environment.demo",
        window_binding_ref="window.binding.demo",
        target_hwnd=4242,
    )
    observer.emit(device="keyboard", action="key_down", control="VK_A")
    result = service.abort(reason="user_cancelled")
    assert result["aborted"] is True
    assert result["committed"] is False
    assert observer.active is False
    assert service.status()["active"] is False
    assert HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence").snapshot().repository_revision == 0


def test_hd2_requires_explicit_target_and_single_active_session(tmp_path: Path) -> None:
    service, _observer, _provider = _service(tmp_path)
    with pytest.raises(HumanDemonstrationRecordingError, match="TARGET_HWND_REQUIRED"):
        service.begin(
            episode_id="episode.bad",
            session_id="session.bad",
            environment_ref="environment.demo",
            window_binding_ref="window.binding.demo",
            target_hwnd=0,
        )
    service.begin(
        episode_id="episode.good",
        session_id="session.good",
        environment_ref="environment.demo",
        window_binding_ref="window.binding.demo",
        target_hwnd=99,
    )
    with pytest.raises(HumanDemonstrationRecordingError, match="ALREADY_ACTIVE"):
        service.begin(
            episode_id="episode.second",
            session_id="session.second",
            environment_ref="environment.demo",
            window_binding_ref="window.binding.demo",
            target_hwnd=99,
        )
    service.abort()


def test_hd2_refuses_to_commit_without_human_input(tmp_path: Path) -> None:
    service, observer, _provider = _service(tmp_path)
    service.begin(
        episode_id="episode.empty",
        session_id="session.empty",
        environment_ref="environment.demo",
        window_binding_ref="window.binding.demo",
        target_hwnd=99,
    )
    with pytest.raises(HumanDemonstrationRecordingError, match="NO_HUMAN_INPUT_OBSERVED"):
        service.end()
    assert observer.active is False
    assert HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence").snapshot().repository_revision == 0


def test_hd2_repository_revision_is_pinned_at_begin_and_conflict_fails_closed(tmp_path: Path) -> None:
    service, observer, provider = _service(tmp_path)
    store = HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence")
    service.begin(
        episode_id="episode.pin",
        session_id="session.pin",
        environment_ref="environment.demo",
        window_binding_ref="window.binding.demo",
        target_hwnd=99,
    )
    observer.emit(device="keyboard", action="key_down", control="VK_A")
    observer.emit(device="keyboard", action="key_up", control="VK_A")

    # A separate writer commits while the recording is in flight.
    from automation_studio.human_demonstration_episode_evidence import build_human_demonstration_episode, make_scene_anchor
    before = make_scene_anchor(sequence=0, offset_ms=0, phase="before", scene_state_id="external.before", scene_state={"fresh": True})
    after = make_scene_anchor(sequence=1, offset_ms=1, phase="after", scene_state_id="external.after", scene_state={"fresh": True})
    external = build_human_demonstration_episode(
        episode_id="episode.external",
        session_id="session.external",
        source_kind="manual_import",
        started_at_ms=1000,
        ended_at_ms=1001,
        environment_ref="environment.demo",
        window_binding_ref="window.binding.demo",
        input_events=[{"sequence": 0, "offset_ms": 0, "device": "keyboard", "action": "key_down", "control": "VK_X"}],
        scene_anchors=[before, after],
    )
    store.append(external, expected_repository_revision=0)
    with pytest.raises(Exception, match="REVISION_CONFLICT"):
        service.end()
    assert provider.count >= 2


class _FakeHost:
    pass


class _FakeInbox:
    pass


def test_hd2_resident_local_control_exposes_only_explicit_begin_status_end_abort(tmp_path: Path) -> None:
    service, observer, _provider = _service(tmp_path)
    server = ResidentLocalControlServer(
        _FakeHost(),
        _FakeInbox(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _r: None,
        started_at_ms=1,
        human_demonstration_recording=service,
    )
    begun = server._dispatch(
        CONTROL_HUMAN_DEMONSTRATION_BEGIN,
        {
            "episode_id": "episode.control",
            "session_id": "session.control",
            "environment_ref": "environment.demo",
            "window_binding_ref": "window.binding.demo",
            "target_hwnd": 77,
        },
    )
    assert begun["active"] is True
    assert server._dispatch(CONTROL_HUMAN_DEMONSTRATION_STATUS, {})["active"] is True
    observer.emit(device="keyboard", action="key_down", control="VK_E")
    observer.emit(device="keyboard", action="key_up", control="VK_E")
    ended = server._dispatch(CONTROL_HUMAN_DEMONSTRATION_END, {})
    assert ended["committed"] is True
    assert ended["input_dispatched"] is False

    server._dispatch(
        CONTROL_HUMAN_DEMONSTRATION_BEGIN,
        {
            "episode_id": "episode.control.abort",
            "session_id": "session.control.abort",
            "environment_ref": "environment.demo",
            "window_binding_ref": "window.binding.demo",
            "target_hwnd": 77,
        },
    )
    aborted = server._dispatch(CONTROL_HUMAN_DEMONSTRATION_ABORT, {"reason": "done"})
    assert aborted["committed"] is False


def test_hd2_control_payload_cannot_supply_scenestate_or_capability_truth(tmp_path: Path) -> None:
    service, _observer, _provider = _service(tmp_path)
    server = ResidentLocalControlServer(
        _FakeHost(), _FakeInbox(), state_dir=tmp_path / "resident", request_process_stop=lambda _r: None,
        started_at_ms=1, human_demonstration_recording=service,
    )
    with pytest.raises(ValueError):
        server._dispatch(
            CONTROL_HUMAN_DEMONSTRATION_BEGIN,
            {
                "episode_id": "episode.bad.control",
                "session_id": "session.bad.control",
                "environment_ref": "environment.demo",
                "window_binding_ref": "window.binding.demo",
                "target_hwnd": 77,
                "scene_state": {"fresh": True},
            },
        )


def test_hd2_windows_observer_is_bound_filtered_human_only_and_has_no_dispatch_authority() -> None:
    source = Path("automation_studio/human_demonstration_recording_session.py").read_text(encoding="utf-8")
    assert "SetWindowsHookExW" in source
    assert "GetForegroundWindow" in source
    assert "LLKHF_INJECTED" in source
    assert "LLMHF_INJECTED" in source
    assert "ScreenToClient" in source
    assert "SendInput" not in source
    assert "pyautogui" not in source
    assert "pynput" not in source
    assert "clipboard" in source.lower()
    assert "character_translation" in source


def test_hd2_has_no_runner_registry_blueprint_or_induction_authority() -> None:
    source = Path("automation_studio/human_demonstration_recording_session.py").read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "CanonicalApplicationRunService",
        "LearnedCapabilityRegistry",
        "BehaviorPromotionService",
        "semantic_composition_planner",
        "from automation_studio.capability_induction",
    )
    for token in forbidden:
        assert token not in source
    assert "Raw human input remains evidence, not\ncapability truth." in source


def test_hd2_product_process_wires_existing_resident_fresh_scene_authority_and_default_hd1_store() -> None:
    source = Path("automation_studio/resident_product_process.py").read_text(encoding="utf-8")
    control = Path("automation_studio/resident_local_control.py").read_text(encoding="utf-8")
    assert "HumanDemonstrationEpisodeEvidenceStore()" in source
    assert "fresh_scene_provider=self._host.observe_environment_fresh_once" in source
    assert "HumanDemonstrationRecordingSessionService(" in source
    assert "human_demonstration_recording=self._human_demonstration_recording" in source
    assert "CONTROL_HUMAN_DEMONSTRATION_BEGIN" in control
    assert "CONTROL_HUMAN_DEMONSTRATION_END" in control
