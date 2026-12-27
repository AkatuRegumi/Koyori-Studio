"""Real Controller/IO/OutputTransport, with all desktop primitives replaced.

No test in this module imports a real keyboard controller or emits OS input.
"""
from types import SimpleNamespace
import sys

import pytest

from automation_studio.controller_product import SupervisedSemanticPulseDriver
from automation_studio.game_control_profile import (
    SemanticControlAction, default_wasd_game_control_profile,
)
from automation_studio.services import input_service as inputs
from automation_studio.supervised_desktop_io import SupervisedDesktopIOError
from test_supervised_desktop_foreground_backend_contract_hotfix import _runtime, _window
from test_continuous_navigation_product import (
    ProductFixture, trials, configured_movement, controller,
)
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import _request


@pytest.fixture
def isolated_dispatch(monkeypatch):
    clock = [10.0]
    events = []
    config = dict(activation_delay=.219, initialization_delay=0., native_delay=0.,
                  activation_ok=True, foreground_ok=True, after_activation=None,
                  after_sleep=None, release_failures=0)

    def advance(seconds):
        clock[0] += seconds

    class Keyboard:
        def __init__(self):
            advance(config['initialization_delay'])
            config['initialization_delay'] = 0.  # One cold dependency initialization.

        def press(self, key):
            events.append(('key_down', key, clock[0]))
            advance(config['native_delay'])

        def release(self, key):
            if config['release_failures']:
                config['release_failures'] -= 1
                raise RuntimeError('isolated release failure')
            events.append(('key_up', key, clock[0]))

    # Do not import pynput at all: this replaces dependency discovery and issue.
    monkeypatch.setitem(sys.modules, 'pynput', SimpleNamespace(
        keyboard=SimpleNamespace(Controller=Keyboard)))
    monkeypatch.setattr(inputs, '_pynput_dependency_available', lambda: True)
    monkeypatch.setattr(inputs, '_pynput_key_object', lambda key, _: key)
    monkeypatch.setattr(inputs.time, 'monotonic', lambda: clock[0])

    def activate(hwnd, *, metadata, **kwargs):
        advance(config['activation_delay'])
        metadata['foreground_activation'] = {'hwnd': hwnd, 'ok': config['activation_ok']}
        if config['after_activation']:
            config['after_activation']()
        return config['activation_ok'], '' if config['activation_ok'] else 'isolated activation denied'

    monkeypatch.setattr(inputs, '_activate_foreground_window_bounded', activate)
    monkeypatch.setattr(inputs, '_exact_foreground_preissue_check',
                        lambda *a, **kw: (config['foreground_ok'], 'isolated foreground changed'))
    service = inputs.InputService()
    runtime = _runtime(backend='bound_foreground_pynput', service=service,
                       resolved_window=_window(4242))
    # A release to an already-prepared target needs no activation delay.
    original_execute = service.execute

    def execute(request):
        delay = config['activation_delay']
        if request.action == 'key_up':
            config['activation_delay'] = 0.
        try:
            return original_execute(request)
        finally:
            config['activation_delay'] = delay

    monkeypatch.setattr(service, 'execute', execute)

    def sleep(seconds):
        advance(seconds)
        if config['after_sleep']:
            config['after_sleep']()

    driver = SupervisedSemanticPulseDriver(profile=default_wasd_game_control_profile(),
        supervised_runtime=runtime, plan=None, owner='isolated-pulse',
        monotonic_fn=lambda: clock[0], sleep_fn=sleep)
    driver.bind_scene_issue_guard(lambda _: {'ok': True, 'admitted': True})
    return driver, runtime, service, clock, config, events, advance


@pytest.mark.parametrize("semantic", ("attack", "jump"))
def test_standalone_nonmovement_pulse_uses_exact_profile_binding(isolated_dispatch, semantic):
    from automation_studio.game_control_profile import ControlBinding, GameControlProfile

    driver, _, _, _, _, physical_events, _ = isolated_dispatch
    driver.profile = GameControlProfile(profile_id="standalone", bindings=(
        ControlBinding(semantic, "keyboard", "f8", action_mode="press", release_policy="after_press"),
    ))
    recorded = []
    driver._dispatch = lambda operation, **kwargs: recorded.append(
        (operation, kwargs["key"], kwargs["semantic"].value)
    ) or True

    assert driver.pulse(SemanticControlAction.parse(semantic), 70)
    assert recorded == [("key_press", "f8", semantic)]
    assert physical_events == []


@pytest.mark.parametrize('hwnd,action,key,delay', [
    (4242, SemanticControlAction.MOVE_RIGHT, 'd', .219),
    (8751, SemanticControlAction.MOVE_LEFT, 'a', .160),
])
def test_foreground_preparation_does_not_consume_the_70ms_hold(
        isolated_dispatch, hwnd, action, key, delay):
    driver, runtime, _, _, config, events, _ = isolated_dispatch
    runtime.resolved_window = _window(hwnd)
    config['activation_delay'] = delay
    assert driver.pulse(action, 70), driver.receipts
    assert [e[:2] for e in events] == [('key_down', key), ('key_up', key)]
    assert events[1][2] - events[0][2] == pytest.approx(.070)
    timing = driver.receipts[0]['pulse_timing']
    assert timing['preparation_elapsed_ms'] == pytest.approx(delay*1000)
    assert not timing['deadline_renewed'] and runtime.ownership.clean


def test_already_foreground_still_prepares_keyboard_before_hold(isolated_dispatch):
    driver, _, _, _, config, events, _ = isolated_dispatch
    config.update(activation_delay=0., initialization_delay=.150)
    assert driver.pulse(SemanticControlAction.MOVE_RIGHT, 70), driver.receipts
    assert events[0][2] == pytest.approx(10.150)
    assert events[-1][2] - events[0][2] == pytest.approx(.070)


@pytest.mark.parametrize('case', ['activation_failure', 'too_slow', 'foreground_lost',
                                  'emergency', 'cancel', 'task_cancel', 'run_deadline',
                                  'lease_changed', 'stale_scene'])
def test_preparation_rejects_without_any_key_down(isolated_dispatch, monkeypatch, case):
    driver, runtime, _, _, config, events, _ = isolated_dispatch
    if case == 'activation_failure':
        config['activation_ok'] = False
    elif case == 'too_slow':
        config['activation_delay'] = 1.1
    elif case == 'foreground_lost':
        config['foreground_ok'] = False
    elif case in {'emergency', 'cancel'}:
        signal = [False]
        setattr(runtime, 'emergency_stop_requested' if case == 'emergency' else 'cancel_requested',
                lambda: signal[0])
        config['after_activation'] = lambda: signal.__setitem__(0, True)
    elif case == 'task_cancel':
        token = SimpleNamespace(requested=False, wait=lambda _: False)
        driver.bind_task_cancellation(token)
        config['after_activation'] = lambda: setattr(token, 'requested', True)
    elif case == 'run_deadline':
        config['after_activation'] = lambda: setattr(runtime, 'deadline_ms', 0)
    elif case == 'lease_changed':
        original = runtime._current_bound_window
        invalid = [False]
        config['after_activation'] = lambda: invalid.__setitem__(0, True)

        def current():
            if invalid[0]:
                raise SupervisedDesktopIOError('ISOLATED_LEASE_REVOKED')
            return original()

        monkeypatch.setattr(runtime, '_current_bound_window', current)
    else:
        driver.bind_scene_issue_guard(lambda _: {'admitted': False, 'reason': 'SCENE_NOT_CURRENT'})
    assert not driver.pulse(SemanticControlAction.MOVE_RIGHT, 70)
    assert not any(e[0] == 'key_down' for e in events)
    assert runtime.ownership.clean
    if case == 'too_slow':
        assert 'CONTINUOUS_PULSE_PREPARATION_DEADLINE_EXPIRED' in driver.receipts[0]['dispatch_detail']


def test_scoped_input_preflight_cannot_start_or_renew_physical_hold(isolated_dispatch):
    driver, _, service, _, _, events, _ = isolated_dispatch
    service._dispatch_validator = lambda *a: {'ok': True, 'admitted': True}
    assert driver.pulse(SemanticControlAction.MOVE_RIGHT, 70), driver.receipts
    assert events[0][2] == pytest.approx(10.219)
    assert events[-1][2] - events[0][2] == pytest.approx(.070)


def test_slow_final_scene_check_still_expires_without_issue(isolated_dispatch):
    driver, runtime, _, _, _, events, advance = isolated_dispatch

    def slow(_):
        advance(.080)
        return {'admitted': True}

    driver.bind_scene_issue_guard(slow)
    assert not driver.pulse(SemanticControlAction.MOVE_RIGHT, 70)
    assert not any(e[0] == 'key_down' for e in events)
    assert 'CONTINUOUS_PULSE_DEADLINE_EXPIRED' in driver.receipts[0]['dispatch_detail']
    assert runtime.ownership.clean


def test_repeated_backend_gate_cannot_renew_an_expired_hold(isolated_dispatch, monkeypatch):
    driver, runtime, _, _, _, events, advance = isolated_dispatch
    original = inputs._run_dispatch_final_admission

    def repeated(request, metadata, **kwargs):
        first = original(request, metadata, **kwargs)
        if request.action == 'key_down' and first is None:
            advance(.080)
            return original(request, metadata, **kwargs)
        return first

    monkeypatch.setattr(inputs, '_run_dispatch_final_admission', repeated)
    assert not driver.pulse(SemanticControlAction.MOVE_RIGHT, 70)
    assert not any(e[0] == 'key_down' for e in events)
    assert 'CONTINUOUS_PULSE_DEADLINE_EXPIRED' in driver.receipts[0]['dispatch_detail']
    assert runtime.ownership.clean


def test_preparation_hook_is_not_a_serialized_input_permission():
    import json
    request = inputs.InputRequest(action='key_down', dispatch_final_admission=lambda _: {},
                                  dispatch_preparation_completed=lambda _: {})
    payload = request.to_dict()
    assert 'dispatch_final_admission' not in payload
    assert 'dispatch_preparation_completed' not in payload
    json.dumps(payload)


@pytest.mark.parametrize('case', ['slow', 'cancel'])
def test_outer_scoped_admission_cannot_issue_after_deadline_or_cancel(isolated_dispatch, case):
    driver, runtime, service, _, _, events, advance = isolated_dispatch
    cancelled = [False]
    runtime.cancel_requested = lambda: cancelled[0]
    calls = [0]

    def outer(*_):
        calls[0] += 1
        if calls[0] == 2:  # Backend issue check, after the early preflight.
            if case == 'slow':
                advance(.080)
            else:
                cancelled[0] = True
        return {'ok': True, 'admitted': True}

    service._dispatch_validator = outer
    assert not driver.pulse(SemanticControlAction.MOVE_RIGHT, 70)
    assert not any(e[0] == 'key_down' for e in events)
    assert runtime.ownership.clean


def test_slow_native_call_cannot_append_a_fresh_70ms_hold(isolated_dispatch):
    driver, runtime, _, _, config, events, _ = isolated_dispatch
    config['native_delay'] = .140
    assert driver.pulse(SemanticControlAction.MOVE_RIGHT, 70)
    assert events[-1][2] - events[0][2] == pytest.approx(.140)
    assert driver.receipts[0]['pulse_timing']['hold_wait_budget_exhausted']
    assert runtime.ownership.clean


@pytest.mark.parametrize('case', ['cancel', 'release_failure'])
def test_hold_cancellation_and_failed_key_up_still_cleanup(isolated_dispatch, case):
    driver, runtime, _, _, config, events, _ = isolated_dispatch
    if case == 'cancel':
        signal = [False]
        runtime.cancel_requested = lambda: signal[0]
        config['after_sleep'] = lambda: signal.__setitem__(0, True)
    else:
        config['release_failures'] = 1
    assert not driver.pulse(SemanticControlAction.MOVE_RIGHT, 70)
    assert events[0][0] == 'key_down' and events[-1][0] == 'key_up'
    assert runtime.ownership.clean and driver._pulse_deadline is None


@pytest.mark.parametrize('player,target', [(300, 700), (700, 300)])
def test_saved_blueprint_unique_runner_accepts_bounded_first_dispatch_preparation(
        trials, player, target):
    import time
    service = ProductFixture()
    service.world.player_x, service.world.target_x = player, target
    first = [True]

    def prepare(request):
        if request.action == 'key_down' and first[0]:
            first[0] = False
            time.sleep(.120)

    service.input_service.mutate = prepare
    outcome = service.run(_request(configured_movement(trials), run_id='bounded-first-preparation'))
    assert outcome.receipt.ok, controller(outcome)
    assert controller(outcome)['reason'] == 'continuous_move_to_arrived'
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
