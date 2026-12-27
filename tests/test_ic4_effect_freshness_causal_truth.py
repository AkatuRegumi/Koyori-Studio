from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import time

import pytest

from automation_studio.action_effect_verification import (
    causal_scene_boundary, causal_effect_verdict, causal_verdict_matches,
)
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.brain_action_closed_loop import BrainActionClosedLoopCoordinator
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.runtime_plan.run_control import RunControl
from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier
from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld, _make_executor
from tests.test_learned_skill_membership_revocation import installed
from tests.test_s4_3b_next_session_installed_skill_reuse import reuse

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / 'examples/reactive_openmenu_bounded_product_path.blueprint_v2.json'
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "effect_freshness_causal_truth",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}


def scene(value=False, *, frame='pre', at=99.9, generation=1):
    return {'fresh': True, 'frame_id': frame, 'observed_at_ms': int(at * 1000),
        'ui': {'done': value}, 'player': {'meter': value},
        'perception': {'frame_manifest': {'frame_id': frame, 'materialization_id': 'same-source',
            'source_generation': generation, 'backend_generation': 1, 'device_generation': 1,
            'window_generation': 1, 'coordinate_space': 'screen', 'captured_at_monotonic': at}}}


def verdict(before, after, **kw):
    boundary = causal_scene_boundary(before, after, run_id='exact-run', action_id='exact-action',
        action_started_monotonic=100.0, now_monotonic=100.2, **kw)
    return causal_effect_verdict(boundary, before_satisfied=before['ui']['done'] is True,
        after_satisfied=after['ui']['done'] is True, values_observed=True)


@pytest.mark.parametrize('family', ['ui', 'player'])
def test_two_families_require_ordered_transition(family):
    before, after = scene(False), scene(True, frame='post', at=100.1)
    if family == 'player':
        before['ui']['done'] = before['player']['meter'] > .5
        after['ui']['done'] = after['player']['meter'] > .5
    proof = verdict(before, after)
    assert proof['outcome'] == 'CONFIRMED'
    assert proof['physical_causality_proven'] is False
    assert causal_verdict_matches(proof, run_id='exact-run', action_id='exact-action')
    assert not causal_verdict_matches(proof, run_id='foreign-run', action_id='exact-action')
    assert not causal_verdict_matches(proof, run_id='exact-run', action_id='foreign-action')


@pytest.mark.parametrize('mutation,reason', [
    ('already', 'ALREADY_TRUE'), ('stale', 'FRESH_BEFORE_AFTER'),
    ('old', 'NOT_AFTER_ACTION'), ('generation', 'GENERATION_CHANGED'),
    ('foreign_run', 'FOREIGN_RUN'), ('foreign_action', 'FOREIGN_ACTION'),
    ('same_frame', 'NOT_AFTER_ACTION'), ('missing', 'FRESH_BEFORE_AFTER'),
])
def test_inadmissible_evidence_is_unknown(mutation, reason):
    before, after = scene(False), scene(True, frame='post', at=100.1)
    if mutation == 'already': before['ui']['done'] = True
    if mutation == 'stale': after['fresh'] = False
    if mutation == 'old': after['perception']['frame_manifest']['captured_at_monotonic'] = 99.8
    if mutation == 'generation': after['perception']['frame_manifest']['source_generation'] = 2
    if mutation == 'foreign_run': after['application_run_id'] = 'another-run'
    if mutation == 'foreign_action': after['action_id'] = 'another-action'
    if mutation == 'same_frame': after = deepcopy(before); after['ui']['done'] = True
    if mutation == 'missing': after = {'ui': {'done': True}}
    proof = verdict(before, after)
    assert proof['outcome'] == 'UNKNOWN'
    assert reason in proof['reason']


def test_fresh_negative_is_distinct_from_no_observation_and_cancel():
    before, after = scene(False), scene(False, frame='post', at=100.1)
    assert verdict(before, after)['outcome'] == 'REJECTED'
    assert verdict(before, after, interrupted=True)['outcome'] == 'UNKNOWN'
    boundary = causal_scene_boundary(before, after, run_id='exact-run', action_id='exact-action', action_started_monotonic=100, now_monotonic=100.2)
    assert causal_effect_verdict(boundary, before_satisfied=False, after_satisfied=False, values_observed=False)['outcome'] == 'UNKNOWN'


@pytest.mark.parametrize('mode,path,operator', [('open_menu', 'ui.menu_open', 'eq'), ('use_potion', 'player.hp_ratio', 'gt_before')])
@pytest.mark.parametrize('condition', ['positive', 'negative', 'already', 'stale', 'background_takeover', 'unobserved_value'])
def test_semantic_owner_two_operation_families(mode, path, operator, condition):
    world = SimulatedSemanticActionWorld(mode=mode, mutate=condition not in {'negative', 'already'})
    if condition == 'already':
        if mode == 'open_menu': world.menu_open = True
        else: world.hp_ratio = 1.0; world.potion_count = 0
    executor, driver = _make_executor(world, owner='ic4-unit')
    control = RunControl(run_id='ic4-run'); control.start()
    provider = executor.scene_state_provider
    def observe(**kwargs):
        result = provider(**kwargs)
        if kwargs.get('phase') == 'after_action':
            if condition == 'unobserved_value':
                parent, key = ('ui', 'menu_open') if mode == 'open_menu' else ('player', 'hp_ratio')
                result['scene_state'][parent][key] = None
            if condition == 'stale': result['scene_state']['fresh'] = False
            if condition == 'background_takeover': control.request_stop('observed_player1_activity')
        return result
    executor.scene_state_provider = observe
    receipt = executor(envelope={'dispatch_id': 'ic4-action', 'goal_id': 'goal', 'intent_id': 'intent',
        'binding_id': 'binding', 'executor_ref': 'semantic', 'executor_kind': 'atomic_executor', 'task_type': 'action',
        'payload': {'semantic_action': mode, 'verification': {'path': path, 'operator': operator, 'expected': True},
            'max_verify_attempts': 1, 'verify_interval_ms': 0}}, node=None, plan=None, run_control=control)
    proof = receipt.payload['semantic_action_result']['causal_verification']
    assert proof['outcome'] == ('CONFIRMED' if condition == 'positive' else 'REJECTED' if condition == 'negative' or (condition == 'already' and mode == 'use_potion') else 'UNKNOWN')
    assert driver.input_clean is True


def canonical_outcome():
    world = SimulatedSemanticActionWorld(mode='open_menu')
    executor, _ = _make_executor(world, owner='ic4-canonical')
    return CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(project_path=PROJECT, max_steps=60),
        services=RuntimeServiceBundle(goal_dispatch_executor=executor, scene_state_provider=world.provider), detailed_view_projection=True)


def test_be5_rejects_unscoped_booleans_and_foreign_run_receipts():
    outcome = canonical_outcome()
    assert BrainActionClosedLoopCoordinator._semantic_verification(outcome)[0] == 'VERIFIED'
    assert BrainActionClosedLoopCoordinator._semantic_verification(replace(outcome, receipt=replace(outcome.receipt, run_state='cancelled')))[0] == 'UNVERIFIED'
    assert BrainActionClosedLoopCoordinator._semantic_verification(replace(outcome, receipt=replace(outcome.receipt, run_id='foreign')))[0] == 'UNVERIFIED'
    data = replace(outcome.result, goal_dispatch_results={}, controller_task_results={},
        data_outputs={'arbitrary': {'verified': True, 'verification_ok': True, 'closed_goal': {'state': 'COMPLETED'}}})
    assert BrainActionClosedLoopCoordinator._semantic_verification(replace(outcome, result=data))[0] == 'UNVERIFIED'


@pytest.mark.parametrize('kind', ['positive', 'already', 'negative', 'cancelled', 'stale', 'foreign_run', 'generation', 'missing', 'unknown_before'])
def test_postcondition_uses_existing_terminal_application_record(kind):
    host = ResidentApplicationHost(application_service=CanonicalApplicationRunService())
    before = scene(kind == 'already', at=time.monotonic() - .01)
    if kind == 'unknown_before': before['ui']['done'] = None
    from tests.ic5_fixtures import recording_observation_port
    recording_observation_port(host, lambda: {"ok": True, "scene_state": before})
    host.observe_environment_fresh_once()
    try:
        outcome = host.run(CanonicalApplicationRunRequest(project_path=PROJECT, max_steps=60))
        run_id = outcome.run_id
        after = scene(kind not in {'negative'}, frame='post', at=time.monotonic() + .001)
        if kind == 'stale': after['fresh'] = False
        if kind == 'generation': after['perception']['frame_manifest']['window_generation'] = 2
        if kind == 'foreign_run': after['application_run_id'] = 'another-run'
        if kind == 'missing': after = {}
        recording_observation_port(host, lambda: {'ok': True, 'scene_state': after})
        verifier = SceneStatePostconditionVerifier(host, cancel_requested=lambda: kind == 'cancelled')
        result = verifier.verify({'run': {'run_id': run_id}, 'before_scene_state': before,
            'expected_postcondition': {'scene_path': 'ui.done', 'operator': 'eq', 'expected': True}})
        assert result['observed'] is (kind == 'positive')
        assert result['outcome'] == ('CONFIRMED' if kind == 'positive' else 'NOT_OBSERVED' if kind == 'negative' else 'OBSERVATION_UNCERTAIN')
    finally:
        host.shutdown()


@pytest.mark.parametrize('condition', ['positive', 'already', 'negative', 'stale', 'foreign_action', 'cancelled'])
def test_player2_consumes_same_formal_causal_truth_and_cleanup(condition):
    from tests.test_v4_434_0_be5_observe_think_act_verify_replan_closed_loop import _setup, _projection, _services
    kernel, session, work, binding, coordinator = _setup('ic4-' + condition)
    admission = coordinator.admit_action(session_id=session.session_id, work_ref=work.work_ref,
        binding_id=binding.binding_id, current_projection=_projection(kernel, session.session_id, 'ic4-admit'))
    services, world, executor, driver = _services(mutate=condition != 'negative')
    if condition == 'already': world.menu_open = True
    original = executor.scene_state_provider
    def observe(**kwargs):
        result = original(**kwargs)
        if kwargs.get('phase') == 'after_action':
            if condition == 'stale': result['scene_state']['fresh'] = False
            if condition == 'foreign_action': result['scene_state']['action_id'] = 'another-action'
            if condition == 'cancelled': kernel.cancel_session(session.session_id, reason='ic4 exact work cancelled')
        return result
    executor.scene_state_provider = observe
    result = coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60)
    assert result.status == ('VERIFIED' if condition == 'positive' else 'FAILED' if condition == 'negative' else 'EFFECT_UNKNOWN')
    assert result.effect_known is (condition in {'positive', 'negative'})
    assert result.retry_safe is False
    assert driver.input_clean is True
    assert result.terminal_cleanup_receipt['run_id'] == result.run_id
    assert result.terminal_cleanup_receipt['terminal_input_release_confirmed'] is True
    assert coordinator._application_run_owner.snapshot(result.run_id).terminal


@pytest.mark.parametrize('snippet', [
    'from automation_studio.services.input_service import InputService as Alias\nAlias()\n',
    'from automation_studio.unified_perception import UnifiedPerceptionSceneSource as Alias\nOther=Alias\nOther()\n',
    'class ParallelEffectRegistry: pass\n',
    'class ParallelVerifierRuntime: pass\n',
    'class ParallelFreshnessScheduler: pass\n',
])
def test_causal_architecture_rejects_replacement_authorities(tmp_path, snippet):
    from automation_studio.architecture_guard import guard_source_tree
    source = tmp_path / 'automation_studio' / 'action_effect_verification.py'
    source.parent.mkdir(); source.write_text(snippet, encoding='utf-8')
    report = guard_source_tree(tmp_path)
    assert any(issue.code.startswith('CAUSAL_VERIFICATION_') for issue in report.errors)


def test_normal_installed_skill_uses_same_causal_contract_after_exact_canonical_run(reuse):
    observations = []
    verify = reuse.session._postcondition_verifier
    def record(payload):
        result = verify(payload)
        observations.append(result)
        return result
    reuse.session._postcondition_verifier = record
    assert reuse.session.start(reuse.request).accepted
    terminal = reuse.session.wait_terminal(timeout_s=15)
    assert terminal['state'] == 'COMPLETED', terminal
    verification = observations[-1]
    run_id = reuse.outcomes[0].run_id
    proof = verification['causal_verification']
    assert proof['contract'] == verdict(scene(), scene(True, frame='post', at=100.1))['contract']
    assert causal_verdict_matches(proof, run_id=run_id, action_id=run_id,
        effect_contract=verification['verification_contract'])
    assert proof['outcome'] == 'CONFIRMED' and proof['physical_causality_proven'] is False
    assert len(reuse.outcomes) == 1 and reuse.native_calls == [False, True]
    assert reuse.host.snapshot(run_id).terminal


def test_observed_intervening_run_invalidates_pre_action_baseline():
    host = ResidentApplicationHost(application_service=CanonicalApplicationRunService())
    try:
        pinned = SceneStatePostconditionVerifier.application_boundary(host)
        SceneStatePostconditionVerifier.revalidate_application_boundary(host, pinned)
        foreign = host.run(CanonicalApplicationRunRequest(project_path=PROJECT, max_steps=60))
        assert foreign.receipt.runner_started
        with pytest.raises(ValueError, match='CAUSAL_INTERVENING_APPLICATION_RUN'):
            SceneStatePostconditionVerifier.revalidate_application_boundary(host, pinned)
        rejected = host.run(CanonicalApplicationRunRequest(project_path=PROJECT, max_steps=60,
            execution_admission_check=lambda: SceneStatePostconditionVerifier.revalidate_application_boundary(host, pinned)))
        assert rejected.receipt.runner_started is False
        assert 'CAUSAL_INTERVENING_APPLICATION_RUN' in rejected.receipt.error
        assert host.health().active_run_id == ''
    finally:
        host.shutdown()


@pytest.mark.parametrize('bad_value', ['broken', float('nan'), float('inf'), True])
def test_malformed_boundary_time_is_unknown(bad_value):
    before, after = scene(), scene(True, frame='post', at=100.1)
    after['perception']['frame_manifest']['captured_at_monotonic'] = bad_value
    assert verdict(before, after)['outcome'] == 'UNKNOWN'


@pytest.mark.parametrize('condition', ['literal_receipt', 'literal_baseline', 'already_true', 'intervening_action', 'cancelled'])
def test_existing_runner_effect_node_rejects_unowned_or_conflicting_evidence(condition):
    from tests.test_gpu_observer_batch_freshness_effect_verification import _effect_plan, _effect_input, _scene
    from automation_studio.runtime_plan import RuntimeNode, RuntimeEdge
    from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
    anchor = time.monotonic()
    plan = _effect_plan(anchor, timeout_ms=10)
    nodes = {node.id: node for node in plan.nodes}
    if condition == 'literal_receipt':
        nodes['receipt'].op = 'data_literal'
        nodes['receipt'].params = {'value': nodes['receipt'].params['fixture_receipt']}
        nodes['verify'].input_bindings['action_receipt'] = replace(nodes['verify'].input_bindings['action_receipt'], source_port='value')
    if condition == 'literal_baseline':
        nodes['scene'].op = 'data_literal'
        nodes['scene'].params = {'value': nodes['scene'].params['fixture_scene']}
        nodes['verify'].input_bindings['scene_state'] = replace(nodes['verify'].input_bindings['scene_state'], source_port='value')
    if condition == 'already_true':
        nodes['scene'].params['fixture_scene'] = _scene(False, frame_id=2, captured_at=anchor - .01)
    if condition == 'intervening_action':
        plan.nodes.append(RuntimeNode(id='foreign', op='key_press', params=dict(nodes['receipt'].params)))
        plan.edges = [edge for edge in plan.edges if edge.id != 'e_receipt_verify'] + [
            RuntimeEdge('e_receipt_foreign', 'exec', 'receipt', 'success', 'foreign', 'exec_in'),
            RuntimeEdge('e_foreign_verify', 'exec', 'foreign', 'success', 'verify', 'exec_in')]
    control = RunControl(run_id='ic4-effect-node')
    def observe(**kwargs):
        if condition == 'cancelled': control.request_cancel('late post observation')
        return {'ok': True, 'status': 'fresh', 'scene_state': _scene(False, frame_id=3, captured_at=anchor + .001)}
    result = run_minimal_runtime_plan(plan, skip_wait=True, run_control=control,
        input_executor=_effect_input, scene_state_provider=lambda **kw: {'ok': True, 'scene_state': kw['node'].params['fixture_scene']},
        observation_barrier_awaiter=observe)
    payload = result.data_outputs['verify']['verification_result']
    assert payload['verified'] is False
    assert payload.get('causal_verification', {}).get('outcome') != 'CONFIRMED'


@pytest.mark.parametrize('op', ['key_press', 'double_click_target'])
def test_existing_runner_keeps_one_exact_receipt_across_input_families(op):
    from tests.test_gpu_observer_batch_freshness_effect_verification import _effect_plan, _effect_input, _scene
    from automation_studio.runtime_plan import RuntimeInputBinding
    from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
    anchor = time.monotonic()
    plan = _effect_plan(anchor)
    nodes = {node.id: node for node in plan.nodes}
    nodes['receipt'].op = op
    if op == 'double_click_target':
        nodes['target'].params['value'].update(x=20, y=30, coordinate_space='screen', target_type='point')
        nodes['receipt'].input_bindings['target'] = RuntimeInputBinding('target', 'target', 'value', 'data', 'd_target_receipt')
    def observe(**kwargs):
        return {'ok': True, 'status': 'fresh', 'scene_state': _scene(False, frame_id=3, captured_at=anchor + .001)}
    result = run_minimal_runtime_plan(plan, skip_wait=True, input_executor=_effect_input,
        scene_state_provider=lambda **kw: {'ok': True, 'scene_state': kw['node'].params['fixture_scene']},
        observation_barrier_awaiter=observe)
    assert result.data_outputs['receipt']['action_receipt'] == result.input_results['receipt']
    assert result.data_outputs['verify']['verification_result']['causal_verification']['outcome'] == 'CONFIRMED'


@pytest.mark.parametrize('condition', ['stale', 'foreign_action', 'generation', 'cached', 'before_true'])
def test_human_demonstration_reuses_same_fail_closed_observable_boundary(condition):
    from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import (
        _grounded_source, _product_packet, _executable_ref, _run, hd10d,
    )
    source = _grounded_source(prefix='ic4-' + condition)
    run = _run('ic4-hd-run')
    before = run['pre_scene_state']['state']; after = run['post_scene_state']['state']
    if condition == 'stale': after['fresh'] = False
    if condition == 'foreign_action': after['action_id'] = 'another-action'
    if condition == 'generation':
        before['perception'] = {'frame_manifest': {'source_generation': 1}}
        after['perception'] = {'frame_manifest': {'source_generation': 2}}
    if condition == 'cached': after['observed_at_ms'] = before['observed_at_ms']
    if condition == 'before_true': before['ui']['panel']['open'] = True
    packet = _product_packet(source, runs=[run], executable_ref=_executable_ref())
    with pytest.raises(hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError):
        hd10d.bind_human_demonstration_capability_candidate_verified_evidence([source], [packet], blueprint_root=ROOT)
