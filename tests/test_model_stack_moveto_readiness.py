"""Formal saved-product regression; deterministic services never issue Windows input."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2, BlueprintV2Resource
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product, run_saved_blueprint_product, RuntimeServiceBundle
from automation_studio.continuous_navigation_authoring import create_continuous_navigation_trials
from automation_studio.formal_resource_authoring import default_formal_resource_value
from automation_studio.navigation_scene_evidence import inspect_navigation_scene
from automation_studio.nodes.builtin import default_registry
from automation_studio.scene_profile_authoring import attach_scene_profile_resource
from tests.test_continuous_navigation_product import trials, ProductFixture, readonly_request, controller
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import _request
from tests.test_layer6b_multi_model_observer_stack_product_closure import (
    _write_layer6b_project, _StackFakePersistentSession, _StaticProvider, _WindowService, _toy_window, TOY_TITLE,
)
from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings
from tests.test_subblueprint_product_authoring_qt import editor
from automation_studio.project_editing_identity import project_uid


def test_author_defaults_to_strict_scope_and_rejects_unknown_without_writes(trials):
    source, _ = trials
    before = {p: p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    with pytest.raises(ValueError, match='NAVIGATION_MOVEMENT_SCOPE_UNSUPPORTED'):
        create_continuous_navigation_trials(source, movement_scope='guess_a_room')
    assert before == {p: p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    result = create_continuous_navigation_trials(source)
    p = load_blueprint_v2(result['movement']['path'])
    assert project_uid(p)
    assert project_uid(p) != project_uid(load_blueprint_v2(result['readonly']['path']))
    assert next(n for n in p.nodes if n.id == 'move').params['require_scene_context'] is True
    assert not p.settings['real_input'] and not p.meta['input_armed']


def test_generated_definitions_can_be_adopted_by_existing_project_owner(trials,tmp_path):
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.koyori_project_asset_adoption import adopt_observation_blueprint,adopt_gameplay_blueprint
    from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
    source,result=trials
    home=KoyoriProjectHomeStore(tmp_path/'home')
    owner=home.create_project(tmp_path/'owner',display_name='Horizontal acceptance')
    before=source.read_bytes()
    adopt_observation_blueprint(owner.manifest_path,result['readonly']['path'])
    adopt_gameplay_blueprint(owner.manifest_path,result['movement']['path'])
    context=load_koyori_project_workbench_context(owner.manifest_path)
    assert context.optional_resolved_path('observation_blueprint')==Path(result['readonly']['path']).resolve()
    assert context.optional_resolved_path('gameplay_blueprint')==Path(result['movement']['path']).resolve()
    assert source.read_bytes()==before


@pytest.mark.parametrize('left,right', [(300,700),(700,300)])
def test_explicit_image_plane_scope_uses_formal_runner_and_supervised_cleanup(trials,left,right):
    source, _ = trials
    result = create_continuous_navigation_trials(source, input_template_path=source,
        left_key='a', right_key='d', stop_radius=72, movement_scope='window_relative_horizontal')
    path = Path(result['movement']['path'])
    p = load_blueprint_v2(path)
    move = next(n for n in p.nodes if n.id == 'move')
    assert move.params['require_entity_evidence'] and not move.params['require_scene_context']
    assert p.meta['movement_scope']=='window_relative_horizontal'
    assert not p.settings['real_input'] and not p.meta['input_armed']
    # Explicit fixture authorization only. Use the existing full Application
    # product and deterministic InputService, not a substitute navigation runner.
    p.settings.update(dry_run=False, real_input=True, supervised_broad_desktop=True)
    save_blueprint_v2(p,path)
    service=ProductFixture();service.world.player_x=left;service.world.target_x=right
    outcome=service.run(_request(path,run_id='explicit-horizontal-fixture'))
    c=controller(outcome)
    assert outcome.receipt.ok, c
    assert c['arrival_confirmations']==2 and c['atomic_action_count']>=3 and c['input_clean']
    assert c['navigation_admission']['ok']
    assert outcome.service_diagnostics['supervised_desktop_io']['closed']
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    assert service.input_service.rejects==[]


@pytest.mark.parametrize('swap',[False,True])
@pytest.mark.parametrize('extra_player',[False,True])
def test_same_class_zero_is_scoped_by_observer_and_model_not_global_role(tmp_path,monkeypatch,swap,extra_player):
    path=_write_layer6b_project(tmp_path)
    p=load_blueprint_v2(path)
    profile=next(r.value for r in p.resources if r.resource_type=='observer_profile')
    for observer,role in zip(profile['observers'], ('target','player') if swap else ('player','target')):
        observer['output'].update(entity_id=role,entity_role=role)
        assert observer['params']['class_filter']==[0]
    value=default_formal_resource_value('temporal_scene_profile','tracking')
    value.update(enabled=True,loss_tolerance_frames=0,reset_on_source_identity_change=True)
    p.resources.append(BlueprintV2Resource('tracking','temporal_scene_profile',value=value))
    attach_scene_profile_resource(p,resource_id='tracking',registry=default_registry())
    save_blueprint_v2(p,path)
    compile_saved_blueprint_product(path)
    admit_all_ready_runtime_model_bindings(path,reason='Isolated two-role regression')
    import automation_studio.approved_model_runtime_product as models
    class Session(_StackFakePersistentSession):
        def detect_rgb(self,payload,**kwargs):
            result=super().detect_rgb(payload,**kwargs)
            is_room='room' in self.model_path.name
            if extra_player and is_room==swap:
                result.detections.append(dict(label='target',class_id=0,confidence=.95,
                    box=dict(x=1 if is_room else 12,y=1,width=2,height=2)))
            return result
    monkeypatch.setattr(models,'PersistentUltralyticsYOLOSession',Session)
    provider=_StaticProvider('mss_window_client',width=16,height=16,rgb=bytes((0,255,0))*256)
    windows=_WindowService([_toy_window(width=16,height=16,title=TOY_TITLE,hwnd=6602)])
    with patch('automation_studio.capture_backend_product.create_explicit_mss_provider',return_value=provider):
        outcome=run_saved_blueprint_product(path,services=RuntimeServiceBundle(capture_window_service=windows),
            execution_settings={'real_input':False,'dry_run':True},max_steps=5000,run_timeout_ms=30000,skip_wait=True)
    assert outcome.result.ok
    scene=outcome.service_diagnostics['capture_backend_product']['perception']['last_scene_state']
    selections=scene['perception']['temporal_scene_state']['role_selections']
    roles={}
    for role in ('player','target'):
        selection=selections[role]
        current=[e for e in scene['entities'] if e['role']==role and e['track_id']==selection['track_id']
                 and e['entity_id']==selection['source_entity_id']]
        assert selection['visible'] and len(current)==1
        roles[role]=current[0]
    assert set(roles)=={'player','target'}
    assert roles['player']['position']!=roles['target']['position']
    evidence=scene['perception']['resolved_evidence']
    assert {o for e in evidence for o in e['source_observer_ids']}=={'global_target_model','room_entity_model'}
    provenance=[p for e in evidence for p in e['source_provenance']]
    assert {p['class_id'] for p in provenance}=={0}
    assert len({p['model_resource_id'] for p in provenance})==2
    guard=inspect_navigation_scene(scene,now_ms=scene['observed_at_ms'])
    if extra_player:
        assert sum(e['role']=='player' for e in scene['entities'])==2
    assert outcome.service_diagnostics['approved_model_runtime']['real_input'] is False
    if extra_player:
        # Two currently visible players cannot borrow the sticky Temporal
        # selection as single-target input authority, even when each model's
        # class_id=0 provenance remains correctly scoped.
        assert not guard['ok'] and guard['reason']=='NAVIGATION_PLAYER_AMBIGUOUS',guard
    else:
        assert guard['ok'],guard
    assert scene['player']['position']==roles['player']['position']
    assert scene['navigation']['target_position']==roles['target']['position']
    if not extra_player:
        # A refused admission intentionally has no selected player/target
        # payload. Per-model provenance was independently checked above.
        assert all(guard[role]['entity_id']==roles[role]['entity_id'] and
                   guard[role]['track_id']==selections[role]['track_id'] for role in roles)
    strict=inspect_navigation_scene(scene,now_ms=scene['observed_at_ms'],require_scene_context=True)
    assert not strict['ok'] and 'CONTEXT' in strict['reason']
    # Temporal's choice must resolve to exactly one current entity; no fallback
    # to list order or confidence when that identity cannot be resolved.
    ambiguous=deepcopy(scene)
    ambiguous['entities'].append(deepcopy(roles['player']))
    refusal=inspect_navigation_scene(ambiguous,now_ms=scene['observed_at_ms'])
    assert not refusal['ok'] and refusal['reason']=='NAVIGATION_PLAYER_AMBIGUOUS'
    unresolved=deepcopy(scene)
    unresolved['perception']['temporal_scene_state']['role_selections']['player']['source_entity_id']='not_current'
    refusal=inspect_navigation_scene(unresolved,now_ms=scene['observed_at_ms'])
    assert not refusal['ok'] and refusal['reason']=='NAVIGATION_PLAYER_AMBIGUOUS'


def test_qt_scope_is_explicit_cancel_does_not_publish(editor,monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox
    from automation_studio.ui_qt.dialogs.navigation_trials_dialog import NavigationTrialsDialog
    window,app,module,path,errors=editor
    source=path.parent/'scope-source.json'
    save_blueprint_v2(load_blueprint_v2(Path(__file__).resolve().parents[1]/'examples/p2_continuous_stateful_browser_moveto_v4320.blueprint_v2.json'),source)
    d=NavigationTrialsDialog(source_path=source,input_template_path=source,parent=window)
    d.show();app.processEvents()
    assert d.movement_scope.currentData()=='qualified_scene'
    d.movement_scope.setCurrentIndex(d.movement_scope.findData('window_relative_horizontal'))
    assert '不证明' in d.scope_hint.text() and '角色选择唯一' in d.scope_hint.text() and 'Temporal' in d.scope_hint.text()
    before={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    seen=[]
    def no(*args,**kwargs):seen.append(args[2]);return QMessageBox.No
    monkeypatch.setattr(QMessageBox,'question',no)
    QTest.mouseClick(d.create,Qt.LeftButton);app.processEvents()
    assert '仅当前窗口内水平像素对齐' in seen[0] and not d.result_paths
    assert before=={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.Yes)
    QTest.mouseClick(d.create,Qt.LeftButton);app.processEvents()
    p=load_blueprint_v2(d.result_paths['movement']['path'])
    assert p.meta['movement_scope']=='window_relative_horizontal'
    assert not next(n for n in p.nodes if n.id=='move').params['require_scene_context']
    assert not p.settings['real_input'] and not errors
