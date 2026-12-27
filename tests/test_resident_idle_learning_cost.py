from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from automation_studio.human_demonstration_recording_session import HumanDemonstrationRecordingSessionService
from automation_studio.learning_session_provenance import LearningSessionService, LearningTargetIdentity
from automation_studio.resident_learning_orchestration import (
    AmbientLearningObservationRepository, ResidentLearningOrchestrationService,
)


def until(predicate, seconds=2):
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline, "owner did not publish the expected transition"
        time.sleep(.005)


class Recording:
    def __init__(self):
        self.active = False
        self.begins = self.aborts = self.ends = self.full_reads = self.control_reads = 0

    def _orchestration_status(self):
        self.control_reads += 1
        return {"active": self.active}

    def status(self):
        self.full_reads += 1
        return {"active": self.active, "evidence_repository": {"read": self.full_reads}}

    def begin(self, **kwargs):
        assert not self.active
        self.begins += 1
        self.active = True
        return {"active": True}

    def abort(self, **kwargs):
        self.active = False
        self.aborts += 1
        return {"aborted": True}

    def end(self, **kwargs):
        self.active = False
        self.ends += 1
        return {"committed": True}


def setup_owner(tmp_path, hwnd=42):
    foreground = {"hwnd": hwnd, "process_id": hwnd, "process_executable": "sample.exe"}
    learning = LearningSessionService(foreground_provider=lambda: dict(foreground))
    recording = Recording()
    repo = AmbientLearningObservationRepository(tmp_path / "ambient")
    scans = []
    original = repo.diagnostics
    repo.diagnostics = lambda: scans.append(True) or original()
    owner = ResidentLearningOrchestrationService(
        learning_session_service=learning, human_demonstration_recording=recording,
        ambient_evidence_provider=lambda: pytest.fail("unarmed/manual cannot sample ambient evidence"),
        foreground_provider=lambda: dict(foreground), ambient_repository=repo, poll_interval_ms=50,
    )
    return owner, learning, recording, foreground, scans


@pytest.mark.parametrize("hwnd", [42, 717])
def test_idle_waits_for_formal_state_wake_and_armed_polling_keeps_gate_current(tmp_path, hwnd):
    owner, learning, recording, foreground, scans = setup_owner(tmp_path, hwnd)
    refreshes = []
    original = learning.status
    learning.status = lambda **kw: refreshes.append(kw) or original(**kw)
    owner.start()
    try:
        until(lambda: owner._last_reason == "LEARNING_SESSION_NOT_ARMED")
        time.sleep(.08)  # Allow the existing start poke to settle.
        before = len(refreshes)
        time.sleep(.22)
        assert len(refreshes) == before
        assert recording.full_reads == 0 and scans == []

        # Direct LS1 use, without a GUI/control-handler poke, must wake LS2.
        target = LearningTargetIdentity(hwnd=hwnd + 1, process_id=hwnd, process_executable="sample.exe")
        learning.begin_manual(session_id="manual", target=target)
        until(lambda: owner._last_reason == "MANUAL_WAITING_FOR_EXACT_TARGET_FOREGROUND")
        assert recording.begins == 0
        foreground["hwnd"] = hwnd + 1
        until(lambda: recording.begins == 1)
        assert recording.full_reads == 0 and scans == []
        foreground["hwnd"] = hwnd + 2
        until(lambda: owner._last_reason == "MANUAL_RECORDING_HELD_PAUSED_BY_LS1_GATE")
        assert not learning.current_eligibility()["evidence_acceptance_allowed"]

        learning.stop(reason="external cancel")
        until(lambda: recording.aborts == 1)
        assert recording.ends == 0 and not recording.active
        until(lambda: owner._last_reason == "LEARNING_SESSION_NOT_ARMED")
        before = len(refreshes)
        time.sleep(.2)
        assert len(refreshes) == before and not owner._manual_recording_owned
    finally:
        owner.close()
    assert not learning._orchestration_wakers


def test_public_projection_remains_live_and_reconcile_result_compatible(tmp_path):
    owner, learning, recording, foreground, scans = setup_owner(tmp_path)
    first = owner.reconcile_once()
    second = owner.status()
    assert first["schema"] == second["schema"]
    assert second["human_demonstration_recording"]["evidence_repository"]["read"] == 2
    assert len(scans) == 2
    assert second["learning_session"]["armed"] is False


def test_real_hd2_control_read_does_not_load_or_validate_stores():
    def forbidden():
        pytest.fail("private control read may not traverse durable evidence")
    recording = HumanDemonstrationRecordingSessionService(
        evidence_store=SimpleNamespace(diagnostics=forbidden), fresh_scene_provider=forbidden,
        visual_evidence_store=SimpleNamespace(diagnostics=forbidden),
    )
    assert recording._orchestration_status()["active"] is False
    with recording._lock:
        recording._active = True
        recording._session_id = "live-owned-session"
    assert recording._orchestration_status() == {
        "active": True, "session_id": "live-owned-session", "episode_id": "", "last_error": ""}


def test_concurrent_control_and_woken_worker_start_only_one_recording(tmp_path):
    owner, learning, recording, foreground, scans = setup_owner(tmp_path)
    owner.start()
    thread = None
    try:
        learning.begin_manual(session_id="parallel", target=LearningTargetIdentity(hwnd=42, process_id=42))
        thread = threading.Thread(target=owner.reconcile_once)
        thread.start()
        until(lambda: recording.begins == 1)
        thread.join(2)
        assert not thread.is_alive()
        time.sleep(.1)
        assert recording.begins == 1
        # Existing external recorder cancellation recovery must still operate.
        recording.active = False
        until(lambda: recording.begins == 2)
        terminal = owner.prepare_learning_stop()
        learning.stop()
        until(lambda: owner._last_reason == "LEARNING_SESSION_NOT_ARMED")
        assert terminal["manual_recording_terminal_action"] == "committed"
        assert recording.ends == 1 and recording.begins == 2
    finally:
        owner.close()
        if thread is not None:
            thread.join(2)


def test_arm_at_idle_wait_boundary_is_not_lost_and_close_unsubscribes(tmp_path):
    owner, learning, recording, foreground, scans = setup_owner(tmp_path)
    boundary, release = threading.Event(), threading.Event()
    original = learning._orchestration_armed
    def paused_check():
        value = original()
        if not boundary.is_set():
            boundary.set()
            assert release.wait(2)
        return value
    learning._orchestration_armed = paused_check
    owner.start()
    try:
        assert boundary.wait(2)
        learning.begin_manual(session_id="boundary", target=LearningTargetIdentity(hwnd=42, process_id=42))
        release.set()
        until(lambda: recording.begins == 1)
    finally:
        release.set()
        owner.close()
    assert not learning._orchestration_wakers
    # A closed service does not receive/revive on later LS1 notifications.
    learning.stop()
    assert not owner._thread


def test_legacy_injected_learning_adapter_retains_bounded_poll_fallback(tmp_path):
    owner, learning, recording, foreground, scans = setup_owner(tmp_path)
    reads = []
    owner._learning = SimpleNamespace(status=lambda **kw: reads.append(kw) or learning.status(**kw))
    owner.start()
    try:
        until(lambda: len(reads) >= 3)
        assert not scans and not recording.full_reads
    finally:
        owner.close()


def test_existing_hook_timing_is_bounded_content_free_and_has_no_export(monkeypatch):
    import automation_studio.player1_physical_activity as module
    profiler = SimpleNamespace(active=lambda: True)
    monkeypatch.setattr(module, 'background_work', profiler)
    backend = module._WindowsLowLevelPhysicalInputBackend()
    calls = []
    wrapped = backend._timed_callback('mouse', lambda *args: calls.append(args) or 17)
    for _ in range(1000):
        assert wrapped(0, 0, 0) == 17
    backend._note_callback_event_age('mouse', 0xfffffff0, lambda: 5)
    # Invalid future/foreign time is unknown, not a four-billion-ms stall.
    backend._note_callback_event_age('mouse', 100, lambda: 5)
    backend._note_callback_event_age('mouse', 1, lambda: (_ for _ in ()).throw(OSError()))
    diag = backend.diagnostics()['callback_timing']
    assert diag['mouse']['count'] == 1000
    assert diag['mouse']['native_event_age_count'] == 1
    assert diag['mouse']['max_native_event_age_ms'] == 21
    assert diag['mouse']['total_wall_ms'] >= diag['mouse']['max_wall_ms']
    assert diag['keyboard']['count'] == 0
    assert len(backend._callback_timings) == 2 and len(calls) == 1000
    # A diagnostic bookkeeping error cannot replace CallNext's return value.
    backend._callback_timings['mouse'] = ()
    assert wrapped(0, 0, 0) == 17


def test_hook_disabled_timing_and_callback_exception_preserve_original_path(monkeypatch):
    import automation_studio.player1_physical_activity as module
    monkeypatch.setattr(module, 'background_work', SimpleNamespace(active=lambda: False))
    backend = module._WindowsLowLevelPhysicalInputBackend()
    assert backend._timed_callback('keyboard', lambda *args: 9)(0, 0, 0) == 9
    assert backend._callback_timings['keyboard'][0] == 0
    monkeypatch.setattr(module, 'background_work', SimpleNamespace(active=lambda: True))
    def fail(*args):
        raise RuntimeError('original callback failure')
    with pytest.raises(RuntimeError, match='original callback failure'):
        backend._timed_callback('keyboard', fail)(0, 0, 0)
