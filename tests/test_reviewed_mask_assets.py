"""Two isolated H.264 sources; fixture reviews are not real-user acceptance."""
from dataclasses import replace
import json
from pathlib import Path
import shutil

import numpy as np
from PIL import Image
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox,QPushButton

from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore,AssetDatasetImporterError,_sha256_bytes
from automation_studio.reviewed_mask_assets import BUNDLE_SCHEMA,REVIEW_KEY,bundle_hash,candidate_fingerprint,load_mask_bundle,png
from automation_studio.gameplay_strategy_teaching import teaching_records,sequence_frames
from automation_studio.gameplay_spatial_teaching import spatial_seed_fingerprint
from automation_studio.gameplay_video import video_assets
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.synthetic_dataset_composer import SyntheticDatasetComposer,SyntheticCompositionProfile,SyntheticDatasetComposerError
from automation_studio.ui_qt.mask_asset_review import MaskAssetReviewDialog
from tests.test_gtw2_temporal_spatial_teaching import moving_video
from tests.test_offline_tracking_comparison import _save_player_seeds
from tests.test_gtw1_gameplay_replay_timeline import qapp

REGRESSION_META={"tiers":("focused",),"area":"reviewed_mask_assets","serial":True,"parallel_safe":False,
    "writes":("tmp_path",),"source_chain":True}


@pytest.fixture
def masks(moving_video,tmp_path):
    session,record,seed,boxes=moving_video
    _save_player_seeds(session,record,seed,boxes);record=teaching_records(session.project)[0]
    seed=record.spatial_keyframes[0];asset=video_assets(session.project)[0]
    source={'dataset_id':session.project.project_id,'project_hash':session.project.project_hash,
        'sequence_id':record.sequence_id,'video_sha256':asset['media_sha256'],'index_sha256':asset['index_sha256'],
        'record_id':record.record_id,'record_revision':record.revision,'seed_fingerprint':spatial_seed_fingerprint(seed)}
    producer={'name':'synthetic_fixture_masks_not_real_model','version':'fixture-v1',
        'weights_sha256':'sha256:'+'a'*64,'implementation_sha256':'sha256:'+'b'*64,'config_sha256':'sha256:'+'c'*64}
    out=tmp_path/'bundle';out.mkdir();rows=[];frames=sequence_frames(session.project,record.sequence_id)
    for i in [0,1,6]:
        rgb=session.video_frame_for_id(frames[i].frame_id,expected_project_hash=session.project.project_hash)
        mask=np.zeros((rgb.height,rgb.width),np.uint8);b=boxes[i]
        mask[int(b.y):int(b.y+b.height),int(b.x):int(b.x+b.width)]=255
        image=png(Image.frombytes('RGB',(rgb.width,rgb.height),rgb.rgb));mask_bytes=png(Image.fromarray(mask))
        (out/f'f{i}.png').write_bytes(image);(out/f'm{i}.png').write_bytes(mask_bytes)
        row={'frame_id':frames[i].frame_id,'frame_one_based':i+1,'pts_us':rgb.pts_us,'width':rgb.width,'height':rgb.height,
            'rgb_path':f'f{i}.png','mask_path':f'm{i}.png','rgb_sha256':_sha256_bytes(rgb.rgb),
            'rgb_png_sha256':_sha256_bytes(image),'mask_sha256':_sha256_bytes(mask_bytes),
            'status':'UNREVIEWED','eligibility_blockers':[]}
        row['candidate_id']=candidate_fingerprint(source,producer,row);rows.append(row)
    payload={'schema':BUNDLE_SCHEMA,'dataset_locator':str(session.store.root),'source':source,'producer':producer,'candidates':rows}
    payload['bundle_hash']=bundle_hash(payload);path=out/'mask_candidates.json';path.write_text(json.dumps(payload),encoding='utf-8')
    dest=tmp_path/'library';AnnotationProjectStore(dest).create(project_id='review.dest',display_name='Review fixture',classes=['training_target','controlled_entity'])
    store=TrainingAssetLibraryStore(dest);store.load()
    before={p:p.read_bytes() for p in session.store.root.rglob('*') if p.is_file()}
    yield path,store,payload,session
    assert all(p.read_bytes()==data for p,data in before.items())


def qualify(path,store,ids,**kwargs):
    return store.review_mask_candidates(path,ids,decision='QUALIFIED',visibility='COMPLETE',class_name='controlled_entity',
        inspected=True,expected_revision=store.load().revision,**kwargs)


def test_unreviewed_rejected_missing_inspection_class_visibility_and_source_destination_fail(masks):
    path,store,payload,session=masks;ids=[r['candidate_id'] for r in payload['candidates']]
    with pytest.raises(AssetDatasetImporterError,match='NOT_QUALIFIED'):store.import_reviewed_masks(path,ids)
    for fields in [dict(inspected=False),dict(visibility='UNKNOWN'),dict(class_name='')]:
        args=dict(decision='QUALIFIED',visibility='COMPLETE',class_name='controlled_entity',inspected=True);args.update(fields)
        with pytest.raises(AssetDatasetImporterError):store.review_mask_candidates(path,ids,**args)
    with pytest.raises(AssetDatasetImporterError,match='SOURCE_READ_ONLY'):
        qualify(path,TrainingAssetLibraryStore(session.store.root),ids)
    assert not store.load().assets and not store.load().extras
    for decision in ['REJECTED','NEEDS_CORRECTION','UNREVIEWED']:
        store.review_mask_candidates(path,ids,decision=decision,inspected=True)
        with pytest.raises(AssetDatasetImporterError,match='NOT_QUALIFIED'):store.import_reviewed_masks(path,ids)


def test_review_commit_reload_dedup_portability_and_original_mask_are_hash_pinned(masks,tmp_path):
    path,store,payload,session=masks;ids=[r['candidate_id'] for r in payload['candidates']]
    qualify(path,store,ids[:1]);reloaded=TrainingAssetLibraryStore(store.project_root)
    assert reloaded.load().extras[REVIEW_KEY][ids[0]]['visibility']=='COMPLETE'
    with pytest.raises(AssetDatasetImporterError,match='NOT_QUALIFIED'):reloaded.import_reviewed_masks(path,ids)
    result=reloaded.import_reviewed_masks(path,ids[:1],expected_revision=reloaded.load().revision)
    assert len(result.imported_assets)==1 and not reloaded.annotation_store.load().annotations
    asset=result.imported_assets[0];proof=asset.extras['reviewed_mask_provenance']
    assert proof['frame_id']==payload['candidates'][0]['frame_id'] and proof['pts_us']==0
    assert proof['review']['semantic_class_name']=='controlled_entity'
    sprite=Image.open(store.project_root/asset.sprite_relative_path);mask=Image.open(store.project_root/asset.mask_relative_path)
    assert sprite.mode=='RGBA' and np.array_equal(np.asarray(sprite)[:,:,3],np.asarray(mask))
    original=store.project_root/asset.extras['provenance_files'][0]['path']
    assert _sha256_bytes(original.read_bytes())==payload['candidates'][0]['mask_sha256']
    again=reloaded.import_reviewed_masks(path,ids[:1],expected_revision=result.library.revision)
    assert again.deduplicated_asset_ids==(asset.asset_id,) and again.library.revision==result.library.revision
    copied=tmp_path/'moved';shutil.copytree(store.project_root,copied)
    assert TrainingAssetLibraryStore(copied).load().library_hash==again.library.library_hash
    text=(copied/'asset_library/asset_library.json').read_text(encoding='utf-8')
    assert str(tmp_path) not in text


def test_class_mapping_and_true_background_gate_then_existing_composer_small_fixture(masks):
    path,store,payload,session=masks;identity=payload['candidates'][0]['candidate_id'];qualify(path,store,[identity])
    asset=store.import_reviewed_masks(path,[identity]).imported_assets[0];composer=SyntheticDatasetComposer(store.project_root)
    assert composer.validate_asset_inputs({asset.asset_id:1})['background_validation']=='NOT_PERFORMED'
    with pytest.raises(SyntheticDatasetComposerError,match='CLASS_MISMATCH'):composer.validate_asset_inputs({asset.asset_id:0})
    bg=store.annotation_store.import_detached_frame(png(Image.new('RGB',(320,200),'#253546')),suffix='.png',
        source_kind='fixture_known_target_free',source_name='blank.png',expected_revision=store.annotation_store.load().revision).frame
    args=dict(background_frame_ids=[bg.frame_id],asset_class_map={asset.asset_id:1})
    with pytest.raises(SyntheticDatasetComposerError,match='TARGET_FREE_BACKGROUND_REVIEW_REQUIRED'):
        composer.compose(**args,profile=SyntheticCompositionProfile(sample_count=1))
    evidence={bg.frame_id:{'human_inspected':True,'target_free':True,'content_sha256':bg.content_sha256,'class_names':['controlled_entity']}}
    result=composer.compose(**args,profile=SyntheticCompositionProfile(sample_count=1,min_objects_per_frame=1,max_objects_per_frame=1,
        extras={'target_free_background_reviews':evidence}))
    assert result.commit.committed and len(result.commit.frames)==1
    assert result.project.annotations[-1].class_id==1
    assert result.project.annotations[-1].extras['source_asset_visibility']=='COMPLETE'
    store.annotation_store.add_annotation(frame_id=bg.frame_id,class_id=1,bbox={'x':1.0,'y':1.0,'width':10.0,'height':12.0},
        expected_revision=store.annotation_store.load().revision)
    with pytest.raises(SyntheticDatasetComposerError,match='BACKGROUND_TARGET_ANNOTATED'):
        composer.compose(**args,profile=SyntheticCompositionProfile(sample_count=1,require_annotation_free_backgrounds=False,
            extras={'target_free_background_reviews':evidence}))


def test_class_rename_preserves_reviewed_asset_and_background_proof(masks):
    from automation_studio.reviewed_mask_assets import import_reviewed_scene_annotations
    from automation_studio.synthetic_dataset_composer import target_free_review_matches
    from automation_studio.training_dataset_project import TARGET_FREE_BACKGROUND_REVIEW_KEY

    path, store, payload, _ = masks
    first_id, second_id = [row["candidate_id"] for row in payload["candidates"][:2]]
    qualify(path, store, [first_id, second_id])
    asset = store.import_reviewed_masks(path, [first_id]).imported_assets[0]
    library = store.load()
    dataset = store.annotation_store
    bg = dataset.import_detached_frame(
        png(Image.new("RGB", (320, 200), "#253546")), suffix=".png",
        source_kind="fixture_known_target_free", source_name="blank.png",
        expected_revision=dataset.load().revision,
    ).frame
    project = dataset.load()
    reviewed = dataset.review_target_free_backgrounds(
        {bg.frame_id: bg.content_sha256}, ["controlled_entity"], inspected=True,
        expected_revision=project.revision, expected_project_hash=project.project_hash,
    )
    renamed = dataset.update_classes(
        renames={1: "player"}, appended_names=["boss"],
        expected_revision=reviewed.revision, expected_project_hash=reviewed.project_hash,
    )
    proof = renamed.extras[TARGET_FREE_BACKGROUND_REVIEW_KEY][bg.frame_id]
    assert proof == reviewed.extras[TARGET_FREE_BACKGROUND_REVIEW_KEY][bg.frame_id]
    assert target_free_review_matches(proof, bg, renamed, {1})
    assert not target_free_review_matches(proof, bg, renamed, {1, 2})
    assert store.load() == library
    assert store.import_reviewed_masks(path, [first_id]).deduplicated_asset_ids == (asset.asset_id,)
    assert store.import_reviewed_masks(path, [second_id]).imported_assets
    composer = SyntheticDatasetComposer(store.project_root)
    result = composer.compose(
        background_frame_ids=[bg.frame_id], asset_class_map={asset.asset_id: 1},
        profile=SyntheticCompositionProfile(sample_count=1, min_objects_per_frame=1, max_objects_per_frame=1),
    )
    assert result.commit.committed and result.project.annotations[-1].class_id == 1
    with pytest.raises(SyntheticDatasetComposerError, match="CLASS_MISMATCH"):
        composer.validate_asset_inputs({asset.asset_id: 2})
    real = import_reviewed_scene_annotations(
        dataset, store, path, [second_id], partition="train", full_scene_reviewed=True,
        expected_revision=result.project.revision, expected_project_hash=result.project.project_hash,
        expected_library_revision=store.load().revision,
    )
    assert real.project.annotations[-1].class_id == 1


def test_correction_is_separate_partial_visible_and_undo_not_importable(masks,tmp_path):
    path,store,payload,session=masks;row=payload['candidates'][0];identity=row['candidate_id']
    raw=(path.parent/row['mask_path']).read_bytes();mask=np.array(Image.open(path.parent/row['mask_path']))
    mask[:int(np.where(mask>0)[0].mean()),:]=0;correction=tmp_path/'manual.png';Image.fromarray(mask).save(correction)
    store.review_mask_candidates(path,[identity],decision='NEEDS_CORRECTION',inspected=True,correction_path=correction)
    store.review_mask_candidates(path,[identity],decision='QUALIFIED',visibility='PARTIAL',class_name='controlled_entity',inspected=True)
    asset=store.import_reviewed_masks(path,[identity]).imported_assets[0]
    assert (path.parent/row['mask_path']).read_bytes()==raw
    review=asset.extras['reviewed_mask_provenance']['review'];assert review['visibility']=='PARTIAL'
    assert review['effective_mask_sha256']!=review['original_mask_sha256']
    assert asset.sprite_height<28
    bg=store.annotation_store.import_detached_frame(png(Image.new('RGB',(320,200),'#253546')),suffix='.png',
        source_kind='fixture_known_target_free',source_name='blank.png',expected_revision=store.annotation_store.load().revision).frame
    evidence={bg.frame_id:{'human_inspected':True,'target_free':True,'content_sha256':bg.content_sha256,'class_names':['controlled_entity']}}
    composer=SyntheticDatasetComposer(store.project_root);args=dict(background_frame_ids=[bg.frame_id],asset_class_map={asset.asset_id:1})
    with pytest.raises(SyntheticDatasetComposerError,match='PARTIAL_ASSET_EXPLICIT_SELECTION_REQUIRED'):
        composer.compose(**args,profile=SyntheticCompositionProfile(sample_count=1,extras={'target_free_background_reviews':evidence}))
    composed=composer.compose(**args,profile=SyntheticCompositionProfile(sample_count=1,
        extras={'target_free_background_reviews':evidence,'allow_partial_reviewed_assets':True}))
    assert composed.project.annotations[-1].extras['source_asset_visibility']=='PARTIAL'
    store.review_mask_candidates(path,[identity],decision='UNREVIEWED',inspected=True)
    with pytest.raises(AssetDatasetImporterError,match='NOT_QUALIFIED'):store.import_reviewed_masks(path,[identity])
    assert len(store.load().assets)==1  # Undo review never silently deletes an installed asset.


def test_exact_batch_selection_cas_and_import_failure_roll_back(masks,monkeypatch):
    path,store,payload,session=masks;ids=[r['candidate_id'] for r in payload['candidates']]
    with pytest.raises(AssetDatasetImporterError,match='NOT_FOUND'):qualify(path,store,ids+['missing'])
    qualify(path,store,ids);before=store.path.read_bytes()
    with pytest.raises(AssetDatasetImporterError,match='REVISION_CONFLICT'):store.import_reviewed_masks(path,ids,expected_revision=0)
    def fail(*args):raise OSError('isolated simulated metadata commit failure')
    monkeypatch.setattr(store,'_atomic_write_library',fail)
    with pytest.raises(OSError):store.import_reviewed_masks(path,ids)
    assert store.path.read_bytes()==before and not list(store.root.rglob('*.png'))


@pytest.mark.parametrize('field',['mask','rgb','pts','path','producer','source','machine_qualified','blocker'])
def test_changed_payload_source_or_unqualified_transport_refused(masks,field):
    path,store,payload,session=masks;row=payload['candidates'][0]
    if field in ['mask','rgb']:(path.parent/row[field+'_path']).write_bytes(b'changed')
    if field=='pts':row['pts_us']+=1
    if field=='path':row['mask_path']='../escape.png'
    if field=='producer':payload['producer'].pop('weights_sha256')
    if field=='source':payload['source']['project_hash']='sha256:'+'e'*64
    if field=='machine_qualified':row['status']='QUALIFIED'
    if field=='blocker':row['eligibility_blockers']=['MASK_RETURN_AFTER_GAP']
    if field not in ['mask','rgb']:
        for r in payload['candidates']:r['candidate_id']=candidate_fingerprint(payload['source'],payload['producer'],r)
        payload['bundle_hash']=bundle_hash(payload);path.write_text(json.dumps(payload),encoding='utf-8')
    with pytest.raises((AssetDatasetImporterError,ValueError,FileNotFoundError)):load_mask_bundle(path)
    assert not store.load().assets


def test_normal_asset_importer_button_uses_same_store_and_cancel_has_no_review(masks,qapp,monkeypatch):
    from PySide6.QtWidgets import QFileDialog,QDialog
    from automation_studio.ui_qt.asset_importer import AssetImporterWindow
    path,store,payload,session=masks
    monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *a,**k:(str(path),'JSON'))
    seen=[]
    def preview_only(dialog):
        seen.append((dialog.store.project_root,len(dialog.bundle.candidates)));return QDialog.Rejected
    monkeypatch.setattr(MaskAssetReviewDialog,'exec',preview_only)
    window=AssetImporterWindow(store.project_root);window.show();qapp.processEvents()
    button=next(b for b in window.findChildren(QPushButton) if b.text()=='审核视频 Mask 候选…')
    QTest.mouseClick(button,Qt.LeftButton)
    assert seen==[(store.project_root,3)] and not store.load().extras and not store.load().assets
    window.close()


def test_exporter_ranks_only_unreviewed_candidates_before_first_loss(masks,tmp_path):
    from dev_harness.sam2_tracking_comparison import prepare_window,export_mask_candidates,digest,write_json
    path,store,payload,session=masks;record=teaching_records(session.project)[0]
    ref=tmp_path/'ref.json';write_json(ref,{'project_id':session.project.project_id,'project_hash':session.project.project_hash,
        'record':record.to_dict(),'seed':record.spatial_keyframes[0].to_dict()})
    run=tmp_path/'offline-fixture';m=prepare_window(session.store.root,record_id=record.record_id,first_frame=1,last_frame=9,
        output=run,reference_baseline=ref);(run/'masks').mkdir();records=[]
    for i,f in enumerate(m['frames']):
        mask=Image.new('L',(f['width'],f['height']),0)
        if i!=5:
            from PIL import ImageDraw
            ImageDraw.Draw(mask).rectangle((20+i,20,45+i,55),fill=255)
        mp=run/'masks'/f'{i}.png';mask.save(mp)
        records.append({**f,'mask':f'masks/{i}.png','mask_sha256':digest(mp),'mask_area_px':int(np.count_nonzero(mask)),
            'bbox_xyxy':list(mask.getbbox()) if mask.getbbox() else None,
            'diagnostic_flags':['FRAGMENTED_MASK'] if i==2 else (['EMPTY_MASK'] if i==5 else [])})
    write_json(run/'A2.analysed.json',{'prompt_calls':1,'reverse':False,'records':records,'model_assets':{'official_commit':'isolated-fixture-not-model-proof',
        'checkpoint_sha256':'a'*64,'predictor_sha256':'b'*64,'config_sha256':'c'*64,'config':'fixture.yaml'}})
    result=export_mask_candidates(run,tmp_path/'preview',maximum=4)
    assert all(c['status']=='UNREVIEWED' and c['frame_one_based']<6 and c['frame_one_based']!=3 for c in result['candidates'])
    assert len(result['candidates'])>=2
    assert not store.load().assets and not store.load().extras
    assert load_mask_bundle(tmp_path/'preview/mask_candidates.json')


def test_actual_qt_selection_review_cancel_and_explicit_import(masks,qapp,monkeypatch):
    path,store,payload,session=masks;notices=[]
    monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:notices.append(a[-1]))
    monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:None)
    dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents();dialog.items.setCurrentRow(0)
    assert dialog.preview.pixmap() is not None and not dialog.preview.pixmap().isNull()
    dialog.select_range();assert len(dialog.selected_ids())==3
    button=next(b for b in dialog.findChildren(QPushButton) if b.text()=='记录合格')
    QTest.mouseClick(button,Qt.LeftButton);assert notices and not store.load().extras
    dialog.class_name.setCurrentText('controlled_entity');dialog.visibility.setCurrentIndex(1);dialog.inspected.setChecked(True)
    from PySide6.QtCore import QItemSelectionModel
    for i in range(dialog.items.count()):dialog.items.setCurrentItem(dialog.items.item(i),QItemSelectionModel.NoUpdate)
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    QTest.mouseClick(button,Qt.LeftButton);assert len(store.load().extras[REVIEW_KEY])==3 and not store.load().assets
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.No)
    QTest.mouseClick(dialog.import_button,Qt.LeftButton);assert not store.load().assets
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    QTest.mouseClick(dialog.import_button,Qt.LeftButton);assert len(store.load().assets)==3
    dialog.close();reopened=MaskAssetReviewDialog(store,path)
    assert 'QUALIFIED' in reopened.items.item(0).text();reopened.close()
