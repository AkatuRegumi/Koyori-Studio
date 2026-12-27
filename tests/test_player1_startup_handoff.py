"""Focused Player-1 lifecycle tests; native input and hooks are never installed."""
import pytest
from test_random_target_moveto_acceptance import app

from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from tests.test_v4_479_0_p2s6_player1_activity_resident_materialization import _Clock, _FakeActivityBackend


def test_startup_mouse_activity_defers_handoff_instead_of_cancelling():
    clock, backend, cancelled = _Clock(1000), _FakeActivityBackend(), []
    activity = Player1PhysicalActivityService(backend=backend, now_ms=clock,
        quiet_period_ms=750, on_physical_activity=cancelled.append)
    activity.start()
    try:
        clock.advance(172)
        backend.emit_physical("mouse")
        assert cancelled == []
        assert activity.snapshot().state == "ACTIVE"
        assert activity.takeover_requested() is True
        assert not activity.arm_takeover()
        clock.advance(749)
        assert not activity.arm_takeover()
        clock.advance(1)
        assert activity.arm_takeover()
    finally:
        activity.close()


@pytest.mark.parametrize("kind", ["mouse", "keyboard"])
def test_new_physical_activity_after_idle_handoff_cancels_immediately(kind):
    clock, backend, cancelled = _Clock(1000), _FakeActivityBackend(), []
    source = Player1PhysicalActivityService(backend=backend, now_ms=clock,
        quiet_period_ms=750, on_physical_activity=cancelled.append)
    source.start()
    clock.advance(750)
    assert source.arm_takeover()
    backend.emit_injected(kind)
    assert cancelled == []
    backend.emit_physical(kind)  # Same timestamp as arm is retained, not ignored.
    assert cancelled == [kind]
    source.close()
    before = source.diagnostics()
    backend.emit_physical(kind)  # Already-queued callback after unsubscribe.
    backend.emit_injected(kind)
    assert source.diagnostics() == before
    assert cancelled == [kind]


@pytest.mark.parametrize("age,state", [(100, "ACTIVE"), (1000, "IDLE")])
def test_queued_pre_handoff_event_keeps_activity_but_has_no_new_cancel_authority(age, state):
    clock, backend, cancelled = _Clock(1000), _FakeActivityBackend(), []
    source = Player1PhysicalActivityService(backend=backend, now_ms=clock,
        quiet_period_ms=750, on_physical_activity=cancelled.append)
    source.start()
    clock.advance(750)
    assert source.arm_takeover()
    clock.advance(10)
    backend.physical("mouse", event_age_ms=age, message=0x0202, native_time_ms=1234)
    assert cancelled == []
    assert source.snapshot().state == state
    assert source.takeover_requested() is (state == "ACTIVE")
    assert source.diagnostics()["last_physical_event"]["phase"] == "startup_handoff"
    source.close()


@pytest.mark.parametrize("kind,flags", [("keyboard", 0x10), ("keyboard", 0x02), ("mouse", 1), ("mouse", 2)])
def test_windows_hook_routes_injected_flags_without_physical_takeover(kind, flags):
    from automation_studio.player1_physical_activity import _WindowsLowLevelPhysicalInputBackend
    backend = _WindowsLowLevelPhysicalInputBackend()
    physical, injected = [], []
    backend._physical_callback = lambda *a, **kw: physical.append((a, kw))
    backend._injected_callback = injected.append
    backend._dispatch_activity(kind, 0x0200, flags, 50, lambda: 60)
    assert injected == [kind] and physical == []


def test_windows_message_time_retains_unsigned_wrap_for_event_ownership():
    from automation_studio.player1_physical_activity import _WindowsLowLevelPhysicalInputBackend
    backend = _WindowsLowLevelPhysicalInputBackend()
    observed = []
    backend._physical_callback = lambda *a, **kw: observed.append(kw)
    backend._dispatch_activity("mouse", 0x0200, 0, 0xfffffff0, lambda: 0x10)
    assert observed == [{"event_age_ms": 32, "message": 0x0200, "native_time_ms": 0xfffffff0}]


def _application(tmp_path, monkeypatch, *, takeover=None, startup_command=None):
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
    from automation_studio.services import input_service as input_module
    from tests.test_s6_1a_input_release_truth_reproduction import (
        _isolated_native_service, _write_atomic_blueprint, _lease, _validator_for, _WindowService,
    )
    inputs, native_events = _isolated_native_service(monkeypatch, "bound_foreground_sendinput_scancode", "none")
    sources, events = [], []

    class Source(Player1PhysicalActivityService):
        def start(self):
            super().start()
            # Launch gesture tail is observed before execution handoff, for both runs.
            events[-1].emit_physical("mouse")
            if startup_command:
                owner.command("startup-command", startup_command, reason="focused explicit startup command")
            if len(events) > 1:
                events[-2].emit_physical("mouse")  # Old source is already closed.
            return self.snapshot()

    def factory(**kw):
        backend = _FakeActivityBackend()
        events.append(backend)
        source = Source(backend=backend, quiet_period_ms=10, **kw)
        sources.append(source)
        return source

    original = input_module._windows_sendinput_scancode_event

    def native_port(key, *, key_up):
        result = original(key, key_up=key_up)  # Existing fixture replaces the OS port.
        if not key_up and takeover:
            if takeover == "injected":
                events[-1].emit_injected("mouse")
                events[-1].emit_injected("keyboard")
            else:
                events[-1].emit_physical(takeover)
        return result

    monkeypatch.setattr(input_module, "_windows_sendinput_scancode_event", native_port)
    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(
        lambda _: RuntimeServiceBundle(input_service=inputs, input_window_service=_WindowService())))
    lease = _lease()
    owner = CanonicalApplicationRunService(window_target_lease_provider=lambda _: lease,
        window_target_lease_validator=_validator_for(lease), player1_physical_activity_factory=factory)
    path = _write_atomic_blueprint(tmp_path / "focused.blueprint_v2.json", "bound_foreground_sendinput_scancode")
    return owner, path, sources, events, native_events


@pytest.mark.parametrize("takeover", [None, "injected"])
def test_same_qt_run_button_can_start_twice_without_launch_gesture_cancelling(app, tmp_path, monkeypatch, takeover):
    from automation_studio.ui_qt.widgets.runtime_command_island import RuntimeCommandIsland
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, APPLICATION_MODE_APPROVED_REAL_INPUT
    owner, path, sources, backends, native = _application(tmp_path, monkeypatch, takeover=takeover)
    island, outcomes = RuntimeCommandIsland(), []

    def run_once():
        outcomes.append(owner.run(CanonicalApplicationRunRequest(path,
            execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT, operator_confirmed_real_input=True,
            source_surface="qt_product_run", skip_wait=True)))

    island.run_requested.connect(run_once)
    try:
        island.run_button.click()  # Qt signal test only: no OS mouse/keyboard input.
        island.run_button.click()
        assert len(outcomes) == 2
        assert len({o.run_id for o in outcomes}) == 2
        assert native == [False, True, False, True]
        for outcome, source, backend in zip(outcomes, sources, backends):
            assert outcome.receipt.ok and outcome.result.visited
            assert not outcome.result.run_control["cancel_requested"]
            assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
            diag = outcome.service_diagnostics["player1_physical_activity"]
            assert diag["closed"] and not diag["takeover_armed"]
            assert backend.closed
        assert not owner.application_safety_snapshot()["quarantined"]
        assert owner._physical_hid_input_ownership.clean
    finally:
        island.close()


@pytest.mark.parametrize("kind", ["mouse", "keyboard"])
def test_human_takeover_during_canonical_execution_still_cancels_and_releases(tmp_path, monkeypatch, kind):
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, APPLICATION_MODE_APPROVED_REAL_INPUT
    owner, path, sources, backends, native = _application(tmp_path, monkeypatch, takeover=kind)
    outcome = owner.run(CanonicalApplicationRunRequest(path, execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        operator_confirmed_real_input=True, skip_wait=True))
    assert outcome.receipt.run_state == "cancelled"
    assert native == [False, True]
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert owner._physical_hid_input_ownership.clean and backends[0].closed
    assert any(e["detail"] == "PLAYER1_PHYSICAL_INPUT_TAKEOVER:" + kind for e in outcome.result.control_events)


@pytest.mark.parametrize("command", ["cancel", "stop"])
def test_explicit_startup_command_interrupts_quiet_handoff_without_input(tmp_path, monkeypatch, command):
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, APPLICATION_MODE_APPROVED_REAL_INPUT
    owner, path, sources, backends, native = _application(tmp_path, monkeypatch, startup_command=command)
    outcome = owner.run(CanonicalApplicationRunRequest(path, requested_run_id="startup-command",
        execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT, operator_confirmed_real_input=True))
    assert outcome.receipt.run_state in {"cancelled", "stopped"}
    assert outcome.result.visited == [] and native == []
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert owner._physical_hid_input_ownership.clean and backends[0].closed
