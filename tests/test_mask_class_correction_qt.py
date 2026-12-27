"""Actual Qt selection/clicks; no F-drive mutations or user approvals."""
from PySide6.QtCore import Qt,QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox,QComboBox
import pytest
from automation_studio.asset_dataset_importer import MASK_CLASS_CORRECTIONS
from automation_studio.reviewed_mask_assets import REVIEW_KEY
from automation_studio.ui_qt.mask_asset_review import MaskAssetReviewDialog,MaskClassCorrectionDialog
from tests.test_mask_class_correction import masks,moving_video,seed_legacy,files
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_mask_review_selection_qt import click

REGRESSION_META={'tiers':('focused',),'area':'mask_class_correction_qt','serial':True,
    'parallel_safe':False,'writes':('tmp_path',),'source_chain':True}


def test_visible_class_label_and_constrained_native_choice(masks,qapp):
    path,store,payload,_=masks;d=MaskAssetReviewDialog(store,path);d.show();qapp.processEvents()
    assert d.class_label.text()=='目标类别（不是备注）'
    assert isinstance(d.class_name,QComboBox) and not d.class_name.isEditable()
    assert {d.class_name.itemData(i) for i in range(d.class_name.count())}=={'training_target','controlled_entity'}
    d.class_name.setCurrentIndex(d.class_name.findData('controlled_entity'))
    d.class_name.setFocus();QTest.keyClicks(d.class_name,'notes');qapp.processEvents()
    assert d.class_name.currentData() in {'training_target','controlled_entity'}
    assert not store.load().extras;d.close()


def test_invalid_legacy_class_blocks_entire_import_and_shows_repair_entry(masks,qapp,monkeypatch):
    path,store,payload,_=masks;before=seed_legacy(path,store,payload);d=MaskAssetReviewDialog(store,path)
    messages=[];questions=[]
    monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:messages.append(a[2]))
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:questions.append(a[2]) or QMessageBox.Yes)
    d.show();qapp.processEvents();click(d,2,qapp)
    QTest.mouseClick(d.import_button,Qt.LeftButton)
    assert '纠正历史误填类别' in messages[-1] and '类别不匹配' in messages[-1]
    assert not questions and store.load().library_hash==before.library_hash
    assert d.correct_class_button.isVisible();d.close()


def test_historical_dialog_native_confirm_cancel_and_atomic_amendment(masks,qapp,monkeypatch):
    path,store,payload,_=masks;before=seed_legacy(path,store,payload)
    d=MaskClassCorrectionDialog(store);d.show();qapp.processEvents()
    assert not d.apply_button.isEnabled()
    d.source.setCurrentIndex(d.source.findData('可'));d.target.setCurrentIndex(d.target.findData('controlled_entity'));qapp.processEvents()
    assert d.rows.count()==3 and '× 3' in d.summary.text()
    assert 'Frame 1' in d.rows.item(0).text() or any('Frame 1' in d.rows.item(i).text() for i in range(3))
    QTest.mouseClick(d.confirmed,Qt.LeftButton,pos=QPoint(8,d.confirmed.height()//2))
    assert d.confirmed.isChecked() and d.apply_button.isEnabled()
    questions=[]
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:questions.append(a[2]) or QMessageBox.No)
    QTest.mouseClick(d.apply_button,Qt.LeftButton)
    assert '可 → controlled_entity × 3' in questions[-1] and store.load().library_hash==before.library_hash
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:None)
    QTest.mouseClick(d.apply_button,Qt.LeftButton)
    after=store.load();assert len(after.assets)==4 and all(r['semantic_class_name']=='controlled_entity' for r in after.extras[REVIEW_KEY].values())
    assert after.extras[MASK_CLASS_CORRECTIONS]


def test_import_confirmation_names_class_and_exact_count(masks,qapp,monkeypatch):
    path,store,payload,_=masks;seed_legacy(path,store,payload,import_count=0)
    plan=store.preview_mask_class_correction('可','controlled_entity');store.correct_mask_review_classes(plan,confirmed=True)
    d=MaskAssetReviewDialog(store,path);d.show();qapp.processEvents();click(d,0,qapp);click(d,1,qapp,Qt.ControlModifier)
    before=files(store.project_root);messages=[]
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:messages.append(a[2]) or QMessageBox.No)
    QTest.mouseClick(d.import_button,Qt.LeftButton)
    assert 'controlled_entity × 2' in messages[-1] and files(store.project_root)==before
    d.close()


def test_composer_only_offers_successors_and_does_not_generate_samples(masks,qapp):
    from automation_studio.ui_qt.synthetic_dataset_composer import SyntheticDatasetComposerWindow
    path,store,payload,_=masks;seed_legacy(path,store,payload)
    p=store.preview_mask_class_correction('可','controlled_entity');store.correct_mask_review_classes(p,confirmed=True)
    before=store.annotation_store.path.read_bytes();d=SyntheticDatasetComposerWindow(store.project_root)
    d.show();qapp.processEvents()
    d.class_combo.setCurrentIndex(d.class_combo.findData(1));qapp.processEvents()
    assert d.asset_selection.count()==2 and '2 可选 / 4 含历史' in d.asset_count.text()
    ids={d.asset_selection.item(i).data(Qt.UserRole) for i in range(d.asset_selection.count())}
    assert ids==set(p['asset_replacements'].values())
    assert store.annotation_store.path.read_bytes()==before;d.close()
