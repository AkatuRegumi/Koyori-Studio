"""Legacy class-typo recovery. Fixtures are isolated, never real user approval."""
from copy import deepcopy
from dataclasses import replace
import json
import pytest
from PIL import Image

from automation_studio.asset_dataset_importer import (TrainingAssetLibraryStore,
    AssetDatasetImporterError, MASK_CLASS_CORRECTIONS)
from automation_studio.reviewed_mask_assets import REVIEW_KEY,load_mask_bundle,mask_review_receipt,prepare_reviewed_asset,png,_sha256_bytes
from automation_studio.synthetic_dataset_composer import SyntheticDatasetComposer,SyntheticDatasetComposerError
from tests.test_reviewed_mask_assets import masks,moving_video

REGRESSION_META={'tiers':('focused',),'area':'mask_class_correction','serial':True,
    'parallel_safe':False,'writes':('tmp_path',),'source_chain':True}


def seed_legacy(path,store,payload,name='可',import_count=2,correction=False):
    """Recreate the old, hash-valid on-disk contract, before the new class guard."""
    bundle=load_mask_bundle(path);library=store.load();extras=deepcopy(library.extras)
    reviews=extras.setdefault(REVIEW_KEY,{})
    assets=[]
    for i,row in enumerate(bundle.candidates):
        r=mask_review_receipt(bundle,row,decision='QUALIFIED',visibility='PARTIAL' if i==1 else 'COMPLETE',
            class_name=name,inspected=True);reviews[row['candidate_id']]=r
        if correction and i==0:
            _,mask=bundle.pixels(row);mask=mask.copy()
            y,x=next(zip(*mask.nonzero()));mask[y,x]=0
            data=png(Image.fromarray(mask));sha=_sha256_bytes(data)
            relative=f'asset_library/masks/review.{sha.split(":")[1]}.png'
            target=store.project_root/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            r.update(correction_relative_path=relative,effective_mask_sha256=sha)
        if i>=import_count:continue
        item=prepare_reviewed_asset(bundle,row,r,store.project_root);assets.append(item.record)
        for relative,contents in ((item.record.sprite_relative_path,item.sprite_png),
                (item.record.mask_relative_path,item.mask_png))+item.auxiliary_files:
            p=store.project_root/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(contents)
    store._atomic_write_library(store._with_hash(library.project_id,library.revision+1,
        tuple(library.assets)+tuple(assets),extras))
    return store.load()


def files(root):return {p.relative_to(root):p.read_bytes() for p in root.rglob('*') if p.is_file()}


@pytest.mark.parametrize('old_name',['可','メモ'])
def test_successors_preserve_pixels_history_and_normal_reimport_deduplicates(masks,old_name):
    path,store,payload,_=masks;before=seed_legacy(path,store,payload,old_name);prior=files(store.project_root)
    plan=store.preview_mask_class_correction(old_name,'controlled_entity')
    assert plan['review_count']==3 and len(plan['asset_replacements'])==2
    result=store.correct_mask_review_classes(plan,confirmed=True)
    assert result.revision==before.revision+1 and len(result.assets)==4
    assert all((store.project_root/p).read_bytes()==v for p,v in prior.items() if p.name!='asset_library.json')
    assert all(r['semantic_class_name']=='controlled_entity' for r in result.extras[REVIEW_KEY].values())
    assert [a.to_dict() for a in result.assets[:2]]==[a.to_dict() for a in before.assets]
    assert len(store.active_assets(result))==2
    by_id={a.asset_id:a for a in result.assets}
    for old,new in plan['asset_replacements'].items():
        a,b=by_id[old],by_id[new]
        assert a.source_region==b.source_region and a.source_sha256==b.source_sha256
        assert (store.project_root/a.sprite_relative_path).read_bytes()==(store.project_root/b.sprite_relative_path).read_bytes()
        assert (store.project_root/a.mask_relative_path).read_bytes()==(store.project_root/b.mask_relative_path).read_bytes()
        assert a.extras['reviewed_mask_provenance']['pts_us']==b.extras['reviewed_mask_provenance']['pts_us']
    retry=store.correct_mask_review_classes(plan,confirmed=True);assert retry.library_hash==result.library_hash
    ids=[r['candidate_id'] for r in payload['candidates'][:2]]
    reimport=store.import_reviewed_masks(path,ids,expected_revision=result.revision)
    assert not reimport.imported_assets and len(reimport.deduplicated_asset_ids)==2
    mapping={a.asset_id:1 for a in store.active_assets(result)}
    assert SyntheticDatasetComposer(store.project_root).validate_asset_inputs(mapping)['asset_ids']
    with pytest.raises(SyntheticDatasetComposerError,match='CLASS_MISMATCH'):
        SyntheticDatasetComposer(store.project_root).validate_asset_inputs({before.assets[0].asset_id:1})


def test_wrong_review_and_import_class_rejected_and_unreviewed_not_promoted(masks):
    path,store,payload,_=masks;cid=payload['candidates'][0]['candidate_id']
    with pytest.raises(AssetDatasetImporterError,match='CLASS_NOT_IN_DATASET'):
        store.review_mask_candidates(path,[cid],decision='QUALIFIED',visibility='COMPLETE',class_name='notes',inspected=True)
    assert not store.load().extras
    legacy=seed_legacy(path,store,payload)
    with pytest.raises(AssetDatasetImporterError,match='CLASS_NOT_IN_DATASET'):store.import_reviewed_masks(path,[cid])
    store.review_mask_candidates(path,[cid],decision='UNREVIEWED',inspected=True)
    with pytest.raises(AssetDatasetImporterError,match='NOT_QUALIFIED'):
        store.preview_mask_class_correction('可','controlled_entity',candidate_ids=[cid])


def test_cancel_tampered_preview_and_library_or_dataset_cas_are_zero_write(masks):
    path,store,payload,_=masks;seed_legacy(path,store,payload)
    plan=store.preview_mask_class_correction('可','controlled_entity');before=files(store.project_root)
    with pytest.raises(AssetDatasetImporterError,match='CONFIRMATION_REQUIRED'):store.correct_mask_review_classes(plan)
    bad={**plan,'review_count':999}
    with pytest.raises(AssetDatasetImporterError,match='PREVIEW_CHANGED'):store.correct_mask_review_classes(bad,confirmed=True)
    assert files(store.project_root)==before
    with pytest.raises(AssetDatasetImporterError,match='TARGET_INVALID'):store.preview_mask_class_correction('可','another class')
    # A concurrent library revision invalidates the preview.
    store.review_mask_candidates(path,[payload['candidates'][2]['candidate_id']],decision='REJECTED',inspected=True)
    with pytest.raises(AssetDatasetImporterError,match='REVISION_CONFLICT'):store.correct_mask_review_classes(plan,confirmed=True)


def test_referenced_legacy_assets_remain_exact_and_rollback_refuses_later_dataset_work(masks):
    path,store,payload,_=masks;before=seed_legacy(path,store,payload)
    # Existing generated-frame owner records carry the exact historical asset id.
    p=store.annotation_store.load();old=before.assets[0].asset_id
    store.annotation_store.import_detached_frame(png(Image.new('RGB',(8,8),'black')),suffix='.png',
        source_kind='fixture_reference',source_name=old,expected_revision=p.revision)
    project_bytes=store.annotation_store.path.read_bytes()
    plan=store.preview_mask_class_correction('可','controlled_entity');assert old in plan['historically_referenced_assets']
    after=store.correct_mask_review_classes(plan,confirmed=True)
    assert store.annotation_store.path.read_bytes()==project_bytes
    assert after.assets[0].to_dict()==before.assets[0].to_dict()
    operation=next(iter(after.extras[MASK_CLASS_CORRECTIONS]))
    p=store.annotation_store.load()
    store.annotation_store.import_detached_frame(png(Image.new('RGB',(8,8),'red')),suffix='.png',
        source_kind='fixture_later',source_name='later',expected_revision=p.revision)
    with pytest.raises(AssetDatasetImporterError,match='LATER_WORK_EXISTS'):
        store.rollback_mask_class_correction(operation,expected_revision=after.revision,expected_hash=after.library_hash,confirmed=True)


def test_immediate_owner_rollback_keeps_files_and_retry_reuses_exact_orphans(masks):
    path,store,payload,_=masks;before=seed_legacy(path,store,payload)
    plan=store.preview_mask_class_correction('可','controlled_entity');after=store.correct_mask_review_classes(plan,confirmed=True)
    operation=next(iter(after.extras[MASK_CLASS_CORRECTIONS]));media=files(store.project_root)
    restored=store.rollback_mask_class_correction(operation,expected_revision=after.revision,expected_hash=after.library_hash,confirmed=True)
    assert len(restored.assets)==len(before.assets) and restored.extras[REVIEW_KEY]==before.extras[REVIEW_KEY]
    assert all((store.project_root/p).read_bytes()==v for p,v in media.items() if p.name!='asset_library.json')
    second=store.preview_mask_class_correction('可','controlled_entity')
    assert len(store.correct_mask_review_classes(second,confirmed=True).assets)==4


def test_atomic_commit_failure_keeps_original_records_and_recoverable_backup(masks,monkeypatch):
    path,store,payload,_=masks;before=seed_legacy(path,store,payload);old=files(store.project_root)
    plan=store.preview_mask_class_correction('可','controlled_entity')
    def fail(*a):raise OSError('isolated publication interruption')
    with monkeypatch.context() as m:
        m.setattr(store,'_atomic_write_library',fail)
        with pytest.raises(OSError):store.correct_mask_review_classes(plan,confirmed=True)
    assert store.load().library_hash==before.library_hash
    assert all((store.project_root/p).read_bytes()==v for p,v in old.items())
    backups=list((store.root/'class_correction_backups').glob('*.json'));assert len(backups)==1
    assert json.loads(backups[0].read_text('utf8'))['library_hash']==before.library_hash
    assert not list(store.root.rglob('*.tmp'))
    assert store.correct_mask_review_classes(plan,confirmed=True).revision==before.revision+1


def test_correction_mask_original_review_and_formal_history_reference_are_preserved(masks):
    path,store,payload,_=masks;before=seed_legacy(path,store,payload,correction=True)
    old=before.assets[0];review=old.extras['reviewed_mask_provenance']['review'];image=(store.project_root/review['correction_relative_path']).read_bytes()
    plan=store.preview_mask_class_correction('可','controlled_entity');after=store.correct_mask_review_classes(plan,confirmed=True)
    successor=next(a for a in after.assets if a.asset_id==plan['asset_replacements'][old.asset_id])
    r=successor.extras['reviewed_mask_provenance']['review']
    assert {k:v for k,v in r.items() if k!='semantic_class_name'}=={k:v for k,v in review.items() if k!='semantic_class_name'}
    assert (store.project_root/r['correction_relative_path']).read_bytes()==image
    with pytest.raises(AssetDatasetImporterError,match='REFERENCED_BY_CLASS_CORRECTION'):store.remove_assets([old.asset_id])


def test_dataset_change_since_preview_rejects_without_asset_or_review_writes(masks):
    path,store,payload,_=masks;seed_legacy(path,store,payload)
    plan=store.preview_mask_class_correction('可','controlled_entity');before=store.path.read_bytes()
    p=store.annotation_store.load()
    store.annotation_store.import_detached_frame(png(Image.new('RGB',(8,8),'blue')),suffix='.png',
        source_kind='fixture_concurrent',source_name='new frame',expected_revision=p.revision)
    with pytest.raises(AssetDatasetImporterError,match='PREVIEW_CHANGED'):store.correct_mask_review_classes(plan,confirmed=True)
    assert store.path.read_bytes()==before


def test_backup_tampering_and_rollback_hash_conflict_do_not_restore_old_json(masks):
    path,store,payload,_=masks;seed_legacy(path,store,payload)
    plan=store.preview_mask_class_correction('可','controlled_entity');after=store.correct_mask_review_classes(plan,confirmed=True)
    operation,h=next(iter(after.extras[MASK_CLASS_CORRECTIONS].items()));current=store.path.read_bytes()
    with pytest.raises(AssetDatasetImporterError,match='REVISION_CONFLICT'):
        store.rollback_mask_class_correction(operation,expected_revision=after.revision,expected_hash='sha256:'+'0'*64,confirmed=True)
    backup=store.project_root/h['backup_path'];backup.write_bytes(b'not a valid metadata backup')
    with pytest.raises(AssetDatasetImporterError,match='BACKUP_CHANGED'):
        store.rollback_mask_class_correction(operation,expected_revision=after.revision,expected_hash=after.library_hash,confirmed=True)
    assert store.path.read_bytes()==current
