"""B2 owner-driven EC3 updates, ordinary Qt, isolated sensors/input only."""
from copy import deepcopy
from dataclasses import replace
import json
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication, QPushButton, QInputDialog, QMessageBox

from automation_studio.project_task_agenda import ProjectTaskAgenda
from automation_studio.project_task_plan import TaskPlanError
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from tests.test_b1_project_task_plan import project, draft, save, select
from tests.ic5_fixtures import scene
from tests.test_s1_strategy_memory_product_loop import isolated_product_data
from tests.test_s3_physical_text_blueprint import _owner, _services
from tests.test_s2_text_live_blueprints import _TextBuffer
from test_random_target_moveto_acceptance import app


def agenda(tmp_path, kind="OBSERVATION_ONLY", predicate=None, supplier=None, application=None):
    home, service = project(tmp_path)
    d = draft(service)
    d['items'][1]['completion'] = {"kind": kind}
    if predicate is not None: d['items'][1]['completion']['predicate'] = predicate
    p = save(service, d); select(service, p)
    a = ProjectTaskAgenda(service, observation_supplier=supplier, application_service=application)
    return home, service, a, d['items'][1]['item_id'], d['items'][2]['item_id']


@pytest.mark.parametrize("kind", ["OBSERVATION_ONLY", "SCENE_PREDICATE"])
def test_formal_fresh_observation_advances_only_declared_subtask_and_dependency(tmp_path, kind):
    calls = []
    def observe():
        calls.append(1)
        return {"ok": True, "scene_state": scene(True, frame="fresh-observer")}
    _, service, a, first, second = agenda(tmp_path, kind,
        {"scene_path": "facts.done", "operator": "eq", "expected": True} if kind == "SCENE_PREDICATE" else None, observe)
    original = service.selected().payload
    assert a.agenda.items[first].state == "READY" and a.agenda.items[second].state == "BLOCKED"
    a.observe(first)
    assert a.agenda.items[first].state == "COMPLETED" and a.agenda.items[second].state == "READY"
    assert calls == [1] and service.selected().payload == original
    assert a.snapshot()['completion_is_historical'] and not a.snapshot()['automatic_execution']
    assert a.agenda.items[a.agenda.root_item_ref].state != "COMPLETED"


@pytest.mark.parametrize("case", ["stale", "empty", "unknown", "mismatch", "changed", "cancelled"])
def test_unqualified_observation_never_completes(tmp_path, case):
    _, s, a, first, _ = agenda(tmp_path, "SCENE_PREDICATE", {"scene_path": "facts.done", "operator": "eq", "expected": True})
    def observe():
        v = scene(case != "mismatch", frame="observation")
        if case == "stale":
            v['observed_at_ms'] -= 10000
            v['perception']['frame_manifest']['captured_at_monotonic'] -= 10
            v['fresh'] = False
        if case == "empty": v = {}
        if case == "changed":
            p = s.selected().payload; p['goal']['title'] = "new plan revision"; save(s,p)
        if case == "cancelled": a.cancel()
        return {"ok": case != "unknown", "scene_state": v}
    a.observation_supplier = observe
    with pytest.raises((ValueError, RuntimeError)): a.observe(first)
    assert a.agenda.items[first].state != "COMPLETED"
    if case in {"changed", "cancelled"}: assert a.snapshot()['session_status'] == "CANCELLED"
    else: assert a.agenda.items[first].state == "WAITING"


@pytest.mark.parametrize("kind", ["OBSERVATION_ONLY", "SCENE_PREDICATE", "ACTION_VERIFIED", "ACTION_THEN_SCENE"])
def test_user_verified_claim_cannot_replace_completion_owner(tmp_path, kind):
    _, _, a, first, _ = agenda(tmp_path,kind,
        {"scene_path": "facts.done", "operator": "eq", "expected": True} if "SCENE" in kind else None)
    with pytest.raises(ValueError, match="MANUAL_REVIEW_CANNOT_REPLACE"):
        a.manual_review(first, approved=True, note="VERIFIED by caller")
    assert a.agenda.items[first].state == "READY"


def canonical(a, tmp_path, *, condition="normal", text="13579", target="1359"):
    source = load_blueprint_v2('examples/s4_reviewed_text_skill/delete_left_once.blueprint_v2.json')
    def substitute(v):
        if isinstance(v,dict):return {k:substitute(x) for k,x in v.items()}
        if isinstance(v,list):return [substitute(x) for x in v]
        return text if v == '13579' else target if v == '1359' else v
    source.settings.update(real_input=False, dry_run=True)
    for node in source.nodes: node.params = substitute(node.params)
    for r in source.resources:
        if r.resource_type == "output_transport": r.value.update(backend_id="dry_run", settings={})
    path=tmp_path/'recording.blueprint_v2.json'; save_blueprint_v2(source,path)
    world = _TextBuffer(value=text, condition=condition, cursor=5 if condition=='rejected' else 4)
    base = _services(world)
    def observe(**kwargs):
        v=world.observe(**kwargs); values=v['scene_state']['text']
        if 'display' in values: values['primary']=values.pop('display')
        return v
    owner=a.application_service
    request=CanonicalApplicationRunRequest(path, skip_wait=True)
    ticket=owner.reserve(request)
    first=a.definition['items'][1]['item_id']
    a.arm_run(first); a.bind_run(ticket)
    result=owner.execute(ticket,services=replace(base,scene_state_provider=observe))
    return owner,result,world


@pytest.mark.parametrize("kind", ["ACTION_VERIFIED", "ACTION_THEN_SCENE"])
@pytest.mark.parametrize("initial,expected", [("13579","1359"),("ABCDE","ABCE")])
def test_standard_canonical_effect_and_cleanup_advance_task(tmp_path, monkeypatch, kind, initial, expected):
    owner=_owner(tmp_path)
    _, _, a, first, second=agenda(tmp_path,kind,
        {"scene_path":"text.primary.value","operator":"eq","expected":expected} if kind=='ACTION_THEN_SCENE' else None,application=owner)
    try:
        _,out,world=canonical(a,tmp_path,text=initial,target=expected)
        assert out.receipt.standard_compiler and out.receipt.unique_runner
        a.accept_outcome(out)
        assert a.agenda.items[first].state=='COMPLETED',a.snapshot()
        assert a.agenda.items[second].state=='READY'
        assert world.keys==['backspace']
        assert not out.result.strategy_memory_commit_receipts
        a.accept_outcome(out)  # no second consumption or dispatch
        assert world.keys==['backspace']
    finally: owner.close_task_journal()


@pytest.mark.parametrize("case", ['unknown','rejected','predicate-mismatch','forged','owner-lost','wrong-run','after-tampered','late-cancel'])
def test_canonical_failure_unknown_or_foreign_evidence_stays_uncompleted(tmp_path,monkeypatch,case):
    owner=_owner(tmp_path)
    _,_,a,first,_=agenda(tmp_path,'ACTION_THEN_SCENE',
        {"scene_path":"text.primary.value","operator":"eq","expected":"other" if case=='predicate-mismatch' else '1359'},application=owner)
    try:
        _,out,world=canonical(a,tmp_path,condition=case if case in {'unknown','rejected'} else 'normal')
        if case=='forged': value={"run_id":out.run_id,"verified":True}
        elif case=='wrong-run': value=replace(out,run_id='foreign')
        else:value=out
        if case=='owner-lost':a.application_service=_owner(tmp_path/'new-owner')
        if case=='after-tampered':
            r=out.result.goal_dispatch_results['dispatch_a']['dispatch_receipt']['payload']['semantic_action_result']
            r['after_scene']['text']['primary']['value']='tampered'
        if case=='late-cancel':a.cancel()
        try:a.accept_outcome(value)
        except (ValueError,RuntimeError):pass
        assert a.agenda.items[first].state!='COMPLETED'
        assert len(world.keys)==1
    finally:
        owner.close_task_journal()
        if a.application_service is not owner: a.application_service.close_task_journal()


def test_causal_after_remains_historical_completion_after_ui_delivery_delay(tmp_path,monkeypatch):
    owner=_owner(tmp_path)
    _,_,a,first,_=agenda(tmp_path,'ACTION_THEN_SCENE',
        {"scene_path":"text.primary.value","operator":"eq","expected":"1359"},application=owner)
    try:
        _,out,_=canonical(a,tmp_path)
        original=deepcopy(out.result.goal_dispatch_results['dispatch_a']['dispatch_receipt']['payload']['semantic_action_result']['after_scene'])
        actual=time.monotonic
        monkeypatch.setattr(time,'monotonic',lambda:actual()+5)
        a.accept_outcome(out)
        assert a.agenda.items[first].state=='COMPLETED'
        assert a.snapshot()['completion_is_historical']
        assert out.result.goal_dispatch_results['dispatch_a']['dispatch_receipt']['payload']['semantic_action_result']['after_scene']==original
    finally:owner.close_task_journal()


def test_normal_qt_observation_manual_review_and_status_projection(tmp_path,monkeypatch):
    from automation_studio.ui_qt.widgets.task_agenda_panel import TaskAgendaPanel
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    app=QApplication.instance() or QApplication([])
    home,s=project(tmp_path);d=draft(s)
    d['items'][2]['completion']={'kind':'MANUAL_REVIEW'}
    p=save(s,d);select(s,p)
    controller=SimpleNamespace(state_dir=home.state_dir,observe_fresh_once=lambda:{'ok':True,'scene_state':scene(True)})
    panel=TaskAgendaPanel(controller=controller)
    try:
        panel.findChild(QPushButton,'LoadTaskAgenda').click()
        first=d['items'][1]['item_id'];second=d['items'][2]['item_id']
        panel.findChild(QPushButton,'ObserveTaskAgenda').click()
        end=time.monotonic()+5
        while panel.worker is not None and time.monotonic()<end:app.processEvents();time.sleep(.01)
        assert panel.coordinator.agenda.items[first].state=='COMPLETED',panel.text.toPlainText()
        panel.items.setCurrentIndex(panel.items.findData(second))
        monkeypatch.setattr(QInputDialog,'getText',lambda *args:('用户确认结果',True))
        monkeypatch.setattr(QMessageBox,'question',lambda *a:QMessageBox.StandardButton.No)
        panel.findChild(QPushButton,'ReviewTaskAgenda').click()
        assert panel.coordinator.agenda.items[second].state=='READY'
        monkeypatch.setattr(QMessageBox,'question',lambda *a:QMessageBox.StandardButton.Yes)
        panel.findChild(QPushButton,'ReviewTaskAgenda').click()
        assert panel.coordinator.agenda.items[second].state=='COMPLETED'
        assert 'COMPLETED' in panel.text.toPlainText()
        assert s.selected().payload==p.payload
        old_session=panel.coordinator.session.session_id
        changed=p.payload;changed['goal']['title']='新的已保存修订';save(s,changed)
        panel.refresh()
        assert panel.coordinator.session.status=='CANCELLED'
        panel.findChild(QPushButton,'LoadTaskAgenda').click()
        assert panel.coordinator.session.session_id!=old_session
        assert panel.coordinator.agenda.items[first].state=='READY'
    finally:panel.close()


def test_ordinary_workbench_run_handoff_produces_agenda_completion(app,tmp_path,monkeypatch):
    import automation_studio.ui_qt.main_window as ui
    import automation_studio.canonical_application_run_service as canonical_service
    from tests.test_s3_failure_typed_edit import _source,_World
    from tests.test_s3_workbench_repair import _until
    from PySide6.QtCore import QSettings
    monkeypatch.setenv('AUTOMATION_STUDIO_RUN_OUTPUT_DIR',str(tmp_path/'ui-runs'))
    monkeypatch.setenv('AUTOMATION_STUDIO_RESIDENT_STATE_DIR',str(tmp_path/'resident'))
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat,QSettings.UserScope,str(tmp_path/'settings'))
    monkeypatch.setattr(ui.ModularShellWindow,'_setup_global_runtime_hotkeys',lambda self:None)
    outcomes=[];worlds=[]
    class RecordingApplication(canonical_service.CanonicalApplicationRunService):
        def execute(self,ticket,**kwargs):
            world=_World();worlds.append(world)
            result=super().execute(ticket,services=world.services(),**kwargs)
            outcomes.append(result);return result
    owner=RecordingApplication(journal_path=tmp_path/'journal.json')
    monkeypatch.setattr(canonical_service,'_DEFAULT_APPLICATION_RUN_SERVICE',owner)
    source=_source(tmp_path,'parameter');bp=load_blueprint_v2(source)
    next(n for n in bp.nodes if n.id=='wrong').params['key']='b'
    save_blueprint_v2(bp,source)
    home,s=project(tmp_path/'task-project');d=draft(s)
    d['items'][1]['completion']={'kind':'ACTION_VERIFIED'};p=save(s,d);select(s,p)
    window=ui.ModularShellWindow(project_path=str(source))
    window._confirm_close_document=lambda *_:True
    window._confirm_close_workspace_document=lambda *_:True
    panel=window.runtime_debug.task_agenda
    panel.controller=SimpleNamespace(state_dir=home.state_dir,observe_fresh_once=lambda:None)
    try:
        panel.findChild(QPushButton,'LoadTaskAgenda').click()
        panel.findChild(QPushButton,'ArmTaskAgendaRun').click()
        assert not outcomes and panel.coordinator.agenda.items[d['items'][1]['item_id']].state=='WAITING'
        window.runtime_debug.run_requested.emit()
        _until(app,lambda:len(outcomes)==1 and not window._runtime_worker_is_running())
        assert panel.coordinator.agenda.items[d['items'][1]['item_id']].state=='COMPLETED',panel.text.toPlainText()
        assert panel.coordinator.details[d['items'][1]['item_id']]['evidence']['run_id']==outcomes[0].run_id
        assert outcomes[0].receipt.standard_compiler and outcomes[0].receipt.unique_runner
        assert worlds[0].keys==['b'] and s.selected().payload==p.payload
    finally:
        window.close();app.processEvents();owner.close_task_journal()
