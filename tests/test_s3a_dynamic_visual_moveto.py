"""Controlled RGB world + recording IO, NOT Windows WGC/physical acceptance.

Only target motion is scripted. Player motion still requires formal InputRequests;
neither positions nor success receipts are supplied to the Controller.
"""
from collections import Counter
from dataclasses import replace
import json
import os
from pathlib import Path
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest

pytest.importorskip('PySide6')
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
)
from automation_studio.services.input_service import InputBackend, InputService
from tools.random_target_tracking_host import PlanarWorld
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_random_target_moveto_acceptance import app, PaintedProduct, PaintedProvider, RecordingInput


class MovingPixels(PaintedProvider):
    """External frame-stepped target; same existing world painter/capture contract."""
    def __init__(self, world, turning, fault):
        super().__init__(world)
        self.turning, self.failure_mode = turning, fault
        self.target_history = []
        self.downs_at_fault = None

    def capture_frame(self, **kwargs):
        n = self.count + 1
        self.world.target_x += -2 if self.turning else 2
        if self.turning:
            self.world.target_y = max(90, 140 + 35 * n if n <= 7 else 385 - 10 * (n - 7))
        if n >= 6 and self.failure_mode in {'lost', 'replacement', 'ambiguous'}:
            if self.downs_at_fault is None:
                self.downs_at_fault = sum(e['down'] for e in self.world.key_events)
            if self.failure_mode == 'lost': self.world.hidden_target = True
            elif self.failure_mode == 'replacement': self.world.target_x, self.world.target_y = 50, 60
            elif self.failure_mode == 'ambiguous': self.world.extra_target = True
        self.target_history.append((self.world.target_x, self.world.target_y))
        result = super().capture_frame(**kwargs)
        return result


def run_case(tmp_path, scenario, fault=''):
    turning = scenario == 'turning'
    size = (920, 620) if turning else (640, 480)
    world = PlanarWorld(rounds=1, width=size[0], height=size[1],
                        speed_x=320 if turning else 340, speed_y=330 if turning else 340)
    world.player_x, world.player_y = (120, 380) if turning else (80, 330)
    world.target_x, world.target_y = (760, 140) if turning else (360, 180)
    if turning:
        world.title = 'Independent dynamic pixel scene'
        world.player_rgb, world.target_rgb = (230, 180, 30), (60, 210, 120)
    path = planar_plan(tmp_path, rounds=1)
    p = load_blueprint_v2(path)
    move = next(n for n in p.nodes if n.id == 'move')
    move.params.update(max_ticks=80, max_duration_ms=10000)
    if fault == 'timeout': move.params['max_duration_ms'] = 1
    if fault == 'expired':
        profile = next(n for n in p.nodes if n.id == 'observe').params['perception_profile']
        profile.update(frame_max_age_ms=40, event_ttl_ms=40, state_ttl_ms=40)
    if turning:
        next(r for r in p.resources if r.resource_type == 'window_binding').value['title_match']['value'] = world.title
        profile = next(n for n in p.nodes if n.id == 'observe').params['perception_profile']
        for o, color in zip(profile['observers'], [world.player_rgb, world.target_rgb]):
            o['params']['target_rgb'] = list(color)
    save_blueprint_v2(p, path)
    stop_radius = compile_saved_blueprint_product(path).plan.node_map()['move'].params['stop_radius']
    product = PaintedProduct(world)
    if turning:
        product.window_service.info = replace(product.window_service.info, title=world.title, hwnd=7322)
    provider = MovingPixels(world, turning, fault)
    product.capture_provider = provider
    recorder = RecordingInput(world)
    if fault == 'expired':
        # Real age advances after final admission; do not fabricate SceneState.
        recorder.before_native_apply = lambda _: time.sleep(.055)
    run_id = 'controlled-dynamic-' + scenario + '-' + (fault or 'success')
    issue_evidence = []

    class Backend(InputBackend):
        name = 'bound_foreground_pyautogui'
        def execute(self, request):
            if request.action == 'key_down':
                scene = product.scenes[-1]
                issue_evidence.append(dict(key=request.key, frame_id=scene['frame_id'],
                    player=scene['player']['position'], target=scene['navigation']['target_position']))
            result = recorder.execute(request)
            if fault == 'cancel' and request.action == 'key_down' and result.ok:
                assert product.command(run_id, 'cancel', reason='controlled-world cancellation').accepted
            return result

    product.input_service = InputService()
    product.input_service.register_backend(Backend())
    try:
        outcome = product.run(CanonicalApplicationRunRequest(project_path=path,
            requested_run_id=run_id, execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=fault != 'unauthorized', max_steps=5000,
            run_timeout_ms=15000, skip_wait=False, event_retention=4000), detailed_view_projection=False)
        world.advance(time.monotonic())
    finally:
        provider.close()
    control = outcome.result.data_outputs.get('move', {}).get('controller_result', {}) if outcome.result else {}
    # Local machine evidence stays in the task's exclusive pytest directory.
    summary = dict(qualification='CONTROLLED_WORLD_RECORDING_ONLY', windows_real_input=False,
        physical_input_count=0, scenario=scenario, fault=fault, ok=outcome.receipt.ok,
        reason=control.get('reason', outcome.receipt.error), unique_runner=outcome.receipt.unique_runner,
        runner_started=outcome.receipt.runner_started, ticks=control.get('ticks'),
        atomic_action_count=control.get('atomic_action_count'), final_distance=control.get('final_distance'),
        arrival_confirmations=control.get('arrival_confirmations'),
        stop_radius=stop_radius, navigation_admission=control.get('navigation_admission'),
        issue_evidence=issue_evidence,
        terminal_input_release=outcome.receipt.terminal_cleanup_receipt.get('terminal_input_release_confirmed'),
        target_history=provider.target_history, key_events=world.key_events,
        scenes=[dict(frame_id=s.get('frame_id'), player=s.get('player'),
                     navigation=s.get('navigation')) for s in product.scenes])
    (tmp_path / 'controlled-dynamic-result.json').write_text(json.dumps(summary), encoding='utf-8')
    return outcome, control, product, provider, world, stop_radius, issue_evidence


@pytest.mark.parametrize('scenario', ['straight', 'turning'])
def test_dynamic_target_follows_new_pixels_with_stable_track_and_arrives(app, tmp_path, scenario):
    outcome, control, product, provider, world, stop_radius, issues = run_case(tmp_path, scenario)
    assert outcome.receipt.ok, (control.get('reason'), outcome.receipt.error)
    assert control['reason'] == 'continuous_move_to_arrived'
    assert control['arrival_confirmations'] >= 2
    assert outcome.receipt.runner_started and outcome.receipt.unique_runner and not outcome.receipt.second_runner
    assert outcome.result.visited.count('move') == 1
    assert len(set(provider.target_history)) >= 4
    current = [s for s in product.scenes if s.get('navigation', {}).get('control_readiness', {}).get('ok')]
    tracks = [s['navigation']['control_readiness']['target']['track_id'] for s in current]
    assert len(set(tracks)) == 1
    assert len({tuple(s['navigation']['target_position'].values()) for s in current}) >= 4
    assert len({s['frame_id'] for s in current}) == len(current)
    for s in current[-2:]:
        a, b = s['player']['position'], s['navigation']['target_position']
        assert ((a['x']-b['x'])**2 + (a['y']-b['y'])**2)**.5 <= stop_radius
    downs = [e['key'] for e in world.key_events if e['down']]
    assert issues
    for issue in issues:
        dx = issue['target']['x'] - issue['player']['x']
        dy = issue['target']['y'] - issue['player']['y']
        assert dict(d=dx > 0, a=dx < 0, s=dy > 0, w=dy < 0)[issue['key']], issue
    if scenario == 'turning':
        ys = [y for _, y in provider.target_history]
        assert any(b>a for a,b in zip(ys, ys[1:])) and any(b<a for a,b in zip(ys, ys[1:]))
        # External target reversal is not necessarily a *relative* sign
        # reversal: a pursuing player may remain below it throughout. Every
        # issued axis direction is independently checked against the fresh
        # player/target error in issue_evidence above; require actual vertical
        # participation without inventing an unnecessary opposite key.
        assert any(key in {'w', 's'} for key in downs)
    assert not world.held and outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    assert Counter(e['key'] for e in world.key_events if e['down']) == Counter(e['key'] for e in world.key_events if not e['down'])


@pytest.mark.parametrize('fault', ['lost', 'replacement', 'expired', 'ambiguous', 'timeout', 'cancel', 'unauthorized'])
def test_dynamic_target_stops_without_fabricating_arrival(app, tmp_path, fault):
    outcome, control, product, provider, world, _, _ = run_case(tmp_path, 'straight', fault)
    assert not outcome.receipt.ok
    assert control.get('reason') != 'continuous_move_to_arrived'
    assert not world.held
    if fault == 'unauthorized':
        assert not outcome.receipt.runner_started and not world.key_events
    else:
        assert outcome.receipt.runner_started
        assert outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    if provider.downs_at_fault is not None:
        assert sum(e['down'] for e in world.key_events) == provider.downs_at_fault
    expected = dict(lost=('TARGET_MISSING', 'TARGET_NOT_CURRENT'),
                    replacement=('IDENTITY_CHANGED',), expired=('CURRENT', 'EXPIRED', 'FRESH', 'NEWER'),
                    ambiguous=('AMBIGUOUS',), timeout=('DEADLINE', 'TIMEOUT'), cancel=('CANCEL',))
    if fault in expected:
        reason = control.get('reason', '') + outcome.receipt.error + control.get('navigation_admission', {}).get('reason', '')
        assert any(s in reason.upper() for s in expected[fault]), reason
