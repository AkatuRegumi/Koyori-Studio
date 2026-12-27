import os
from types import SimpleNamespace
from pathlib import Path

import pytest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import Qt,QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog,QPushButton
from tests.test_subblueprint_product_authoring_qt import editor
from tests.test_nlba1_blueprint_authoring import provider
from automation_studio.ui_qt.dialogs.natural_language_blueprint_dialog import NaturalLanguageBlueprintDialog
from automation_studio.blueprint_v2 import load_blueprint_v2


class FixtureHost:
    def __init__(self,call):self.call=call
    def diagnostics(self):return {'registered_identities':[{'provider_id':'fixture','model_id':'isolated'}]}
    def resolve(self,p,m):return self.call if (p,m)==('fixture','isolated') else None
    def cancel_run(self,*a,**kw):return 0


def wait_for(app,predicate):
    for _ in range(500):
        app.processEvents()
        if predicate():return
        QTest.qWait(10)
    raise AssertionError('Qt authoring request did not terminate')


def test_normal_menu_real_mouse_preview_save_editor_undo_redo_and_reopen(editor,monkeypatch):
    window,app,module,path,errors=editor
    import automation_studio.ui_qt.dialogs.natural_language_blueprint_dialog as dialogs
    import automation_studio.koyori_project_home as home
    monkeypatch.setattr(home,'KoyoriProjectHomeStore',lambda *a,**k:SimpleNamespace(load=lambda:SimpleNamespace(active_project_id='',entries=[])))
    original=path.read_bytes();source_ids=[n.id for n in window.project.nodes]
    host=FixtureHost(provider([{'op':'SET_PARAM','object_ref':'object_2','parameter':'message','value':'Edited through NLBA'}]))
    dialogs_seen=[];callback_errors=[]
    def factory(*a,**kw):
        dialog=NaturalLanguageBlueprintDialog(*a,**kw,host=host)
        dialogs_seen.append(dialog)
        def interact():
            try:
                dialog.providers.setCurrentIndex(1)
                dialog.goal.setPlainText('将现有日志改为新说明，保留原来的对象和执行顺序')
                QTest.mouseClick(dialog.generate,Qt.LeftButton)
                wait_for(app,lambda:dialog.thread is None)
                assert dialog.session.preview is not None,dialog.preview.toPlainText()
                assert window.project.nodes[1].params['message']!='Edited through NLBA'
                assert path.read_bytes()==original
                QTest.mouseClick(dialog.accept_step,Qt.LeftButton)
                assert dialog.save.isEnabled(),dialog.state.text()
                QTest.mouseClick(dialog.save,Qt.LeftButton)
            except Exception as exc:
                callback_errors.append(exc);dialog.reject()
        QTimer.singleShot(0,interact)
        return dialog
    monkeypatch.setattr(dialogs,'NaturalLanguageBlueprintDialog',factory)
    action=window.findChild(type(window.menuBar().actions()[0]),'nlba_author_blueprint')
    assert action is not None
    action.trigger();app.processEvents()
    assert not callback_errors,callback_errors
    assert not errors,errors
    assert window.project.nodes[1].params['message']=='Edited through NLBA'
    assert [n.id for n in window.project.nodes]==source_ids
    assert load_blueprint_v2(path).nodes[1].params['message']=='Edited through NLBA'
    window.undo();assert window.project.nodes[1].params['message']!='Edited through NLBA'
    window.redo();assert window.project.nodes[1].params['message']=='Edited through NLBA'
    window.load_project(path,replace_active=True,quiet=True)
    assert window.project.nodes[1].params['message']=='Edited through NLBA'


@pytest.mark.parametrize('status',['CLARIFY','NO_CHANGE'])
def test_actual_qt_clarification_and_cancel_have_zero_saved_writes(editor,status):
    window,app,module,path,errors=editor
    original=path.read_bytes()
    dialog=NaturalLanguageBlueprintDialog(window.project,path,window.registry,
        project_identity={'display_name':'Isolated'},host=FixtureHost(provider(status=status)))
    dialog.show();dialog.providers.setCurrentIndex(1);dialog.goal.setPlainText('含糊或否定的隔离请求')
    QTest.mouseClick(dialog.generate,Qt.LeftButton)
    wait_for(app,lambda:dialog.thread is None)
    assert not dialog.accept_step.isEnabled() and not dialog.save.isEnabled()
    assert status in dialog.preview.toPlainText()
    QTest.mouseClick(dialog.cancel,Qt.LeftButton)
    assert dialog.result()==QDialog.Rejected and path.read_bytes()==original


def test_incomplete_draft_cannot_be_confirmed_for_save(editor):
    window,app,module,path,errors=editor
    host=FixtureHost(provider([{'op':'REMOVE_OBJECT','object_ref':'object_1'}]))
    dialog=NaturalLanguageBlueprintDialog(window.project,path,window.registry,
        project_identity={'display_name':'Isolated'},host=host)
    dialog.show();dialog.providers.setCurrentIndex(1);dialog.goal.setPlainText('删除入口，仅作为未完成作者草稿')
    QTest.mouseClick(dialog.generate,Qt.LeftButton);wait_for(app,lambda:dialog.thread is None)
    assert dialog.session.preview and not dialog.session.preview.compiled
    QTest.mouseClick(dialog.accept_step,Qt.LeftButton)
    assert not dialog.save.isEnabled() and not dialog.apply.isEnabled()
    assert '尚未编译' in dialog.state.text()
    dialog.reject()


def test_cancel_running_proposal_discards_late_result_and_finishes_qt_worker(editor):
    from threading import Event
    window,app,module,path,errors=editor
    entered,released=Event(),Event()
    def slow(payload):
        entered.set()
        assert released.wait(5)
        return provider([{'op':'SET_PARAM','object_ref':'object_2','parameter':'message','value':'late'}])(payload)
    host=FixtureHost(slow)
    host.cancel_run=lambda *a,**kw:(released.set() or 0)
    original=path.read_bytes()
    dialog=NaturalLanguageBlueprintDialog(window.project,path,window.registry,project_identity={'display_name':'Isolated'},host=host)
    dialog.show();dialog.providers.setCurrentIndex(1);dialog.goal.setPlainText('取消中的请求')
    QTest.mouseClick(dialog.generate,Qt.LeftButton);wait_for(app,entered.is_set)
    assert dialog.thread is not None
    QTest.mouseClick(dialog.cancel,Qt.LeftButton)
    wait_for(app,lambda:dialog.thread is None)
    assert dialog.result()==QDialog.Rejected and path.read_bytes()==original
    assert dialog.session.cursor==0 and not dialog.session.owned_files


def test_model_catalog_refresh_is_readonly_until_explicit_selection_and_request(editor):
    window,app,module,path,errors=editor
    admitted=[]
    class CatalogHost(FixtureHost):
        def local_model_catalog(self,p):return [{'model_id':'alternate'}]
        def admit_local_model(self,p,m):admitted.append((p,m))
        def resolve(self,p,m):
            if m=='alternate' and (p,m) not in admitted:return None
            def call(payload):
                result=provider(status='NO_CHANGE')(payload)
                result.model_id=payload['model_id']
                return result
            return call
    dialog=NaturalLanguageBlueprintDialog(window.project,path,window.registry,project_identity={'display_name':'Isolated'},host=CatalogHost(None))
    dialog.show();QTest.mouseClick(dialog.models,Qt.LeftButton)
    assert admitted==[] and dialog.providers.count()==3
    dialog.providers.setCurrentIndex(2);assert admitted==[]
    dialog.goal.setPlainText('只查询，不修改')
    QTest.mouseClick(dialog.generate,Qt.LeftButton);wait_for(app,lambda:dialog.thread is None)
    assert admitted==[('fixture','alternate')]
    assert dialog.session.cursor==0
    dialog.reject()



@pytest.mark.parametrize('register',['yes','no'])
def test_project_new_extracted_module_registration_requires_separate_explicit_yes(
    editor,tmp_path,monkeypatch,register
):
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.koyori_project_asset_adoption import adopt_gameplay_blueprint
    from automation_studio.koyori_project_context import ROLE_GAMEPLAY_BLUEPRINT, load_project_context_store
    from automation_studio.natural_language_blueprint_authoring import project_authoring_catalog
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Edge, save_blueprint_v2
    from tests.test_subblueprint_product_authoring import ordinary
    import automation_studio.koyori_project_home as home_module
    import automation_studio.ui_qt.dialogs.natural_language_blueprint_dialog as dialogs
    window,app,module,_,errors=editor
    home=KoyoriProjectHomeStore(tmp_path/'home')
    project=home.create_project(tmp_path/'Project',display_name='Module project')
    source=Path(project.project_root)/'main.blueprint_v2.json'
    parent=ordinary('Main')
    parent.nodes.append(BlueprintV2Node('after','core.log','After'))
    parent.edges.append(BlueprintV2Edge('log_after','exec','log','success','after','exec_in'))
    materialize_project_editing_identity(parent)
    save_blueprint_v2(parent,source)
    initial=adopt_gameplay_blueprint(project.manifest_path,source)
    window.load_project(source,replace_active=True,quiet=True)
    monkeypatch.setattr(home_module,'KoyoriProjectHomeStore',lambda *a,**k:home)
    dialogs_seen=[]
    prompts=[]
    def confirm(_owner,title,*_args,**_kwargs):
        prompts.append(str(title))
        if '登记' in str(title):
            return module.QMessageBox.Yes if register=='yes' else module.QMessageBox.No
        return module.QMessageBox.Yes
    monkeypatch.setattr(module.QMessageBox,'question',confirm)
    callback_errors=[]
    def factory(*a,**kw):
        dialog=NaturalLanguageBlueprintDialog(*a,**kw,host=FixtureHost(provider([
            {'op':'EXTRACT_SUBBLUEPRINT','local_ref':'new_combo',
             'selected_refs':['object_2'],'module_id':'qt_combo','display_name':'Qt Combo'},
        ])))
        dialogs_seen.append(dialog)
        def interact():
            try:
                dialog.providers.setCurrentIndex(1)
                dialog.goal.setPlainText('将 Log 封装成可复用模块')
                QTest.mouseClick(dialog.generate,Qt.LeftButton)
                wait_for(app,lambda:dialog.thread is None)
                assert dialog.session.preview and dialog.session.preview.compiled,dialog.preview.toPlainText()
                QTest.mouseClick(dialog.accept_step,Qt.LeftButton)
                assert dialog.save.isEnabled(),dialog.state.text()
                QTest.mouseClick(dialog.save,Qt.LeftButton)
            except Exception as exc:
                callback_errors.append(exc)
                dialog.reject()
        QTimer.singleShot(0,interact)
        return dialog
    monkeypatch.setattr(dialogs,'NaturalLanguageBlueprintDialog',factory)
    window.author_blueprint_natural_language()
    app.processEvents()
    assert not callback_errors,callback_errors
    assert not errors,errors
    assert any('登记' in title for title in prompts)
    child=Path(project.project_root)/'modules'/'qt_combo.blueprint_v2.json'
    assert child.exists()
    selected=load_project_context_store(project.manifest_path).load().selections[ROLE_GAMEPLAY_BLUEPRINT]
    assert selected==initial.asset_id
    facts=project_authoring_catalog(project.manifest_path)
    indexed=child.resolve() in {p.resolve() for p in facts['paths']}
    assert indexed == (register=='yes')


@pytest.mark.parametrize('decision',['confirm','cancel','concurrent'])
def test_project_saved_content_uses_existing_owner_and_reports_partial_state(editor,tmp_path,monkeypatch,decision):
    from dataclasses import replace
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.koyori_project_asset_adoption import adopt_gameplay_blueprint
    from automation_studio.koyori_project_manifest import load_koyori_project_manifest
    from automation_studio.koyori_project_asset_index import KoyoriProjectAssetIndexStore
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.blueprint_v2 import save_blueprint_v2
    from tests.test_subblueprint_product_authoring import ordinary
    import automation_studio.ui_qt.dialogs.natural_language_blueprint_dialog as dialogs
    import automation_studio.koyori_project_home as home_module
    window,app,module,_,errors=editor
    home=KoyoriProjectHomeStore(tmp_path/'home')
    project=home.create_project(tmp_path/'Project',display_name='Isolated Project')
    path=Path(project.project_root)/'action.json';p=ordinary();materialize_project_editing_identity(p);save_blueprint_v2(p,path)
    adoption=adopt_gameplay_blueprint(project.manifest_path,path)
    store=KoyoriProjectAssetIndexStore(load_koyori_project_manifest(project.manifest_path))
    initial=store.load().index
    window.load_project(path,replace_active=True,quiet=True)
    monkeypatch.setattr(home_module,'KoyoriProjectHomeStore',lambda *a,**k:home)
    monkeypatch.setattr(module.QMessageBox,'question',lambda *a,**k:module.QMessageBox.Yes if decision=='confirm' else module.QMessageBox.No)
    original_save=window._save_document
    def save_then_concurrent(doc,*a,**kw):
        result=original_save(doc,*a,**kw)
        if decision=='concurrent':
            current=store.load().index
            store.compare_and_swap_write(replace(current,index_revision=current.index_revision+1),expected_revision=current.index_revision)
        return result
    monkeypatch.setattr(window,'_save_document',save_then_concurrent)
    callback_errors=[]
    def factory(*a,**kw):
        dialog=NaturalLanguageBlueprintDialog(*a,**kw,host=FixtureHost(provider([
            {'op':'SET_PARAM','object_ref':'object_2','parameter':'message','value':'Project saved through ordinary UI'}])))
        def interact():
            try:
                dialog.providers.setCurrentIndex(1);dialog.goal.setPlainText('修改现有日志说明，保留其余内容')
                QTest.mouseClick(dialog.generate,Qt.LeftButton)
                wait_for(app,lambda:dialog.thread is None)
                assert dialog.session.preview,dialog.preview.toPlainText()
                QTest.mouseClick(dialog.accept_step,Qt.LeftButton)
                assert dialog.save.isEnabled(),dialog.state.text()
                QTest.mouseClick(dialog.save,Qt.LeftButton)
            except Exception as exc:
                callback_errors.append(exc);dialog.reject()
        QTimer.singleShot(0,interact)
        return dialog
    monkeypatch.setattr(dialogs,'NaturalLanguageBlueprintDialog',factory)
    window.author_blueprint_natural_language();app.processEvents()
    assert not callback_errors,callback_errors
    assert load_blueprint_v2(path).nodes[1].params['message']=='Project saved through ordinary UI'
    current=store.load().index
    assert [a.asset_id for a in current.assets]==[a.asset_id for a in initial.assets]
    if decision=='confirm':
        assert current.index_revision==initial.index_revision+1
        assert current.assets[0].fingerprint!=initial.assets[0].fingerprint
        assert not errors,errors
    elif decision=='cancel':
        assert current==initial and not errors
    else:
        assert current.index_revision==initial.index_revision+1
        assert current.assets==initial.assets
        assert any('Project 更新未完成' in str(e) for e in errors)
