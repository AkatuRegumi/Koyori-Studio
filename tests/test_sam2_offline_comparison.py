"""Offline adapter protocol tests; fake masks are not SAM2/model evidence."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from dev_harness import sam2_tracking_comparison as a2
from tests.test_gtw2_temporal_spatial_teaching import moving_video
from tests.test_offline_tracking_comparison import _save_player_seeds

REGRESSION_META = {"tiers":("focused",), "area":"offline_tracking_comparison", "serial":True,
    "parallel_safe":False, "writes":("tmp_path",), "source_chain":True}


def _prepared(moving_video, tmp_path, *, first=7, last=9):
    session,record,seed,boxes=moving_video
    record=_save_player_seeds(session,record,seed,boxes)
    seed=record.spatial_keyframes[0 if first==1 else 1]
    ref=tmp_path/'reference.json'
    a2.write_json(ref,{"project_hash":session.project.project_hash,"project_id":session.project.project_id,
        "record":record.to_dict(),"seed":seed.to_dict()})
    before={p:p.read_bytes() for p in session.store.root.rglob('*') if p.is_file()}
    output=tmp_path/'a2'
    manifest=a2.prepare_window(session.store.root,record_id=record.record_id,first_frame=first,last_frame=last,
        output=output,reference_baseline=ref)
    return session,record,manifest,output,before


def test_original_replay_source_seed_pts_local_zero_and_no_dataset_write(moving_video,tmp_path):
    session,record,m,out,before=_prepared(moving_video,tmp_path)
    assert m['prompt_local_index']==0 and m['frames'][0]['frame_one_based']==7
    assert m['frames'][0]['frame_id'].endswith('.frame.6')
    assert m['seed']['pts_us']==m['frames'][0]['pts_us']
    assert m['frames'][1]['pts_us']>m['frames'][0]['pts_us']
    assert a2.validate_prepared(m,out)
    assert all(p.read_bytes()==data for p,data in before.items())
    with Image.open(out/'input'/'000000.jpg') as image:
        assert image.size==(m['frames'][0]['width'],m['frames'][0]['height'])


@pytest.mark.parametrize('field', ['prompt_local_index','pts','path','seed_review','bbox','jpeg','source'])
def test_tampered_mapping_seed_media_or_source_rejected(moving_video,tmp_path,field):
    session,record,m,out,before=_prepared(moving_video,tmp_path)
    if field=='prompt_local_index': m['prompt_local_index']=6
    if field=='pts': m['frames'][1]['pts_us']+=1
    if field=='path': m['frames'][0]['jpeg']='../outside.jpg'
    if field=='seed_review': m['seed']['review']='pending'
    if field=='bbox': m['prompt_bbox_xyxy'][0]+=1
    if field=='jpeg': (out/'input'/'000000.jpg').write_bytes(b'changed')
    if field=='source': m['project_hash']='sha256:'+'0'*64
    with pytest.raises(ValueError,match='A2_'): a2.validate_prepared(m,out)
    assert all(p.read_bytes()==data for p,data in before.items())


def test_missing_human_seed_and_reference_change_reject(moving_video,tmp_path):
    session,record,seed,boxes=moving_video
    record=_save_player_seeds(session,record,seed,boxes)
    ref=tmp_path/'reference.json'
    a2.write_json(ref,{"project_hash":'stale'})
    with pytest.raises(ValueError,match='EXACT_REVIEWED_PLAYER_SEED'):
        a2.prepare_window(session.store.root,record_id=record.record_id,first_frame=2,last_frame=4,
            output=tmp_path/'out',reference_baseline=ref)
    with pytest.raises(ValueError,match='REFERENCE_OR_SEED_CHANGED'):
        a2.prepare_window(session.store.root,record_id=record.record_id,first_frame=1,last_frame=4,
            output=tmp_path/'out',reference_baseline=ref)
    assert not (tmp_path/'out').exists()


def test_original_video_change_after_preparation_rejected(moving_video,tmp_path):
    from automation_studio.gameplay_video import video_assets, media_path
    session,record,m,out,before=_prepared(moving_video,tmp_path)
    asset=video_assets(session.project)[0]
    # Isolated fixture only, never a user recording.
    path=media_path(session.store.root,asset['media_path'])
    with path.open('ab') as f:f.write(b'concurrent fixture change')
    with pytest.raises(ValueError,match='VIDEO_CONTENT_CHANGED'):a2.validate_prepared(m,out)


class Tensor:
    def __init__(self,array): self.array=array
    def __getitem__(self,key): return Tensor(self.array[key])
    def detach(self): return self
    def float(self): return self
    def cpu(self): return self
    def numpy(self): return self.array


class Predictor:
    def __init__(self, *, empty=None, wrong_order=False, count=3):
        self.calls=[]; self.empty=empty; self.wrong_order=wrong_order; self.closed=False;self.count=count
    def init_state(self,path,**kwargs):
        self.calls.append(('init',kwargs));return {'num_frames':self.count}
    def add_new_points_or_box(self,state,**kwargs): self.calls.append(('prompt',kwargs))
    def propagate_in_video(self,state,**kwargs):
        self.calls.append(('propagate',kwargs))
        try:
            for i in range(self.count):
                mask=np.full((1,1,6,8),-1,dtype=np.float32)
                if i!=self.empty: mask[0,0,2:5,1+(i%3):4+(i%3)]=1
                yield i+int(self.wrong_order),[1],Tensor(mask)
        finally:self.closed=True
    def reset_state(self,state): self.calls.append(('reset',{}))


def _manifest(count=3):
    return {'prompt_bbox_xyxy':[1,2,4,5], 'frames':[{'local_index':i,'width':8,'height':6,
        'frame_id':f'v.frame.{234+i}','frame_one_based':235+i,'pts_us':11828000+i*50000}
        for i in range(count)]}


def test_single_original_bbox_prompt_forward_only_offload_and_unknown(tmp_path):
    predictor=Predictor(); checks=[]
    result=a2.collect_masks(predictor,_manifest(),tmp_path,check=lambda:checks.append(True))
    assert result['frames']==3 and result['stop_reason']=='WINDOW_END'
    assert result['records'][1]['bbox_xyxy']==[2,2,5,5]
    assert all(r['identity']=='UNKNOWN' and r['footpoint']=='UNKNOWN' for r in result['records'])
    assert predictor.calls[0][1]==dict(offload_video_to_cpu=True,offload_state_to_cpu=True,async_loading_frames=False)
    prompts=[kw for name,kw in predictor.calls if name=='prompt']
    assert len(prompts)==1 and prompts[0]['frame_idx']==0 and prompts[0]['obj_id']==1
    assert prompts[0]['box'].tolist()==[1,2,4,5]
    assert predictor.calls[2]==('propagate',dict(start_frame_idx=0,max_frame_num_to_track=2,reverse=False))
    assert predictor.closed and predictor.calls[-1][0]=='reset'
    analysed=a2.analyse_masks(tmp_path)
    assert analysed['records'][1]['largest_component_fraction']==1
    assert all(r['other_entity_switch']=='UNKNOWN' for r in analysed['records'])


def test_empty_mask_stops_without_reseed_and_invalid_order_releases(tmp_path):
    empty=tmp_path/'empty';empty.mkdir();p=Predictor(empty=1)
    result=a2.collect_masks(p,_manifest(),empty,check=lambda:None)
    assert result['frames']==2 and result['stop_reason']=='EMPTY_MASK'
    assert p.closed and sum(name=='prompt' for name,kw in p.calls)==1
    wrong=tmp_path/'wrong';wrong.mkdir();p=Predictor(wrong_order=True)
    with pytest.raises(RuntimeError,match='ORDER_OR_OBJECT'):
        a2.collect_masks(p,_manifest(),wrong,check=lambda:None)
    assert p.closed and p.calls[-1][0]=='reset'


def test_health_denial_does_not_initialize_model(tmp_path):
    p=Predictor()
    def denied(): raise RuntimeError('HEALTH_DENIED_FIXTURE')
    with pytest.raises(RuntimeError,match='HEALTH_DENIED'):
        a2.collect_masks(p,_manifest(),tmp_path,check=denied)
    assert p.calls==[]


def test_review_sheet_contains_requested_frames_and_is_bounded(tmp_path):
    p=Predictor();manifest=_manifest();manifest['seed']={'region':{'x':1,'y':2,'width':3,'height':3}}
    (tmp_path/'input').mkdir()
    for row in manifest['frames']:
        row['jpeg']=f"{row['local_index']:06d}.jpg"
        Image.new('RGB',(8,6)).save(tmp_path/'input'/row['jpeg'])
    a2.collect_masks(p,manifest,tmp_path,check=lambda:None);a2.analyse_masks(tmp_path)
    a2.write_json(tmp_path/'window.json',manifest)
    for name in ['A0','A1']:a2.write_json(tmp_path/f'{name}.baseline.json',{'proposals':[]})
    assert a2.review_sheet([(tmp_path,tmp_path)],[235,237],tmp_path/'review.jpg')
    with Image.open(tmp_path/'review.jpg') as image:assert image.size==(1800,520)
    with pytest.raises(ValueError,match='FRAME_BUDGET'):a2.review_sheet([],list(range(13)),tmp_path/'bad.jpg')
    with pytest.raises(ValueError,match='FRAME_MISSING'):a2.review_sheet([(tmp_path,tmp_path)],[238],tmp_path/'bad.jpg')
    assert not (tmp_path/'bad.jpg').exists()


def test_concurrent_compute_refused_and_worker_cancel_terminates(monkeypatch):
    monkeypatch.setattr(a2.subprocess,'run',lambda *a,**k:SimpleNamespace(stdout='123, python.exe, 8000\n'))
    with pytest.raises(RuntimeError,match='CONCURRENT_COMPUTE_REJECTED'): a2.check_compute_exclusivity()
    monkeypatch.setattr(a2.subprocess,'run',lambda *a,**k:SimpleNamespace(stdout='123, dwm.exe, N/A\n'))
    assert a2.check_compute_exclusivity()['known_model_process_conflicts']==0
    calls=[]
    p=SimpleNamespace(poll=lambda:None,terminate=lambda:calls.append('terminate'),
        wait=lambda **kw:calls.append('wait'))
    a2.stop_worker(p)
    assert calls==['terminate','wait']


def test_unreviewed_tail_is_explicit_offline_only_and_does_not_extend_teaching(moving_video,tmp_path):
    from dataclasses import replace
    from automation_studio.gameplay_strategy_teaching import teaching_records
    session,record,seed,boxes=moving_video
    _save_player_seeds(session,record,seed,boxes)
    prior=teaching_records(session.project)[0]
    shortened=replace(prior,end_frame_id=prior.spatial_keyframes[1].frame_id)
    session.save_gameplay_teaching(shortened,expected_revision=session.project.revision,
        expected_project_hash=session.project.project_hash,expected_record_revision=prior.revision)
    record=teaching_records(session.project)[0];seed=record.spatial_keyframes[1]
    ref=tmp_path/'reference.json';a2.write_json(ref,{'project_hash':session.project.project_hash,
        'project_id':session.project.project_id,'record':record.to_dict(),'seed':seed.to_dict()})
    before={p:p.read_bytes() for p in session.store.root.rglob('*') if p.is_file()}
    kwargs=dict(record_id=record.record_id,first_frame=7,last_frame=9,output=tmp_path/'long',reference_baseline=ref)
    with pytest.raises(ValueError,match='OUTSIDE_TEACHING'):a2.prepare_window(session.store.root,**kwargs)
    manifest=a2.prepare_window(session.store.root,**kwargs,frame_budget=150,allow_unreviewed_tail=True,continue_after_empty=True)
    assert [f['within_teaching_range'] for f in manifest['frames']]==[True,False,False]
    assert manifest['teaching_range_one_based']==[1,7] and a2.validate_prepared(manifest,tmp_path/'long')
    assert all(p.read_bytes()==data for p,data in before.items())
    manifest['experiment_limits']['allow_unreviewed_tail']=False
    with pytest.raises(ValueError,match='UNREVIEWED_TAIL_NOT_ENABLED'):a2.validate_prepared(manifest,tmp_path/'long')


def test_staged_150_frame_budget_keeps_one_state_one_prompt_and_empty_has_no_bbox(tmp_path):
    manifest=_manifest(150);manifest['experiment_limits']=a2.experiment_limits(150,continue_after_empty=True)
    p=Predictor(count=150,empty=31)
    r=a2.collect_masks(p,manifest,tmp_path,check=lambda:None)
    assert [c['completed_frames'] for c in r['stage_checkpoints']]==[30,60,100,150]
    assert r['frames']==150 and r['mask_nonempty_frames']==149
    assert r['records'][31]['bbox_xyxy'] is None and r['records'][32]['bbox_xyxy'] is not None
    assert sum(name=='init' for name,kw in p.calls)==sum(name=='prompt' for name,kw in p.calls)==1
    assert p.calls[2][1]==dict(start_frame_idx=0,max_frame_num_to_track=149,reverse=False)
    assert r['identity_accuracy']=='UNKNOWN' and r['identity_confirmed_frames_after_seed']==0
    analysed=a2.analyse_masks(tmp_path)
    assert 'EMPTY_MASK' in analysed['records'][31]['diagnostic_flags']
    assert analysed['records'][31]['bbox_xyxy'] is None
    assert 'MASK_RETURN_AFTER_GAP' in analysed['records'][32]['diagnostic_flags']
    assert analysed['records'][32]['preceding_empty_frames']==1
    assert analysed['records'][32]['geometry_review_recommendation']=='WITHHOLD'
    assert not any(row['scene_state_or_input_authority'] for row in analysed['records'])


def test_stage_resource_failure_stops_and_releases_without_reseed(tmp_path):
    p=Predictor(count=150);calls=[];m=_manifest(150);m['experiment_limits']=a2.experiment_limits(150)
    def resources():
        calls.append(1);return {'host':{'rss_bytes':a2.MAX_HOST_RSS_BYTES+1 if len(calls)>32 else 1024}}
    with pytest.raises(RuntimeError,match='HOST_RSS_BUDGET'):
        a2.collect_masks(p,m,tmp_path,check=lambda:None,resource=resources)
    assert p.closed and p.calls[-1][0]=='reset'
    assert sum(name=='prompt' for name,kw in p.calls)==1


@pytest.mark.parametrize('budget', [0,True,149,151,1000])
def test_experiment_budget_is_finite_and_explicit(budget):
    with pytest.raises(ValueError,match='BUDGET_PROFILE'):a2.experiment_limits(budget)
