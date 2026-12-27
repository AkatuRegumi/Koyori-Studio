"""Synthetic algorithm checks and existing Replay/seed/report contract only."""
from dataclasses import replace
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from automation_studio.training_dataset_project import BoundingBox, FrameRecord, TrainingDatasetProjectError
from automation_studio.track_assisted_annotation import TrackerParameters, OpenCvTemplateTracker
from automation_studio.gameplay_strategy_teaching import sequence_frames
from automation_studio.gameplay_spatial_teaching import SpatialTeachingKeyframe
from dev_harness.tracking_comparison import FlowParameters, SparseFlowCandidate, compare_window
from tests.test_gtw2_temporal_spatial_teaching import moving_video

REGRESSION_META = {"tiers":("focused",), "area":"offline_tracking_comparison", "serial":True,
    "parallel_safe":False, "writes":("tmp_path",), "source_chain":True}


@pytest.fixture(autouse=True)
def single_cv_thread():
    threads=cv2.getNumThreads(); cv2.setNumThreads(1)
    yield
    cv2.setNumThreads(threads)


def _sequence(*, camera=(0,0), motion=(3,1), count=12, damage=None):
    random=np.random.default_rng(317)
    background=random.integers(15,60,(220,320),np.uint8)
    texture=random.integers(65,245,(48,56),np.uint8)
    frames=[]; images={}; boxes=[]
    for i in range(count):
        image=cv2.warpAffine(background,np.float32([[1,0,camera[0]*i],[0,1,camera[1]*i]]),(320,220))
        x,y=84+(motion[0]+camera[0])*i,72+(motion[1]+camera[1])*i
        patch=texture
        if damage=="animation" and i>=4: patch=random.integers(65,245,texture.shape,np.uint8)
        if not (damage=="occlusion" and i>=4): image[y:y+48,x:x+56]=patch
        frame=FrameRecord(f"frame.{i}",f"frames/f{i}.png",320,220,"sha256:"+"a"*64,"imported","fixture",
            {"capture_sequence":{"sequence_id":"sequence.synthetic","sequence_index":i}})
        frames.append(frame); images[frame.frame_id]=image; boxes.append(BoundingBox(x,y,56,48))
    return frames,images,boxes


def _run(frames,images,box,*,candidate=None,cancelled=None):
    candidate=candidate or SparseFlowCandidate()
    return candidate.propose_forward(project_root=Path("."),frames=frames,keyframe_index=0,keyframe_bbox=box,
        class_id=0,batch_id="synthetic",parameters=TrackerParameters(max_frames=len(frames)-1),
        frame_loader=lambda f:images[f.frame_id],cancelled=cancelled)


@pytest.mark.parametrize("camera,motion", [((0,0),(3,1)),((2,1),(-1,2))])
def test_foreground_motion_and_camera_translation(camera,motion):
    frames,images,boxes=_sequence(camera=camera,motion=motion)
    candidate=SparseFlowCandidate(); predictions,reason,_=_run(frames,images,boxes[0],candidate=candidate)
    assert reason=="END_OF_SEQUENCE" and len(predictions)==11
    for p,b in zip(predictions,boxes[1:]):
        assert abs(p.bbox.x-b.x)<1.5 and abs(p.bbox.y-b.y)<1.5
        assert p.decision=="pending" and p.recommendation=="needs_review"
        assert p.extras["score_semantics"]!="identity_probability"
    assert any(d["background_inliers"]>=12 for d in candidate.diagnostics)


@pytest.mark.parametrize("damage", ["occlusion","animation"])
def test_appearance_loss_never_grants_identity(damage):
    frames,images,boxes=_sequence(damage=damage)
    candidate=SparseFlowCandidate(); predictions,reason,stopped=_run(frames,images,boxes[0],candidate=candidate)
    assert all(p.decision=="pending" for p in predictions)
    assert reason in {"FOREGROUND_FEATURES_LOST","FOREGROUND_MOTION_INCONSISTENT","FOREGROUND_SUPPORT_COLLAPSED",
        "END_OF_SEQUENCE","CENTER_JUMP"}
    # Neither retaining points nor refusing a frame is an identity verdict.
    assert all("identity_verified" not in p.to_dict() for p in predictions)
    if reason=="END_OF_SEQUENCE":
        assert any("APPEARANCE_CHANGE_OR_DRIFT" in d["flags"] for d in candidate.diagnostics[3:])
    else: assert stopped


def test_low_texture_dimension_sequence_cancel_and_budget():
    frames,images,boxes=_sequence()
    blank={key:np.zeros_like(value) for key,value in images.items()}
    assert _run(frames,blank,boxes[0])[1]=="INSUFFICIENT_SEED_FEATURES"
    assert _run(frames,images,boxes[0],cancelled=lambda:True)[1]=="CANCELLED"
    images[frames[2].frame_id]=images[frames[2].frame_id][:100]
    assert _run(frames,images,boxes[0])[1]=="FRAME_DIMENSIONS_CHANGED"
    frames,images,boxes=_sequence()
    frames[2]=replace(frames[2],extras={"capture_sequence":{"sequence_id":"other"}})
    predictions,reason,stopped=_run(frames,images,boxes[0])
    assert reason=="SEQUENCE_BOUNDARY_REACHED" and len(predictions)==1 and stopped=="frame.2"
    frames,images,boxes=_sequence()
    assert _run(frames,images,boxes[0],candidate=SparseFlowCandidate(FlowParameters(wall_budget_s=1e-8)))[1]=="WALL_BUDGET_REACHED"


@pytest.mark.parametrize("kwargs", [{"max_points":1000},{"min_points":2},{"fb_error_px":0},
    {"min_consensus":0.1},{"wall_budget_s":float('inf')},{"max_pixels":0}])
def test_bounded_flow_parameters(kwargs):
    with pytest.raises(ValueError): SparseFlowCandidate(FlowParameters(**kwargs))


def _save_player_seeds(session,record,seed,boxes):
    frames=sequence_frames(session.project,record.sequence_id)
    first=replace(seed,role="player",shape="rectangle")
    second=SpatialTeachingKeyframe(frames[6].frame_id,session.video_pts_for_frame(frames[6].frame_id),
        "player","rectangle",boxes[6],review="human_reviewed")
    record=replace(record,kind="observation",spatial_keyframes=(first,second))
    session.save_gameplay_teaching(record,expected_revision=session.project.revision,expected_project_hash=session.project.project_hash)
    return record


def test_existing_replay_two_windows_unknown_reports_pts_and_no_asset_write(moving_video,tmp_path):
    session,record,seed,boxes=moving_video
    record=_save_player_seeds(session,record,seed,boxes)
    before={p:p.read_bytes() for p in session.store.root.rglob('*') if p.is_file()}
    original=Path('automation_studio/track_assisted_annotation.py').read_bytes()
    for first,last in [(1,5),(7,9)]:
        output=tmp_path/f"result-{first}"
        summary=compare_window(session.store.root,record_id=record.record_id,first_frame=first,last_frame=last,output=output)
        assert summary['identity_accuracy']=='UNKNOWN'
        assert summary['human_seed']['frame_id'].endswith(f".frame.{first-1}")
        for name in ['A0','A1']:
            raw=json.loads((output/f'{name}.baseline.json').read_text())
            report=json.loads((output/f'{name}.report.json').read_text())
            assert report['metrics']['reviewed_visible_frames']==0 and report['metrics']['correct_coverage_reviewed_visible'] is None
            assert len(report['frames'])==last-first
            assert all(f['human_verdict']=='unknown' and type(f['pts_us']) is int for f in report['frames'])
            assert raw['seed']==summary['human_seed']
        with Image.open(output/'review.jpg') as image: assert image.height<=960
    assert Path('automation_studio/track_assisted_annotation.py').read_bytes()==original
    assert all(p.read_bytes()==value for p,value in before.items())


def test_missing_unreviewed_seed_invalid_scope_and_cancel_produce_no_output(moving_video,tmp_path):
    session,record,seed,boxes=moving_video
    with pytest.raises(ValueError,match='SAVED_TEACHING'):
        compare_window(session.store.root,record_id=record.record_id,first_frame=1,last_frame=5,output=tmp_path/'absent')
    record=_save_player_seeds(session,record,seed,boxes)
    for first,last in [(2,5),(5,7)]:
        with pytest.raises(ValueError,match='HUMAN_PLAYER_SEED'):
            compare_window(session.store.root,record_id=record.record_id,first_frame=first,last_frame=last,output=tmp_path/'absent')
    with pytest.raises(ValueError,match='CANCELLED'):
        compare_window(session.store.root,record_id=record.record_id,first_frame=1,last_frame=5,
            output=tmp_path/'absent',cancelled=lambda:True)
    with pytest.raises(ValueError,match='WINDOW_BUDGET'):
        compare_window(session.store.root,record_id=record.record_id,first_frame=1,last_frame=90,output=tmp_path/'absent')
    with pytest.raises(ValueError,match='OUTSIDE_DATASET'):
        compare_window(session.store.root,record_id=record.record_id,first_frame=1,last_frame=5,output=session.store.root/'unsafe')
    assert not (tmp_path/'absent').exists() and not (session.store.root/'unsafe').exists()


@pytest.mark.parametrize('kind',['pending','duplicate'])
def test_seed_review_and_uniqueness_required(moving_video,tmp_path,kind):
    session,record,seed,boxes=moving_video
    player=replace(seed,role='player',review='pending' if kind=='pending' else 'human_reviewed')
    record=replace(record,spatial_keyframes=(player,) if kind=='pending' else (player,player))
    if kind=='duplicate':
        before=session.store.path.read_bytes()
        with pytest.raises(TrainingDatasetProjectError,match='ANCHOR_DUPLICATE'):
            session.save_gameplay_teaching(record,expected_revision=session.project.revision,expected_project_hash=session.project.project_hash)
        assert session.store.path.read_bytes()==before
        return
    session.save_gameplay_teaching(record,expected_revision=session.project.revision,expected_project_hash=session.project.project_hash)
    with pytest.raises(ValueError,match='EXACT_HUMAN_PLAYER_SEED'):
        compare_window(session.store.root,record_id=record.record_id,first_frame=1,last_frame=5,output=tmp_path/'absent')
    assert not (tmp_path/'absent').exists()


def test_crossing_similar_objects_never_claims_identity():
    frames,images,boxes=_sequence(motion=(6,0))
    texture=images[frames[0].frame_id][72:120,84:140].copy()
    for i,frame in enumerate(frames):
        x=210-6*i
        images[frame.frame_id][72:120,x:x+56]=texture
    predictions,reason,stopped=_run(frames,images,boxes[0])
    assert all(p.recommendation=='needs_review' and p.decision=='pending' for p in predictions)
    assert all('identity_verified' not in p.to_dict() for p in predictions)


def test_source_changed_during_decode_rejects_report(moving_video,tmp_path,monkeypatch):
    session,record,seed,boxes=moving_video
    record=_save_player_seeds(session,record,seed,boxes)
    from automation_studio.replay_review_workbench import ReplayReviewSession
    method=ReplayReviewSession.video_frame_for_id
    changed=[False]
    def mutate(self,*args,**kwargs):
        rgb=method(self,*args,**kwargs)
        if not changed[0]:
            changed[0]=True
            self.store._atomic_write_unlocked(self.store._committed_project(self.project,display_name='concurrent fixture edit'))
        return rgb
    monkeypatch.setattr(ReplayReviewSession,'video_frame_for_id',mutate)
    with pytest.raises(TrainingDatasetProjectError,match='SOURCE_CHANGED|PROJECT_CHANGED'):
        compare_window(session.store.root,record_id=record.record_id,first_frame=1,last_frame=5,output=tmp_path/'absent')
    assert not (tmp_path/'absent').exists()
