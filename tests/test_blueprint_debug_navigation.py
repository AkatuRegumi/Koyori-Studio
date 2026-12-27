"""Read-only Canonical fault navigation and existing Canvas presentation, no OS I/O."""
from dataclasses import replace
from pathlib import Path
import json
import os
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from automation_studio.blueprint_v2 import (BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge,
    BlueprintV2SubBlueprintRef, SubBlueprintInstance, BlueprintInterfaceDefinition,
    BlueprintInterfaceBinding, BlueprintInterfacePort, load_blueprint_v2, save_blueprint_v2)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.nodes import default_registry
from automation_studio.product_run_viewmodel import freeze_value
from automation_studio.same_canvas_runtime_projection import (project_critical_failure,
    build_same_canvas_runtime_projection, RuntimeEdgeDecoration)
from automation_studio.ui_qt.canvas.graph_canvas_input_profile import BlueprintCanvasView, EdgeItem
from tests.test_s3_physical_text_blueprint import _owner

REGRESSION_META = {'tiers': ('focused',), 'area': 'blueprint_debug_navigation',
    'serial': True, 'parallel_safe': False, 'writes': ('tmp_path',), 'source_chain': True}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv('AUTOMATION_STUDIO_DATA_ROOT', str(tmp_path/'data'))
    monkeypatch.setenv('AUTOMATION_STUDIO_RESIDENT_STATE_DIR', str(tmp_path/'resident'))


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def run(path, tmp_path, control='', **kwargs):
    owner = _owner(tmp_path)
    if control:
        original = owner._record_task_evidence
        def event(payload):
            original(payload)
            if payload.get('event') == 'node_enter': owner.command(payload['run_id'], control, reason='explicit test control')
        owner._record_task_evidence = event
    try:
        return owner.run(CanonicalApplicationRunRequest(path, **kwargs))
    finally: owner.close_task_journal()


def parse_source(tmp_path, mode='fatal'):
    p = load_blueprint_v2('examples/s3_failure_repair/parse_integer.blueprint_v2.json')
    if mode == 'handled':
        for n in p.nodes:
            if n.spec == 'core.fail': n.spec, n.params = 'core.log', {'message': 'handled failure branch'}
    if mode == 'unhandled':
        p.edges = [e for e in p.edges if not (e.src_node == 'parse' and e.kind == 'exec' and e.src_port == 'failure')]
    if mode == 'succeeded': next(n for n in p.nodes if n.id == 'parse').params['trim_whitespace'] = True
    file = tmp_path / (mode+'.json'); save_blueprint_v2(p, file)
    return file


@pytest.mark.parametrize('mode', ['fatal', 'unhandled', 'handled', 'succeeded', 'stop', 'cancel'])
def test_canonical_fault_classification_and_no_fake_edges(tmp_path, mode):
    out = run(parse_source(tmp_path, mode), tmp_path, mode if mode in {'stop','cancel'} else '')
    info = project_critical_failure(out.view_model)
    assert out.receipt.standard_compiler and out.receipt.unique_runner
    if mode in {'fatal','unhandled'}:
        assert info['status'] == 'CONFIRMED', (info, out.receipt.to_dict())
        assert info['node_id'] == 'parse'  # Explicit authored fail preserves its real cause.
        proj = build_same_canvas_runtime_projection(out.view_model)
        assert proj.fault_origin_hierarchical_id == 'parse'
        assert proj.object_map['parse'].state == ('route_terminated' if mode == 'unhandled' else 'fatal')
        if mode == 'unhandled':
            assert info['kind'] == 'ROUTE_TERMINATED' and info['source_port'] == 'failure'
        assert not any(e.state == 'fatal' for e in proj.edge_decorations)
    else:
        assert info['status'] == 'NOT_FATAL' and not info['hierarchical_id']
    assert not out.result.input_results and out.receipt.terminal_cleanup_receipt['cleanup_complete']


def test_foreign_run_and_unproven_terminal_never_guess_node(tmp_path):
    out = run(parse_source(tmp_path), tmp_path)
    foreign = {**out.receipt.to_dict(), 'run_id': 'another-run'}
    v = replace(out.view_model, receipt_summary=freeze_value(foreign))
    assert project_critical_failure(v)['status'] == 'UNRESOLVED'
    entries = tuple(e for e in out.view_model.run_trace.entries if e.event != 'explicit_terminal_failure')
    unknown = {**out.receipt.to_dict(), 'error': 'max_steps exceeded: 20'}
    v = replace(out.view_model, receipt_summary=freeze_value(unknown),
        run_trace=replace(out.view_model.run_trace, entries=entries))
    assert not build_same_canvas_runtime_projection(v).fault_origin_hierarchical_id
    unknown['error']='EFFECT_UNKNOWN'
    v=replace(v,receipt_summary=freeze_value(unknown))
    assert project_critical_failure(v)['status']=='UNRESOLVED'
    entries=tuple(replace(e,attributes=tuple((k,x) for k,x in e.attributes if k!='run_id')+(('run_id','other-run'),))
        for e in out.view_model.run_trace.entries)
    v=replace(out.view_model,run_trace=replace(out.view_model.run_trace,entries=entries))
    assert project_critical_failure(v)['status']=='UNRESOLVED'
    assert not build_same_canvas_runtime_projection(v).object_decorations


@pytest.mark.parametrize('spec,port', [('logic.branch','false'),('logic.wait_until','timeout')])
def test_legitimate_condition_and_wait_routes_are_not_fatal(tmp_path,spec,port):
    p=BlueprintV2Project(name='Handled pure logic',entry_node='source',settings={'dry_run':True,'real_input':False},
        nodes=[BlueprintV2Node('source','data.literal',params={'value':False}),
            BlueprintV2Node('check',spec,params={'timeout_ms':0} if spec=='logic.wait_until' else {}),
            BlueprintV2Node('done','core.log',params={'message':'handled outcome'})],
        edges=[BlueprintV2Edge('a','exec','source','success','check','exec_in'),
            BlueprintV2Edge('b','data','source','value','check','condition'),
            BlueprintV2Edge('c','exec','check',port,'done','exec_in')])
    path=tmp_path/'logic.json';save_blueprint_v2(p,path);out=run(path,tmp_path)
    assert out.result.ok and project_critical_failure(out.view_model)['status']=='NOT_FATAL'
    assert not build_same_canvas_runtime_projection(out.view_model).fault_origin_hierarchical_id


def graph(nodes=8, edges=16):
    return BlueprintV2Project(name='Canvas fixture', entry_node='n0',
        nodes=[BlueprintV2Node(f'n{i}', 'core.log', position=Position((i%10)*310, (i//10)*160),
            params={'message':str(i)}) for i in range(nodes)],
        edges=[BlueprintV2Edge(f'e{i}', ('exec','data','resource')[i%3],f'n{i%nodes}',
            'success',f'n{(i+1)%nodes}','exec_in',enabled=i%7!=0) for i in range(edges)])


@pytest.mark.parametrize('module', ['graph_canvas_input_profile','graph_canvas'])
def test_selection_union_priority_geometry_and_clear(app, monkeypatch, module):
    from importlib import import_module
    m=import_module('automation_studio.ui_qt.canvas.'+module)
    c=m.BlueprintCanvasView();p=graph();c.set_project(p,None,default_registry());c.resize(900,650);c.show();app.processEvents()
    before=p.to_dict(); calls=[]
    for edge in c._edge_items.values():
        monkeypatch.setattr(edge,'update_path',lambda: pytest.fail('selection recomputed geometry'))
        original=edge.refresh_style
        monkeypatch.setattr(edge,'refresh_style',lambda e=edge,f=original:(calls.append(e.edge.id),f())[-1])
    monkeypatch.setattr(c,'_rebuild_scene',lambda **kw:pytest.fail('selection rebuilt scene'))
    monkeypatch.setattr(c,'fit_all',lambda:pytest.fail('selection fitted view'))
    c.select_node('n1',center=False)
    a=c._node_items['n1'];b=c._node_items['n2']
    expected={e for e in c._edge_items.values() if e.src_item is a or e.dst_item is a}
    assert c._selected_connection_edges==expected
    assert all(e.pen().color().name()=='#ffffff' for e in expected)
    b.setSelected(True)
    union={e for e in c._edge_items.values() if e.src_item in {a,b} or e.dst_item in {a,b}}
    assert c._selected_connection_edges==union
    calls.clear();a.setSelected(False)
    assert len(calls)==len(union ^ c._selected_connection_edges)
    fatal=next(e for e in c._selected_connection_edges if e.edge.enabled)
    fatal.set_runtime_state('fatal')
    assert fatal.pen().color().name()=='#ff334f' and fatal.pen().widthF()==4.8
    c.scene_obj.clearSelection()
    assert not c._selected_connection_edges and all(e.opacity()==1 for e in c._edge_items.values())
    assert fatal.pen().color().name()=='#ff334f'
    edge=c._edge_items['e0'];edge.setSelected(True)
    assert not c._selected_connection_edges and edge.pen().color().name()=='#ffffff'
    assert p.to_dict()==before
    c.close();app.processEvents()


def test_ambiguous_ports_and_disabled_edges_are_not_fatal(app):
    c=BlueprintCanvasView();p=graph(3,3)
    p.edges.extend([BlueprintV2Edge('other-port','exec','n0','failure','n1','exec_in'),
        BlueprintV2Edge('disabled','exec','n1','success','n2','exec_in',enabled=False)])
    c.set_project(p,None,default_registry())
    from automation_studio.same_canvas_runtime_projection import SameCanvasRuntimeProjection
    proj=SameCanvasRuntimeProjection('test','read_only','run','FAILED',1,True,
        edge_decorations=(RuntimeEdgeDecoration('n0','n1','fatal'),))
    c.apply_same_canvas_runtime_projection(proj)
    assert not any(e._runtime_state=='fatal' for e in c._edge_items.values())
    proj=replace(proj,edge_decorations=(RuntimeEdgeDecoration('n0','n1','fatal','other-port','failure','exec_in'),
        RuntimeEdgeDecoration('n1','n2','fatal','disabled','success','exec_in')))
    c.apply_same_canvas_runtime_projection(proj)
    assert c._edge_items['other-port']._runtime_state=='fatal'
    assert c._edge_items['disabled']._runtime_state==''
    c.close()


def test_real_qt_pointer_switch_only_updates_incident_edges(app,monkeypatch):
    c=BlueprintCanvasView();c.resize(1100,700);c.set_project(graph(5,10),None,default_registry());c.show();app.processEvents()
    counts=[]
    for e in c._edge_items.values():
        original=e.refresh_style
        monkeypatch.setattr(e,'refresh_style',lambda e=e,f=original:(counts.append(e.edge.id),f())[-1])
        monkeypatch.setattr(e,'update_path',lambda:pytest.fail('click recomputed geometry'))
    def click(node):
        item=c._node_items[node];point=c.mapFromScene(item.mapToScene(item.boundingRect().center()))
        QTest.mouseClick(c.viewport(),Qt.LeftButton,pos=point);app.processEvents()
    click('n1');old=set(c._selected_connection_edges);counts.clear();click('n2')
    assert c.selected_node_ids()==['n2']
    assert len(counts)==len(old ^ c._selected_connection_edges)
    c.close()


def hierarchy(tmp_path, depth):
    leaf=BlueprintV2Project(name='Leaf',entry_node='entry',nodes=[BlueprintV2Node('entry','core.log',params={'message':'begin'}),
        BlueprintV2Node('fail','core.fail',params={'reason':'FORMAL_LEAF_FAILURE'}),BlueprintV2Node('done','core.log',params={'message':'done'})],
        edges=[BlueprintV2Edge('to-fail','exec','entry','success','fail','exec_in')])
    def expose(p,name):
        p.blueprint_interface=BlueprintInterfaceDefinition('interface.'+name,'definition.'+name,'',
            ports=[BlueprintInterfacePort('in',direction='input',edge_kind='exec',port_type='exec'),
                BlueprintInterfacePort('out',direction='output',edge_kind='exec',port_type='exec')],
            bindings=[BlueprintInterfaceBinding('in','entry','exec_in'),BlueprintInterfaceBinding('out','done','success')])
        p.blueprint_interface.revision_or_hash=canonical_interface_revision(p.blueprint_interface)
        return p
    current=expose(leaf,'leaf');path=tmp_path/'leaf.json';save_blueprint_v2(current,path)
    def parent(child,path,name,instances):
        p=BlueprintV2Project(name=name,entry_node='entry',nodes=[BlueprintV2Node('entry','core.log',params={'message':'begin'}),
            BlueprintV2Node('done','core.log',params={'message':'done'})],
            subblueprints=[BlueprintV2SubBlueprintRef('ref',path.name)],
            subblueprint_instances=[SubBlueprintInstance(instance_id=i,definition_ref='ref',
                resolved_definition_document_id=child.blueprint_interface.definition_document_id,
                pinned_interface_revision_or_hash=child.blueprint_interface.revision_or_hash) for i in instances],
            edges=[BlueprintV2Edge('enter','exec','entry','success',instances[-1],'in'),
                BlueprintV2Edge('exit','exec',instances[-1],'out','done','exec_in')])
        return expose(p,name)
    if depth==2:
        current=parent(current,path,'middle',['inner']);path=tmp_path/'middle.json';save_blueprint_v2(current,path)
    root=parent(current,path,'root',['left','right']);rootpath=tmp_path/'root.json';save_blueprint_v2(root,rootpath)
    return rootpath


@pytest.fixture
def shell(app, tmp_path, monkeypatch):
    from automation_studio.ui_qt import main_window as m
    monkeypatch.setattr(m,'QSettings',lambda *a:QSettings(str(tmp_path/'settings.ini'),QSettings.IniFormat))
    monkeypatch.setattr(m.ModularShellWindow,'_setup_global_runtime_hotkeys',lambda self:None)
    monkeypatch.setattr(m.ModularShellWindow,'_restore_workspace_layout',lambda self:None)
    monkeypatch.setattr(m.ModularShellWindow,'closeEvent',lambda self,e:e.accept())
    monkeypatch.setattr(QTimer,'singleShot',lambda *a:None)
    class Disconnected:
        def __init__(self,**kw):pass
        def __getattr__(self,name):return lambda *a,**kw:{}
    monkeypatch.setattr(m,'KoyoriDesktopShellController',Disconnected)
    w=m.ModularShellWindow();w.show();app.processEvents()
    yield w
    from tests.qt_workspace_cleanup import clean_close_window
    clean_close_window(w, app)


@pytest.mark.parametrize('depth',[0,1,2])
def test_actual_shell_button_navigation_identity_zoom_and_unsaved_tab(shell,tmp_path,app,monkeypatch,depth):
    w=shell;path=hierarchy(tmp_path,depth) if depth else parse_source(tmp_path)
    doc=w.load_project(path);doc.canvas.resetTransform();doc.canvas.scale(.65,.65)
    binding=w._begin_runtime_document_binding();out=run(path,tmp_path);binding.run_id=out.run_id;binding.active=False
    w._critical_failure_binding=binding
    w.runtime_debug.show_critical_failure(out.view_model,source_status='bound')
    assert w.runtime_debug.critical_failure_button.isEnabled(),project_critical_failure(out.view_model)
    other=w._create_document(graph(),dirty=True,message='unsaved',activate=True)
    before=other.project.to_dict();undo=list(other.undo_stack)
    monkeypatch.setattr(BlueprintCanvasView,'fit_all',lambda self:pytest.fail('debug jump fitted scene'))
    # Any navigation-only attempt to compile/save/run/capture is a defect.
    monkeypatch.setattr(w,'compile_runtime_plan',lambda:pytest.fail('navigation compiled'),raising=False)
    started=time.perf_counter();w.runtime_debug.critical_failure_button.click();app.processEvents()
    (tmp_path/'navigation-performance.json').write_text(json.dumps({'depth':depth,
        'location_to_center_ms':(time.perf_counter()-started)*1000,'scale':w.canvas.transform().m11()}))
    info=project_critical_failure(out.view_model)
    assert w.selected_node_id==info['node_id'],w.runtime_debug.critical_failure_label.text()
    assert w.canvas.transform().m11()==pytest.approx(.65)
    assert w.canvas._node_items[info['node_id']]._runtime_state=='fatal'
    assert other.dirty and other.project.to_dict()==before and other.undo_stack==undo
    assert not binding.active
    if depth:
        frame=w.subblueprint_navigation.frames[-1]
        assert frame.instance_path==('right/inner' if depth==2 else 'right')
    assert '已定位' in w.runtime_debug.critical_failure_label.text()


@pytest.mark.parametrize('bad',['changed-root','missing-node','foreign-run','changed-definition'])
def test_navigation_rejects_changed_source_without_touching_other_document(shell,tmp_path,app,bad):
    w=shell;path=hierarchy(tmp_path,1) if bad=='changed-definition' else parse_source(tmp_path)
    doc=w.load_project(path);binding=w._begin_runtime_document_binding();out=run(path,tmp_path);binding.run_id=out.run_id
    w._critical_failure_binding=binding
    view=out.view_model
    if bad=='changed-root':doc.project.nodes[0].params['unexpected']=True
    if bad=='missing-node':
        from automation_studio.same_canvas_runtime_projection import _attributes
        entries=tuple(replace(e,node_id='missing',attributes=tuple((k,v) for k,v in e.attributes
            if k not in {'provenance','source_node_id','instance_path','definition_document_id'}))
            if e.event=='explicit_terminal_failure' else e for e in view.run_trace.entries)
        receipt={**out.receipt.to_dict(),'failure_provenance':{}}
        view=replace(view,receipt_summary=freeze_value(receipt),run_trace=replace(view.run_trace,entries=entries))
    if bad=='foreign-run':binding.run_id='another-run'
    if bad=='changed-definition':
        child=w.load_project(tmp_path/'leaf.json');child.project.nodes[0].params['message']='unsaved change';child.dirty=True
    w.runtime_debug.show_critical_failure(view,source_status='bound')
    other=w._create_document(graph(),dirty=True,message='unsaved',activate=True)
    w.runtime_debug.critical_failure_button.click();app.processEvents()
    assert w.active_document is other and other.dirty
    assert not w.runtime_debug.critical_failure_button.isEnabled()
    assert 'UNRESOLVED' not in w.runtime_debug.critical_failure_label.text()
    w.show_current_run_error()
    assert 'UNRESOLVED' in w.runtime_debug.critical_failure_details.toPlainText()


def test_selection_remains_correct_after_delete_undo_redo_and_drag(shell,tmp_path,app):
    w=shell;doc=w.load_project(parse_source(tmp_path))
    before=doc.project.to_dict();history=len(doc.undo_stack)
    w.canvas.select_node('parse',center=False);app.processEvents()
    assert not doc.dirty and len(doc.undo_stack)==history and doc.project.to_dict()==before
    edge=next(e for e in doc.project.edges if e.src_node=='parse')
    w._delete_edge(edge.id);w.undo();w.canvas.select_node('parse',center=False)
    assert edge.id in w.canvas._edge_items
    w.redo();w.canvas.select_node('parse',center=False)
    assert edge.id not in w.canvas._edge_items
    item=w.canvas._node_items['parse'];old_path=next(iter(w.canvas._selected_connection_edges)).path()
    # Actual geometry updates remain available for ordinary drag authoring.
    from PySide6.QtCore import QPointF
    item.setPos(item.pos()+QPointF(20,15));app.processEvents()
    assert next(iter(w.canvas._selected_connection_edges)).path()!=old_path


def test_expanded_child_and_instance_selection_use_existing_edges(shell,tmp_path,app):
    w=shell;doc=w.load_project(hierarchy(tmp_path,1));c=doc.canvas
    c.select_instance('right')
    assert c._selected_connection_edges and not c._instance_child_node_items
    c.resetTransform();c.scale(1.5,1.5);c.set_instance_expanded('right',True)
    c._refresh_semantic_detail_visibility(force=True);app.processEvents()
    item=c._instance_child_node_items['right/entry']
    c.scene_obj.clearSelection();item.setSelected(True);app.processEvents()
    expected={e for e in c._instance_child_edge_items.values() if e.src_item is item or e.dst_item is item}
    assert expected and c._selected_connection_edges==expected
    assert all(e.pen().color().name()=='#ffffff' for e in expected)


@pytest.mark.parametrize('edges',[220,1000])
def test_large_canvas_bounded_selection_and_no_rebuild(app,tmp_path,monkeypatch,edges):
    import tracemalloc
    c=BlueprintCanvasView();p=graph(100,edges);c.resize(1200,800);c.set_project(p,None,default_registry());c.show();app.processEvents()
    counts={'geometry':0,'rebuild':0,'styles':0};latencies=[]
    def bad_geometry():counts['geometry']+=1
    for e in c._edge_items.values():
        monkeypatch.setattr(e,'update_path',bad_geometry)
        original=e.refresh_style
        def style(f=original):counts['styles']+=1;return f()
        monkeypatch.setattr(e,'refresh_style',style)
    monkeypatch.setattr(c,'_rebuild_scene',lambda **kw:counts.__setitem__('rebuild',counts['rebuild']+1))
    gaps=[];last=[time.perf_counter()]
    timer=QTimer()
    def heartbeat():
        now=time.perf_counter();gaps.append((now-last[0])*1000);last[0]=now
    timer.timeout.connect(heartbeat);timer.start(1)
    # Keep allocation tracing out of the latency measurements.
    for i in range(25):
        t=time.perf_counter();c.select_node(f'n{i}',center=False);app.processEvents()
        latencies.append((time.perf_counter()-t)*1000)
    timer.stop()
    style_count=counts['styles']
    tracemalloc.start();start=tracemalloc.get_traced_memory()[0]
    c.select_node('n25',center=False);app.processEvents()
    memory=tracemalloc.get_traced_memory()[0]-start;tracemalloc.stop()
    assert counts['geometry']==counts['rebuild']==0
    assert style_count <= edges+24*(edges//100*4)
    assert max(latencies)<1000  # Regression ceiling, raw times retained below.
    data={'nodes':100,'edges':edges,'latencies_ms':latencies,'max_ms':max(latencies),
        'styles':style_count,'geometry':0,'rebuild':0,'python_memory_delta_bytes':memory,
        'native_memory':'NOT_MEASURED','gui_max_heartbeat_gap_ms':max(gaps,default=0)}
    (tmp_path/'canvas-performance.json').write_text(json.dumps(data,indent=2))
    c.close();app.processEvents()
