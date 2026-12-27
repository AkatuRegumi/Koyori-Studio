"""Isolated formal Compiler/Runner/Admission tests; no Windows input evidence."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import time

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.controller_product import SupervisedSemanticPulseDriver
from automation_studio.navigation_scene_evidence import inspect_navigation_scene
from automation_studio.scene_context_classifier import SceneContextClassifierProfile
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import _request
from tests.test_continuous_navigation_product import (
    ProductFixture, trials, configured_movement, controller, readonly_request,
)
from tests.test_navigation_safety_and_training_free import initialized, PatternProvider


@pytest.fixture
def pulse_clock(monkeypatch):
    clock = [10.0]
    drivers = []
    original = SupervisedSemanticPulseDriver.__init__

    def advance(seconds):
        clock[0] += seconds

    def create(driver, **kwargs):
        kwargs.update(monotonic_fn=lambda: clock[0], sleep_fn=advance)
        original(driver, **kwargs)
        drivers.append(driver)

    monkeypatch.setattr(SupervisedSemanticPulseDriver, '__init__', create)
    return clock, drivers, advance


@pytest.mark.parametrize('case', ['slow', 'fast', 'expired_before', 'scene_rejected', 'exception'])
def test_final_issue_checks_deadline_after_actual_scene_guard(trials, pulse_clock, monkeypatch, case):
    clock, drivers, advance = pulse_clock
    calls = []
    original = SupervisedSemanticPulseDriver.bind_scene_issue_guard

    if case == 'scene_rejected':
        import automation_studio.supervised_desktop_io as io
        materialize = io.SupervisedDesktopInputRuntime.__post_init__

        def stale_materialization(runtime):
            materialize(runtime)
            peek = runtime.latest_scene_state_peek

            def stale_owner():
                scene = deepcopy(peek())
                scene['fresh'] = False
                return scene

            runtime.latest_scene_state_peek = stale_owner

        monkeypatch.setattr(io.SupervisedDesktopInputRuntime, '__post_init__', stale_materialization)

    def bind(driver, guard):
        if guard is None:
            return original(driver, None)
        def guarded(issue):
            # The first deadline check has passed. This is the real scene/lease
            # guard inside SupervisedDesktopInputRuntime -> InputService.
            started = clock[0]
            deadline = driver._pulse_deadline
            assert deadline is None or started < deadline
            result = guard(issue)
            if case == 'exception':
                raise RuntimeError('isolated guard failure')
            advance(.2 if case == 'slow' else .001)
            calls.append((started, clock[0], deadline, deepcopy(result)))
            return result

        original(driver, guarded)

    monkeypatch.setattr(SupervisedSemanticPulseDriver, 'bind_scene_issue_guard', bind)
    path = configured_movement(trials)
    service = ProductFixture()
    if case == 'expired_before':
        # Preparation now has its own one-second bound, separate from the hold.
        service.input_service.mutate = lambda request: advance(1.1) if request.action == 'key_down' else None
    outcome = service.run(_request(path, run_id='final-deadline-'+case))
    downs = [r for r in service.world.requests if r.action == 'key_down']
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    assert outcome.service_diagnostics['supervised_desktop_io']['closed']
    assert drivers and all(d.input_clean for d in drivers)
    if case == 'fast':
        assert calls and downs and outcome.receipt.ok, controller(outcome)
        assert all(start < end < deadline and result['admitted'] for start, end, deadline, result in calls)
    else:
        assert not outcome.receipt.ok and not downs
        assert service.input_service.rejects
        reason = service.input_service.rejects[0]['reason']
        if case == 'slow':
            start, end, deadline, result = calls[0]
            assert start < deadline <= end and result['admitted'] is True
            assert reason == 'CONTINUOUS_PULSE_DEADLINE_EXPIRED'
        elif case == 'expired_before':
            assert not calls and reason == 'CONTINUOUS_PULSE_PREPARATION_DEADLINE_EXPIRED'
        elif case == 'scene_rejected':
            assert calls and calls[0][1] < calls[0][2]
            assert 'SCENE_NOT_CURRENT' in reason
        else:
            assert 'CONTROLLER_ISSUE_GUARD_FAILED' in reason


@pytest.mark.parametrize('fail_guard', [False, True])
def test_expired_or_failed_hold_guard_cannot_block_release(trials, pulse_clock, monkeypatch, fail_guard):
    clock, drivers, advance = pulse_clock
    original = SupervisedSemanticPulseDriver.bind_hold_guard

    def bind(driver, guard, **kwargs):
        def delayed():
            result = guard()
            advance(.2)
            if fail_guard:
                raise RuntimeError('isolated held guard failure')
            return result
        original(driver, delayed if guard is not None else None, **kwargs)

    monkeypatch.setattr(SupervisedSemanticPulseDriver, 'bind_hold_guard', bind)
    service = ProductFixture()
    outcome = service.run(_request(configured_movement(trials), run_id='hold-release-'+str(fail_guard)))
    actions = [r.action for r in service.world.requests]
    assert 'key_down' in actions and actions.count('key_up') >= actions.count('key_down')
    assert any(r['phase'] == 'key_up' and r['ok'] for d in drivers for r in d.receipts)
    assert all(d.input_clean and d._pulse_deadline is None for d in drivers)
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']


@pytest.mark.parametrize('mode', ['press', 'toggle'])
@pytest.mark.parametrize('reject', [False, True])
def test_non_hold_semantics_still_use_formal_scene_guard_without_invented_hold_budget(
        trials, pulse_clock, monkeypatch, mode, reject):
    clock, drivers, advance = pulse_clock
    path = configured_movement(trials)
    bp = load_blueprint_v2(path)
    for resource in bp.resources:
        if resource.resource_type == 'game_control_profile':
            for binding in resource.value['bindings']:
                binding['action_mode'] = mode
        if resource.resource_type == 'supervised_desktop_io_policy':
            resource.value['allowed_actions'].append('key_press')
    # Continuous MoveTo requires keyboard hold. Exercise legal press/toggle
    # through the existing generic bounded-action Controller instead.
    node = next(n for n in bp.nodes if n.id == 'move')
    node.spec = 'controller.bounded_verified_action_task'
    node.params = {'semantic_action': 'move_right', 'verification_path': 'navigation.distance',
        'verification_operator': 'changed', 'retry_policy': 'single_attempt',
        'max_attempts': 1, 'max_duration_ms': 3000, 'post_action_verify_attempts': 1,
        'post_action_verify_interval_ms': 0, 'required_newer_scene': True, 'press_ms': 60}
    save_blueprint_v2(bp, path)
    original = SupervisedSemanticPulseDriver.pulse
    calls = []

    def pulse(driver, action, duration_ms):
        def checked(issue):
            assert driver._pulse_deadline is None
            calls.append(issue)
            result = inspect_navigation_scene(driver.supervised_runtime.latest_scene_state_peek(), now_ms=issue*1000)
            result['admitted'] = result['ok']
            return {'admitted': False, 'reason': 'isolated_scene_rejection'} if reject else result
        driver.bind_scene_issue_guard(checked)
        return original(driver, action, duration_ms)

    monkeypatch.setattr(SupervisedSemanticPulseDriver, 'pulse', pulse)
    service = ProductFixture()
    outcome = service.run(_request(path, run_id=mode+'-guard-'+str(reject)))
    assert calls, (outcome.receipt.to_dict(), str(getattr(outcome.result, 'error', '')))
    assert bool([r for r in service.world.requests if r.action == 'key_press']) is not reject
    assert not any(r.action == 'key_down' for r in service.world.requests)
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']


@pytest.mark.parametrize('mode', ['press', 'toggle'])
def test_continuous_navigation_preserves_keyboard_hold_binding_requirement(trials, mode):
    path = configured_movement(trials)
    bp = load_blueprint_v2(path)
    for resource in bp.resources:
        if resource.resource_type == 'game_control_profile':
            for binding in resource.value['bindings']:
                binding['action_mode'] = mode
    save_blueprint_v2(bp, path)
    service = ProductFixture()
    outcome = service.run(_request(path, run_id='invalid-movement-binding-'+mode))
    assert not outcome.receipt.ok and not service.world.requests
    assert 'CONTINUOUS_MOVE_TO_BINDING_MUST_BE_KEYBOARD_HOLD' in str(outcome.receipt.to_dict())


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('method', ['template', 'color'])
def test_visual_candidate_survives_preview_but_cannot_qualify_room_control(trials, reverse, method):
    source, paths, _, _, _ = initialized(trials, reverse=reverse, methods={'player': method, 'target': method})
    original = source.read_bytes()
    readonly = Path(paths['readonly']['path'])
    bp = load_blueprint_v2(readonly)
    next(n for n in bp.nodes if n.id == 'sample_gate').params['max_cycles'] = 1
    save_blueprint_v2(bp, readonly)
    service = ProductFixture()
    service.capture_provider = PatternProvider(service.world, variant=37 if reverse else 0)
    service.world.target_x = 650
    if reverse:
        service.world.player_x, service.world.target_x = 650, 300
    outcome = service.run(readonly_request(readonly))
    assert outcome.receipt.ok and not service.world.requests
    scene = service.scenes[-1]
    assert scene['scene_id'].startswith('visual-feature:')
    candidate = scene['navigation']['context_candidate_readiness']
    assert candidate['ok'] and candidate['context_use'] == 'preview'
    assert candidate['scene_context_qualification'] == 'VISUAL_CONTEXT_CANDIDATE_ONLY'
    assert candidate['scene_identity_proven'] is False and candidate['input_authority'] is False
    # Preserve existing saved read-only gates without granting Controller use.
    assert scene['navigation']['context_control_readiness'] == candidate
    strict = scene['navigation']['qualified_context_control_readiness']
    assert not strict['ok'] and strict['reason'] == 'NAVIGATION_SCENE_IDENTITY_UNPROVEN'
    expired = inspect_navigation_scene(scene, now_ms=scene['expires_at_ms']+1,
        require_scene_context=True, context_use='preview')
    assert not expired['ok'] and expired['reason'] == 'NAVIGATION_SCENE_NOT_CURRENT'
    movement = Path(paths['movement']['path'])
    bp = load_blueprint_v2(movement)
    assert next(n for n in bp.nodes if n.id == 'move').params['require_scene_context'] is True
    assert bp.settings['dry_run'] and not bp.settings['real_input']
    assert compile_saved_blueprint_product(movement).plan
    # Explicitly arm only the isolated fake backend; the default room contract
    # must refuse even though all template/color/entity evidence is valid.
    bp.settings.update(dry_run=False, real_input=True, supervised_broad_desktop=True)
    save_blueprint_v2(bp, movement)
    outcome = service.run(_request(movement, run_id='unqualified-context-'+method+str(reverse)))
    assert not outcome.receipt.ok and not service.world.requests
    assert controller(outcome)['reason'] == 'NAVIGATION_SCENE_IDENTITY_UNPROVEN'
    assert controller(outcome)['input_clean']
    assert source.read_bytes() == original


@pytest.mark.parametrize('label', ['visual-feature:other', 'declared-room-name'])
def test_scene_label_or_metadata_is_not_room_validation(trials, label):
    source, paths, _, _, _ = initialized(trials)
    movement = Path(paths['movement']['path'])
    bp = load_blueprint_v2(movement)
    source_node = next(n for n in bp.nodes if n.spec == 'orchestrator.scene_state_source')
    profile = source_node.params['scene_context_classifier_profile']
    profile['rules'][0]['context'] = {'scene_id': label}
    assert SceneContextClassifierProfile.from_dict(profile).to_dict() == profile
    bp.meta.update(validated_scene_identity=True, human_confirmed=True, room_calibrated=True)
    bp.settings.update(dry_run=False, real_input=True, supervised_broad_desktop=True)
    save_blueprint_v2(bp, movement)
    service = ProductFixture()
    service.capture_provider = PatternProvider(service.world)
    outcome = service.run(_request(movement, run_id='label-is-not-proof'))
    assert service.scenes[-1]['scene_id'] == label
    assert not outcome.receipt.ok and not service.world.requests
    assert controller(outcome)['reason'] == 'NAVIGATION_SCENE_IDENTITY_UNPROVEN'


def test_classifier_contract_has_no_self_declared_validation_switch():
    profile = {'profile_id': 'context', 'rules': [{'rule_id': 'signal', 'context': {'scene_id': 'room'},
        'all_of': [{'observer_id': 'anchor'}]}], 'validated_scene_identity': True}
    with pytest.raises(ValueError, match='unsupported fields'):
        SceneContextClassifierProfile.from_dict(profile)


def test_actual_delayed_guard_is_rejected_before_backend_down(trials, monkeypatch):
    original = SupervisedSemanticPulseDriver.bind_scene_issue_guard
    timings = []

    def bind(driver, guard):
        def slow(issue):
            start = time.monotonic()
            result = guard(issue)
            # Actual wall delay, separately from the controlled-clock matrix.
            time.sleep(.25)
            timings.append((start, time.monotonic(), driver._pulse_deadline, result))
            return result
        original(driver, slow if guard is not None else None)

    monkeypatch.setattr(SupervisedSemanticPulseDriver, 'bind_scene_issue_guard', bind)
    path = configured_movement(trials)
    bp = load_blueprint_v2(path)
    next(n for n in bp.nodes if n.id == 'move').params['pulse_ms'] = 200
    save_blueprint_v2(bp, path)
    service = ProductFixture()
    outcome = service.run(_request(path, run_id='actual-guard-delay'))
    start, end, deadline, result = timings[0]
    assert start < deadline <= end and end-start >= .25 and result['admitted']
    assert not outcome.receipt.ok and not any(r.action == 'key_down' for r in service.world.requests)
    assert service.input_service.rejects[0]['reason'] == 'CONTINUOUS_PULSE_DEADLINE_EXPIRED'
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']


def test_same_context_feature_in_two_layouts_cannot_prove_unique_room(trials):
    _, paths, _, _, _ = initialized(trials)
    readonly = Path(paths['readonly']['path'])
    bp = load_blueprint_v2(readonly)
    next(n for n in bp.nodes if n.id == 'sample_gate').params['max_cycles'] = 1
    save_blueprint_v2(bp, readonly)
    scenes = []
    for player_x, target_x in [(300, 650), (500, 780)]:
        service = ProductFixture()
        service.world.player_x, service.world.target_x = player_x, target_x
        # Same real template pixels, different observed entity layout. No
        # injected SceneState, room label, or fake positive validation receipt.
        service.capture_provider = PatternProvider(service.world)
        outcome = service.run(replace(readonly_request(readonly), requested_run_id='context-layout-'+str(player_x)))
        assert outcome.receipt.ok and not service.world.requests
        scene = service.scenes[-1]
        assert scene['navigation']['context_candidate_readiness']['ok']
        strict = inspect_navigation_scene(scene, now_ms=scene['observed_at_ms'], require_scene_context=True)
        assert not strict['ok'] and strict['reason'] == 'NAVIGATION_SCENE_IDENTITY_UNPROVEN'
        scenes.append(scene)
    assert scenes[0]['scene_id'] == scenes[1]['scene_id']
    assert scenes[0]['player']['position'] != scenes[1]['player']['position']
    assert (scenes[0]['perception']['frame_manifest']['materialization_id']
            != scenes[1]['perception']['frame_manifest']['materialization_id'])
