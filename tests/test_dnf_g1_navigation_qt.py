"""Actual isolated Qt controls and saved authoring; no desktop input or models."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import pytest
from PySide6.QtCore import Qt,QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox,QDialog
from tests.test_subblueprint_product_authoring_qt import editor
from tests.test_game_observation_g01 import saved_recognition
from tests.test_training_free_navigation_qt import Owner
from tests.test_navigation_safety_and_training_free import training_free_rgb_frame
from automation_studio.ui_qt.dialogs.navigation_trials_dialog import NavigationTrialsDialog
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product


@pytest.mark.parametrize('with_action',[False,True])
def test_parent_child_qt_preserves_xy_keys_anchor_wait_and_action(editor,saved_recognition,monkeypatch,with_action):
    window,app,_,_,errors=editor;_,model,source,_=saved_recognition
    frame,selections=training_free_rgb_frame();original=source.read_bytes(),model.read_bytes()
    parent=NavigationTrialsDialog(source_path=source,parent=window)
    parent.plane.setCurrentIndex(parent.plane.findData('xy'));parent.movement_scope.setCurrentIndex(1)
    for field,key in [(parent.left_key,'h'),(parent.right_key,'k'),(parent.up_key,'u'),(parent.down_key,'n')]:field.setText(key)
    parent.reacquire.setValue(420)
    for role,anchor,y in [('player','bottom_center',-4),('target','center',8)]:
        a,x,offset=parent.position_controls[role];a.setCurrentIndex(a.findData(anchor));offset.setValue(y)
    parent.after_action.setChecked(with_action);parent.action_key.setText('j')
    parent.effect_path.setCurrentText('facts.navigation_visual_context')
    parent.effect_operator.setCurrentIndex(parent.effect_operator.findData('gte'));parent.effect_expected.setText('3')
    import automation_studio.koyori_desktop_shell_controller as shell
    import automation_studio.ui_qt.dialogs.navigation_trials_dialog as dialogs
    monkeypatch.setattr(shell,'KoyoriDesktopShellController',lambda:Owner(source,frame))
    original_dialog=dialogs.TrainingFreeNavigationDialog;failures=[]
    def factory(*args,**kwargs):
        dialog=original_dialog(*args,**kwargs)
        def act():
            try:
                dialog.frame=frame;dialog.selections=deepcopy(selections)
                dialog.window_identity=dialog.source_state()[2];dialog.source_digest=sha256(source.read_bytes()).hexdigest()
                dialog.role.setCurrentIndex(dialog.role.findData('target'))
                dialog.method.setFocus();QTest.keyClick(dialog.method,Qt.Key.Key_End)
                assert dialog.methods['target']=='yolo' and 'target' not in dialog.selections
                QTest.mouseClick(dialog.save,Qt.MouseButton.LeftButton)
                assert dialog.result()==QDialog.DialogCode.Accepted,dialog.status.text()
            except Exception as exc:failures.append(exc);dialog.reject()
        QTimer.singleShot(0,act);return dialog
    monkeypatch.setattr(dialogs,'TrainingFreeNavigationDialog',factory)
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.StandardButton.Yes)
    parent.show();QTest.mouseClick(parent.select_objects,Qt.MouseButton.LeftButton);app.processEvents()
    assert not failures and parent.result_paths,(failures,errors)
    p=load_blueprint_v2(parent.result_paths['movement']['path']);plan=compile_saved_blueprint_product(parent.result_paths['movement']['path']).plan
    move=next(n for n in p.nodes if n.id=='move')
    assert move.params['movement_plane']=='xy' and not move.params['require_scene_context'] and move.params['reacquire_timeout_ms']==420
    bindings=next(r for r in p.resources if r.resource_type=='game_control_profile').value['bindings']
    assert {b['binding'] for b in bindings if b['semantic_action'].startswith('move_')}=={'h','k','u','n'}
    action=[n for n in p.nodes if n.id=='after_arrival'];assert bool(action)==with_action
    if with_action:assert action[0].params['verification_operator']=='gte' and action[0].params['verification_expected']==3
    profile=next(n for n in plan.nodes if n.op=='scene_state_source').params['perception_profile']
    assert next(o for o in profile['observers'] if o['output'].get('entity_role')=='player')['output']['position_offset_y']==-4
    assert next(o for o in profile['observers'] if o['output'].get('entity_role')=='target')['output']['position_offset_y']==8
    assert original==(source.read_bytes(),model.read_bytes()) and not errors
    parent.close()


def test_invalid_expected_json_is_not_silently_defaulted(editor,monkeypatch):
    window,app,_,path,_=editor
    parent=NavigationTrialsDialog(source_path=path,parent=window)
    parent.after_action.setChecked(True);parent.effect_operator.setCurrentIndex(parent.effect_operator.findData('eq'))
    parent.effect_expected.setText('invalid JSON');warnings=[]
    monkeypatch.setattr(QMessageBox,'warning',lambda *args:warnings.append(args))
    parent.show();QTest.mouseClick(parent.create,Qt.MouseButton.LeftButton);app.processEvents()
    assert warnings and parent.result_paths is None
    parent.close()
