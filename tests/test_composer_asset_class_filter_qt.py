"""Class-aware Composer selection through native Qt; no user data or generation."""
from copy import deepcopy
from dataclasses import replace
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
from automation_studio.synthetic_dataset_composer import SyntheticDatasetComposer,SyntheticDatasetComposerError
from automation_studio.ui_qt.synthetic_dataset_composer import SyntheticDatasetComposerWindow
from tests.test_mask_class_correction import masks,moving_video,seed_legacy,files
from tests.test_gtw1_gameplay_replay_timeline import qapp

REGRESSION_META={'tiers':('focused',),'area':'composer_asset_class_filter','serial':True,
    'parallel_safe':False,'writes':('tmp_path',),'source_chain':True}


@pytest.fixture
def mixed_library(masks):
    path,store,payload,_=masks
    seed_legacy(path,store,payload,name='old note',import_count=2)
    plan=store.preview_mask_class_correction('old note','controlled_entity')
    store.correct_mask_review_classes(plan,confirmed=True)
    cid=payload['candidates'][2]['candidate_id']
    store.review_mask_candidates(path,[cid],decision='QUALIFIED',visibility='COMPLETE',class_name='training_target',inspected=True)
    other=store.import_reviewed_masks(path,[cid]).imported_assets[0]
    active=store.active_assets(store.load())
    controlled={a.asset_id for a in active if a.asset_id!=other.asset_id}
    return store,controlled,other.asset_id


def select_all(window,qapp):
    b=next(b for b in window.findChildren(QPushButton) if b.text()=='全选可用')
    QTest.mouseClick(b,Qt.LeftButton);qapp.processEvents()


def target(window,name,qapp):
    i=next(i for i in range(window.class_combo.count()) if window.class_combo.itemText(i).endswith(': '+name))
    if window.class_combo.currentIndex()!=i:
        window.class_combo.setFocus();QTest.keyClick(window.class_combo,Qt.Key_Home)
        for _ in range(i):QTest.keyClick(window.class_combo,Qt.Key_Down)
    qapp.processEvents();assert window.class_combo.currentIndex()==i


def test_select_all_matches_formal_class_validation_and_excludes_history(mixed_library,qapp):
    store,controlled,other=mixed_library;w=SyntheticDatasetComposerWindow(store.project_root)
    w.show();qapp.processEvents();target(w,'controlled_entity',qapp);select_all(w,qapp)
    assert set(w._selected_asset_ids())==controlled
    assert '2 可选' in w.asset_count.text() and '类别不兼容 1' in w.asset_count.text()
    assert '历史 2' in w.asset_count.text() and '已选 2' in w.asset_count.text()
    row=next(w.asset_selection.item(i) for i in range(w.asset_selection.count()) if w.asset_selection.item(i).data(Qt.UserRole)==other)
    assert row.checkState()==Qt.Unchecked and not row.flags()&Qt.ItemIsUserCheckable
    assert 'training_target' in row.text() and 'SYNTHETIC_REVIEWED_ASSET_CLASS_MISMATCH' in row.toolTip()
    historical={old for h in store.load().extras['mask_class_corrections'].values() for old in h['asset_replacements']}
    assert not historical&set(w._selected_asset_ids())
    assert SyntheticDatasetComposer(store.project_root).validate_asset_inputs({a:1 for a in w._selected_asset_ids()})
    w.close()


def test_target_change_prunes_checks_and_select_all_uses_new_class(mixed_library,qapp):
    store,controlled,other=mixed_library;w=SyntheticDatasetComposerWindow(store.project_root)
    w.show();qapp.processEvents();target(w,'controlled_entity',qapp);select_all(w,qapp)
    target(w,'training_target',qapp)
    assert not w._selected_asset_ids() and '已选 0' in w.asset_count.text()
    select_all(w,qapp);assert w._selected_asset_ids()==(other,)
    assert '1 可选' in w.asset_count.text() and '类别不兼容 2' in w.asset_count.text()
    target(w,'controlled_entity',qapp);assert not w._selected_asset_ids()
    select_all(w,qapp);w._refresh_all();assert set(w._selected_asset_ids())==controlled
    w.close()


def test_incompatible_check_injection_cannot_leak_to_generation_or_summary(mixed_library,qapp):
    store,controlled,other=mixed_library;w=SyntheticDatasetComposerWindow(store.project_root)
    w.show();qapp.processEvents();target(w,'controlled_entity',qapp)
    row=next(w.asset_selection.item(i) for i in range(w.asset_selection.count()) if w.asset_selection.item(i).data(Qt.UserRole)==other)
    row.setCheckState(Qt.Checked);qapp.processEvents()
    assert other not in w._selected_asset_ids() and '已选 0' in w.asset_count.text()
    select_all(w,qapp);assert row.checkState()==Qt.Unchecked
    assert not w.generate_button.isEnabled()  # No background chosen; class filtering grants no background authority.
    with pytest.raises(SyntheticDatasetComposerError,match='CLASS_MISMATCH'):
        w.composer.validate_asset_inputs({other:1})
    w.close()


def test_unqualified_review_is_disabled_and_cancel_does_not_write(mixed_library,qapp):
    store,controlled,other=mixed_library;l=store.load();assets=list(l.assets)
    index=next(i for i,a in enumerate(assets) if a.asset_id==other)
    extras=deepcopy(assets[index].extras);extras['reviewed_mask_provenance']['review']['decision']='UNREVIEWED'
    assets[index]=replace(assets[index],extras=extras)
    # Isolated legacy hash-valid metadata exercises the unchanged formal rejection.
    store._atomic_write_library(store._with_hash(l.project_id,l.revision+1,assets,l.extras))
    before=files(store.project_root);w=SyntheticDatasetComposerWindow(store.project_root)
    w.show();qapp.processEvents();target(w,'training_target',qapp);select_all(w,qapp)
    assert not w._selected_asset_ids() and '审核无效 1' in w.asset_count.text()
    assert all('正式类别' in w.asset_selection.item(i).text() for i in range(w.asset_selection.count()))
    w.close();assert files(store.project_root)==before


def test_signal_blocked_class_change_cannot_reuse_old_selection(mixed_library,qapp):
    store,controlled,other=mixed_library;w=SyntheticDatasetComposerWindow(store.project_root)
    w.show();qapp.processEvents();target(w,'controlled_entity',qapp);select_all(w,qapp)
    w.class_combo.blockSignals(True);w.class_combo.setCurrentIndex(0);w.class_combo.blockSignals(False)
    assert not w._selected_asset_ids()
    select_all(w,qapp);assert w._selected_asset_ids()==(other,)
    w.close()
