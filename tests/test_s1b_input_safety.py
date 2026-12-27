"""Recording/native-port fault injection only; never sends desktop input."""
import pytest
import sys
from types import SimpleNamespace
from test_random_target_moveto_acceptance import app


@pytest.mark.parametrize("backend", ["current_foreground_pyautogui", "bound_foreground_pynput"])
@pytest.mark.parametrize("fault", ["hold", "down"])
def test_user_mode_backend_releases_after_hold_exception(monkeypatch, backend, fault):
    import automation_studio.services.input_service as inputs
    from test_current_foreground_pyautogui_broad_output import _FakePyAutoGui, _verify
    events = []
    monkeypatch.setattr(inputs, "_validated_target_process_id_for_integrity_check", lambda _: (9001, {}))
    monkeypatch.setattr(inputs, "project_process_integrity_parity", lambda _: {"status": "compatible"})
    monkeypatch.setattr(inputs, "_activate_foreground_window_bounded", lambda *a, **kw: (True, ""))
    monkeypatch.setattr(inputs, "_exact_foreground_preissue_check", lambda *a, **kw: (True, ""))
    monkeypatch.setattr(inputs, "_current_foreground_verify_only_check", _verify)
    monkeypatch.setattr(inputs, "_run_dispatch_final_admission", lambda *a: None)
    if "pynput" in backend:
        class Keyboard:
            def press(self, key):
                events.append("down")
                if fault == "down":
                    raise RuntimeError("fixture uncertain down issue")
            def release(self, key): events.append("up")
        monkeypatch.setitem(sys.modules, "pynput", SimpleNamespace(keyboard=SimpleNamespace(Controller=Keyboard)))
        monkeypatch.setattr(inputs, "_pynput_dependency_available", lambda: True)
        monkeypatch.setattr(inputs, "_pynput_key_object", lambda key, _: key)
    else:
        fake = _FakePyAutoGui()
        def key_down(key):
            events.append("down")
            if fault == "down":
                raise RuntimeError("fixture uncertain down issue")
        fake.keyDown = key_down
        fake.keyUp = lambda key: events.append("up")
        monkeypatch.setitem(sys.modules, "pyautogui", fake)

    def interrupted(_):
        raise RuntimeError("fixture interrupted key hold")

    monkeypatch.setattr(inputs.time, "sleep", interrupted)
    result = inputs.InputService().execute(inputs.InputRequest(
        action="key_press", backend=backend, key="k", duration=0.01,
        hwnd=777, safety_confirmed=True, real_input_enabled=True,
        metadata={"output_transport_settings": {"post_action_pause_ms": 0}},
    ))
    assert events == (["down"] if fault == "down" else ["down", "up"]), result.to_dict()
    assert not result.ok
    if fault == "down":
        # No accepted-DOWN receipt exists. The existing atomic owner must keep
        # issued-without-evidence UNKNOWN, not mistake this for confirmed no-input.
        assert "key_press_release" not in result.metadata
    else:
        assert result.metadata["key_press_release"]["schema"] == "key_press_release_evidence_v0_1"
        assert result.metadata["key_press_release"]["up_confirmed"]


@pytest.mark.parametrize("backend", ["bound_foreground_sendinput_scancode", "targeted_win32_message"])
def test_interrupted_hold_still_releases_once_through_canonical_product(tmp_path, monkeypatch, backend):
    from test_s6_1a_input_release_truth_reproduction import (
        _isolated_native_service, _run_canonical_partial_release,
    )
    inputs, events = _isolated_native_service(monkeypatch, backend, "hold_failure")
    execute = inputs.execute

    def with_hold(request):
        request.duration = 0.01
        return execute(request)

    monkeypatch.setattr(inputs, "execute", with_hold)
    service, request, outcome, _ = _run_canonical_partial_release(
        tmp_path, monkeypatch, backend, requested_run_id="s1b-hold-" + backend,
        input_service=inputs,
    )
    assert events == [False, True]
    assert not outcome.receipt.ok  # Interruption is still failure, even after cleanup.
    atomic = outcome.service_diagnostics["atomic_input_product"]
    assert atomic["last_input_result"]["metadata"]["key_press_release"]["up_confirmed"]
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert not service.application_safety_snapshot()["quarantined"]


@pytest.mark.parametrize("action", ["key_press", "key_down"])
def test_supervised_atomic_release_uncertainty_survives_logical_cleanup(action):
    from test_supervised_desktop_foreground_backend_contract_hotfix import (
        _ContractInputService, _success_result, _runtime, _node,
    )
    from automation_studio.services.input_service import PyAutoGuiInputBackend

    def failed_up(request):
        result = _success_result(request, foreground_activated=False)
        result.ok = False
        result.error = "fixture key_up failure" if action == "key_press" else "fixture failed after entering key_down"
        if action == "key_press":
            result.metadata["key_press_release"] = {
                "state": "release_uncertain", "down_accepted": True, "up_confirmed": False,
            }
        else:
            result.metadata["output_dispatch_lifecycle"] = {"issued_at_monotonic": 1.0}
        return result

    inputs = _ContractInputService(spec=PyAutoGuiInputBackend().spec(), result_factory=failed_up)
    runtime = _runtime(backend="foreground_pyautogui", service=inputs)
    result = runtime.execute(_node(action, key="k"), None)
    assert not result.ok
    runtime.close()
    assert runtime.ownership.clean  # Bookkeeping alone proves no OS release.
    assert not runtime.summary()["terminal_input_release_confirmed"]
    assert len(inputs.requests) == 1  # No input retry is invented.


class PhysicalEvents:
    supported = True

    def __init__(self, ready=True):
        self.ready = ready
        self.closed = 0

    def start(self, physical, injected):
        self.physical, self.injected = physical, injected
        return self.ready

    def close(self, **kwargs):
        self.closed += 1


def test_physical_activity_observer_ignores_injected_events():
    from automation_studio.player1_physical_activity import Player1PhysicalActivityService
    events = PhysicalEvents()
    observed = []
    source = Player1PhysicalActivityService(
        backend=events, quiet_period_ms=0, on_physical_activity=observed.append,
    )
    source.start()
    events.injected("keyboard")
    events.injected("mouse")
    assert observed == []
    events.physical("keyboard")
    events.physical("mouse")
    assert observed == ["keyboard", "mouse"]
    source.close()
    assert events.closed == 1


@pytest.mark.parametrize("takeover", [False, True])
def test_existing_host_takeover_signal_is_reused_without_starting_another_source(tmp_path, monkeypatch, takeover):
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunService, CanonicalApplicationRunRequest, APPLICATION_MODE_APPROVED_REAL_INPUT,
    )
    from test_s6_1a_input_release_truth_reproduction import (
        _isolated_native_service, _write_atomic_blueprint, _lease, _validator_for, _WindowService,
    )
    inputs, events = _isolated_native_service(monkeypatch, "bound_foreground_sendinput_scancode", "none")
    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(
        lambda _: RuntimeServiceBundle(input_service=inputs, input_window_service=_WindowService(),
                                        supervised_desktop_human_takeover_requested=lambda: takeover)))
    lease = _lease()
    def unexpected_source(**kwargs):
        pytest.fail("the host already owns a Player1 signal")
    owner = CanonicalApplicationRunService(
        window_target_lease_provider=lambda _: lease, window_target_lease_validator=_validator_for(lease),
        player1_physical_activity_factory=unexpected_source,
    )
    path = _write_atomic_blueprint(tmp_path / "reuse.blueprint_v2.json", "bound_foreground_sendinput_scancode")
    outcome = owner.run(CanonicalApplicationRunRequest(
        project_path=path, execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        operator_confirmed_real_input=True, max_steps=16, skip_wait=True,
    ))
    assert outcome.receipt.ok is (not takeover)
    assert events == ([] if takeover else [False, True])


@pytest.mark.parametrize("mode", ["dry_run", "readonly_live_perception"])
def test_non_input_application_modes_do_not_install_activity_hooks(tmp_path, mode):
    import json
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
    def unexpected_source(**kwargs):
        pytest.fail("no physical-input sensor needed in a non-input mode")
    path = tmp_path / "readonly.blueprint_v2.json"
    path.write_text(json.dumps({"schema": "blueprint_v2", "schema_version": 1, "name": "read-only fixture",
        "entry_node": "done", "nodes": [{"id": "done", "spec": "core.log", "params": {}}],
        "edges": [], "resources": [], "settings": {"dry_run": True, "real_input": False}}), encoding="utf-8")
    outcome = CanonicalApplicationRunService(player1_physical_activity_factory=unexpected_source).run(
        CanonicalApplicationRunRequest(project_path=path, execution_mode=mode))
    assert outcome.receipt.ok and outcome.result.input_results == {}


@pytest.mark.parametrize("backend", ["bound_foreground_sendinput_scancode", "targeted_win32_message"])
@pytest.mark.parametrize("case", ["normal", "startup_quiet", "physical_before", "physical_during", "injected", "unavailable"])
def test_application_player1_priority_uses_canonical_atomic_owner(tmp_path, monkeypatch, backend, case):
    import automation_studio.services.input_service as inputs_module
    from automation_studio.player1_physical_activity import Player1PhysicalActivityService
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunService, CanonicalApplicationRunRequest, APPLICATION_MODE_APPROVED_REAL_INPUT,
    )
    from test_s6_1a_input_release_truth_reproduction import (
        _isolated_native_service, _write_atomic_blueprint, _lease, _validator_for, _WindowService,
    )
    inputs, native_events = _isolated_native_service(monkeypatch, backend, "none")
    events = PhysicalEvents(ready=case != "unavailable")

    class Source(Player1PhysicalActivityService):
        def start(self):
            super().start()
            if case == "physical_before":
                events.physical("mouse")
            return self.snapshot()

    def factory(**kwargs):
        return Source(backend=events, quiet_period_ms=10 if case == "startup_quiet" else 0, **kwargs)

    def on_down():
        if case == "physical_during":
            events.physical("keyboard")
        elif case == "injected":
            events.injected("keyboard")

    if backend == "bound_foreground_sendinput_scancode":
        original = inputs_module._windows_sendinput_scancode_event
        def event(key, *, key_up):
            result = original(key, key_up=key_up)
            if not key_up:
                on_down()
            return result
        monkeypatch.setattr(inputs_module, "_windows_sendinput_scancode_event", event)
    else:
        transport = inputs._backends[backend]
        original = transport._send
        def send(*args, **kwargs):
            result = original(*args, **kwargs)
            if kwargs["message"] == inputs_module._WM_KEYDOWN:
                on_down()
            return result
        monkeypatch.setattr(transport, "_send", send)

    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(
        lambda _: RuntimeServiceBundle(input_service=inputs, input_window_service=_WindowService())))
    lease = _lease()
    app = CanonicalApplicationRunService(
        window_target_lease_provider=lambda role: lease if role == "primary" else None,
        window_target_lease_validator=_validator_for(lease),
        player1_physical_activity_factory=factory,
    )
    path = _write_atomic_blueprint(tmp_path / "body.blueprint_v2.json", backend)
    outcome = app.run(CanonicalApplicationRunRequest(
        project_path=path, execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        operator_confirmed_real_input=True, requested_run_id="s1b-priority-" + case,
        max_steps=16, skip_wait=True,
    ))
    assert outcome.unique_runner and not outcome.second_runner
    assert outcome.receipt.ok is (case in {"normal", "startup_quiet", "injected"})
    assert native_events == ([] if case in {"physical_before", "unavailable"} else [False, True])
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert events.closed == 1
    if case.startswith("physical_"):
        assert outcome.receipt.run_state == "cancelled"


@pytest.mark.parametrize("size,key", [((640, 480), "a"), ((900, 620), "w")])
@pytest.mark.parametrize("cause", ["stop", "cancel", "human"])
def test_existing_command_and_player1_event_release_a_held_key(app, tmp_path, monkeypatch, size, key, cause):
    import threading
    import automation_studio.services.input_service as inputs_module
    from automation_studio.services.input_service import InputBackend, InputService
    from automation_studio.player1_physical_activity import Player1PhysicalActivityService
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2, BlueprintV2Node, BlueprintV2Edge
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    )
    from test_random_target_moveto_acceptance import PaintedProduct, RecordingInput
    from tools.random_target_moveto_acceptance import prepare
    from tools.random_target_tracking_host import PlanarWorld

    monkeypatch.setattr(inputs_module, "_validated_target_process_id_for_integrity_check", lambda _: (9001, {}))
    monkeypatch.setattr(inputs_module, "project_process_integrity_parity", lambda _: {"status": "compatible"})
    prepared = prepare(tmp_path / "case", backend="bound_foreground_pyautogui", movement_plane="xy")
    path = prepared["movement"]["path"]
    bp = load_blueprint_v2(path)
    bp.entry_node = "down"
    resources = [n for n in bp.nodes if n.spec.startswith("resource.")]
    body_bindings = [e for e in bp.edges if e.kind == "resource" and e.dst_node == "move"
                     and e.dst_port in {"supervised_desktop_io_policy", "output_transport"}]
    bp.nodes = resources + [BlueprintV2Node("down", "input.key_down", params={"key": key}),
                BlueprintV2Node("wait", "core.wait", params={"seconds": 10.0}),
                BlueprintV2Node("up", "input.key_up", params={"key": key})]
    bp.edges = [BlueprintV2Edge("wait", "exec", "down", "success", "wait", "exec_in"),
                BlueprintV2Edge("up", "exec", "wait", "success", "up", "exec_in")]
    bp.edges.extend(BlueprintV2Edge("bind_" + target + "_" + e.dst_port, "resource",
                    e.src_node, e.src_port, target, e.dst_port)
                    for target in ("down", "up") for e in body_bindings)
    save_blueprint_v2(bp, path)
    world = PlanarWorld(rounds=1, width=size[0], height=size[1])
    product = PaintedProduct(world)
    recorder = RecordingInput(world)
    held = threading.Event()

    class RecordingBackend(InputBackend):
        name = "bound_foreground_pyautogui"
        def execute(self, request):
            result = recorder.execute(request)
            if request.action == "key_down" and result.ok:
                held.set()
            return result

    inputs = InputService()
    inputs.register_backend(RecordingBackend())
    product.input_service = inputs
    events = PhysicalEvents()
    if cause == "human":
        product._player1_physical_activity_factory = lambda **kw: Player1PhysicalActivityService(
            backend=events, quiet_period_ms=0, **kw)
    results, failures = [], []

    def execute():
        try:
            results.append(product.run(CanonicalApplicationRunRequest(
                project_path=path, requested_run_id="s1b-held-" + cause,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True, max_steps=20, run_timeout_ms=15000,
            )))
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=execute)
    thread.start()
    try:
        assert held.wait(3), failures or [(o.receipt.phase, o.receipt.error) for o in results]
        assert key in world.held
        if cause == "human":
            events.physical("keyboard")
        else:
            assert product.command("s1b-held-" + cause, cause, reason="isolated C-end command").accepted
        thread.join(3)
        assert not thread.is_alive()
    finally:
        if thread.is_alive():
            product.command("s1b-held-" + cause, "cancel", reason="test teardown")
            thread.join(3)
        product.capture_provider.close()
    assert not failures and len(results) == 1
    outcome = results[0]
    assert not outcome.receipt.ok
    assert outcome.receipt.run_state == ("stopped" if cause == "stop" else "cancelled")
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert not world.held
    assert [r.action for r in recorder.requests] == ["key_down", "key_up"]
    if cause == "human":
        assert events.closed == 1
        assert any("PLAYER1_PHYSICAL_INPUT_TAKEOVER" in e["detail"]
                   for e in outcome.result.control_events)
    else:
        assert any(e["event"] == cause + "_requested" and e["detail"] == "isolated C-end command"
                   for e in outcome.result.control_events)
