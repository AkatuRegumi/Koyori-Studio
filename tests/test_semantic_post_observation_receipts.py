"""Bounded per-attempt evidence via Saved Blueprint/Canonical, isolated I/O."""
from dataclasses import replace
import json

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.action_effect_verification import terminal_receipt_truth
from tests.test_s3_physical_text_blueprint import _recording_source, _services, _owner, _semantic, _clean, isolated_product_data
from tests.test_s2_text_live_blueprints import _TextBuffer

REGRESSION_META={"tiers": ("focused",), "area": "semantic_post_observation_receipts",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.mark.parametrize('initial,cursor,expected', [('ABCDE',3,'ABDE'),('50729',2,'5729')])
@pytest.mark.parametrize('case,verdict,count', [('correct','VERIFIED',1),('transient','VERIFIED',2),
    ('wrong','REJECTED',3),('unknown','EFFECT_UNKNOWN',3),('capture','EFFECT_UNKNOWN',1),
    ('generation','EFFECT_UNKNOWN',3),('window','EFFECT_UNKNOWN',3)])
def test_canonical_records_only_actual_observations_and_never_repeats_input(tmp_path,initial,cursor,expected,case,verdict,count):
    path=_recording_source(tmp_path)
    p=load_blueprint_v2(path)
    for node in p.nodes:
        if node.id=='candidate_eval_a':
            # Change only the generic task data, not its evaluator/verifier.
            value=json.dumps(node.params).replace('13579',initial)
            node.params=json.loads(value)
        if node.id=='dispatch_a':
            payload=node.params['executor_bindings'][0]['payload_defaults']
            payload['semantic_action']='delete_backward'
            payload['verification']['expected']=expected
    save_blueprint_v2(p,path)
    world=_TextBuffer(initial,cursor)
    apply=world.apply
    def applied(request):
        apply(request)
        if case=='wrong': world.value=initial
    world.apply=applied
    samples=[]
    def observe(phase='',**kwargs):
        if phase=='after_action' and case=='capture':
            raise RuntimeError('CAPTURE_SOURCE_TARGET_DESTROYED: isolated source')
        value=world.observe(phase=phase,**kwargs)
        scene=value['scene_state']
        scene['expires_at_ms']=scene['observed_at_ms']+1200
        if phase=='after_action':
            if case=='unknown':scene['text']={}
            if case=='transient' and not samples:
                scene['text']['display'].update(value='uncertain glyph',confidence=.83144)
            if case in {'generation','window'}:
                scene['perception']['frame_manifest']['device_generation' if case=='generation' else 'window_generation']+=1
            samples.append((scene['frame_id'],scene['text'].get('display',{}).get('value')))
        return value
    services=replace(_services(world),scene_state_provider=observe)
    owner=_owner(tmp_path)
    try:
        outcome=owner.run(CanonicalApplicationRunRequest(path,skip_wait=True),services=services)
        _clean(outcome)
        assert terminal_receipt_truth(outcome.receipt.to_dict())['effect_state']==verdict
        assert world.keys==['backspace']
        semantic=_semantic(outcome)
        assert semantic['input_ok'] and semantic['input_clean']
        diag=semantic['diagnostics'];history=diag['verification_observations']
        assert diag['verify_attempts']==len(history)==count
        assert diag['max_verify_attempts']==3 and diag['verify_interval_ms']==80
        if case=='capture':
            assert history[0]['observation_error']['phase']=='after_action'
            assert 'frame_id' not in history[0] and history[0]['outcome']=='UNKNOWN'
        else:
            assert [(r['frame_id'],r['value']) for r in history]==samples
            assert len(set(r['frame_id'] for r in history))==count
            assert all(r['captured_at_monotonic'] for r in history)
            assert all(r['expires_at_ms']>r['observed_at_ms'] for r in history)
        if case=='transient':
            assert history[0]['value']=='uncertain glyph' and history[0]['confidence']==.83144
            assert history[-1]['value']==expected and history[-1]['outcome']=='CONFIRMED'
        if verdict!='VERIFIED':assert not semantic['verification_ok']
        (tmp_path/'semantic-receipt.json').write_text(json.dumps(semantic,ensure_ascii=False,indent=2),encoding='utf8')
    finally:owner.close_task_journal()
