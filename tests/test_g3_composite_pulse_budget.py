"""Canonical RGB/recording runs and patched native primitives: zero OS input."""
from collections import Counter
from dataclasses import replace
import json
import time

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
)
from automation_studio.game_control_profile import SemanticControlAction as A
from automation_studio.services.input_service import InputService, InputBackend, InputResult
from tests.test_continuous_pulse_dispatch_preparation import isolated_dispatch
from tests.test_supervised_desktop_foreground_backend_contract_hotfix import _window
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_random_target_moveto_acceptance import app, PaintedProduct, RecordingInput
from tools.random_target_tracking_host import PlanarWorld


SCENES = [((640, 480), ((32, 96, 255), (255, 64, 64))),
          ((920, 620), ((220, 170, 40), (50, 210, 130)))]


@pytest.mark.parametrize('hwnd,keys,cost', [(4242, ('d', 'w'), .020), (8751, ('right', 'up'), .023)])
@pytest.mark.parametrize('pulse_ms', [31, 70])
def test_shared_deadline_never_extends_for_second_key_and_cleans_partial_issue(
        isolated_dispatch, hwnd, keys, cost, pulse_ms):
    driver, runtime, _, _, config, events, advance = isolated_dispatch
    runtime.policy = replace(runtime.policy, max_action_burst=4)
    runtime.rate_tokens = 4.
    runtime.resolved_window = _window(hwnd)
    driver.profile = replace(driver.profile, bindings=tuple(
        replace(b, binding={A.MOVE_RIGHT: keys[0], A.MOVE_UP: keys[1]}.get(b.semantic_action, b.binding))
        for b in driver.profile.bindings))
    config['activation_delay'] = 0.
    def guard(_):
        if driver._pulse_preparation_deadline is None:
            advance(cost)
        return dict(ok=True, admitted=True)
    driver.bind_scene_issue_guard(guard)
    ok = driver.pulse_actions((A.MOVE_RIGHT, A.MOVE_UP), pulse_ms)
    downs = [r for r in driver.receipts if r['phase'] == 'key_down']
    assert len(downs) == 2
    assert downs[0]['pulse_timing']['deadline_monotonic'] == downs[1]['pulse_timing']['deadline_monotonic']
    assert all(not r['pulse_timing']['deadline_renewed'] for r in downs)
    assert all(not r['os_atomic_group'] for r in driver.receipts)
    if pulse_ms == 31:
        assert not ok
        assert downs[0]['ok'] and not downs[1]['ok']
        assert 'CONTINUOUS_PULSE_DEADLINE_EXPIRED' in downs[1]['dispatch_detail']
        assert [key for op, key, _ in events if op == 'key_down'] == [keys[0]]
    else:
        assert ok
        assert all(r['ok'] for r in downs)
        assert [key for op, key, _ in events if op == 'key_down'] == list(keys)
    assert {key for op, key, _ in events if op == 'key_up'} == set(keys)
    assert driver.input_clean and runtime.ownership.clean


def run_pixels(tmp_path, scene, *, reject_second=False, relocate_twice=False, reverse=False):
    size, colors = SCENES[scene]
    world = PlanarWorld(rounds=1, width=size[0], height=size[1], speed_x=430, speed_y=430,
                        normalize_diagonal=False)
    world.player_rgb, world.target_rgb = colors
    world.player_x, world.player_y = 80, size[1] * .65
    world.target_x, world.target_y = size[0] - 100, world.player_y - 48
    if relocate_twice:
        world.target_y = world.player_y - 120
    if reverse:
        world.player_x, world.target_x = size[0] - 80, 100
        world.target_y = world.player_y + 48
    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    move = next(n for n in bp.nodes if n.id == 'move')
    move.params.update(pulse_ms=70, max_ticks=80, max_duration_ms=8000, reacquire_timeout_ms=500)
    temporal = next(r for r in bp.resources if r.resource_type == 'temporal_scene_profile')
    temporal.value.update(enabled=True, association_distance_px=64, loss_tolerance_frames=0,
        identity_reacquisition=dict(enabled=True, minimum_similarity=.95, confirmation_frames=2))
    profile = next(n for n in bp.nodes if n.id == 'observe').params['perception_profile']
    for observer, rgb in zip(profile['observers'], colors):
        observer['params']['target_rgb'] = list(rgb)
    save_blueprint_v2(bp, path)
    product = PaintedProduct(world)
    recorder = RecordingInput(world)
    events = []
    down_count = [0]
    relocations = [0]
    class Backend(InputBackend):
        name = 'bound_foreground_pyautogui'
        def execute(self, request):
            if request.action == 'key_down':
                down_count[0] += 1
                reject_at = 3 if relocate_twice else 2
                if reject_second and down_count[0] == reject_at:
                    return InputResult(ok=False, action=request.action, backend=request.backend,
                        key=request.key, hwnd=request.hwnd, dry_run=False,
                        error=('OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:' if reject_second == 'transport' else '')
                              + 'CONTINUOUS_PULSE_DEADLINE_EXPIRED', metadata=dict(request.metadata))
                guard = request.dispatch_final_admission
                def delayed(at):
                    time.sleep(.012)
                    return guard(at)
                request = replace(request, dispatch_final_admission=delayed)
            out = recorder.execute(request)
            if out.ok and request.action in {'key_down', 'key_up'}:
                events.append(dict(at=time.monotonic(), key=request.key, down=request.action == 'key_down'))
                if relocate_twice and request.action == 'key_up' and relocations[0] < 2:
                    world.player_x += 90  # External response to delivered input, rendered next frame.
                    relocations[0] += 1
            return out
    product.input_service = InputService()
    product.input_service.register_backend(Backend())
    try:
        out = product.run(CanonicalApplicationRunRequest(project_path=path,
            requested_run_id='g3-pulse-controlled', execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True, run_timeout_ms=12000, max_steps=5000), detailed_view_projection=False)
    finally:
        product.capture_provider.close()
    c = out.result.data_outputs['move']['controller_result']
    (tmp_path/'pulse-result.json').write_text(json.dumps(dict(qualification='RGB_RECORDING_ONLY',
        physical_input_count=0, receipt=out.receipt.to_dict(), controller=c, events=events,
        scenes=product.scenes), default=str), encoding='utf-8')
    return out, c, events, world


@pytest.mark.parametrize('scene', [0, 1])
def test_continuous_xy_serializes_unbounded_nonatomic_compound_issue(app, tmp_path, scene):
    out, c, events, world = run_pixels(tmp_path, scene)
    assert out.receipt.ok, (out.receipt.error, c['reason'])
    short = []
    issued_axes = set()
    for r in c['receipts']:
        downs = [i for i in r['payload']['input_receipts'] if i['phase'] == 'key_down']
        ms = round((downs[0]['pulse_timing']['deadline_monotonic']-
                    downs[0]['pulse_timing']['started_at_monotonic']) * 1000)
        if ms < 70:
            short.append(downs)
            assert len(downs) == 1, (ms, [d['physical_key'] for d in downs])
        # Every XY correction issues one key so the second dispatch cannot
        # overrun the first key's shared 70ms physical hold deadline.
        assert len(downs) == 1
        issued_axes.add(downs[0]['semantic_action'])
        assert r['status'] == 'SUCCEEDED'
    assert {'move_right', 'move_up'} <= issued_axes
    assert c['reason'] == 'continuous_move_to_arrived'
    assert out.receipt.unique_runner and not out.receipt.second_runner
    assert not world.held and out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    assert Counter(e['key'] for e in events if e['down']) == Counter(e['key'] for e in events if not e['down'])


@pytest.mark.parametrize('scene', [0, 1])
@pytest.mark.parametrize('reason_form', ['bare', 'transport'])
def test_partial_input_failure_keeps_primary_cause_and_never_enters_g3_reacquisition(app, tmp_path, scene, reason_form):
    out, c, events, world = run_pixels(tmp_path, scene, reject_second=reason_form)
    assert not out.receipt.ok
    assert c['reason'] == ('CONTINUOUS_MOVE_TO_ATOMIC_ACTION_FAILED:'
        'SEMANTIC_ACTION_INPUT_FAILED:CONTINUOUS_PULSE_DEADLINE_EXPIRED')
    assert c['outcome'] == 'failure'
    assert c['atomic_action_count'] == 2
    assert not c['reacquisition_records']
    assert c['receipts'][0]['status'] == 'SUCCEEDED'
    r = c['receipts'][-1]
    assert r['status'] == 'FAILED' and r['detail'] == 'SEMANTIC_ACTION_INPUT_FAILED'
    rows = r['payload']['input_receipts']
    downs = [i for i in rows if i['phase'] == 'key_down']
    assert [i['ok'] for i in downs] == [False]
    assert len([e for e in events if e['down']]) == 1
    assert {i['physical_key'] for i in rows if i['phase'] == 'key_up' and i['ok']} == {downs[0]['physical_key']}
    assert not world.held and c['input_clean']
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


@pytest.mark.parametrize('key,start,finish', [('right', 10.020, 10.114), ('i', 25.035, 25.113)])
def test_velocity_sample_uses_issued_interval_not_requested_pulse_or_preparation(key, start, finish):
    from automation_studio.controller_product import _issued_movement_intervals_ms
    rows = [dict(phase=phase, ok=True, semantic_action='move_up', physical_key=key,
                 dispatch_returned_monotonic=at,
                 pulse_timing=dict(preparation_started_at_monotonic=start-.219))
            for phase, at in [('key_down', start), ('key_up', finish)]]
    assert _issued_movement_intervals_ms(rows) == {'move_up': pytest.approx((finish-start)*1000)}
    rows[-1]['ok'] = False
    assert _issued_movement_intervals_ms(rows) == {}


@pytest.mark.parametrize('scene', [0, 1])
def test_prior_confirmed_migrations_survive_a_later_partial_group_failure(app, tmp_path, scene):
    out, c, events, world = run_pixels(tmp_path, scene, reject_second='transport', relocate_twice=True)
    assert not out.receipt.ok
    assert c['atomic_action_count'] == 3
    assert 'SEMANTIC_ACTION_INPUT_FAILED:CONTINUOUS_PULSE_DEADLINE_EXPIRED' in c['reason']
    records = c['reacquisition_records']
    assert len(records) == 2 and all(r['outcome'] == 'recovered' for r in records)
    assert all(len(r['identity_migration']['supporting_frames']) == 2 for r in records)
    assert [r['status'] for r in c['receipts']] == ['SUCCEEDED', 'SUCCEEDED', 'FAILED']
    assert not world.held and c['input_clean']
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


@pytest.mark.parametrize('scene', [0, 1])
def test_serialized_xy_converges_from_opposite_side(app, tmp_path, scene):
    out, c, events, world = run_pixels(tmp_path, scene, reverse=True)
    assert out.receipt.ok, (out.receipt.error, c['reason'])
    assert c['reason'] == 'continuous_move_to_arrived'
    downs = [
        item for receipt in c['receipts']
        for item in receipt['payload']['input_receipts']
        if item['phase'] == 'key_down'
    ]
    assert {'move_left', 'move_down'} <= {item['semantic_action'] for item in downs}
    assert all(sum(item['phase'] == 'key_down' for item in receipt['payload']['input_receipts']) == 1
               for receipt in c['receipts'])
    assert not world.held and c['input_clean']
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
