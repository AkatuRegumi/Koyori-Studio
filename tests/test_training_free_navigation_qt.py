from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest
from tests.test_game_observation_g01 import saved_recognition
pytest.importorskip('PySide6')
from PySide6.QtCore import QPoint,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog,QMessageBox
from tests.test_subblueprint_product_authoring_qt import editor
from tests.test_continuous_navigation_product import trials
from tests.test_navigation_safety_and_training_free import initialized
from automation_studio.ui_qt.dialogs.navigation_trials_dialog import TrainingFreeNavigationDialog,NavigationTrialsDialog
from automation_studio.blueprint_v2 import load_blueprint_v2


class Owner:
    def __init__(self,source,frame):
        self.source=source;self.frame=frame;self.configs=[]
        self.window={'status':'BOUND_RESOLVED','active_profile_id':'reference','binding_generation':1,
            'window_generation':1,'runtime_lease':{'lease_id':'reference-lease','runtime_hwnd':123,'runtime_pid':456}}
    def environment_snapshot(self):
        identity={'sha256':'sha256:'+sha256(self.source.read_bytes()).hexdigest()}
        return {'source_blueprint_path':str(self.source),'active_task':False,'configuration_revision':2,
            'configured_source_identity':identity,'last_observation_source_identity':identity}
    def window_target_status(self):return deepcopy(self.window)
    def observe_fresh_once(self):return {'ok':True,'scene_state':{'perception':{'frame_manifest':self.frame.projection['frame']}}}
    def authoritative_visual_snapshot(self):return {'latest_projection':deepcopy(self.frame.projection)}
    def configure_observation(self,**kw):self.configs.append(kw)


@pytest.mark.parametrize('reverse',[False,True])
def test_real_qt_draw_cancel_create_and_formal_reopen(editor,trials,monkeypatch,reverse):
    window,app,module,path,errors=editor
    source,_,_,frame,selections=initialized(trials,reverse=reverse)
    owner=Owner(source,frame);subscriptions=[]
    class Client:
        def __init__(self,*a,**kw):pass
        def start(self):subscriptions.append('start')
        def poll_latest(self,**kw):return frame
        def stop(self):subscriptions.append('stop')
    import automation_studio.authoritative_visual_live_client as clients
    monkeypatch.setattr(clients,'AuthoritativeVisualLiveClient',Client)
    dialog=TrainingFreeNavigationDialog(source,controller=owner,trial_options={
        'input_template_path':source,'left_key':'a','right_key':'d','stop_radius':72},parent=window)
    dialog.show();app.processEvents();QTest.mouseClick(dialog.acquire,Qt.LeftButton);app.processEvents()
    assert dialog.frame is not None,dialog.status.text()
    assert subscriptions==['start','stop']
    for role,item in selections.items():
        dialog.role.setCurrentIndex(dialog.role.findData(role))
        x,y,w,h=item['frame_local_rect'];transform=dialog.canvas.current_transform()
        p1=QPoint(*map(round,transform.source_to_viewport(x,y)))
        p2=QPoint(*map(round,transform.source_to_viewport(x+w,y+h)))
        QTest.mousePress(dialog.canvas,Qt.LeftButton,pos=p1)
        QTest.mouseMove(dialog.canvas,p2)
        QTest.mouseRelease(dialog.canvas,Qt.LeftButton,pos=p2);app.processEvents()
    assert set(dialog.selections)=={'player','target','context'}
    before={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.No)
    QTest.mouseClick(dialog.save,Qt.LeftButton);assert dialog.result_paths is None
    assert before=={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.Yes)
    QTest.mouseClick(dialog.save,Qt.LeftButton);app.processEvents()
    assert dialog.result()==QDialog.Accepted,dialog.status.text()
    for role in ('readonly','movement'):
        saved=load_blueprint_v2(dialog.result_paths[role]['path'])
        assert saved.settings['real_input'] is False and saved.settings['dry_run'] is True
        window.load_project(Path(dialog.result_paths[role]['path']),activate=True,quiet=True)
    assert all(p.read_bytes()==raw for p,raw in before.items())
    assert not errors and not owner.configs


def test_preview_uses_original_owner_cas_and_existing_gameplay_cancel_is_zero_change(editor,trials,monkeypatch):
    window,app,module,path,errors=editor
    source,paths,_,frame,_=initialized(trials);owner=Owner(source,frame)
    d=NavigationTrialsDialog(source_path=source,input_template_path=source,parent=window)
    d.result_paths=paths;d.preview_controller=owner;d.preview.setEnabled(True);d.show();app.processEvents()
    calls=[]
    import automation_studio.gameplay_trial_workbench as workbench
    monkeypatch.setattr(workbench,'open_gameplay_trial_workbench',lambda parent,controller:calls.append(controller))
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.No)
    QTest.mouseClick(d.preview,Qt.LeftButton)
    assert not calls and not owner.configs
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.Yes)
    QTest.mouseClick(d.preview,Qt.LeftButton)
    assert calls==[owner] and len(owner.configs)==1
    assert owner.configs[0]['expected_configuration_revision']==2
    assert owner.configs[0]['require_idle'] is True
    assert owner.configs[0]['expected_window_lease']==owner.window['runtime_lease']
    assert not errors



def prepared_dialog(source,frame,selections,window):
    dialog=TrainingFreeNavigationDialog(source,controller=Owner(source,frame),parent=window)
    dialog.frame=frame;dialog.selections=deepcopy(selections)
    dialog.window_identity=dialog.source_state()[2]
    dialog.source_digest=sha256(source.read_bytes()).hexdigest()
    dialog.show()
    return dialog


def test_real_qt_save_bound_wgc_profile_uses_saved_resource_identity(editor,saved_recognition,monkeypatch):
    from tests.test_navigation_safety_and_training_free import training_free_rgb_frame
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    window,app,_,_,errors=editor
    _,_,source,_=saved_recognition;frame,selections=training_free_rgb_frame()
    dialog=prepared_dialog(source,frame,selections,window);app.processEvents()
    original=source.read_bytes()
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.Yes)
    QTest.mouseClick(dialog.save,Qt.LeftButton);app.processEvents()
    assert dialog.result()==QDialog.Accepted,dialog.status.text()
    assert dialog.result_paths and not dialog.controller.configs and not errors
    for key in ('observation','readonly','movement'):
        assert compile_saved_blueprint_product(dialog.result_paths[key]['path']).plan
    assert source.read_bytes()==original


@pytest.mark.parametrize('error',[StopIteration(),RuntimeError()])
def test_real_qt_empty_exception_always_shows_stage_and_type(editor,trials,monkeypatch,error):
    import automation_studio.continuous_navigation_authoring as author
    from tests.test_navigation_safety_and_training_free import training_free_rgb_frame
    window,app,_,_,errors=editor;source,_=trials;frame,selections=training_free_rgb_frame()
    dialog=prepared_dialog(source,frame,selections,window);app.processEvents()
    before={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    def fail(*a,**kw):raise error
    monkeypatch.setattr(author,'create_training_free_navigation_trials',fail)
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.Yes)
    QTest.mouseClick(dialog.save,Qt.LeftButton);app.processEvents()
    assert dialog.result_paths is None and dialog.isVisible()
    assert 'publish_selected' in dialog.status.text() and type(error).__name__ in dialog.status.text()
    assert before=={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    assert not errors
    dialog.close()


@pytest.mark.parametrize('role',['player','target','context'])
def test_real_qt_oversize_preflight_before_confirmation_and_write(editor,trials,monkeypatch,role):
    from tests.test_navigation_safety_and_training_free import training_free_rgb_frame
    from tests.test_gameplay_live_canvas_a09_qt_authoring_actions import _interaction
    window,app,_,_,errors=editor;source,_=trials;frame,selections=training_free_rgb_frame()
    selections[role]=_interaction(frame.projection,rect=(4,12,65,9))
    dialog=prepared_dialog(source,frame,selections,window);app.processEvents()
    # Same validator also runs when the user commits a selection, independently
    # of display zoom: frame_local_rect is in original RGB pixel coordinates.
    dialog.role.setCurrentIndex(dialog.role.findData(role));dialog.selected(selections[role])
    assert role in dialog.status.text() and '65×9' in dialog.status.text()
    before={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:pytest.fail('invalid size must fail before confirmation'))
    QTest.mouseClick(dialog.save,Qt.LeftButton);app.processEvents()
    assert '65×9' in dialog.status.text() and '64×64' in dialog.status.text()
    assert dialog.result_paths is None and not errors and not dialog.controller.configs
    assert before=={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    dialog.close()
