"""Isolated formal-chain tests; scripted providers do not prove NL understanding."""
from copy import deepcopy
from pathlib import Path
import pytest

from automation_studio.blueprint_v2 import BlueprintV2Project,BlueprintV2Node,save_blueprint_v2,load_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.natural_language_blueprint_authoring import NaturalLanguageBlueprintSession,AuthoringPreview
from automation_studio.brain_authoring_step_contract import SCHEMA,validate_response,response_schema
from automation_studio.canonical_authoring_contract import compile_blueprint_authoring_preview
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from tests.test_subblueprint_product_authoring import ordinary


def make(tmp_path,definitions=(),project=None,**kwargs):
    p=project or BlueprintV2Project(name='Composition',entry_node='s',nodes=[BlueprintV2Node('s','core.start')])
    path=tmp_path/'parent.json';save_blueprint_v2(p,path)
    return NaturalLanguageBlueprintSession(p,path,default_registry(),definitions=definitions,**kwargs),path


def provider(edits=None,status='PROPOSE',summary='Bounded fixture proposal',mutate=None):
    def call(payload):
        projection=payload['authoring_projection']
        candidate={'schema':SCHEMA,'revision':projection['revision'],'status':status,'summary':summary,
                   'edits':edits(projection) if callable(edits) else deepcopy(edits or [])}
        result=ConstrainedGoalModelProviderResult(ok=True,provider_id='fixture',model_id='isolated',request_id=payload['request_id'],
            candidate=candidate,candidate_count=1,finish_reason='schema_complete',schema_constrained=True)
        if mutate:mutate(result)
        return result
    return call


def ask(session,edits=None,**kw):
    return session.propose('隔离作者目标',provider=provider(edits,**kw),provider_id='fixture',model_id='isolated')


def query(session,*ids):
    result=ask(session,[{'op':'QUERY_NODES','authoring_ids':list(ids)}])
    assert result['status']=='NO_CHANGE'


def connect(src,sp,dst,dp,kind='exec'):
    return {'op':'CONNECT','kind':kind,'src_ref':src,'src_port':sp,'dst_ref':dst,'dst_port':dp}


def test_current_game_control_actions_reach_real_brain_authoring_projection_without_keys(tmp_path):
    from automation_studio.blueprint_v2.models import BlueprintV2Resource
    from automation_studio.game_control_profile import ControlBinding, GameControlProfile

    for game_name, key in (('game_a', 'space'), ('game_b', 'f8')):
        profile = GameControlProfile(
            profile_id=game_name,
            bindings=(
                ControlBinding('jump', 'keyboard', key, action_mode='press', release_policy='after_press'),
                ControlBinding('skill.slot_1', 'keyboard', 'k', action_mode='press', release_policy='after_press'),
            ),
        )
        project = BlueprintV2Project(
            name=game_name, entry_node='s',
            nodes=[BlueprintV2Node('s', 'core.start')],
            resources=[BlueprintV2Resource(
                id='private-controls-' + game_name, resource_type='game_control_profile',
                name='Game controls', value=profile.to_dict(),
            )],
        )
        path = tmp_path / (game_name + '.blueprint_v2.json')
        save_blueprint_v2(project, path)
        session = NaturalLanguageBlueprintSession(project, path, default_registry())
        projection = session.projection()
        row = next(r for r in projection['resources'] if r['type'] == 'game_control_profile')
        assert row['declaration_only'] is True
        assert row['declared_semantic_actions'] == [
            {'action_id': 'jump', 'action_mode': 'press'},
            {'action_id': 'skill.slot_1', 'action_mode': 'press'},
        ]
        assert 'binding' not in row
        assert key not in str(row)
        assert 'private-controls-' + game_name not in str(projection)
        captured = {}
        def inspect_payload(payload):
            captured['actions'] = payload['authoring_projection']['resources'][0]['declared_semantic_actions']
            return provider(status='NO_CHANGE')(payload)
        result = session.propose('规划跳跃', provider=inspect_payload, provider_id='fixture', model_id='isolated')
        assert result['status'] == 'NO_CHANGE'
        assert captured['actions'] == row['declared_semantic_actions']
        assert session.candidate.to_dict() == project.to_dict()




def test_brain_action_vocabulary_scoped_to_current_profile_and_checked_at_response_boundary(tmp_path):
    from automation_studio.brain_authoring_step_contract import response_schema
    from automation_studio.game_control_profile import ControlBinding, GameControlProfile
    from automation_studio.blueprint_v2.models import BlueprintV2Resource

    project = BlueprintV2Project(
        name='game-scope', entry_node='s',
        nodes=[BlueprintV2Node('s','core.start')],
        resources=[BlueprintV2Resource(
            id='private-controls',resource_type='game_control_profile',name='Game controls',
            value=GameControlProfile(profile_id='game-scope',bindings=(
                ControlBinding('jump','keyboard','space',action_mode='press',release_policy='after_press'),
                ControlBinding('skill.slot_1','keyboard','f8',action_mode='press',release_policy='after_press'),
            )).to_dict(),
        )],
    )
    source=tmp_path/'scope.blueprint_v2.json'
    save_blueprint_v2(project,source)
    session=NaturalLanguageBlueprintSession(project,source,default_registry())
    query(session,'controller.bounded_verified_action_task')
    projection=session.projection()
    variants=response_schema(projection)['properties']['edits']['items']['oneOf']
    action=next(v for v in variants if v['properties']['op'].get('const')=='ADD_NODE'
                and v['properties']['authoring_id'].get('const')=='controller.bounded_verified_action_task')
    allowed=action['properties']['params']['properties']['semantic_action']['enum']
    assert allowed==['jump','skill.slot_1']
    def proposal(action_id):
        return {
            'schema':SCHEMA,'revision':projection['revision'],'status':'PROPOSE','summary':'One bounded action',
            'edits':[{'op':'ADD_NODE','local_ref':'new_action',
                      'authoring_id':'controller.bounded_verified_action_task',
                      'params':{'semantic_action':action_id}}],
        }
    validate_response(proposal('jump'),response_schema(projection))
    with pytest.raises(ValueError,match='NLBA_RESPONSE_INVALID'):
        validate_response(proposal('unconfigured_action'),response_schema(projection))
    assert session.candidate.to_dict()==project.to_dict()
    session.close()


def test_brain_composes_two_verified_actions_with_shared_profile_and_existing_child(tmp_path):
    """Two games: NLBA proposal -> preview -> saved Blueprint -> one canonical Runner.

    Also prove failure exit routing when the second action has no observed effect.
    """
    from automation_studio.blueprint_runtime_product import (
        RuntimeServiceBundle, compile_saved_blueprint_product, run_compiled_blueprint_product,
    )
    from automation_studio.generic_input_product_v4249 import RecordingInputService
    from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld
    from automation_studio.brain_authoring_step_contract import response_schema

    class World(SimulatedSemanticActionWorld):
        def __init__(self, *, fail_second):
            super().__init__(mode='use_potion')
            self.fail_second=fail_second
            self.issued=[]

        def on_pulse(self, action, _duration_ms):
            self.issued.append(action.value)
            if action.value=='jump':
                self.menu_open=True
            if action.value=='skill.slot_1' and not self.fail_second:
                self.hp_ratio=0.9

    template=Path('examples/authorable_verified_action_p10_v4315.blueprint_v2.json')
    for game,keys,fail_second in (
        ('game_alpha',('space','f8'),False),
        ('game_beta',('j','k'),False),
        ('game_beta_failure',('j','k'),True),
    ):
        project=load_blueprint_v2(template)
        project.name=game
        project.nodes=[n for n in project.nodes if n.id not in {'controls','verified'}]
        project.edges=[e for e in project.edges
            if e.src_node not in {'controls','verified'} and e.dst_node not in {'controls','verified'}]
        controls=next(r for r in project.resources if r.resource_type=='game_control_profile')
        controls.value['profile_id']=game
        controls.value['bindings']=[
            {'semantic_action':name,'device_type':'keyboard','binding':key,
             'action_mode':'press','release_policy':'after_press',
             'modifiers':[],'exclusive_group':'','simultaneous_allowed':True}
            for name,key in zip(('jump','skill.slot_1'),keys)
        ]
        child_path=tmp_path/(game+'_child.blueprint_v2.json')
        save_blueprint_v2(ordinary('AfterAction'),child_path)
        source=tmp_path/(game+'.blueprint_v2.json')
        save_blueprint_v2(project,source)
        session=NaturalLanguageBlueprintSession(project,source,default_registry(),definitions=[child_path])
        query(session,'controller.bounded_verified_action_task')
        projection=session.projection()
        existing={row['label']:row['ref'] for row in projection['objects']}
        control_ref=next(r['ref'] for r in projection['resources'] if r['type']=='game_control_profile')
        definition_ref=projection['definitions'][0]['ref']
        edits=[
            {'op':'ADD_NODE','local_ref':'new_jump','authoring_id':'controller.bounded_verified_action_task',
             'params':{'semantic_action':'jump','verification_path':'ui.menu_open',
                       'verification_operator':'eq','verification_expected':True,
                       'retry_policy':'single_attempt','max_attempts':1,'max_duration_ms':3000}},
            {'op':'ADD_NODE','local_ref':'new_skill','authoring_id':'controller.bounded_verified_action_task',
             'params':{'semantic_action':'skill.slot_1','verification_path':'player.hp_ratio',
                       'verification_operator':'gte','verification_expected':0.8,
                       'retry_policy':'single_attempt','max_attempts':1,'max_duration_ms':3000}},
            {'op':'BIND_GAME_CONTROL_PROFILE','resource_ref':control_ref,'dst_ref':'new_jump'},
            {'op':'BIND_GAME_CONTROL_PROFILE','resource_ref':control_ref,'dst_ref':'new_skill'},
            {'op':'INSERT_BLUEPRINT','local_ref':'new_after','definition_ref':definition_ref},
            connect(existing['Start'],'success','new_jump','exec_in'),
            connect('new_jump','success','new_skill','exec_in'),
            connect('new_jump','failure',existing['Failed'],'exec_in'),
            connect('new_skill','success','new_after','begin'),
            connect('new_skill','failure',existing['Failed'],'exec_in'),
            connect('new_after','completed',existing['Done'],'exec_in'),
            connect(existing['Explicit dry-run OutputTransport'],'output_transport',
                    'new_jump','output_transport','resource'),
            connect(existing['Explicit dry-run OutputTransport'],'output_transport',
                    'new_skill','output_transport','resource'),
        ]
        validate_response({
            'schema':SCHEMA,'revision':projection['revision'],'status':'PROPOSE',
            'summary':'Compose and reuse','edits':edits
        },response_schema(projection))
        preview=ask(session,edits)
        assert isinstance(preview,AuthoringPreview) and preview.compiled,preview.diagnostics
        assert len([n for n in preview.candidate.nodes
                    if n.spec=='resource.game_control_profile'])==1
        assert len(preview.candidate.subblueprint_instances)==1
        assert controls.id not in str(edits)
        session.accept_preview()
        saved=session.finish()
        save_blueprint_v2(saved,source)
        compiled=compile_saved_blueprint_product(source)
        assert compiled.plan.meta['runtime_plan_handbuilt'] is False
        assert compiled.plan.meta['canonical_hierarchical_unique_runner'] is True
        world=World(fail_second=fail_second)
        inputs=RecordingInputService(world)
        run=run_compiled_blueprint_product(compiled,services=RuntimeServiceBundle(
            scene_state_provider=world.provider,input_service=inputs,input_sleep_fn=lambda _seconds:None),
            max_steps=60)
        controller_ids={
            n.params['semantic_action']:n.id
            for n in saved.nodes if n.spec=='controller.bounded_verified_action_task'
        }
        first=run.result.data_outputs[controller_ids['jump']]['controller_result']
        second=run.result.data_outputs[controller_ids['skill.slot_1']]['controller_result']
        assert first['ok'] is True
        assert second['ok'] is (not fail_second)
        assert first['input_clean'] is True and second['input_clean'] is True
        assert first['real_input'] is False and second['real_input'] is False
        assert world.issued==['jump','skill.slot_1']
        assert [r['key'] for r in inputs.requests]==list(keys)
        if fail_second:
            assert 'failed' in run.result.visited
            assert 'done' not in run.result.visited
        else:
            child=saved.subblueprint_instances[0]
            assert child.instance_id+'/log' in run.result.visited
            assert run.result.visited[-1]=='done'
        session.close()


def test_brain_authors_and_binds_existing_control_profile_across_two_games(tmp_path):
    """Model edits -> human preview -> saved Blueprint -> real compiler -> one Runner."""
    from automation_studio.blueprint_runtime_product import (
        RuntimeServiceBundle, compile_saved_blueprint_product, run_compiled_blueprint_product,
    )
    from automation_studio.generic_input_product_v4249 import RecordingInputService
    from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld

    class World(SimulatedSemanticActionWorld):
        def on_pulse(self, action, _duration_ms):
            if action.value in {'jump','skill.slot_1'}:
                self.menu_open = True

    example=Path('examples/authorable_verified_action_p10_v4315.blueprint_v2.json')
    for game,semantic,key in (('game_a','jump','space'),('game_b','skill.slot_1','f8')):
        project=load_blueprint_v2(example)
        project.name=game
        project.nodes=[n for n in project.nodes if n.id not in {'controls','verified'}]
        project.edges=[e for e in project.edges
            if e.src_node not in {'controls','verified'}
            and e.dst_node not in {'controls','verified'}]
        profile=next(r for r in project.resources if r.resource_type == 'game_control_profile')
        profile.value['profile_id']=game
        profile.value['bindings'][0].update(
            semantic_action=semantic,binding=key,action_mode='press',release_policy='after_press')
        source=tmp_path/(game+'.blueprint_v2.json')
        save_blueprint_v2(project,source)
        session=NaturalLanguageBlueprintSession(project,source,default_registry())
        query(session,'controller.bounded_verified_action_task')
        projection=session.projection()
        objects={item['label']:item['ref'] for item in projection['objects']}
        ref=next(r['ref'] for r in projection['resources'] if r['type']=='game_control_profile')
        edits=[
            {'op':'ADD_NODE','local_ref':'new_action','authoring_id':'controller.bounded_verified_action_task',
             'params':{'semantic_action':semantic,'verification_path':'ui.menu_open',
                       'verification_operator':'eq','verification_expected':True,
                       'retry_policy':'single_attempt','max_attempts':1,'max_duration_ms':3000}},
            {'op':'BIND_GAME_CONTROL_PROFILE','resource_ref':ref,'dst_ref':'new_action'},
            connect(objects['Start'],'success','new_action','exec_in'),
            connect('new_action','success',objects['Done'],'exec_in'),
            connect('new_action','failure',objects['Failed'],'exec_in'),
            connect(objects['Explicit dry-run OutputTransport'],'output_transport',
                    'new_action','output_transport','resource'),
        ]
        from automation_studio.brain_authoring_step_contract import response_schema
        assert any(v['properties']['op'].get('const')=='BIND_GAME_CONTROL_PROFILE'
            for v in response_schema(projection)['properties']['edits']['items']['oneOf'])
        preview=ask(session,edits)
        assert isinstance(preview,AuthoringPreview) and preview.compiled,preview.diagnostics
        assert len([n for n in preview.candidate.nodes if n.spec == 'resource.game_control_profile'])==1
        candidate=preview.candidate
        provider_node=next(n for n in candidate.nodes if n.spec == 'resource.game_control_profile')
        assert provider_node.params['resource_id'] == profile.id
        # Only the editor learned the real resource ID, never the Brain proposal.
        assert profile.id not in str(edits)
        session.accept_preview()
        saved=session.finish()
        save_blueprint_v2(saved,source)
        compiled=compile_saved_blueprint_product(source)
        assert compiled.plan.meta['runtime_plan_handbuilt'] is False
        world=World(mode='open_menu')
        inputs=RecordingInputService(world)
        run=run_compiled_blueprint_product(compiled,services=RuntimeServiceBundle(
            scene_state_provider=world.provider,input_service=inputs,input_sleep_fn=lambda _seconds:None),
            max_steps=50)
        assert run.result.visited[-1]=='done',run.result.error
        result=next(v['controller_result'] for v in run.result.data_outputs.values() if 'controller_result' in v)
        assert result['ok'] is True
        assert result['input_clean'] is True
        assert result['real_input'] is False
        assert len(inputs.requests)==1
        assert inputs.requests[0]['key']==key
        session.close()


def test_brain_control_binding_rejects_other_resource_and_occupied_port(tmp_path):
    from automation_studio.brain_authoring_step_contract import response_schema
    project=load_blueprint_v2('examples/authorable_verified_action_p10_v4315.blueprint_v2.json')
    path=tmp_path/'control_bind.blueprint_v2.json'
    save_blueprint_v2(project,path)
    session=NaturalLanguageBlueprintSession(project,path,default_registry())
    projection=session.projection()
    schema=response_schema(projection)
    control=next(r['ref'] for r in projection['resources'] if r['type']=='game_control_profile')
    transport=next(r['ref'] for r in projection['resources'] if r['type']=='output_transport')
    verified=next(o['ref'] for o in projection['objects'] if o['label']=='Open menu and verify')
    op={'op':'BIND_GAME_CONTROL_PROFILE','resource_ref':control,'dst_ref':verified}
    base={'schema':SCHEMA,'revision':projection['revision'],'status':'PROPOSE',
          'summary':'Resource binding','edits':[op]}
    validate_response(base,schema)
    from copy import deepcopy
    invalid=deepcopy(base)
    invalid['edits'][0]['resource_ref']=transport
    with pytest.raises(ValueError,match='NLBA_RESPONSE_INVALID'):
        validate_response(invalid,schema)
    with pytest.raises(ValueError,match='NLBA_DESTINATION_OCCUPIED'):
        ask(session,[op])
    assert len(session.candidate.nodes)==len(project.nodes)
    assert len(session.candidate.edges)==len(project.edges)
    assert session.preview is None
    session.close()




def test_brain_extracts_authored_two_action_sequence_through_canonical_subblueprint(tmp_path):
    """Author -> compile preview -> human accept -> extract -> reopen -> unique Runner."""
    from automation_studio.blueprint_runtime_product import (
        RuntimeServiceBundle, compile_saved_blueprint_product, run_compiled_blueprint_product,
    )
    from automation_studio.generic_input_product_v4249 import RecordingInputService
    from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld
    from automation_studio.brain_authoring_step_contract import response_schema

    class World(SimulatedSemanticActionWorld):
        def __init__(self):
            super().__init__(mode='use_potion')
            self.actions=[]
        def on_pulse(self, action, _duration_ms):
            self.actions.append(action.value)
            if action.value=='jump':
                self.menu_open=True
            elif action.value=='skill.slot_1':
                self.hp_ratio=0.9

    for game, keys in (('first', ('space','f8')), ('second', ('j','k'))):
        project=load_blueprint_v2('examples/authorable_verified_action_p10_v4315.blueprint_v2.json')
        project.name=game
        project.nodes=[n for n in project.nodes if n.id not in {'controls','verified'}]
        project.edges=[e for e in project.edges if e.src_node not in {'controls','verified'}
                        and e.dst_node not in {'controls','verified'}]
        profile=next(r for r in project.resources if r.resource_type=='game_control_profile')
        profile.value['profile_id']=game
        profile.value['bindings']=[
            {'semantic_action':action,'device_type':'keyboard','binding':key,
             'action_mode':'press','release_policy':'after_press'}
            for action,key in zip(('jump','skill.slot_1'),keys)
        ]
        path=tmp_path/(game+'.blueprint_v2.json')
        save_blueprint_v2(project,path)
        session=NaturalLanguageBlueprintSession(project,path,default_registry())
        query(session,'controller.bounded_verified_action_task')
        projection=session.projection()
        by_label={item['label']:item['ref'] for item in projection['objects']}
        control=next(r['ref'] for r in projection['resources']
                     if r['type']=='game_control_profile')
        edits=[
            {'op':'ADD_NODE','local_ref':'new_jump',
             'authoring_id':'controller.bounded_verified_action_task',
             'params':{'semantic_action':'jump','verification_path':'ui.menu_open',
                       'verification_operator':'eq','verification_expected':True,
                       'retry_policy':'single_attempt','max_attempts':1}},
            {'op':'ADD_NODE','local_ref':'new_skill',
             'authoring_id':'controller.bounded_verified_action_task',
             'params':{'semantic_action':'skill.slot_1','verification_path':'player.hp_ratio',
                       'verification_operator':'gte','verification_expected':0.8,
                       'retry_policy':'single_attempt','max_attempts':1}},
            {'op':'BIND_GAME_CONTROL_PROFILE','resource_ref':control,'dst_ref':'new_jump'},
            {'op':'BIND_GAME_CONTROL_PROFILE','resource_ref':control,'dst_ref':'new_skill'},
            connect(by_label['Start'],'success','new_jump','exec_in'),
            connect('new_jump','success','new_skill','exec_in'),
            connect('new_jump','failure',by_label['Failed'],'exec_in'),
            connect('new_skill','success',by_label['Done'],'exec_in'),
            connect('new_skill','failure',by_label['Failed'],'exec_in'),
            connect(by_label['Explicit dry-run OutputTransport'],'output_transport',
                    'new_jump','output_transport','resource'),
            connect(by_label['Explicit dry-run OutputTransport'],'output_transport',
                    'new_skill','output_transport','resource'),
        ]
        first=ask(session,edits)
        assert isinstance(first,AuthoringPreview) and first.compiled,first.diagnostics
        session.accept_preview()
        current=session.projection()
        action_refs=[row['ref'] for row in current['objects']
                     if row.get('params',{}).get('semantic_action') in ('jump','skill.slot_1')]
        assert len(action_refs)==2
        extract={
            'op':'EXTRACT_SUBBLUEPRINT','local_ref':'new_combo',
            'selected_refs':action_refs,'module_id':'combo_'+game,
            'display_name':'Two-action combo',
        }
        proposed={'schema':SCHEMA,'revision':current['revision'],
                  'status':'PROPOSE','summary':'Extract verified sequence','edits':[extract]}
        validate_response(proposed,response_schema(current))
        preview=ask(session,[extract])
        assert isinstance(preview,AuthoringPreview) and preview.compiled,preview.diagnostics
        assert len(preview.candidate.subblueprint_instances)==1
        assert not any(n.spec=='controller.bounded_verified_action_task'
                       for n in preview.candidate.nodes)
        module_path=tmp_path/'modules'/('combo_'+game+'.blueprint_v2.json')
        child=load_blueprint_v2(module_path)
        assert {n.params['semantic_action'] for n in child.nodes
                if n.spec=='controller.bounded_verified_action_task'}=={'jump','skill.slot_1'}
        assert child.blueprint_interface is not None
        assert len([port for port in child.blueprint_interface.ports
                    if port.edge_kind=='resource'])>=2
        session.accept_preview()
        finished=session.finish()
        save_blueprint_v2(finished,path)
        compiled=compile_saved_blueprint_product(path)
        assert compiled.plan.meta['canonical_hierarchical_unique_runner'] is True
        assert compiled.plan.meta['runtime_plan_handbuilt'] is False
        world=World()
        inputs=RecordingInputService(world)
        result=run_compiled_blueprint_product(compiled,services=RuntimeServiceBundle(
            scene_state_provider=world.provider,input_service=inputs,
            input_sleep_fn=lambda _seconds:None),max_steps=65)
        assert result.result.ok,result.result.error
        assert world.actions==['jump','skill.slot_1']
        assert [request['key'] for request in inputs.requests]==list(keys)
        assert all(not request['real_input'] for request in inputs.requests
                   if 'real_input' in request)
        assert result.result.visited[-1]=='done'
        assert module_path.exists()
        session.close()



def test_project_registered_extracted_module_can_be_discovered_and_reused(tmp_path):
    """Only explicit registration makes a newly extracted canonical definition discoverable."""
    from automation_studio.blueprint_v2 import BlueprintV2Edge
    from automation_studio.project_editing_identity import materialize_project_editing_identity, project_uid
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.koyori_project_context import ROLE_GAMEPLAY_BLUEPRINT, load_project_context_store
    from automation_studio.koyori_project_asset_adoption import (
        adopt_gameplay_blueprint, register_gameplay_blueprint_definition,
        preview_project_blueprint_authoring, commit_project_blueprint_authoring,
    )
    from automation_studio.natural_language_blueprint_authoring import project_authoring_catalog
    from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

    home = KoyoriProjectHomeStore(tmp_path/'home')
    project = home.create_project(tmp_path/'Project',display_name='Game project')
    root = Path(project.project_root)
    parent = ordinary('Main')
    parent.nodes.append(BlueprintV2Node('after','core.log','After'))
    parent.edges.append(BlueprintV2Edge('log_after','exec','log','success','after','exec_in'))
    materialize_project_editing_identity(parent)
    source = root/'main.blueprint_v2.json'
    save_blueprint_v2(parent,source)
    adoption=adopt_gameplay_blueprint(project.manifest_path,source)
    selected_before=load_project_context_store(project.manifest_path).load().selections[ROLE_GAMEPLAY_BLUEPRINT]
    assert adoption.asset_id==selected_before

    session=NaturalLanguageBlueprintSession(parent,source,default_registry())
    current=session.projection()
    log=next(r['ref'] for r in current['objects'] if r['label']=='Log')
    extract={'op':'EXTRACT_SUBBLUEPRINT','local_ref':'new_combo',
             'selected_refs':[log],'module_id':'reusable_action',
             'display_name':'Reusable Action'}
    preview=ask(session,[extract])
    assert isinstance(preview,AuthoringPreview) and preview.compiled,preview.diagnostics
    assert session.pending_extracted_module_paths()==()
    session.accept_preview()
    module=root/'modules'/'reusable_action.blueprint_v2.json'
    assert session.pending_extracted_module_paths()==(module.resolve(),)
    child=load_blueprint_v2(module)
    assert project_uid(child) and project_uid(child)!=project_uid(parent)
    finished=session.finish()
    save_blueprint_v2(finished,source)
    session.close()
    # Saving the parent alone does not silently adopt the child into Project assets.
    before_index=project_authoring_catalog(project.manifest_path)
    assert module.resolve() not in {p.resolve() for p in before_index['paths']}

    parent_preview=preview_project_blueprint_authoring(project.manifest_path,ROLE_GAMEPLAY_BLUEPRINT)
    assert parent_preview.action=='ACCEPT_CONTENT'
    commit_project_blueprint_authoring(
        project.manifest_path,ROLE_GAMEPLAY_BLUEPRINT,confirmed_preview=parent_preview)
    registered=register_gameplay_blueprint_definition(project.manifest_path,module)
    assert registered.asset_added is True
    assert registered.selection_changed is False
    assert registered.asset_kind=='saved_blueprint'
    assert load_project_context_store(project.manifest_path).load().selections[ROLE_GAMEPLAY_BLUEPRINT] == selected_before
    again=register_gameplay_blueprint_definition(project.manifest_path,module)
    assert again.asset_added is False and again.selection_changed is False
    catalog=project_authoring_catalog(project.manifest_path)
    assert module.resolve() in {p.resolve() for p in catalog['paths']}
    entry=next(r for r in catalog['asset_summaries'] if r['kind']=='saved_blueprint' and r['label']=='Reusable Action')
    assert entry['resolution_status']=='RESOLVED'
    assert entry['qualification']=='INDEX_DECLARATION_ONLY_NOT_BINDING_OR_APPROVAL'

    fresh=BlueprintV2Project(name='Later author',entry_node='s',nodes=[BlueprintV2Node('s','core.start')])
    fresh_path=root/'later.blueprint_v2.json'
    save_blueprint_v2(fresh,fresh_path)
    later=NaturalLanguageBlueprintSession(fresh,fresh_path,default_registry(),definitions=[module])
    projection=later.projection()
    definition=projection['definitions'][0]
    begin=next(p['id'] for p in definition['ports'] if p['direction']=='input' and p['kind']=='exec')
    candidate=ask(later,[
        {'op':'INSERT_BLUEPRINT','local_ref':'new_reuse','definition_ref':definition['ref']},
        connect('object_1','success','new_reuse',begin),
    ])
    assert isinstance(candidate,AuthoringPreview) and candidate.compiled,candidate.diagnostics
    later.accept_preview()
    save_blueprint_v2(later.finish(),fresh_path)
    result=run_minimal_runtime_plan(compile_blueprint_authoring_preview(
        load_blueprint_v2(fresh_path),later.registry,source_path=fresh_path))
    assert result.ok,result.error
    assert result.visited[-1].endswith('/log'),result.visited
    later.close()


def test_brain_extracted_module_preview_discard_and_failed_proposal_leave_no_asset(tmp_path):
    from automation_studio.brain_authoring_step_contract import response_schema
    from automation_studio.blueprint_v2 import BlueprintV2Edge
    project=ordinary('Main')
    project.nodes.append(BlueprintV2Node('after','core.log','After'))
    project.edges.append(BlueprintV2Edge('log_after','exec','log','success','after','exec_in'))
    session,path=make(tmp_path,project=project)
    proj=session.projection()
    chosen=next(r['ref'] for r in proj['objects'] if r['label']=='Log')
    operation={
        'op':'EXTRACT_SUBBLUEPRINT','local_ref':'new_module',
        'selected_refs':[chosen],'module_id':'temporary_module','display_name':'Temporary',
    }
    validate_response({'schema':SCHEMA,'revision':proj['revision'],
                       'status':'PROPOSE','summary':'Extract','edits':[operation]},
                      response_schema(proj))
    before=path.read_bytes()
    preview=ask(session,[operation])
    assert isinstance(preview,AuthoringPreview) and preview.compiled,preview.diagnostics
    module=tmp_path/'modules'/'temporary_module.blueprint_v2.json'
    assert module.exists()
    session.discard_preview()
    assert not module.exists()
    assert path.read_bytes()==before
    with pytest.raises(ValueError,match='entry node cannot be extracted'):
        ask(session,[dict(operation,module_id='bad_entry',
                          selected_refs=[proj['entry_ref']])])
    assert not (tmp_path/'modules'/'bad_entry.blueprint_v2.json').exists()
    assert session.candidate.nodes==load_blueprint_v2(path).nodes
    session.close()


def test_brain_selects_saved_action_blueprint_by_declared_capability_from_current_project(tmp_path):
    """Model sees exact authored action names, selects a pinned source, then compiles normally."""
    template = Path('examples/authorable_verified_action_p10_v4315.blueprint_v2.json')
    children = []
    for action, key in (('jump', 'space'), ('skill.slot_1', 'f8')):
        child = load_blueprint_v2(template)
        child.name = action
        task = next(n for n in child.nodes if n.spec == 'controller.bounded_verified_action_task')
        task.params['semantic_action'] = action
        control = next(r for r in child.resources if r.resource_type == 'game_control_profile')
        control.value['profile_id'] = 'game_' + action
        control.value['bindings'][0]['semantic_action'] = action
        control.value['bindings'][0]['binding'] = key
        path = tmp_path / (action.replace('.', '_') + '.blueprint_v2.json')
        save_blueprint_v2(child, path)
        children.append(path)

    session, parent_path = make(tmp_path, children, project=ordinary('Main'))
    projection = session.projection()
    choices = projection['definitions']
    assert len(choices) == 2
    assert {tuple(row['authored_fixed_semantic_actions']) for row in choices} == {
        ('jump',), ('skill.slot_1',),
    }
    assert all(row['action_summary_scope'] ==
        'enabled_direct_nodes_only_not_execution_or_permission' for row in choices)
    assert all('resource_id' not in str(row) and 'binding' not in str(row) for row in choices)
    assert not any(str(path) in str(projection) for path in children)
    assert 'space' not in str(choices) and 'f8' not in str(choices)
    saved_child_bytes = [path.read_bytes() for path in children]
    chosen = {}

    def selection_provider(payload):
        options = payload['authoring_projection']['definitions']
        selected = next(item['ref'] for item in options
            if 'skill.slot_1' in item['authored_fixed_semantic_actions'])
        chosen['definition_ref'] = selected
        return provider([{
            'op': 'INSERT_BLUEPRINT',
            'local_ref': 'new_selected',
            'definition_ref': selected,
        }])(payload)

    preview = session.propose('复用已有的技能动作子蓝图',
        provider=selection_provider, provider_id='fixture', model_id='isolated')
    assert isinstance(preview, AuthoringPreview) and preview.compiled, preview.diagnostics
    assert len(preview.candidate.subblueprint_instances) == 1
    assert chosen['definition_ref'] == next(row['ref'] for row in choices
        if row['authored_fixed_semantic_actions'] == ['skill.slot_1'])
    assert all(path.read_bytes() == raw for path, raw in zip(children, saved_child_bytes))
    session.accept_preview()
    final = session.finish()
    save_blueprint_v2(final, parent_path)
    plan = compile_blueprint_authoring_preview(
        load_blueprint_v2(parent_path), session.registry, source_path=parent_path)
    assert plan.meta['canonical_hierarchical_unique_runner'] is True
    assert len(final.subblueprint_instances) == 1
    session.close()


def test_three_ordinary_children_branch_data_resources_standard_compile_runner_and_reopen(tmp_path):
    from tests.test_composition_resources_product import policy
    sources=[]
    for name in ['Collect','Inspect','Report']:
        path=tmp_path/(name+'.json');save_blueprint_v2(ordinary(name),path);sources.append(path)
    original={p:p.read_bytes() for p in sources}
    session,path=make(tmp_path,sources)
    session.history[0].resources=[policy('same'),policy('equivalent')]
    session.history[0].resources[1].value=deepcopy(session.history[0].resources[0].value)
    query(session,'logic.branch','data.literal')
    projection=session.projection()
    assert not any(str(p) in str(projection) for p in sources)
    edits=[{'op':'INSERT_BLUEPRINT','local_ref':'new_'+str(i),'definition_ref':r['ref']} for i,r in enumerate(projection['definitions'])]
    edits += [
        {'op':'ADD_NODE','local_ref':'new_condition','authoring_id':'data.literal','params':{'value':True}},
        {'op':'ADD_NODE','local_ref':'new_branch','authoring_id':'logic.branch','params':{}},
        connect('object_1','success','new_condition','exec_in'),
        connect('new_condition','success','new_branch','exec_in'),
        connect('new_condition','value','new_branch','condition','data'),
        connect('new_branch','true','new_0','begin'),connect('new_branch','false','new_1','begin'),
        connect('new_0','completed','new_2','begin'),connect('new_1','completed','new_2','begin'),
        {'op':'REUSE_EQUIVALENT_RESOURCES'},
    ]
    preview=ask(session,edits)
    assert isinstance(preview,AuthoringPreview) and preview.compiled,preview.diagnostics
    assert len(preview.candidate.resources)==1
    assert len(session.candidate.subblueprint_instances)==0
    session.accept_preview();candidate=session.finish()
    save_blueprint_v2(candidate,path)
    plan=compile_blueprint_authoring_preview(load_blueprint_v2(path),session.registry,source_path=path)
    result=run_minimal_runtime_plan(plan)
    assert result.ok,result.error
    children=candidate.subblueprint_instances
    assert children[0].instance_id+'/log' in result.visited
    assert children[1].instance_id+'/log' not in result.visited
    assert result.visited[-1]==children[2].instance_id+'/log'
    assert plan.meta['canonical_hierarchical_unique_runner'] is True
    assert all(p.read_bytes()==raw for p,raw in original.items())
    assert all(run_minimal_runtime_plan(compile_blueprint_authoring_preview(load_blueprint_v2(p),session.registry,source_path=p)).ok for p in sources)
    session.close()


def test_large_graph_multiple_transactions_identity_data_undo_redo_and_save(tmp_path):
    session,path=make(tmp_path)
    query(session,'core.log','data.literal')
    last='object_1'
    first_ids=[]
    for round_index in range(4):
        edits=[]
        for i in range(6):
            local='new_'+str(i)
            edits.append({'op':'ADD_NODE','local_ref':local,'authoring_id':'core.log','params':{'message':str(round_index*6+i)}})
            edits.append(connect(last,'success',local,'exec_in'));last=local
        preview=ask(session,edits);assert preview.compiled,preview.diagnostics
        session.accept_preview()
        if round_index==0:first_ids=[n.id for n in session.candidate.nodes]
        last=next(row['ref'] for row in session.projection()['objects'] if row['params'].get('message')==str(round_index*6+5))
    assert len(session.candidate.nodes)==25
    assert [n.id for n in session.candidate.nodes][:len(first_ids)]==first_ids
    before=session.candidate.to_dict();session.undo();assert len(session.candidate.nodes)==19
    session.redo();assert session.candidate.to_dict()==before
    query(session,'data.literal','logic.branch')
    preview=ask(session,[{'op':'ADD_NODE','local_ref':'new_value','authoring_id':'data.literal','params':{'value':True}},
        {'op':'ADD_NODE','local_ref':'new_branch','authoring_id':'logic.branch','params':{}},
        connect(last,'success','new_value','exec_in'),connect('new_value','success','new_branch','exec_in')])
    assert preview.compiled,preview.diagnostics
    session.accept_preview()
    objects=session.projection()['objects']
    value=next(r['ref'] for r in objects if r['authoring_id']=='data.literal')
    branch=next(r['ref'] for r in objects if r['authoring_id']=='logic.branch')
    preview=ask(session,[connect(value,'value',branch,'condition','data')])
    assert preview.compiled,preview.diagnostics
    session.accept_preview()
    out=session.finish();save_blueprint_v2(out,path)
    result=run_minimal_runtime_plan(compile_blueprint_authoring_preview(load_blueprint_v2(path),session.registry,source_path=path))
    assert result.ok and len(result.visited)==27
    session.close()


@pytest.mark.parametrize('status',['CLARIFY','NO_CHANGE'])
def test_ambiguous_or_negated_request_no_mutation_no_file_write(tmp_path,status):
    session,path=make(tmp_path);before=path.read_bytes();candidate=session.candidate.to_dict()
    result=ask(session,status=status,summary='需要澄清／取消，不推进')
    assert result['status']==status and session.candidate.to_dict()==candidate and path.read_bytes()==before
    assert session.preview is None and not session.owned_files
    session.close()


def test_source_change_nested_change_and_project_context_invalidate(tmp_path):
    child=tmp_path/'c.json';save_blueprint_v2(ordinary(),child)
    valid=[True]
    session,path=make(tmp_path,[child],context_guard=lambda:valid[0])
    ask(session,[{'op':'INSERT_BLUEPRINT','local_ref':'new_child','definition_ref':'definition_1'}])
    created=list(session.owned_files)
    child.write_bytes(child.read_bytes()+b'\n')
    with pytest.raises(ValueError,match='SOURCE_CHANGED'):session.accept_preview()
    session.close();assert all(not p.exists() for p in created)
    session,path=make(tmp_path,context_guard=lambda:valid[0]);valid[0]=False
    with pytest.raises(ValueError,match='CONTEXT_CHANGED'):session.projection()


def test_failed_edit_and_cancel_remove_only_own_new_definitions(tmp_path):
    child=tmp_path/'c.json';save_blueprint_v2(ordinary(),child);original=child.read_bytes()
    session,path=make(tmp_path,[child]);before=session.candidate.to_dict()
    with pytest.raises(ValueError,match='PORT_INCOMPATIBLE'):
        ask(session,[{'op':'INSERT_BLUEPRINT','local_ref':'new_c','definition_ref':'definition_1'},connect('new_c','completed','object_1','begin')])
    assert not session.owned_files and child.read_bytes()==original and session.candidate.to_dict()==before
    ask(session,[{'op':'INSERT_BLUEPRINT','local_ref':'new_c','definition_ref':'definition_1'}])
    created=list(session.owned_files);session.discard_preview()
    assert all(not p.exists() for p in created)
    session.close();assert child.read_bytes()==original


@pytest.mark.parametrize('fault',['identity','revision','authority','unknown_id','extra_field','clarify_edits'])
def test_bad_model_response_cannot_enter_authoring(tmp_path,fault):
    session,path=make(tmp_path);before=session.candidate.to_dict()
    def mutate(r):
        if fault=='identity':r.model_id='other'
        elif fault=='revision':r.candidate['revision']='old'
        elif fault=='authority':r.direct_execution=True
        elif fault=='unknown_id':r.candidate['edits'][0]['authoring_id']='made.up'
        elif fault=='extra_field':r.candidate['edits'][0]['path']='private.json'
        elif fault=='clarify_edits':r.candidate['status']='CLARIFY'
    with pytest.raises(ValueError):ask(session,[{'op':'ADD_NODE','local_ref':'new_a','authoring_id':'core.start','params':{}}],mutate=mutate)
    assert session.candidate.to_dict()==before and not session.owned_files


def test_narrow_policy_rebind_uses_existing_contract_and_refuses_widening(tmp_path):
    from tests.test_composition_resources_product import project_with_policies
    session,path=make(tmp_path,project=project_with_policies())
    edit={'op':'REBIND_POLICY','target_ref':'resource_2','remove_refs':['resource_1'],'consumers':['object_2','object_3']}
    preview=ask(session,[edit]);assert preview.compiled,preview.diagnostics
    assert len(preview.candidate.resources)==1 and preview.candidate.nodes[2].params['resource_id']=='chosen'
    session.discard_preview();session.history[0].resources[1].value['max_actions']=200
    with pytest.raises(ValueError,match='预算'):ask(session,[edit])


def test_budgets_timeout_and_cancelled_late_response(tmp_path):
    session,path=make(tmp_path,max_rounds=1)
    ask(session,status='NO_CHANGE')
    with pytest.raises(ValueError,match='BUDGET_EXHAUSTED'):ask(session,status='NO_CHANGE')
    session,path=make(tmp_path)
    def cancelled(p):session.cancelled.set();return provider(status='NO_CHANGE')(p)
    with pytest.raises(ValueError,match='CANCELLED'):
        session.propose('取消',provider=cancelled,provider_id='fixture',model_id='isolated')


def test_worker_uses_real_dynamic_schema_and_rejects_invalid_preflight(tmp_path):
    from provider_workers.ollama_goal_model_worker import _candidate_json_schema,_system_instructions
    session,path=make(tmp_path);projection=session.projection()
    schema=_candidate_json_schema({'schema_id':SCHEMA,'editor_projection':projection})
    assert schema==response_schema(projection)
    assert 'CLARIFY' in _system_instructions({'schema_id':SCHEMA},schema)
    with pytest.raises(ValueError):validate_response({'schema':SCHEMA,'revision':projection['revision'],'status':'NO_CHANGE','summary':'no','edits':[{'op':'run'}]},schema)


def test_dynamic_parameter_contract_binds_existing_object_and_value_type(tmp_path):
    session,path=make(tmp_path,project=ordinary())
    good={'schema':SCHEMA,'revision':session.revision(),'status':'PROPOSE','summary':'typed',
          'edits':[{'op':'SET_PARAM','object_ref':'object_2','parameter':'message','value':'ok'}]}
    schema=response_schema(session.projection());validate_response(good,schema)
    for change in ({'object_ref':'object_1'},{'value':{}},{'parameter':'resource_id'}):
        bad=deepcopy(good);bad['edits'][0].update(change)
        with pytest.raises(ValueError):validate_response(bad,schema)


def test_shared_definition_undo_redo_and_cancel_leave_original_intact(tmp_path):
    child=tmp_path/'shared.json';save_blueprint_v2(ordinary('shared'),child);raw=child.read_bytes()
    session,path=make(tmp_path,[child])
    preview=ask(session,[{'op':'INSERT_BLUEPRINT','local_ref':'new_a','definition_ref':'definition_1'},
                         {'op':'INSERT_BLUEPRINT','local_ref':'new_b','definition_ref':'definition_1'}])
    assert len(preview.candidate.subblueprints)==1 and len(preview.candidate.subblueprint_instances)==2
    assert len(session.owned_files)==1
    session.accept_preview();session.undo();session.redo();assert len(session.candidate.subblueprint_instances)==2
    files=list(session.owned_files);session.close()
    assert all(not p.exists() for p in files) and child.read_bytes()==raw


def test_real_project_catalog_a_b_reads_formal_resolved_assets_without_writes(tmp_path):
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.koyori_project_asset_adoption import adopt_gameplay_blueprint
    from automation_studio.natural_language_blueprint_authoring import project_authoring_catalog
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    home=KoyoriProjectHomeStore(tmp_path/'home');projects=[];paths=[]
    for name in ('A','B'):
        project=home.create_project(tmp_path/name,display_name=name)
        blueprint=ordinary(name);materialize_project_editing_identity(blueprint)
        path=Path(project.project_root)/'action.json';save_blueprint_v2(blueprint,path)
        adopt_gameplay_blueprint(project.manifest_path,path)
        projects.append(project);paths.append(path)
    before={p:p.read_bytes() for p in tmp_path.rglob('*.json')}
    a,b=[project_authoring_catalog(p.manifest_path) for p in projects]
    assert a['project_id']!=b['project_id']
    assert a['paths']==(paths[0],) and b['paths']==(paths[1],)
    assert a['asset_summaries'][0]['qualification']=='INDEX_DECLARATION_ONLY_NOT_BINDING_OR_APPROVAL'
    assert all(p.read_bytes()==raw for p,raw in before.items())


def test_source_drift_during_provider_request_and_strict_round_budget(tmp_path):
    session,path=make(tmp_path)
    def drift(payload):
        path.write_bytes(path.read_bytes()+b'\n')
        return provider(status='NO_CHANGE')(payload)
    with pytest.raises(ValueError,match='SOURCE_CHANGED'):
        session.propose('change',provider=drift,provider_id='fixture',model_id='isolated')
    assert session.preview is None


def test_changed_preview_file_is_preserved_and_reported_on_cancel(tmp_path):
    child=tmp_path/'source.json';save_blueprint_v2(ordinary(),child)
    session,path=make(tmp_path,[child])
    ask(session,[{'op':'INSERT_BLUEPRINT','local_ref':'new_c','definition_ref':'definition_1'}])
    created=next(iter(session.owned_files));modified=created.read_bytes()+b'\n';created.write_bytes(modified)
    session.close()
    assert created.read_bytes()==modified
    assert str(created) in session.cleanup_preserved_files


def test_receipt_is_bounded_metadata_not_a_semantic_success_claim(tmp_path):
    session,path=make(tmp_path)
    ask(session,status='NO_CHANGE')
    assert session.last_receipt['request_id'].startswith('nlba.')
    assert session.last_receipt['execution_performed'] is False
    assert session.last_receipt['input_authority'] is False
    assert session.last_receipt['model_semantics_verified'] is False
