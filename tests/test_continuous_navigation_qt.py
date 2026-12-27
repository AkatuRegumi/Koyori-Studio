import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path

import pytest
pytest.importorskip('PySide6')
from PySide6.QtCore import Qt,QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.ui_qt.dialogs.navigation_trials_dialog import NavigationTrialsDialog
from tests.test_subblueprint_product_authoring_qt import editor

ROOT=Path(__file__).resolve().parents[1]


def observation(path):
    save_blueprint_v2(load_blueprint_v2(ROOT/'examples/p2_continuous_stateful_browser_moveto_v4320.blueprint_v2.json'),path)


def test_real_qt_inspect_cancel_zero_write_then_explicit_create_and_reopen(editor,monkeypatch):
    window,app,module,path,errors=editor
    source=path.parent/'observation.json';observation(source)
    before={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    dialog=NavigationTrialsDialog(source_path=source,input_template_path=source,parent=window)
    dialog.show();app.processEvents()
    assert '声明齐全' in dialog.summary.toPlainText()
    monkeypatch.setattr(module.QMessageBox,'question',lambda *a,**kw:module.QMessageBox.No)
    QTest.mouseClick(dialog.create,Qt.LeftButton);app.processEvents()
    assert not dialog.result_paths
    assert before=={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    monkeypatch.setattr(module.QMessageBox,'question',lambda *a,**kw:module.QMessageBox.Yes)
    QTest.mouseClick(dialog.create,Qt.LeftButton);app.processEvents()
    assert dialog.result()==QDialog.Accepted,errors
    assert not errors
    for key in ('readonly','movement'):
        generated=Path(dialog.result_paths[key]['path'])
        saved=load_blueprint_v2(generated)
        assert saved.settings['real_input'] is False
        window.load_project(generated,activate=True,quiet=True);app.processEvents()
        assert Path(window.project_path)==generated
    assert all(p.read_bytes()==raw for p,raw in before.items())


def test_normal_menu_routes_to_existing_editor_without_running_or_switching_owner(editor,monkeypatch):
    window,app,module,path,errors=editor
    source=path.parent/'other_observation.json';observation(source)
    import automation_studio.ui_qt.dialogs.navigation_trials_dialog as dialogs
    seen=[];failures=[]
    def factory(*a,**kw):
        dialog=NavigationTrialsDialog(source_path=source,input_template_path=source,**kw);seen.append(dialog)
        def click():
            try:
                dialog.stop_radius.setValue(72)
                QTest.mouseClick(dialog.inspect,Qt.LeftButton)
                QTest.mouseClick(dialog.create,Qt.LeftButton)
            except Exception as exc:failures.append(exc);dialog.reject()
        QTimer.singleShot(0,click);return dialog
    monkeypatch.setattr(dialogs,'NavigationTrialsDialog',factory)
    monkeypatch.setattr(module.QMessageBox,'question',lambda *a,**kw:module.QMessageBox.Yes)
    monkeypatch.setattr(module.QMessageBox,'information',lambda *a,**kw:None)
    action=window.findChild(type(window.menuBar().actions()[0]),'prepare_navigation_trials')
    assert action is not None
    action.trigger();app.processEvents()
    assert not failures and not errors,(failures,errors)
    assert len(seen)==1 and seen[0].result_paths
    saved=load_blueprint_v2(window.project_path)
    assert saved.meta['purpose']=='bounded_horizontal_navigation_trial'
    assert saved.settings['real_input'] is False


def test_missing_source_failure_does_not_accept_or_write(editor,monkeypatch):
    window,app,module,path,errors=editor
    before={p:p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
    dialog=NavigationTrialsDialog(source_path=path.parent/'not-present.json',parent=window)
    dialog.show();app.processEvents()
    assert '来源未确认' in dialog.summary.toPlainText()
    monkeypatch.setattr(module.QMessageBox,'question',lambda *a,**kw:module.QMessageBox.Yes)
    QTest.mouseClick(dialog.create,Qt.LeftButton);app.processEvents()
    assert dialog.result_paths is None and errors
    QTest.mouseClick(dialog.cancel,Qt.LeftButton)
    assert dialog.result()==QDialog.Rejected
    assert before=={p:p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
