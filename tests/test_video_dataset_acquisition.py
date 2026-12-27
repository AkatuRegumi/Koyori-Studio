"""Data-only acquisition. Synthetic fixture reviews never represent real-user approval."""
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
import pytest

from automation_studio import gameplay_spatial_teaching as spatial
from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore, _sha256_bytes
from automation_studio.authoritative_video_recording import CompressedVideoWriter, VideoRecordingOptions
from automation_studio.gameplay_strategy_teaching import make_teaching_record, sequence_frames
from automation_studio.gameplay_video import video_assets
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.reviewed_mask_assets import (prepare_candidate_batches, review_batch_paths, load_mask_bundle,
    import_reviewed_scene_annotations, png)
from automation_studio.training_dataset_project import (AnnotationProjectStore, BoundingBox, SOURCE_PARTITION_KEY,
    source_partitioned_splits, frame_source_media_ids, GeneratedFrameSpec, GeneratedAnnotationSpec)
from automation_studio.training_runner import TrainingDatasetSnapshotBuilder, verify_training_snapshot
from tests.test_reviewed_mask_assets import masks, qualify, moving_video

REGRESSION_META={"tiers":("focused",),"area":"video_dataset_acquisition","serial":True,
    "parallel_safe":False,"writes":("tmp_path",),"source_chain":True}


def offline_source(root, *, variant=1, count=9, loss=None):
    """Independent encoded RGB/PTS fixture with an explicitly authored test seed."""
    root.mkdir();scratch=root/'encoder';scratch.mkdir();sid='video.'+str(variant)*32
    writer=CompressedVideoWriter(scratch,sequence_id=sid,width=96,height=80,
        source={'authority_epoch':variant,'window_target':{'lease_id':str(variant),'profile_id':'test'}},
        options=VideoRecordingOptions(duration_s=600,prefer_nvenc=False,min_free_bytes=0,segment_s=1))
    rng=np.random.default_rng(variant)
    for i in range(count):
        pixels=rng.integers(0,255,(80,96,3),dtype=np.uint8)
        writer.write(pixels.tobytes(),10+i*.041,f'isolated.{i}',i+1)
    media,index,asset=writer.finalize();store=AnnotationProjectStore(root/'recording')
    project=store.import_video_recording(media,index,asset,new_project={'project_id':f'source.{variant}',
        'display_name':'Encoded fixture','classes':[]})
    frames=sequence_frames(project,sid)
    seed=spatial.SpatialTeachingKeyframe(frames[0].frame_id,0,'player','rectangle',BoundingBox(28,20,22,30),review='human_reviewed')
    record=make_teaching_record(project,sequence_id=sid,start_frame_id=frames[0].frame_id,end_frame_id=frames[-1].frame_id,
        kind='danger_action',description='Generic moving entity',spatial_keyframes=(seed,))
    store.save_gameplay_teaching(record,expected_revision=project.revision,expected_project_hash=project.project_hash)
    project=store.load();record=store.read_gameplay_teaching(sid,expected_project_id=project.project_id)[0]
    output=root/'tracking';manifest=spatial.prepare_window(store.root,record_id=record.record_id,first_frame=1,last_frame=count,
        output=output,frame_budget=60 if count<=60 else 150)
    (output/'masks').mkdir();rows=[]
    for i,frame in enumerate(manifest['frames']):
        mask=Image.new('L',(96,80));box=(28,20,50+i%9,50+i%5)
        if i!=loss:ImageDraw.Draw(mask).rectangle((box[0],box[1],box[2]-1,box[3]-1),fill=255)
        path=output/'masks'/f'{i}.png';mask.save(path)
        rows.append({**frame,'mask':path.relative_to(output).as_posix(),'mask_sha256':spatial.digest(path),
            'mask_area_px':int(np.count_nonzero(mask)),'bbox_xyxy':list(mask.getbbox()) if mask.getbbox() else None,
            'diagnostic_flags':[]})
    spatial.write_json(output/'A2.analysed.json',{'prompt_calls':1,'reverse':False,'records':rows,
        'model_assets':{'official_commit':'fixture-not-real-model','checkpoint_sha256':'a'*64,
            'predictor_sha256':'b'*64,'config_sha256':'c'*64}})
    return store,output


def ingest(destination, library, path, ids, *, partition='train', inspected=True, revision=None):
    p=destination.load()
    return import_reviewed_scene_annotations(destination,library,path,ids,partition=partition,full_scene_reviewed=inspected,
        expected_revision=p.revision if revision is None else revision,expected_project_hash=p.project_hash,
        expected_library_revision=library.load().revision)


def test_diverse_bounded_batches_reopen_no_automatic_truth_and_cancel(tmp_path):
    store,out=offline_source(tmp_path/'source',count=61,loss=55)
    before=store.path.read_bytes()
    index=prepare_candidate_batches(out,tmp_path/'candidates',maximum=60,minimum_gap=1,minimum_difference=0)
    report=json.loads(index.read_text());paths=review_batch_paths(index)
    assert 21<=report['selected']<=55 and len(paths)==3
    bundles=[load_mask_bundle(p) for p in paths]
    assert all(len(b.candidates)<=20 for b in bundles)
    assert all(c['status']=='UNREVIEWED' and c['frame_one_based']<56 for b in bundles for c in b.candidates)
    assert any('AFTER_LOSS' in ' '.join(r['reasons']) for r in report['excluded'])
    assert not store.load().annotations and store.path.read_bytes()==before
    with pytest.raises(InterruptedError):
        prepare_candidate_batches(out,tmp_path/'cancelled',cancelled=lambda:True)
    assert not (tmp_path/'cancelled').exists()
    bundle=paths[0];bundle.write_text('{}')
    with pytest.raises(ValueError,match='BATCH_CHANGED'):review_batch_paths(index)


def test_near_duplicates_not_padded_and_range_geometry_source_guards(tmp_path):
    store,out=offline_source(tmp_path/'source')
    index=prepare_candidate_batches(out,tmp_path/'different',maximum=60,minimum_difference=1,first_frame=2,last_frame=8)
    report=json.loads(index.read_text());assert report['selected']==1
    assert 2<=load_mask_bundle(review_batch_paths(index)[0]).candidates[0]['frame_one_based']<=8
    path=out/'A2.analysed.json';data=json.loads(path.read_text());data['records'][0]['mask_area_px']+=1
    spatial.write_json(path,data)
    with pytest.raises(ValueError,match='GEOMETRY_CHANGED'):prepare_candidate_batches(out,tmp_path/'bad')
    with pytest.raises(ValueError,match='NEW_OUTPUT'):prepare_candidate_batches(out,store.root/'bad')


@pytest.mark.parametrize('decision',['UNREVIEWED','REJECTED','NEEDS_CORRECTION'])
def test_real_ingress_requires_explicit_review_and_whole_scene_confirmation(masks,tmp_path,decision):
    path,library,payload,session=masks;ids=[payload['candidates'][0]['candidate_id']]
    destination=AnnotationProjectStore(tmp_path/'real');destination.create(project_id='real',display_name='Real',classes=['controlled_entity'])
    library.review_mask_candidates(path,ids,decision=decision,inspected=True)
    before=destination.path.read_bytes()
    with pytest.raises(ValueError,match='NOT_QUALIFIED'):ingest(destination,library,path,ids)
    qualify(path,library,ids)
    with pytest.raises(ValueError,match='FULL_SCENE'):ingest(destination,library,path,ids,inspected=False)
    assert destination.path.read_bytes()==before and not list(destination.root.rglob('*.png'))


def test_real_frame_bbox_pts_effective_mask_and_class_cas_dedup(masks,tmp_path):
    path,library,payload,session=masks;row=payload['candidates'][0];ids=[row['candidate_id']]
    mask=np.array(Image.open(path.parent/row['mask_path']));mask[:40,:]=0
    correction=tmp_path/'corrected.png';Image.fromarray(mask).save(correction)
    library.review_mask_candidates(path,ids,decision='NEEDS_CORRECTION',correction_path=correction,inspected=True)
    qualify(path,library,ids)
    destination=AnnotationProjectStore(tmp_path/'real');destination.create(project_id='real',display_name='Real',classes=['controlled_entity'])
    result=ingest(destination,library,path,ids);p=result.project;frame=p.frames[0];ann=p.annotations[0]
    assert frame.source_kind=='human_reviewed_video_frame' and ann.review_status=='confirmed' and ann.class_id==0
    assert (destination.root/frame.relative_path).read_bytes()==(path.parent/row['rgb_path']).read_bytes()
    box=Image.fromarray(mask).getbbox();assert ann.bbox==BoundingBox(box[0],box[1],box[2]-box[0],box[3]-box[1])
    proof=frame.extras['reviewed_video_source'];assert proof['pts_us']==row['pts_us'] and proof['producer']==payload['producer']
    assert proof['review']['original_mask_sha256']!=proof['effective_mask_sha256']
    assert not ingest(destination,library,path,ids).committed
    with pytest.raises(ValueError,match='REVISION'):ingest(destination,library,path,ids,revision=0)
    wrong=AnnotationProjectStore(tmp_path/'wrong');wrong.create(project_id='wrong',display_name='Wrong',classes=['training_target'])
    with pytest.raises(ValueError,match='EXACT_DESTINATION_CLASS'):ingest(wrong,library,path,ids)
    assert not wrong.load().frames
    assert source_partitioned_splits(p)=={frame.frame_id:'train'}
    with pytest.raises(ValueError,match='SOURCE_VALIDATION_REQUIRED.*single_recording_group_warning'):
        TrainingDatasetSnapshotBuilder(destination.root).build(tmp_path/'snapshot')
    assert not (tmp_path/'snapshot').exists()


def test_atomic_ingress_failure_no_orphan_and_postcommit_reload_preserves_files(masks,tmp_path,monkeypatch):
    path,library,payload,session=masks;ids=[payload['candidates'][0]['candidate_id']];qualify(path,library,ids)
    dest=AnnotationProjectStore(tmp_path/'real');dest.create(project_id='real',display_name='Real',classes=['controlled_entity'])
    before=dest.path.read_bytes();write=dest._atomic_write_unlocked
    def fail(p):raise OSError('isolated failure before commit')
    monkeypatch.setattr(dest,'_atomic_write_unlocked',fail)
    with pytest.raises(OSError):ingest(dest,library,path,ids)
    assert dest.path.read_bytes()==before and not list(dest.root.rglob('*.png'))
    def after(p):write(p);raise OSError('isolated exception after atomic replace')
    monkeypatch.setattr(dest,'_atomic_write_unlocked',after)
    with pytest.raises(ValueError,match='COMMITTED_RELOAD'):ingest(dest,library,path,ids)
    assert len(AnnotationProjectStore(dest.root).load().frames)==1


def test_two_independent_video_groups_snapshot_export_and_same_source_refusal(tmp_path):
    from automation_studio.synthetic_dataset_composer import SyntheticDatasetComposer,SyntheticCompositionProfile
    destination=AnnotationProjectStore(tmp_path/'dataset');destination.create(project_id='d',display_name='Separate sources',classes=['controlled_entity'])
    library=TrainingAssetLibraryStore(destination.root);library.load();hashes=[]
    for variant,partition in [(1,'train'),(2,'val')]:
        source,out=offline_source(tmp_path/f'source{variant}',variant=variant)
        index=prepare_candidate_batches(out,tmp_path/f'batches{variant}',maximum=2,minimum_difference=0)
        path=review_batch_paths(index)[0];bundle=load_mask_bundle(path);ids=[c['candidate_id'] for c in bundle.candidates]
        qualify(path,library,ids);ingest(destination,library,path,ids,partition=partition)
        if partition=='train':asset=library.import_reviewed_masks(path,ids[:1]).imported_assets[0]
        before=destination.path.read_bytes()
        with pytest.raises(ValueError,match='SOURCE_PARTITION_CONFLICT'):
            ingest(destination,library,path,ids,partition='val' if variant==1 else 'train')
        assert destination.path.read_bytes()==before
        hashes.append(bundle.payload['source']['video_sha256'])
    assert len(set(hashes))==2
    p=destination.load();splits=source_partitioned_splits(p);assert set(splits.values())=={'train','val'}
    for f in p.frames:
        assert splits[f.frame_id]==('train' if hashes[0] in frame_source_media_ids(p,f) else 'val')
    bg=destination.import_detached_frame(png(Image.new('RGB',(320,200),'#152536')),suffix='.png',
        source_kind='fixture_target_free',source_name='blank.png',expected_revision=p.revision).frame
    evidence={bg.frame_id:{'human_inspected':True,'target_free':True,'content_sha256':bg.content_sha256,'class_names':['controlled_entity']}}
    result=SyntheticDatasetComposer(destination.root).compose(background_frame_ids=[bg.frame_id],asset_class_map={asset.asset_id:0},
        profile=SyntheticCompositionProfile(sample_count=3,min_objects_per_frame=1,max_objects_per_frame=1,
            extras={'target_free_background_reviews':evidence}))
    p=destination.load();splits=source_partitioned_splits(p)
    assert all(splits[f.frame_id]=='train' and frame_source_media_ids(p,f)=={hashes[0]} for f in result.commit.frames)
    snapshot=TrainingDatasetSnapshotBuilder(destination.root).build(tmp_path/'snapshot')
    assert snapshot.split_counts=={'train':6,'val':2,'test':0};verify_training_snapshot(snapshot)
    manifest=json.loads((snapshot.root/'training_dataset_snapshot.json').read_text())
    assert manifest['source_partition_plan']==p.split.extras[SOURCE_PARTITION_KEY]
    destination.export_yolo_detect(tmp_path/'export')
    assert len(list((tmp_path/'export/images/val').glob('*')))==2


def test_synthetic_ancestry_cannot_cross_holdout_and_legacy_is_unchanged(masks,tmp_path):
    from automation_studio.synthetic_dataset_composer import SyntheticDatasetComposer,SyntheticCompositionProfile
    path,library,payload,session=masks;ids=[payload['candidates'][0]['candidate_id']];qualify(path,library,ids)
    asset=library.import_reviewed_masks(path,ids).imported_assets[0]
    store=library.annotation_store;assert source_partitioned_splits(store.load()) is None
    # Keep legacy fixtures/classes, import one explicitly assigned real validation source.
    ingest(store,library,path,ids,partition='val')
    background=store.import_detached_frame(png(Image.new('RGB',(320,200),'#405060')),suffix='.png',
        source_kind='fixture_background',source_name='blank.png',expected_revision=store.load().revision).frame
    composer=SyntheticDatasetComposer(store.root)
    with pytest.raises(ValueError,match='SOURCE_NOT_TRAIN'):
        composer.compose(background_frame_ids=[background.frame_id],asset_class_map={asset.asset_id:1},profile=SyntheticCompositionProfile(sample_count=1))
    synthetic=replace(store.load().frames[0],frame_id='fake-derived',source_kind='synthetic_composite',
        extras={'synthetic_recipe':{'objects':[{'reviewed_source':{'source':payload['source']}}]}})
    with pytest.raises(ValueError,match='HOLDOUT_REQUIRES_REAL'):
        source_partitioned_splits(replace(store.load(),frames=(synthetic,)))


def test_shared_producer_health_denial_and_cancel_no_model_or_orphan_process(tmp_path,monkeypatch):
    _,source=offline_source(tmp_path/'source');manifest=json.loads((source/'window.json').read_text())
    monkeypatch.setattr(spatial,'prepare_window',lambda *a,**k:manifest)
    called=[];monkeypatch.setattr(spatial.subprocess,'Popen',lambda *a,**k:called.append(a))
    output=tmp_path/'denied';output.mkdir();assets=tmp_path/'assets.json';assets.write_text('{"python":"unused"}')
    def denied():raise RuntimeError('HEALTH_DENIED')
    monkeypatch.setattr(spatial,'health_guard',denied)
    with pytest.raises(RuntimeError,match='HEALTH_DENIED'):
        spatial.run_window('unused',record_id='r',first_frame=1,last_frame=3,output=output,assets_path=assets)
    assert not called
    monkeypatch.setattr(spatial,'health_guard',lambda:None)
    class Process:
        def poll(self):return None
        def wait(self,timeout):
            if timeout==5:called.append('released');return 0
            raise spatial.subprocess.TimeoutExpired('worker',timeout)
        def terminate(self):called.append('terminate')
    monkeypatch.setattr(spatial.subprocess,'Popen',lambda *a,**k:Process())
    checks=iter([False,True])
    with pytest.raises(InterruptedError):
        spatial.run_window('unused',record_id='r',first_frame=1,last_frame=3,output=output,assets_path=assets,cancelled=lambda:next(checks))
    assert called==['terminate','released']


def test_read_only_replay_keeps_source_files_unchanged_and_rejects_store_writes(tmp_path,monkeypatch):
    source,_=offline_source(tmp_path/'source')
    before={p:p.read_bytes() for p in source.root.rglob('*') if p.is_file()}
    def recovery_forbidden(*a,**k):raise AssertionError('read-only acquisition may not perform durable recovery')
    monkeypatch.setattr(AnnotationProjectStore,'recover_recording_deletions',recovery_forbidden)
    session=ReplayReviewSession(source.root,read_only=True);session.seek_index(1);session.current_image_bytes();session.reload()
    with pytest.raises(ValueError,match='READ_ONLY'):
        session.store.import_detached_frame(png(Image.new('RGB',(16,16))),suffix='.png')
    session.close()
    assert before=={p:p.read_bytes() for p in source.root.rglob('*') if p.is_file()}
