"""VD2: two isolated video origins, real Stores/Composer/Qt; not user live evidence."""
from pathlib import Path
import json
import io
import hashlib

import pytest
from PIL import Image,ImageOps
from PySide6.QtCore import Qt,QPoint
from PySide6.QtWidgets import QDialog,QDialogButtonBox,QListWidget,QCheckBox,QMessageBox,QFileDialog,QPushButton
from PySide6.QtTest import QTest

from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
from automation_studio.synthetic_dataset_composer import SyntheticDatasetComposer,SyntheticCompositionProfile,SyntheticDatasetComposerError
from automation_studio.training_dataset_project import AnnotationProjectStore,TrainingDatasetProjectError,TARGET_FREE_BACKGROUND_REVIEW_KEY
from automation_studio.ui_qt.synthetic_dataset_composer import SyntheticDatasetComposerWindow
from automation_studio.reviewed_mask_assets import png
from tests.test_reviewed_mask_assets import masks,qualify
from tests.test_gtw2_temporal_spatial_teaching import moving_video
from tests.test_gtw1_gameplay_replay_timeline import qapp

REGRESSION_META={"tiers":("focused",),"area":"reviewed_asset_composition","serial":True,"parallel_safe":False,
    "writes":("tmp_path",),"source_chain":True}


@pytest.fixture
def scene(masks,tmp_path):
    bundle,library,payload,source=masks;ids=[r['candidate_id'] for r in payload['candidates']]
    qualify(bundle,library,ids);assets=library.import_reviewed_masks(bundle,ids).imported_assets
    store=library.annotation_store;paths=[]
    for i,color in enumerate(['#203040','#403020']):
        path=tmp_path/f'background-{i}.png';Image.new('RGB',(320+i*32,200+i*24),color).save(path);paths.append(path)
    return store,library,assets,paths


def import_backgrounds(store,paths):
    frames=[]
    for path in paths:
        result=store.import_detached_frame(path.read_bytes(),suffix='.png',source_kind='user_background_candidate',
            source_name=path.name,expected_revision=store.load().revision);frames.append(result.frame)
    return frames


def approve(store,frames,**kwargs):
    project=store.load();args=dict(inspected=True,target_free=True,expected_revision=project.revision,expected_project_hash=project.project_hash)
    args.update(kwargs)
    return store.review_target_free_backgrounds({f.frame_id:f.content_sha256 for f in frames},['controlled_entity'],**args)


def test_background_confirmation_cas_hash_scope_and_revocation(scene):
    store,library,assets,paths=scene;frames=import_backgrounds(store,paths);before=store.path.read_bytes()
    with pytest.raises(TrainingDatasetProjectError,match='INSPECTION'):approve(store,frames,inspected=False)
    with pytest.raises(TrainingDatasetProjectError,match='REVISION_CONFLICT'):approve(store,frames,expected_revision=0)
    with pytest.raises(TrainingDatasetProjectError,match='PROJECT_CHANGED'):approve(store,frames,expected_project_hash='wrong')
    p=store.load()
    with pytest.raises(TrainingDatasetProjectError,match='FRAME_CHANGED'):
        store.review_target_free_backgrounds({frames[0].frame_id:'sha256:'+'0'*64},['controlled_entity'],inspected=True,
            expected_revision=p.revision,expected_project_hash=p.project_hash)
    assert store.path.read_bytes()==before
    approved=approve(store,frames);assert len(approved.extras[TARGET_FREE_BACKGROUND_REVIEW_KEY])==2
    assert approve(store,frames).project_hash==approved.project_hash
    composer=SyntheticDatasetComposer(store.root);mapping={a.asset_id:1 for a in assets}
    old=approved.extras[TARGET_FREE_BACKGROUND_REVIEW_KEY]
    approve(store,frames[:1],target_free=False,inspected=False)
    with pytest.raises(SyntheticDatasetComposerError,match='BACKGROUND_REVIEW_REQUIRED'):
        composer.compose(background_frame_ids=[f.frame_id for f in frames],asset_class_map=mapping,
            profile=SyntheticCompositionProfile(sample_count=16,extras={TARGET_FREE_BACKGROUND_REVIEW_KEY:old}))
    # Withdrawing persisted truth defeats an old transient positive claim.
    assert not store.load().annotations


def test_sixteen_samples_exact_class_mask_bbox_recipe_idempotent_detect_export(scene,tmp_path):
    store,library,assets,paths=scene;frames=import_backgrounds(store,paths)
    library_before=library.path.read_bytes();sprite_files={p:p.read_bytes() for p in library.root.rglob('*.png')}
    composer=SyntheticDatasetComposer(store.root);mapping={a.asset_id:1 for a in assets}
    args=dict(background_frame_ids=[f.frame_id for f in frames],asset_class_map=mapping,
        profile=SyntheticCompositionProfile(sample_count=16,min_objects_per_frame=1,max_objects_per_frame=2))
    with pytest.raises(SyntheticDatasetComposerError,match='BACKGROUND_REVIEW_REQUIRED'):composer.compose(**args)
    approve(store,frames);result=composer.compose(**args,expected_project_revision=store.load().revision)
    assert len(result.generated_frame_ids)==16
    asset_map={a.asset_id:a for a in assets};background_map={f.frame_id:f for f in frames}
    for frame in result.commit.frames:
        recipe=frame.extras['synthetic_recipe'];review=recipe['background_review']
        assert review['human_inspected'] is True and review['content_sha256']==background_map[recipe['background_frame_id']].content_sha256
        for obj in recipe['objects']:
            asset=asset_map[obj['asset_id']];assert obj['class_id']==1
            assert obj['reviewed_source']['review']['semantic_class_name']=='controlled_entity'
            assert obj['mask_sha256']==asset.extras['mask_sha256']
            with Image.open(store.root/asset.mask_relative_path) as original:
                mask=original.convert('L').resize((max(1,round(asset.sprite_width*obj['scale'])),
                    max(1,round(asset.sprite_height*obj['scale']))),Image.Resampling.NEAREST)
            if obj['horizontal_flip']:mask=ImageOps.mirror(mask)
            box=mask.getbbox();assert obj['bbox']['width']==box[2]-box[0] and obj['bbox']['height']==box[3]-box[1]
    again=composer.compose(**args,expected_project_revision=result.project.revision)
    assert not again.commit.committed and again.recipe_id==result.recipe_id and again.project.revision==result.project.revision
    receipt=store.export_yolo_detect(tmp_path/'detect-export');assert receipt.image_count==18
    labels=[line.split() for p in (tmp_path/'detect-export/labels').rglob('*.txt') for line in p.read_text().splitlines()]
    assert labels and all(len(t)==5 and t[0]=='1' and all(0<=float(v)<=1 for v in t[1:]) for t in labels)
    assert library.path.read_bytes()==library_before and all(p.read_bytes()==data for p,data in sprite_files.items())


def test_background_known_target_synthetic_frame_and_file_tamper_refused(scene):
    store,library,assets,paths=scene;frames=import_backgrounds(store,paths)
    store.add_annotation(frame_id=frames[0].frame_id,class_id=1,bbox={'x':1.0,'y':1.0,'width':10.0,'height':20.0},expected_revision=store.load().revision)
    with pytest.raises(TrainingDatasetProjectError,match='ANNOTATED_FRAME'):approve(store,frames)
    approve(store,frames[1:]);composer=SyntheticDatasetComposer(store.root)
    result=composer.compose(background_frame_ids=[frames[1].frame_id],asset_class_map={assets[0].asset_id:1},profile=SyntheticCompositionProfile(sample_count=1))
    with pytest.raises(TrainingDatasetProjectError,match='FRAME_INVALID'):approve(store,result.commit.frames)
    (store.root/frames[1].relative_path).write_bytes(b'tampered fixture only')
    with pytest.raises(TrainingDatasetProjectError):store.load()


@pytest.mark.parametrize("annotated", [False, True])
def test_background_review_scopes_file_checks_to_selected_batch(tmp_path, monkeypatch, annotated):
    store = AnnotationProjectStore(tmp_path / "dataset")
    store.create(project_id="background.batch", display_name="Backgrounds", classes=["object"])
    source = tmp_path / "frames"
    source.mkdir()
    for index in range(26):
        Image.new("RGB", (32, 24), (index, 64, 128)).save(source / f"{index:02}.png")
    *selected, unrelated = store.import_image_folder(source).imported
    if annotated:
        for frame in selected:
            store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox={"x": 1, "y": 1, "width": 4, "height": 4})

    def review(frames):
        project = store.load(verify_frame_files=False)
        hashes = {frame.frame_id: frame.content_sha256 for frame in frames}
        cas = dict(inspected=True, expected_revision=project.revision, expected_project_hash=project.project_hash)
        if annotated:
            return store.review_annotated_backgrounds(hashes, **cas)
        return store.review_target_free_backgrounds(hashes, ["object"], **cas)

    checked = []
    read = store._read_frame_bytes_unlocked

    def record_read(frame):
        checked.append(frame.frame_id)
        return read(frame)

    monkeypatch.setattr(store, "_read_frame_bytes_unlocked", record_read)
    (store.root / unrelated.relative_path).write_bytes(b"corrupt unrelated pixels")
    with pytest.raises(TrainingDatasetProjectError, match="BACKGROUND_REVIEW_SELECTION_REQUIRED"):
        review([])
    before = store.load(verify_frame_files=False)
    assert review(selected).revision == before.revision + 1
    assert checked == [frame.frame_id for frame in selected]
    before_bytes = store.path.read_bytes()
    (store.root / selected[0].relative_path).write_bytes(b"corrupt selected pixels")
    with pytest.raises(TrainingDatasetProjectError, match="FRAME_FILE_HASH_MISMATCH"):
        review(selected[:1])
    assert store.path.read_bytes() == before_bytes


def test_qt_import_batches_and_submit_only_pending_backgrounds(scene, qapp, monkeypatch):
    store, _, _, paths = scene
    sources = list(paths[:1])
    for index in range(24):
        path = paths[0].with_name(f"extra-{index:02}.png")
        Image.new("RGB", (32, 24), (index, 64, 128)).save(path)
        sources.append(path)
    approved, = import_backgrounds(store, sources[:1])
    approve(store, [approved])
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(path) for path in sources], "PNG"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(args[-1]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: pytest.fail(args[-1]))
    window = SyntheticDatasetComposerWindow(store.root)
    window.class_combo.setCurrentIndex(window.class_combo.findData(1))
    submitted = []
    review = window.annotation_store.review_target_free_backgrounds

    def record_review(hashes, *args, **kwargs):
        submitted.append(set(hashes))
        return review(hashes, *args, **kwargs)

    def inspect_and_accept(dialog):
        items = dialog.findChild(QListWidget, "background_candidates")
        assert items.count() == 25
        assert all(items.item(i).checkState() == Qt.Checked for i in range(items.count()))
        dialog.findChild(QCheckBox, "background_inspected").setChecked(True)
        return QDialog.Accepted

    monkeypatch.setattr(window.annotation_store, "review_target_free_backgrounds", record_review)
    monkeypatch.setattr(QDialog, "exec", inspect_and_accept)
    try:
        window._import_backgrounds()
        reviews = set(store.load().extras[TARGET_FREE_BACKGROUND_REVIEW_KEY])
        assert len(reviews) == 25
        assert submitted == [reviews - {approved.frame_id}]
        assert set(window._selected_background_ids()) == reviews
    finally:
        window.close()


def test_qt_import_background_preview_explicit_review_generate_and_reopen(scene,qapp,monkeypatch):
    store,library,assets,paths=scene;notices=[]
    monkeypatch.setattr(QMessageBox,'critical',lambda *a,**k:notices.append(a[-1]))
    monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:notices.append(a[-1]))
    monkeypatch.setattr(QFileDialog,'getOpenFileNames',lambda *a,**k:([str(p) for p in paths],'PNG'))
    window=SyntheticDatasetComposerWindow(store.root);window.show();qapp.processEvents()
    window.class_combo.setCurrentIndex(window.class_combo.findData(1));window._select_all_assets()
    def inspect_and_accept(dialog):
        dialog.show();qapp.processEvents();items=dialog.findChild(QListWidget,'background_candidates')
        assert items.count()==2;items.setCurrentRow(0)
        ok=dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok);assert not ok.isEnabled()
        check=dialog.findChild(QCheckBox,'background_inspected');QTest.mouseClick(check,Qt.LeftButton,pos=QPoint(10,check.height()//2))
        assert check.isChecked() and ok.isEnabled();QTest.mouseClick(ok,Qt.LeftButton);return QDialog.Accepted
    monkeypatch.setattr(QDialog,'exec',inspect_and_accept)
    window._import_backgrounds();assert not notices and window.generate_button.isEnabled()
    assert len(store.load().extras[TARGET_FREE_BACKGROUND_REVIEW_KEY])==2 and not store.load().annotations
    window.blend_mode.setCurrentIndex(window.blend_mode.findData("screen"))
    QTest.mouseClick(window.generate_button,Qt.LeftButton);assert not notices
    generated=[f for f in store.load().frames if f.source_kind=='synthetic_composite'];assert len(generated)==16
    assert all(obj["blend_mode"] == "screen" for f in generated for obj in f.extras["synthetic_recipe"]["objects"])
    assert window.preview.pixmap() is not None and not window.preview.pixmap().isNull()
    window.close();reopened=SyntheticDatasetComposerWindow(store.root);reopened.class_combo.setCurrentIndex(reopened.class_combo.findData(1));reopened._select_all_assets()
    rev=store.load().revision
    def choose_existing(dialog):
        items=dialog.findChild(QListWidget,'background_candidates')
        for i in range(items.count()):items.item(i).setCheckState(Qt.Checked)
        assert dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).isEnabled()
        return QDialog.Accepted
    monkeypatch.setattr(QDialog,'exec',choose_existing);reopened._choose_backgrounds()
    assert store.load().revision==rev and reopened.generate_button.isEnabled()
    reopened.blend_mode.setCurrentIndex(reopened.blend_mode.findData("screen"))
    reopened._generate();assert store.load().revision==rev;reopened.close()


def test_qt_annotated_mode_reviews_source_boxes_and_generates_both_kinds(scene, qapp, monkeypatch):
    from automation_studio.training_dataset_project import ANNOTATED_BACKGROUND_REVIEW_KEY, BoundingBox

    store, _, _, paths = scene
    frame, = import_backgrounds(store, paths[:1])
    original = store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox=BoundingBox(4, 6, 20, 24))
    window = SyntheticDatasetComposerWindow(store.root)
    window.show()
    qapp.processEvents()
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: warnings.append(args[-1]))
    try:
        assert window.background_count.text() == "0"
        window.background_mode.setCurrentIndex(window.background_mode.findData("annotated"))
        assert window.background_count.text() == "1"
        window.class_combo.setCurrentIndex(window.class_combo.findData(1))
        window._select_all_assets()
        window.sample_count.setValue(1)
        window.min_objects.setValue(1)
        window.max_objects.setValue(1)

        def confirm(dialog):
            dialog.show()
            qapp.processEvents()
            items = dialog.findChild(QListWidget, "background_candidates")
            items.item(0).setCheckState(Qt.Checked)
            ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
            check = dialog.findChild(QCheckBox, "background_inspected")
            assert "所有目标" in check.text() and not ok.isEnabled()
            QTest.mouseClick(check, Qt.LeftButton, pos=QPoint(10, check.height()//2))
            assert ok.isEnabled()
            QTest.mouseClick(ok, Qt.LeftButton)
            return int(dialog.result())

        monkeypatch.setattr(QDialog, "exec", confirm)
        window._choose_backgrounds()
        assert window.generate_button.isEnabled()
        QTest.mouseClick(window.generate_button, Qt.LeftButton)
        project = store.load()
        assert not warnings and frame.frame_id in project.extras[ANNOTATED_BACKGROUND_REVIEW_KEY]
        assert frame.frame_id not in project.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY, {})
        generated, = [f for f in project.frames if f.source_kind == "synthetic_composite"]
        labels = [a for a in project.annotations if a.frame_id == generated.frame_id]
        assert {(a.source, a.class_id) for a in labels} == {("background_inherited", 0), ("asset_synthetic", 1)}
        assert any(a.extras.get("background_annotation_id") == original.annotation_id for a in labels)
        assert "原有=1 · 新增=1" in window.preview_detail.text()
    finally:
        window.close()


def test_qt_cancel_import_review_root_switch_and_class_change(scene,qapp,monkeypatch,tmp_path):
    store,library,assets,paths=scene;window=SyntheticDatasetComposerWindow(store.root)
    window.class_combo.setCurrentIndex(window.class_combo.findData(1));window._select_all_assets();before=store.path.read_bytes()
    monkeypatch.setattr(QFileDialog,'getOpenFileNames',lambda *a,**k:([],''));window._import_backgrounds();assert store.path.read_bytes()==before
    frames=import_backgrounds(store,paths);window._refresh_all();window._selected_background_ids_state={f.frame_id for f in frames}
    monkeypatch.setattr(QDialog,'exec',lambda *a:QDialog.Rejected);window._choose_backgrounds();assert TARGET_FREE_BACKGROUND_REVIEW_KEY not in store.load().extras
    approve(store,frames);window._refresh_all();assert window.generate_button.isEnabled()
    window.class_combo.setCurrentIndex(window.class_combo.findData(0));assert not window.generate_button.isEnabled()
    newroot=tmp_path/'other-dataset';AnnotationProjectStore(newroot).create(project_id='other',display_name='Other',classes=['different'])
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *a,**k:str(newroot));window._choose_project_root()
    assert window.project.project_id=='other' and not window._selected_background_ids() and not window._selected_asset_ids()
    assert not window.generate_button.isEnabled();window.close()


def test_qt_explicit_revoke_survives_selection_cancel_without_deleting_pixels(scene,qapp,monkeypatch):
    store,library,assets,paths=scene;frames=import_backgrounds(store,paths);approve(store,frames)
    pixels={store.root/f.relative_path:(store.root/f.relative_path).read_bytes() for f in frames}
    window=SyntheticDatasetComposerWindow(store.root);window.class_combo.setCurrentIndex(window.class_combo.findData(1));window._select_all_assets()
    window._selected_background_ids_state={f.frame_id for f in frames};window._update_generate_enabled();assert window.generate_button.isEnabled()
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    def revoke_then_cancel(dialog):
        dialog.show();qapp.processEvents()
        button=next(b for b in dialog.findChildren(QPushButton) if b.text()=='撤销勾选背景的确认')
        QTest.mouseClick(button,Qt.LeftButton);return QDialog.Rejected
    monkeypatch.setattr(QDialog,'exec',revoke_then_cancel);window._choose_backgrounds()
    assert all(r['target_free'] is False for r in store.load().extras[TARGET_FREE_BACKGROUND_REVIEW_KEY].values())
    assert not window.generate_button.isEnabled() and all(p.read_bytes()==data for p,data in pixels.items());window.close()


def test_background_preview_uses_same_rgb_as_composer_and_partial_import_stays_unreviewed(scene,qapp,monkeypatch,tmp_path):
    store,library,assets,paths=scene;rgba=tmp_path/'transparent.png';Image.new('RGBA',(64,48),(210,15,25,0)).save(rgba)
    frame=import_backgrounds(store,[rgba])[0];window=SyntheticDatasetComposerWindow(store.root)
    pixel=window._background_pixmap(frame).toImage().pixelColor(1,1)
    assert (pixel.red(),pixel.green(),pixel.blue())==(210,15,25)
    # Transparent preview must not hide RGB that the RGB composer will reveal.
    notices=[];monkeypatch.setattr(QMessageBox,'critical',lambda *a,**k:notices.append(a[-1]))
    monkeypatch.setattr(QFileDialog,'getOpenFileNames',lambda *a,**k:([str(paths[0]),str(tmp_path/'missing.png')],''))
    window._import_backgrounds()
    assert notices and '已提交 1 项候选' in notices[-1]
    assert TARGET_FREE_BACKGROUND_REVIEW_KEY not in store.load().extras and not store.load().annotations
    window.close()
