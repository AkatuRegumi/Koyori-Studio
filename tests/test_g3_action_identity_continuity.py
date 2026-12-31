"""Accepted rendered pixels -> canonical Runner, recording transport only.

The external world changes only via delivered InputRequests or declared visual
events. No SceneState coordinates, track IDs or success receipts are injected.
"""
from collections import Counter
from copy import deepcopy
from dataclasses import replace
import json
import time

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
)
from automation_studio.services.input_service import InputService, InputBackend, InputResult
from automation_studio.temporal_scene_state import TemporalSceneStateProfile
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_random_target_moveto_acceptance import app, PaintedProduct, PaintedProvider, RecordingInput
from tools.random_target_tracking_host import PlanarWorld


SCENES = [((640, 480), ((32, 96, 255), (255, 64, 64))),
          ((920, 620), ((220, 170, 40), (50, 210, 130)))]


def run_case(tmp_path, *, scene=0, mode='fast', enabled=True, fault=''):
    size, colors = SCENES[scene]
    world = PlanarWorld(rounds=1, width=size[0], height=size[1], speed_x=330, speed_y=300)
    world.player_rgb, world.target_rgb = colors
    world.player_x, world.player_y = 80, size[1] * .6
    world.target_x, world.target_y = size[0] - 100, world.player_y
    if scene:
        world.target_y -= 150
    if mode == 'camera':
        world.target_x -= 120
        world.speed_x = .001
    if fault == 'bbox':
        world.speed_x = .001
    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    move = next(n for n in bp.nodes if n.id == 'move')
    move.params.update(max_ticks=80, max_duration_ms=7000, reacquire_timeout_ms=500)
    temporal = next(r for r in bp.resources if r.resource_type == 'temporal_scene_profile')
    temporal.value.update(enabled=True, association_distance_px=64, replacement_distance_px=160,
                          loss_tolerance_frames=0, max_retained_age_ms=750)
    if enabled:
        temporal.value['identity_reacquisition'] = dict(enabled=True, minimum_similarity=.95, confirmation_frames=2)
    profile = next(n for n in bp.nodes if n.id == 'observe').params['perception_profile']
    for observer, color in zip(profile['observers'], colors):
        observer['params']['target_rgb'] = list(color)
    if fault == 'appearance':
        profile['observers'][0]['params']['tolerance'] = 80
    controls = next(r for r in bp.resources if r.resource_type == 'game_control_profile')
    action = 'attack' if fault == 'ordinary_attack' else 'dodge'
    if mode == 'teleport':
        move.params['concurrent_action'] = dict(semantic_action=action, press_ms=25, after_move_pulses=1,
            verification=dict(path='ui.effect', operator='changed', required_fresh=True))
        binding = dict(semantic_action=action, device_type='keyboard', binding='e', action_mode='press',
                       release_policy='after_press', simultaneous_allowed=True)
        if fault != 'ordinary_attack':
            binding['displacement_mode'] = 'relocation'
        controls.value['bindings'].append(binding)
        profile['observers'].append(dict(observer_id='effect_indicator', observer_type='rgb_color_region',
            enabled=True, params=dict(target_rgb=[30, 240, 40], tolerance=8, min_pixels=30),
            output=dict(kind='presence_flag', scene_path='ui.effect', present_value=True)))
    if fault == 'bbox':
        profile['observers'][0]['output']['position_anchor'] = 'bottom_center'
    save_blueprint_v2(bp, path)
    product = PaintedProduct(world)
    recorder = RecordingInput(world)
    events, issue_scenes, held = [], [], set()
    state = dict(changed=False, captures_after=0, effect=False)
    original_color = colors[0]

    class Provider(PaintedProvider):
        def capture_frame(self, **kw):
            if state['changed']:
                state['captures_after'] += 1
            result = super().capture_frame(**kw)
            pixels = bytearray(result.frame.data)
            def rect(x, y, w, h, rgb):
                for yy in range(int(y), int(y+h)):
                    for xx in range(int(x), int(x+w)):
                        k = yy*result.frame.bytes_per_line+xx*4
                        pixels[k:k+4] = bytes((*rgb[::-1], 255))
            if state['changed']:
                if fault in {'invisible', 'never_visible', 'cancel', 'timeout'}:
                    if fault != 'invisible' or state['captures_after'] <= 2:
                        # Remove only the visible body, without giving the
                        # Controller another position or a fabricated result.
                        rect(world.player_x-18, world.player_y-18, 36, 36, (18, 22, 29))
                if fault == 'appearance':
                    # Still accepted by the configured detector, but no longer
                    # appearance-compatible with the pre-action identity.
                    rect(world.player_x-18, world.player_y-18, 36, 36, (32, 160, 255))
                if fault == 'ambiguous':
                    rect(world.player_x, world.player_y-100, 28, 28, original_color)
                if fault in {'target_cross', 'target_jump'}:
                    rect(world.target_x-70, world.target_y-100, 24, 24, world.target_rgb)
                if fault == 'bbox':
                    rect(world.player_x-14, world.player_y+10, 28, 35, original_color)
                if fault == 'source':
                    result.frame = replace(result.frame, metadata=dict(result.frame.metadata, device_generation=2))
                if fault == 'window':
                    product.window_service.info = replace(product.window_service.info, hwnd=5321)
                if fault == 'cancel' and state['captures_after'] == 2:
                    assert product.command('g3-controlled', 'cancel', reason='cancel reacquisition').accepted
                if fault == 'timeout' and state['captures_after'] == 2:
                    time.sleep(.52)
            if state['effect']:
                rect(40, 40, 15, 15, (30, 240, 40))
            result.frame = replace(result.frame, data=bytes(pixels))
            return result

    provider = Provider(world)
    product.capture_provider = provider

    class Backend(InputBackend):
        name = 'bound_foreground_pyautogui'
        def execute(self, request):
            if fault == 'partial' and request.key == 'e' and request.action == 'key_down':
                return InputResult(ok=False, action=request.action, backend=request.backend, error='RECORDING_REFUSED')
            if fault == 'release' and request.key == 'e' and request.action == 'key_up':
                return InputResult(ok=False, action=request.action, backend=request.backend, error='RECORDING_RELEASE_REFUSED')
            if request.action == 'key_down':
                issue_scenes.append(deepcopy(product.scenes[-1]))
            # Only this recording backend is registered; no OS backend can run.
            result = recorder.execute(request)
            if result.ok and request.action in {'key_down', 'key_up'}:
                down = request.action == 'key_down'
                events.append(dict(at=time.monotonic(), key=request.key, down=down))
                held.add(request.key) if down else held.discard(request.key)
                if not state['changed'] and ((mode == 'teleport' and request.key == 'e' and down)
                        or (mode != 'teleport' and not down)):
                    state['changed'] = True
                    if mode in {'fast', 'teleport'}:
                        world.player_x += 230 if mode == 'teleport' else 110
                    if mode == 'camera':
                        world.player_x += 100
                        world.target_x += 100
                        world.speed_x = 330
                    if fault == 'target_jump':
                        world.target_x -= 120
                    state['effect'] = mode == 'teleport' and fault != 'effect_unknown'
            return result

    product.input_service = InputService()
    product.input_service.register_backend(Backend())
    try:
        out = product.run(CanonicalApplicationRunRequest(project_path=path, requested_run_id='g3-controlled',
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=fault != 'unauthorized', max_steps=5000,
            run_timeout_ms=12000, event_retention=5000), detailed_view_projection=False)
    finally:
        provider.close()
    control = out.result.data_outputs.get('move', {}).get('controller_result', {}) if out.result else {}
    (tmp_path/'g3-result.json').write_text(json.dumps(dict(qualification='CONTROLLED_RGB_RECORDING_ONLY',
        blueprint_path=str(path),
        physical_input_count=0, receipt=out.receipt.to_dict(), controller=control, scenes=product.scenes,
        events=events, issue_scenes=issue_scenes), default=str), encoding='utf-8')
    return out, control, product.scenes, events, held, issue_scenes


def assert_clean(out, events, held):
    assert out.receipt.unique_runner and not out.receipt.second_runner
    assert not held
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    assert Counter(e['key'] for e in events if e['down']) == Counter(e['key'] for e in events if not e['down'])


@pytest.mark.parametrize('scene', [0, 1])
def test_fast_displacement_regression_old_policy_rejects_new_proof_continues(app, tmp_path, scene):
    old, previous, *_ = run_case(tmp_path/'before', scene=scene, enabled=False)
    assert not old.receipt.ok and previous['reason'] == 'NAVIGATION_TASK_IDENTITY_CHANGED'
    out, control, scenes, events, held, issues = run_case(tmp_path/'after', scene=scene)
    assert out.receipt.ok, (out.receipt.error, control.get('reason'))
    assert control['reason'] == 'continuous_move_to_arrived'
    migrations = [r['identity_migration'] for r in control['reacquisition_records'] if 'identity_migration' in r]
    assert migrations and migrations[0]['mode'] == 'movement'
    assert migrations[0]['identity'] != migrations[0]['previous_identity']
    assert len(migrations[0]['supporting_frames']) == 2
    assert all(m['physical_causality_proven'] is False for m in migrations)
    assert len({s['frame_id'] for s in issues}) > 2
    assert_clean(out, events, held)


@pytest.mark.parametrize('scene', [0, 1])
@pytest.mark.parametrize('fault', ['', 'invisible'])
def test_declared_relocation_recovers_fresh_identity_without_replaying_action(app, tmp_path, scene, fault):
    out, c, scenes, events, held, issues = run_case(tmp_path, scene=scene, mode='teleport', fault=fault)
    assert out.receipt.ok, (out.receipt.error, c.get('reason'))
    migration = next(r['identity_migration'] for r in c['reacquisition_records'] if 'identity_migration' in r)
    assert migration['mode'] == 'relocation'
    assert len([e for e in events if e['key'] == 'e' and e['down']]) == 1
    assert any(s['frame_id'] in migration['supporting_frames'] for s in scenes)
    if fault:
        missing = [s for s in scenes if not s['navigation']['control_readiness']['ok']]
        assert missing
        first = min(s['perception']['frame_manifest']['captured_at_monotonic'] for s in missing)
        recovered = next(s['perception']['frame_manifest']['captured_at_monotonic'] for s in scenes
                         if s['frame_id'] == migration['supporting_frames'][-1])
        # A capture and the following key-down can share one Windows clock tick.
        # Check the actual committed scene at each key-down, including both ties.
        order = {s['frame_id']: i for i, s in enumerate(scenes)}
        start = order[missing[0]['frame_id']]
        confirmed = order[migration['supporting_frames'][-1]]
        for event, issued in zip((e for e in events if e['down']), issues, strict=True):
            assert issued['navigation']['control_readiness']['ok']
            if order[issued['frame_id']] < start:
                assert event['at'] <= first
            else:
                assert order[issued['frame_id']] >= confirmed and event['at'] >= recovered
    assert_clean(out, events, held)


@pytest.mark.parametrize('fault', ['ambiguous', 'appearance', 'never_visible', 'source', 'window',
    'target_jump', 'target_cross', 'cancel', 'timeout', 'unauthorized'])
def test_uncertain_identity_never_authorizes_further_movement(app, tmp_path, fault):
    out, c, scenes, events, held, _ = run_case(tmp_path, fault=fault)
    assert not out.receipt.ok
    assert not any('identity_migration' in r for r in c.get('reacquisition_records', []))
    assert len([e for e in events if e['down']]) <= 1
    if fault == 'unauthorized':
        assert not events
    if fault == 'cancel':
        assert out.receipt.run_state == 'cancelled'
    assert_clean(out, events, held)


@pytest.mark.parametrize('fault', ['ordinary_attack', 'partial', 'release', 'effect_unknown'])
def test_action_qualification_and_release_are_not_inferred_from_request_acceptance(app, tmp_path, fault):
    out, c, _, events, held, _ = run_case(tmp_path, mode='teleport', fault=fault)
    assert not out.receipt.ok
    assert not any('identity_migration' in r for r in c.get('reacquisition_records', []))
    if fault == 'release':
        assert 'e' in held and not out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    elif fault == 'partial':
        assert not held and out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
        # Failed/unknown key issue still requires a protective key_up attempt.
        assert any(e['key'] == 'e' and not e['down'] for e in events)
    else:
        assert_clean(out, events, held)


def test_common_image_translation_does_not_claim_physical_camera_or_target_motion(app, tmp_path):
    out, c, _, events, held, _ = run_case(tmp_path, mode='camera')
    assert out.receipt.ok, (out.receipt.error, c.get('reason'))
    m = next(r['identity_migration'] for r in c['reacquisition_records'] if 'identity_migration' in r)
    assert m['mode'] == 'common_image_translation' and not m['physical_causality_proven']
    assert_clean(out, events, held)


def test_bbox_deformation_is_not_claimed_as_verified_physical_progress(app, tmp_path):
    out, c, _, events, held, _ = run_case(tmp_path, mode='normal', fault='bbox')
    assert not out.receipt.ok
    assert c['reason'] == 'CONTINUOUS_MOVE_TO_VISUAL_MOTION_UNPROVEN'
    assert c['visual_motion_records'][-1]['reason'] == 'BBOX_DEFORMATION_ONLY'
    assert_clean(out, events, held)


def test_normal_motion_keeps_original_track_and_policy_roundtrips(app, tmp_path):
    out, c, scenes, events, held, _ = run_case(tmp_path, mode='normal')
    assert out.receipt.ok, c.get('reason')
    assert not c['reacquisition_records']
    assert len({s['navigation']['control_readiness']['identity']['player_track_id'] for s in scenes}) == 1
    assert 'identity_reacquisition' not in TemporalSceneStateProfile().to_dict()
    policy = dict(enabled=True, minimum_similarity=.95, confirmation_frames=2)
    assert TemporalSceneStateProfile.from_dict(dict(identity_reacquisition=policy)).to_dict()['identity_reacquisition'] == policy
    assert_clean(out, events, held)


def test_identity_proof_rejects_wrong_receipt_lineage_and_unverified_effect(app, tmp_path):
    from automation_studio.navigation_scene_evidence import inspect_action_identity_reacquisition
    from automation_studio.game_control_profile import GameControlProfile
    out, c, scenes, _, _, _ = run_case(tmp_path)
    assert out.receipt.ok
    migration = next(r['identity_migration'] for r in c['reacquisition_records'] if 'identity_migration' in r)
    receipt = c['receipts'][0]
    before = receipt['payload']['semantic_action_result']['before_scene']
    after = next(s for s in scenes if s['frame_id'] == migration['supporting_frames'][-1])
    first = next(s for s in scenes if s['frame_id'] == migration['supporting_frames'][0])
    bp = load_blueprint_v2(json.loads((tmp_path/'g3-result.json').read_text(encoding='utf-8'))['blueprint_path'])
    # The exact formal resource used in this run, not a fabricated permit.
    control = GameControlProfile.from_dict(next(r.value for r in bp.resources if r.resource_type == 'game_control_profile'))
    def proof(r, s=after, confirmations=(first,)):
        return inspect_action_identity_reacquisition(before, s, receipt=r, control_profile=control,
            expected_identity=migration['previous_identity'], confirmations=confirmations, now_ms=after['observed_at_ms'])
    assert proof(receipt)['confirmed']
    mutations = [
        lambda p: p.update(input_clean=False),
        lambda p: p['input_receipts'][0].update(ok=False),
        lambda p: p['input_receipts'][0]['input_result']['metadata'].update(run_id='another-run'),
        lambda p: p['input_receipts'][0]['input_result'].update(hwnd=9876),
        lambda p: p['input_receipts'][-1]['input_result']['metadata'].update(input_ownership_clean=False),
        lambda p: p['semantic_action_result']['before_scene'].update(frame_id='other-frame'),
        lambda p: p['semantic_action_result']['before_scene']['perception']['temporal_scene_state']['source_identity'].update(materialization_id='another-run'),
        lambda p: p['semantic_action_result']['causal_verification'].update(action_id='another-dispatch'),
        lambda p: p.update(concurrent_action_result=dict(verification_ok=False)),
    ]
    for mutate in mutations:
        changed = deepcopy(receipt)
        mutate(changed['payload'])
        decision = proof(changed)
        assert not decision['confirmed'] and not decision['input_authority'], decision
    assert not proof(receipt, confirmations=(after,))['confirmed']  # repeated frame is not a second observation
    changed = deepcopy(after)
    changed['perception']['temporal_scene_state']['source_identity']['model_bindings'] = ['other-model']
    assert not proof(receipt, s=changed)['confirmed']
    changed = deepcopy(after)
    end = max(r['dispatch_returned_monotonic'] for r in receipt['payload']['input_receipts']
              if r['phase'].endswith('key_up'))
    changed['perception']['frame_manifest']['captured_at_monotonic'] = end - .0001
    decision = proof(receipt, s=changed)
    assert decision['reason'] == 'NAVIGATION_IDENTITY_POST_ACTION_FRAME_REQUIRED'
    assert decision['wait_allowed'] and not decision['confirmed'] and not decision['input_authority']


@pytest.mark.parametrize('policy', [dict(enabled=True, confirmation_frames=1),
    dict(enabled=True, minimum_similarity=0), dict(enabled=True, unknown_option=True)])
def test_identity_policy_requires_bounded_explicit_contract(policy):
    with pytest.raises(ValueError):
        TemporalSceneStateProfile.from_dict(dict(identity_reacquisition=policy))
