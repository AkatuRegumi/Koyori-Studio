"""Real-size SceneState boundary replay; formal product chain, isolated I/O."""
from copy import deepcopy
from hashlib import sha256
import json
import time

import pytest

from automation_studio.brain_context_projection import (
    BrainContextProjectionError, MAX_SOURCE_PAYLOAD_BYTES,
    brain_source_facts_from_resident_context, create_brain_context_source_fact,
)
from automation_studio.resident_reuse_first_turn import _scene_semantic_payload, ResidentReuseFirstTurnCoordinator
from tests.test_s4_selected_skill_execution import execution_owner, request, finish, approve, isolated_product_data

REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_p2s1_projection",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def size(value):
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8'))


def real_size_scene(scene, scenario, family):
    """Sanitized structure/23821-byte size of the original Windows receipt.

    No production frame, user path, HWND, model response or receipt is created.
    """
    scene = deepcopy(scene)
    scene.update(schema_version='scene_state_v0_1', entities=[], measurements={}, observations={})
    if scenario == 'document':
        scene['facts'] = {}
        scene['text'] = {'primary': {'value': '13579', 'confidence': .99994,
            'coordinate_space': 'window_client', 'evidence_ids': ['resolved-ocr'],
            'source_event_ids': ['detection-ocr'], 'source_observer_ids': ['ocr-primary'],
            'words': [{'text': '13579', 'polygon': [[0,0],[20,0],[20,20],[0,20]]}]}}
    else:
        # The goal/model choice cannot ground applicability: only this actual
        # entity role supplies the matching textual semantics; booleans do not.
        scene['facts'] = {'visible': True}
        scene['text'] = {}
        scene['entities'] = [{'entity_id': 'target-1', 'role': family,
            'label': 'interactive panel', 'point': {'x': 30, 'y': 40},
            'evidence_ids': ['det-1', 'det-2']},
            {'entity_id': 'other-1', 'role': 'unrelated_object', 'evidence_ids': ['det-3']}]
        scene['measurements'] = {'target_distance': {'value': 25.5, 'unit': 'pixel', 'evidence_ids': ['det-1', 'det-2']}}
        scene['navigation'] = {'target_id': 'target-1', 'target_position': {'x': 30, 'y': 40},
            'distance': 25.5, 'evidence_ids': ['det-1', 'det-2']}
    scene['perception']['raw_detection_events'] = [{'diagnostics': 'd'*700} for _ in range(24)]
    scene['perception']['frame_manifest']['metadata'] = {'internal': 'm'*1000}
    scene['perception']['observer_activation'] = {'diagnostics': 'a'*1000}
    scene['perception']['padding'] = ''
    scene['perception']['padding'] = 'p'*(23821-size(scene))
    assert size(scene) == 23821
    return scene


@pytest.mark.parametrize('scenario', ['document', 'desktop'])
def test_large_scene_old_entries_fail_but_semantics_reach_p2s0_and_canonical(tmp_path, monkeypatch, scenario):
    service, context, registry, path, family, world, body, calls, activity, application = execution_owner(
        tmp_path, scenario=scenario, text=scenario=='document')
    handoff = service._player2_action_handoff
    supplier = handoff._fresh_scene_supplier
    scenes, projections = [], []
    def fresh():
        value = supplier()
        value['scene_state'] = real_size_scene(value['scene_state'], scenario, family)
        scenes.append(deepcopy(value['scene_state']))
        return value
    handoff._fresh_scene_supplier = fresh
    original = ResidentReuseFirstTurnCoordinator._projection_for_turn
    def project(self, **kwargs):
        result = original(self, **kwargs)
        projections.append(result[0])
        return result
    monkeypatch.setattr(ResidentReuseFirstTurnCoordinator, '_projection_for_turn', project)
    try:
        request(service, family); selected = finish(service)
        assert selected['state']=='ACCEPTED_UNEXECUTED' and not calls and not body.outcomes
        approve(service); result=finish(service)
        assert result['state']=='ACTION_RESULT',result.get('reason')
        scene=scenes[0]
        # Reproduce both unchanged legacy BE1 entry points, not an invented
        # expected exception or a manufactured final product receipt.
        with pytest.raises(BrainContextProjectionError, match='BE1_CONTEXT_PAYLOAD_TOO_LARGE'):
            brain_source_facts_from_resident_context({'sample': {'sampled_at_ms': scene['observed_at_ms'],
                'observation': scene}}, now_ms=int(time.time()*1000))
        with pytest.raises(BrainContextProjectionError, match='BE1_CONTEXT_PAYLOAD_TOO_LARGE'):
            create_brain_context_source_fact(kind='FRESH_EVIDENCE',ref='raw-replay',source_schema='scene_state_v0_1',
                payload=scene,summary='raw replay',observed_at_ms=1)
        fact=next(i.source for i in projections[0].selected if i.source.kind=='FRESH_EVIDENCE')
        payload=fact.payload
        assert fact.payload_bytes < MAX_SOURCE_PAYLOAD_BYTES and MAX_SOURCE_PAYLOAD_BYTES==12288
        for key in ('facts','entities','measurements','observed_at_ms','expires_at_ms'):
            assert payload[key]==scene[key]
        assert payload['perception']['frame_manifest']['captured_at_monotonic']==scene['perception']['frame_manifest']['captured_at_monotonic']
        assert fact.expires_at_ms-fact.observed_at_ms==1200
        assert fact.source_content_hash=='sha256:'+sha256(json.dumps(scene,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        for key in ('materialization_id','source_generation','backend_generation','device_generation','window_generation'):
            assert payload['perception']['frame_manifest'][key]==scene['perception']['frame_manifest'][key]
        if scenario=='document': assert payload['text']['primary']['value']=='13579'
        else: assert payload['entities'][0]['role']==family
        assert payload==_scene_semantic_payload(scene)  # No mutation or semantic truncation.
        assert len(body.outcomes)==1 and body.outcomes[0].receipt.unique_runner and body.outcomes[0].receipt.standard_compiler
        assert result['execution_result']['effect_verdict']==('VERIFIED' if scenario=='document' else 'EFFECT_UNKNOWN')
        assert not body.outcomes[0].result.strategy_memory_commit_receipts
        clean=body.outcomes[0].receipt.terminal_cleanup_receipt
        assert clean['cleanup_complete'] and clean['terminal_input_release_confirmed']
        (tmp_path/'projection-sizes.json').write_text(json.dumps({'old_bytes':size(scene),'new_bytes':fact.payload_bytes}),encoding='utf8')
    finally:
        service.close(); activity.close(); application.close_task_journal()


@pytest.mark.parametrize('scenario', ['document', 'desktop'])
def test_semantic_capacity_failure_keeps_work_pending_and_allows_only_explicit_new_observation(tmp_path, monkeypatch, scenario):
    service, _, _, _, family, world, body, calls, activity, application=execution_owner(tmp_path,scenario=scenario,text=scenario=='document')
    handoff=service._player2_action_handoff; supplier=handoff._fresh_scene_supplier
    large=[True]
    def fresh():
        value=supplier()
        if large[0]: value['scene_state']['facts']['statement']='semantic-content-'*1000
        return value
    handoff._fresh_scene_supplier=fresh
    try:
        request(service,family); selected=finish(service); approve(service); blocked=finish(service)
        assert blocked['state']=='SCENE_STATE_UNAVAILABLE'
        assert blocked['reason']=='P2S1_SCENE_SEMANTIC_PAYLOAD_TOO_LARGE'
        assert blocked['action_handoff']['scene_diagnostics']['failure_stage']=='BE1_PROJECTION'
        assert blocked['execution_recovery']['available'] and not body.requests and not world.keys
        assert blocked['task_session']['status']=='PAUSED'
        assert blocked['task_session']['outstanding_work'][0]['status']=='PENDING'
        monkeypatch.setattr(service._provider_host,'invoke',lambda *a,**k:pytest.fail('No new model turn'))
        assert not approve(service,authorized=False)['accepted'] and len(calls)==1
        large[0]=False
        approve(service); result=finish(service)
        assert result['state']=='ACTION_RESULT',result.get('reason')
        assert result['request_id']==selected['request_id'] and len(body.outcomes)==1 and len(calls)==2
        assert result['execution_authorization']['reapproval'] and not result['execution_authorization']['live_input']
    finally:
        service.close(); activity.close(); application.close_task_journal()


def test_late_generic_be1_error_after_canonical_never_grants_retry(tmp_path):
    service, _, _, _, family, world, body, calls, activity, application=execution_owner(tmp_path,text=True)
    run=body.run
    def late(*a,**k):
        run(*a,**k)
        raise BrainContextProjectionError('BE1_CONTEXT_PAYLOAD_TOO_LARGE')
    body.run=late
    try:
        request(service,family);finish(service);approve(service); result=finish(service)
        assert result['state']=='EXECUTION_FAILED' and len(body.outcomes)==1 and world.keys
        assert not result['execution_recovery']['available']
        with pytest.raises(ValueError): approve(service)
        assert len(body.outcomes)==1
    finally:
        service.close();activity.close();application.close_task_journal()


@pytest.mark.parametrize('scenario', ['document', 'desktop'])
def test_metadata_and_wrong_semantics_cannot_make_selected_skill_applicable(tmp_path, scenario):
    service, _, _, _, family, world, body, calls, activity, application=execution_owner(tmp_path,scenario=scenario,text=scenario=='document')
    handoff=service._player2_action_handoff; supplier=handoff._fresh_scene_supplier
    def fresh():
        value=supplier()
        scene=real_size_scene(value['scene_state'],scenario,family)
        scene['facts']={'visible':True}
        scene['text']={}
        if scenario=='desktop': scene['entities'][0]['role']='unrelated_state'
        value['scene_state']=scene
        return value
    handoff._fresh_scene_supplier=fresh
    try:
        request(service,family);finish(service);approve(service);result=finish(service)
        assert result['state']!='ACTION_RESULT' and not body.requests and not world.keys
        assert not result['execution_recovery']['available']
    finally:
        service.close();activity.close();application.close_task_journal()
