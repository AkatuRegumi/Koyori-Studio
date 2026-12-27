"""Real native Qt selection; isolated reviewed records are not user acceptance."""
import json
import shutil
import numpy as np
from PIL import Image
import pytest
from PySide6.QtCore import Qt,QItemSelectionModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox,QPushButton,QFileDialog

from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
from automation_studio.reviewed_mask_assets import (REVIEW_KEY,prepare_candidate_batches,load_mask_bundle,
    candidate_fingerprint,bundle_hash,_sha256_bytes)
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.ui_qt.mask_asset_review import MaskAssetReviewDialog
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_reviewed_mask_assets import masks,qualify,moving_video
from tests.test_video_dataset_acquisition import offline_source

REGRESSION_META={'tiers':('focused',),'area':'mask_review_selection','serial':True,
    'parallel_safe':False,'writes':('tmp_path',),'source_chain':True}


def click(dialog,index,qapp,modifier=Qt.NoModifier):
    item=dialog.items.item(index);dialog.items.scrollToItem(item);qapp.processEvents()
    QTest.mouseClick(dialog.items.viewport(),Qt.LeftButton,modifier,dialog.items.visualItemRect(item).center())
    qapp.processEvents()


def assert_count(dialog,count):
    assert len(dialog.items.selectedItems())==len(dialog.selected_ids())==count
    assert f'已选 {count} / 共 {dialog.items.count()} 项' in dialog.selection_summary.text()


def button(dialog,text):return next(b for b in dialog.findChildren(QPushButton) if b.text()==text)


def test_native_click_ctrl_toggle_shift_preview_and_inactive_highlight(masks,qapp):
    path,store,payload,session=masks;dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents()
    click(dialog,0,qapp);assert_count(dialog,1)
    click(dialog,1,qapp,Qt.ControlModifier);assert_count(dialog,2)
    click(dialog,0,qapp,Qt.ControlModifier);assert_count(dialog,1)
    assert dialog.items.currentRow()==0 and '未选中' in dialog.preview_summary.text()
    click(dialog,0,qapp);click(dialog,2,qapp,Qt.ShiftModifier);assert_count(dialog,3)
    before=set(dialog.selected_ids());QTest.keyClick(dialog.items,Qt.Key_Up,Qt.ControlModifier)
    assert set(dialog.selected_ids())==before and dialog.items.currentRow()!=2
    preview_row=dialog.items.currentRow()  # IconMode arrows follow the visual grid, not linear indices.
    dialog.class_name.setFocus();qapp.processEvents()
    image=dialog.items.viewport().grab().toImage();rect=dialog.items.visualItemRect(dialog.items.item(0))
    assert any(image.pixelColor(x,y).name()=='#39e4ff'
        for x in range(max(0,rect.left()),min(image.width(),rect.left()+8))
        for y in range(max(0,rect.top()),min(image.height(),rect.bottom())))
    QTest.mouseClick(dialog.clear_selection_button,Qt.LeftButton);assert_count(dialog,0)
    assert dialog.items.currentRow()==preview_row and '未选中' in dialog.preview_summary.text()
    dialog.close();assert not store.load().assets and not store.load().extras


def test_selected_frames_dialog_lists_whole_selection_and_filter_has_no_hidden_selection(masks,qapp,monkeypatch):
    path,store,payload,session=masks;ids=[r['candidate_id'] for r in payload['candidates']]
    qualify(path,store,ids[:1]);notes=[]
    monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:notes.append(a[-1]))
    dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents()
    click(dialog,0,qapp);click(dialog,2,qapp,Qt.ControlModifier)
    QTest.mouseClick(dialog.selected_frames_button,Qt.LeftButton)
    assert '本批 2 项' in notes[-1] and '1, 7' in notes[-1] and str(store.project_root) in notes[-1]
    dialog.status_filter.setCurrentIndex(dialog.status_filter.findData('QUALIFIED'));assert_count(dialog,0)
    assert dialog.items.item(1).isHidden() and dialog.items.item(2).isHidden()
    click(dialog,0,qapp);assert_count(dialog,1)
    store.review_mask_candidates(path,ids[:1],decision='REJECTED',inspected=True)
    dialog.refresh();assert_count(dialog,0)  # refreshed status no longer matches the filter
    assert dialog.items.item(0).isHidden()
    dialog.status_filter.setCurrentIndex(0);assert_count(dialog,0)
    assert all(not dialog.items.item(i).isHidden() for i in range(3));dialog.close()


def test_batch_approval_requires_each_effective_preview_and_cancel_is_zero_write(masks,qapp,monkeypatch):
    path,store,payload,session=masks;warnings=[];questions=[]
    monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:questions.append(a[-1]) or QMessageBox.No)
    dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents()
    click(dialog,0,qapp);click(dialog,2,qapp,Qt.ShiftModifier);assert_count(dialog,3)
    dialog.class_name.setCurrentText('controlled_entity');dialog.visibility.setCurrentIndex(1);dialog.inspected.setChecked(True)
    before=store.load().library_hash
    QTest.mouseClick(button(dialog,'记录合格'),Qt.LeftButton)
    assert warnings and '逐一打开' in warnings[-1] and not questions and store.load().library_hash==before
    dialog.items.setCurrentItem(dialog.items.item(1),QItemSelectionModel.NoUpdate)
    dialog.inspected.setChecked(True)
    # Capture the complete question body, not only its default-answer argument.
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:questions.append(a[2]) or QMessageBox.No)
    QTest.mouseClick(button(dialog,'记录合格'),Qt.LeftButton)
    assert '本批 3 项' in questions[-1] and '1, 2, 7' in questions[-1]
    assert store.load().library_hash==before
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    QTest.mouseClick(button(dialog,'记录合格'),Qt.LeftButton)
    assert len(store.load().extras[REVIEW_KEY])==3 and not store.load().assets
    assert_count(dialog,3);assert not dialog.inspected.isChecked()
    # A selection change invalidates the batch assertion.
    click(dialog,0,qapp,Qt.ControlModifier);assert_count(dialog,2)
    QTest.mouseClick(button(dialog,'拒绝'),Qt.LeftButton)
    assert all(r['decision']=='QUALIFIED' for r in store.load().extras[REVIEW_KEY].values())
    dialog.close()


def test_mixed_import_explicit_eligible_excluded_and_duplicate_guard(masks,qapp,monkeypatch):
    path,store,payload,session=masks;ids=[r['candidate_id'] for r in payload['candidates']]
    qualify(path,store,ids[:2]);store.import_reviewed_masks(path,ids[:1])
    store.review_mask_candidates(path,ids[2:],decision='REJECTED',inspected=True)
    dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents();click(dialog,0,qapp);click(dialog,2,qapp,Qt.ShiftModifier)
    questions=[];messages=[];calls=[];original=store.import_reviewed_masks
    def spy(bundle,identities,**kwargs):calls.append(tuple(identities));return original(bundle,identities,**kwargs)
    monkeypatch.setattr(store,'import_reviewed_masks',spy)
    monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:messages.append(a[2]))
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:questions.append(a[2]) or QMessageBox.No)
    before=store.load().library_hash;QTest.mouseClick(dialog.import_button,Qt.LeftButton)
    assert not calls and store.load().library_hash==before
    assert '可正式导入 1 项；排除 2 项' in questions[-1] and '导入帧号：2' in questions[-1]
    assert '同源帧已入库' in questions[-1] and 'NOT_QUALIFIED' in questions[-1]
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    QTest.mouseClick(dialog.import_button,Qt.LeftButton);assert calls==[(ids[1],)] and len(store.load().assets)==2
    after=store.load().library_hash;QTest.mouseClick(dialog.import_button,Qt.LeftButton)
    assert len(calls)==1 and store.load().library_hash==after and '可正式导入 0 项；排除 3 项' in messages[-1]
    dialog.close()


def test_changed_candidate_identity_same_source_frame_is_not_reimported(masks,qapp,monkeypatch,tmp_path):
    path,store,payload,session=masks;old=payload['candidates'][0]['candidate_id'];qualify(path,store,[old]);store.import_reviewed_masks(path,[old])
    payload['producer']['version']='another-fixture-proposal'
    for row in payload['candidates']:row['candidate_id']=candidate_fingerprint(payload['source'],payload['producer'],row)
    payload['bundle_hash']=bundle_hash(payload);path.write_text(json.dumps(payload),'utf-8')
    new=payload['candidates'][0]['candidate_id'];assert new!=old;qualify(path,store,[new])
    messages=[];monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:messages.append(a[2]))
    dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents();click(dialog,0,qapp)
    before=store.load().library_hash;QTest.mouseClick(dialog.import_button,Qt.LeftButton)
    assert store.load().library_hash==before and len(store.load().assets)==1 and '同源帧已入库' in messages[-1]
    dialog.close()


def test_selection_changed_while_confirmation_open_does_not_dispatch(masks,qapp,monkeypatch):
    path,store,payload,session=masks;ids=[r['candidate_id'] for r in payload['candidates']];qualify(path,store,ids)
    dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents();click(dialog,0,qapp)
    warnings=[];monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:warnings.append(a[2]))
    def changed(*a,**k):dialog.items.clearSelection();return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox,'question',changed)
    before=store.load().library_hash;QTest.mouseClick(dialog.import_button,Qt.LeftButton)
    assert warnings and '选区或批次已变化' in warnings[-1] and store.load().library_hash==before
    dialog.close()


def test_distinct_reviewed_mask_on_same_frame_is_not_misclassified_as_duplicate(masks,qapp,monkeypatch,tmp_path):
    path,store,payload,session=masks;identity=payload['candidates'][0]['candidate_id']
    qualify(path,store,[identity]);store.import_reviewed_masks(path,[identity])
    other=tmp_path/'another-proposal';shutil.copytree(path.parent,other)
    payload=json.loads(path.read_text('utf-8'));row=payload['candidates'][0];payload['candidates']=[row]
    mask=np.array(Image.open(other/row['mask_path']));mask[:42,:]=0;Image.fromarray(mask).save(other/row['mask_path'])
    row['mask_sha256']=_sha256_bytes((other/row['mask_path']).read_bytes())
    row['candidate_id']=candidate_fingerprint(payload['source'],payload['producer'],row);payload['bundle_hash']=bundle_hash(payload)
    new_path=other/'mask_candidates.json';new_path.write_text(json.dumps(payload),'utf-8')
    store.review_mask_candidates(new_path,[row['candidate_id']],decision='QUALIFIED',class_name='controlled_entity',visibility='PARTIAL',inspected=True)
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:None)
    dialog=MaskAssetReviewDialog(store,new_path);dialog.show();qapp.processEvents();click(dialog,0,qapp)
    QTest.mouseClick(dialog.import_button,Qt.LeftButton);assert len(store.load().assets)==2;dialog.close()


@pytest.mark.parametrize('label,decision',[('拒绝','REJECTED'),('待修正','NEEDS_CORRECTION'),('撤销为未审核','UNREVIEWED')])
def test_other_batch_actions_state_exact_targets_and_cancel(masks,qapp,monkeypatch,label,decision):
    path,store,payload,session=masks;ids=[r['candidate_id'] for r in payload['candidates']];qualify(path,store,ids)
    store.import_reviewed_masks(path,ids[:1]);before=store.load().library_hash
    dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents();click(dialog,0,qapp);click(dialog,1,qapp,Qt.ControlModifier)
    questions=[];monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:questions.append(a[2]) or QMessageBox.No)
    dialog.inspected.setChecked(True);QTest.mouseClick(button(dialog,label),Qt.LeftButton)
    assert '本批 2 项' in questions[-1] and '1, 2' in questions[-1] and store.load().library_hash==before
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    QTest.mouseClick(button(dialog,label),Qt.LeftButton)
    library=store.load();assert [library.extras[REVIEW_KEY][i]['decision'] for i in ids]==[decision,decision,'QUALIFIED']
    assert len(library.assets)==1;dialog.close()


def test_manual_correction_requires_view_of_effective_mask_before_qualification(masks,qapp,monkeypatch,tmp_path):
    path,store,payload,session=masks;row=payload['candidates'][0];identity=row['candidate_id']
    corrected=np.array(Image.open(path.parent/row['mask_path']));corrected[:42,:]=0
    correction=tmp_path/'correction.png';Image.fromarray(corrected).save(correction)
    warnings=[];monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:warnings.append(a[2]))
    monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *a,**k:(str(correction),'PNG'))
    dialog=MaskAssetReviewDialog(store,path);dialog.show();qapp.processEvents();click(dialog,0,qapp)
    dialog.inspected.setChecked(True);QTest.mouseClick(button(dialog,'载入人工修正 Mask…'),Qt.LeftButton)
    assert store.load().extras[REVIEW_KEY][identity]['decision']=='NEEDS_CORRECTION'
    dialog.class_name.setCurrentText('controlled_entity');dialog.visibility.setCurrentIndex(2);dialog.inspected.setChecked(True)
    QTest.mouseClick(button(dialog,'记录合格'),Qt.LeftButton)
    assert warnings and '人工修正 Mask' in warnings[-1]
    dialog.mask_mode.setCurrentIndex(1);dialog.inspected.setChecked(True);QTest.mouseClick(button(dialog,'记录合格'),Qt.LeftButton)
    assert store.load().extras[REVIEW_KEY][identity]['decision']=='QUALIFIED'
    assert not store.load().assets;dialog.close()


def test_scroll_and_batch_switch_do_not_retarget_hidden_items(qapp,tmp_path):
    source,out=offline_source(tmp_path/'source',count=44)
    index=prepare_candidate_batches(out,tmp_path/'batches',maximum=44,minimum_gap=1,minimum_difference=0)
    root=tmp_path/'library';AnnotationProjectStore(root).create(project_id='l',display_name='Library',classes=['controlled_entity'])
    store=TrainingAssetLibraryStore(root);dialog=MaskAssetReviewDialog(store,index);dialog.show();qapp.processEvents()
    click(dialog,0,qapp);click(dialog,19,qapp,Qt.ControlModifier);assert_count(dialog,2)
    ids=set(dialog.selected_ids());dialog.items.verticalScrollBar().setValue(0);qapp.processEvents()
    assert set(dialog.selected_ids())==ids and dialog.selection_summary.toolTip().endswith('1, 20')
    dialog.batch_combo.setCurrentIndex(1);qapp.processEvents();assert_count(dialog,0)
    assert not dialog._full_frames_viewed and not dialog.inspected.isChecked() and dialog.status_filter.currentIndex()==0
    assert not ids.intersection(r['candidate_id'] for r in dialog.bundle.candidates)
    dialog.close();assert not store.load().assets and not store.load().extras
