"""Formal saved-source failures and exact readonly Qt fault projection; no OS I/O."""
from dataclasses import replace
import importlib

import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QImage, QPainter

from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, save_blueprint_v2, load_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.product_run_viewmodel import freeze_value
from automation_studio.runtime_plan.models import RuntimeNode, RuntimeInputBinding
from automation_studio.runtime_plan.runner import _action_target_failure_fact, _resolve_action_target_for_node
from automation_studio.same_canvas_runtime_projection import project_critical_failure, build_same_canvas_runtime_projection
from automation_studio.ui_qt.canvas.instance_child_detail import paint_runtime_fault_port
from tests.test_blueprint_debug_navigation import app, shell, isolated, run, hierarchy, parse_source

REGRESSION_META = {'tiers': ('focused',), 'area': 'blueprint_debug_navigation',
    'serial': True, 'parallel_safe': False, 'writes': ('tmp_path',), 'source_chain': True}


def source(tmp_path, mode='unconnected', spec='input.click_target'):
    p = BlueprintV2Project(name='Target contract failure', entry_node='begin',
        settings={'dry_run': True, 'real_input': False}, nodes=[
            BlueprintV2Node('begin', 'core.log', params={'message': 'begin'}),
            BlueprintV2Node('consume', spec)],
        edges=[BlueprintV2Edge('exec-arrival', 'exec', 'begin', 'success', 'consume', 'exec_in')])
    if mode != 'unconnected':
        p.nodes.append(BlueprintV2Node('producer', 'data.literal', params={'value': 'invalid target'}))
        p.edges.append(BlueprintV2Edge('data-binding', 'data', 'producer', 'value', 'consume', 'target'))
        if mode == 'invalid':
            p.entry_node = 'producer'
            p.edges.append(BlueprintV2Edge('exec-producer', 'exec', 'producer', 'success', 'begin', 'exec_in'))
    path = tmp_path/'source.json'; save_blueprint_v2(p, path)
    return path


@pytest.mark.parametrize('spec', ['input.click_target', 'target.offset', 'target.convert_space', 'target.debug_log'])
@pytest.mark.parametrize('mode,kind,status', [('unconnected','PORT_INPUT_FAILURE','UNCONNECTED'),
    ('absent','PORT_INPUT_FAILURE','UPSTREAM_NOT_PROVIDED'), ('invalid','EDGE_DATA_FAILURE','INVALID_VALUE')])
def test_saved_canonical_early_failure_facts(tmp_path, mode, kind, status, spec):
    out = run(source(tmp_path, mode, spec), tmp_path)
    assert out.receipt.standard_compiler and out.receipt.unique_runner
    assert not out.result.ok, out.receipt.to_dict()
    info = project_critical_failure(out.view_model)
    assert info['status'] == 'CONFIRMED', (info, out.receipt.to_dict())
    assert info['node_id'] == 'consume' and info['target_port'] == 'target'
    assert info['kind'] == kind and info['binding_status'] == status
    assert info['expected_type'] == 'ActionTarget'
    assert info['actual_type'] == ('str' if mode == 'invalid' else 'MISSING')
    assert not out.result.input_results
    if spec == 'input.click_target': assert info['dispatch_state'] == 'NOT_ISSUED'
    assert out.receipt.terminal_cleanup_receipt['cleanup_complete']
    proj = build_same_canvas_runtime_projection(out.view_model)
    node = proj.object_map['consume']
    assert node.state == 'port_failure' and node.fault_port == 'target' and node.fault_direction == 'input'
    assert not proj.active_hierarchical_id
    fatal = [e for e in proj.edge_decorations if e.state == 'fatal']
    assert [e.edge_id for e in fatal] == (['data-binding'] if mode == 'invalid' else [])
    assert all(e.edge_id != 'exec-arrival' for e in fatal)
    assert out.receipt.failure_provenance['target_port'] == 'target'


def test_resolver_records_actual_lookup_not_static_connection():
    node = RuntimeNode('consumer', 'click_target', input_bindings={'target':
        RuntimeInputBinding('target','producer','target','action_target',edge_id='binding')})
    for outputs, status, edge in [({}, 'UPSTREAM_NOT_PROVIDED', ''),
        ({'producer': {'result': 'invalid'}}, 'UPSTREAM_NOT_PROVIDED', ''),
        ({'producer': {'target': None}}, 'INVALID_VALUE', 'binding')]:
        resolution = {}
        value, error = _resolve_action_target_for_node(node,'target',outputs,{}, {}, resolution)
        assert value is None and error
        fact = _action_target_failure_fact(node,resolution,dispatch='NOT_ISSUED')
        assert fact['binding_status'] == status and fact['edge_id'] == edge
    node.input_bindings['target'] = [node.input_bindings['target'], RuntimeInputBinding('target','other','target','action_target',edge_id='other')]
    fact = _action_target_failure_fact(node,{'value_provided': True, 'declared_output':True},dispatch='NOT_RECORDED')
    assert fact['binding_status'] == 'AMBIGUOUS' and not fact['edge_id'] and not fact['source_node']


@pytest.mark.parametrize('control', ['stop','cancel'])
def test_explicit_control_never_blames_port(tmp_path, control):
    out = run(source(tmp_path),tmp_path,control)
    assert project_critical_failure(out.view_model)['status'] == 'NOT_FATAL'
    assert not build_same_canvas_runtime_projection(out.view_model).fault_origin_hierarchical_id
    assert out.receipt.terminal_cleanup_receipt['cleanup_complete']


def test_missing_typed_evidence_and_finalization_override_are_unresolved(tmp_path):
    out = run(source(tmp_path),tmp_path)
    for update in [{'failure_provenance': {}}, {'error': 'max_steps exceeded: 20'},
        {'error': 'EFFECT_UNKNOWN'}, {'failure_provenance': {'phase':'terminal_finalization'}},
        {'failure_provenance': {'phase':'terminal_cleanup'}}]:
        receipt = {**dict(out.view_model.receipt_summary), **{k:freeze_value(v) for k,v in update.items()}}
        v = replace(out.view_model, receipt_summary=tuple(receipt.items()))
        assert project_critical_failure(v)['status'] == 'UNRESOLVED'
        assert not build_same_canvas_runtime_projection(v).fault_origin_hierarchical_id


def test_formal_step_limit_does_not_blame_last_visited(tmp_path):
    path=source(tmp_path)
    out=run(path,tmp_path,max_steps=1)
    assert not out.result.ok and 'max_steps' in out.result.error
    assert project_critical_failure(out.view_model)['status']=='UNRESOLVED'
    assert not build_same_canvas_runtime_projection(out.view_model).fault_origin_hierarchical_id


def test_canonical_fact_survives_bounded_view_without_node_trace(tmp_path):
    out=run(source(tmp_path),tmp_path)
    view=replace(out.view_model,run_trace=replace(out.view_model.run_trace,entries=()))
    decoration=build_same_canvas_runtime_projection(view).object_map['consume']
    assert decoration.state=='port_failure' and decoration.fault_port=='target'


@pytest.mark.parametrize('module',['graph_canvas','graph_canvas_input_profile'])
def test_canvas_exact_port_edge_priority_and_no_geometry(tmp_path,app,monkeypatch,module):
    path = source(tmp_path,'invalid');out = run(path,tmp_path)
    c = importlib.import_module('automation_studio.ui_qt.canvas.'+module).BlueprintCanvasView()
    c.set_project(load_blueprint_v2(path),None,default_registry())
    for edge in c._edge_items.values(): monkeypatch.setattr(edge,'update_path',lambda:pytest.fail('fault changed geometry'))
    monkeypatch.setattr(c,'_rebuild_scene',lambda **kw:pytest.fail('fault rebuilt scene'))
    c.apply_product_run_view_model(out.view_model)
    assert c._node_items['consume']._runtime_fault_port == ('input','target','EDGE_DATA_FAILURE')
    c.select_node('consume',center=False);c._node_items['producer'].setSelected(True)
    assert c._edge_items['data-binding'].pen().color().name() == '#ff334f'
    assert c._edge_items['exec-arrival']._runtime_state != 'fatal'
    assert c._edge_items['exec-arrival'].pen().color().name() == '#ffffff'
    assert c.focus_runtime_port('consume','target','input')
    assert not c.focus_runtime_port('consume','absent','input')
    c.clear_runtime_highlights();assert c._node_items['consume']._runtime_fault_port == ('','','')
    c.close()


@pytest.mark.parametrize('mode',['unconnected','invalid'])
def test_actual_workbench_button_targets_port(shell,tmp_path,app,mode):
    path=source(tmp_path,mode);doc=shell.load_project(path)
    binding=shell._begin_runtime_document_binding();out=run(path,tmp_path);binding.run_id=out.run_id
    shell._critical_failure_binding=binding
    shell.runtime_debug.show_critical_failure(out.view_model,source_status='bound')
    shell.runtime_debug.critical_failure_button.click();app.processEvents()
    assert shell.selected_node_id=='consume'
    assert doc.canvas._node_items['consume']._runtime_fault_port[:2]==('input','target')
    assert '端口已定位' in shell.runtime_debug.critical_failure_label.text()
    text=shell.runtime_debug.overview_text.toPlainText()
    assert '本次动作未派发' in text and 'ActionTarget' in text


@pytest.mark.parametrize('scale',[.03,.55,1.0])
@pytest.mark.parametrize('kind,color',[('PORT_INPUT_FAILURE','#ff334f'),('ROUTE_TERMINATED','#f59e0b')])
def test_port_ring_real_device_lod(app,scale,kind,color):
    class Item: _runtime_fault_port=('input','target',kind)
    image=QImage(80,80,QImage.Format_ARGB32_Premultiplied);image.fill(Qt.transparent)
    painter=QPainter(image);painter.translate(40,40);painter.scale(scale,scale)
    paint_runtime_fault_port(Item(),painter,QPointF(), 'input','target',4)
    pen=painter.pen();painter.end()
    assert pen.isCosmetic() and pen.widthF()==pytest.approx(max(1,2.4*min(1,scale)))
    assert pen.color().name()==color and any(image.pixelColor(x,y).alpha() for x in range(80) for y in range(80))


@pytest.mark.parametrize('invalid',[False,True])
def test_same_contract_failure_in_nested_definition(shell,tmp_path,app,invalid):
    root=hierarchy(tmp_path,2)
    child=load_blueprint_v2(tmp_path/'leaf.json')
    n=next(n for n in child.nodes if n.id=='fail');n.spec='input.click_target';n.params={}
    if invalid:
        entry=next(n for n in child.nodes if n.id=='entry');entry.spec='data.literal';entry.params={'value':'invalid'}
        child.edges.append(BlueprintV2Edge('bad-data','data','entry','value','fail','target'))
    save_blueprint_v2(child,tmp_path/'leaf.json')
    doc=shell.load_project(root);binding=shell._begin_runtime_document_binding()
    out=run(root,tmp_path);binding.run_id=out.run_id;shell._critical_failure_binding=binding
    info=project_critical_failure(out.view_model)
    assert info['hierarchical_id']=='right/inner/fail' and info['target_port']=='target'
    shell.runtime_debug.show_critical_failure(out.view_model,source_status='bound')
    shell.runtime_debug.critical_failure_button.click();app.processEvents()
    assert shell.subblueprint_navigation.frames[-1].instance_path=='right/inner'
    assert shell.canvas._node_items['fail']._runtime_fault_port[:2]==('input','target')
    assert shell.canvas._edge_items['to-fail']._runtime_state != 'fatal'
    if invalid: assert shell.canvas._edge_items['bad-data']._runtime_state == 'fatal'


@pytest.mark.parametrize('spec,port', [('data.parse_scalar','failure'),('logic.wait_until','timeout')])
def test_unhandled_failure_timeout_highlights_only_output(tmp_path,app,spec,port):
    if port=='failure':
        path=parse_source(tmp_path,'unhandled')
        node_id='parse'
    else:
        p=BlueprintV2Project(name='Timeout route',entry_node='literal',nodes=[
            BlueprintV2Node('literal','data.literal',params={'value':False}),
            BlueprintV2Node('wait','logic.wait_until',params={'timeout_ms':0})],edges=[
            BlueprintV2Edge('exec','exec','literal','success','wait','exec_in'),
            BlueprintV2Edge('data','data','literal','value','wait','condition')])
        path=tmp_path/'wait.json';save_blueprint_v2(p,path);node_id='wait'
    out=run(path,tmp_path);info=project_critical_failure(out.view_model)
    assert info['kind']=='ROUTE_TERMINATED' and info['source_port']==port
    proj=build_same_canvas_runtime_projection(out.view_model)
    assert proj.object_map[node_id].fault_port==port and proj.object_map[node_id].fault_direction=='output'
    assert not any(e.state=='fatal' for e in proj.edge_decorations)


def test_node_disabled_exact_owner_without_enter_trace(tmp_path):
    path=source(tmp_path);p=load_blueprint_v2(path);p.nodes[-1].enabled=False;save_blueprint_v2(p,path)
    out=run(path,tmp_path);info=project_critical_failure(out.view_model)
    assert info['status']=='CONFIRMED' and info['kind']=='NODE_FAILURE' and info['node_id']=='consume'
    assert build_same_canvas_runtime_projection(out.view_model).object_map['consume'].state=='fatal'


def test_multiple_authoring_edges_use_actual_compiled_binding_not_first_candidate(tmp_path):
    from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
    path=source(tmp_path,'invalid');p=load_blueprint_v2(path)
    p.nodes.append(BlueprintV2Node('second','data.literal',params={'value':False}))
    p.edges.append(BlueprintV2Edge('other-data','data','second','value','consume','target'))
    # The existing compiler keeps the last binding for a non-multiple port.
    # Keep that execution contract; never accuse the earlier invalid producer.
    plan=compile_blueprint_v2_to_runtime_plan(p,default_registry())
    assert plan.node_map()['consume'].input_bindings['target'].edge_id=='other-data'
    save_blueprint_v2(p,path)
    out=run(path,tmp_path);info=project_critical_failure(out.view_model)
    assert info['binding_edge_id']=='other-data' and info['binding_status']=='UPSTREAM_NOT_PROVIDED'
    assert not any(e.state=='fatal' for e in build_same_canvas_runtime_projection(out.view_model).edge_decorations)
