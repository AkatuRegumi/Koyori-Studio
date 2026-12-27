"""Saved Blueprint -> standard product Host -> unique Runner, recording-only IO."""
import json
import threading
import time
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_product_run_service import CanonicalProductRunRequest, run_canonical_product
from automation_studio.runtime_plan.runner import RuntimeInputResult


def saved_graph(tmp_path, spec="input.key_press", params=None, *, recovery=None, settings=None):
    nodes=[{"id":"action", "spec":spec, "params":params or {"key":"x", "duration":0.0}}]
    edges=[]
    if recovery:
        nodes.append({"id":"recovery", "spec":"core.log", "params":{"message":"handled rejection"}})
        edges.append({"id":"recover", "kind":"exec", "src_node":"action", "src_port":recovery,
                      "dst_node":"recovery", "dst_port":"exec_in"})
    path=tmp_path/'scenario.blueprint_v2.json'
    path.write_text(json.dumps({"schema":"blueprint_v2", "schema_version":1, "name":"dispatch truth fixture",
        "entry_node":"action", "nodes":nodes, "edges":edges, "resources":[],
        "settings":{"dry_run":True, "real_input":False, **(settings or {})}}),encoding='utf-8')
    return path


def product(path, executor=None, *, services=None, control=None, **kwargs):
    return run_canonical_product(CanonicalProductRunRequest(path, max_steps=20, **kwargs),
        services=services or RuntimeServiceBundle(input_executor=executor), run_control=control,
        runtime_event_callback=lambda event:None)


def test_internal_typeerror_never_reenters_input_executor(tmp_path):
    calls=[]
    def executor(node, plan, recognition=None):
        calls.append(node.id)  # stands for an irreversible side effect already attempted
        raise TypeError("executor implementation failed after dispatch attempt")
    outcome=product(saved_graph(tmp_path),executor)
    assert calls==["action"]
    assert outcome.result is not None, outcome.receipt
    assert not outcome.result.ok
    assert not outcome.receipt.ok
    assert outcome.result.input_results['action']['metadata']['input_issue_state']=='UNKNOWN'
    assert outcome.result.input_results['action']['metadata']['input_issued'] is None


def test_materialization_failure_projects_actual_zero_participant_cleanup(tmp_path, monkeypatch):
    from automation_studio import read_only_perception_product as perception

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("fixture materialization source unavailable")

    monkeypatch.setattr(perception, "materialize_read_only_perception_product", unavailable)
    outcome = product(saved_graph(tmp_path, "core.log", {"message": "not reached"}))
    cleanup = outcome.receipt.terminal_cleanup_receipt
    assert outcome.result is None and outcome.receipt.runner_event_count == 0
    assert cleanup["present_participant_count"] == 0
    assert cleanup["cleanup_complete"] and cleanup["terminal_input_release_confirmed"]
    assert outcome.view_model.run_trace.terminal_explanation.input_cleanup_confirmed is True


@pytest.mark.parametrize('case',['exception','empty','empty_claimed_success','bridge_false','payload_false','issued_failure'])
def test_failed_bridge_receipts_never_claim_success(tmp_path,case):
    def executor(node,plan,recognition):
        if case=='exception':raise RuntimeError('after dispatch attempt')
        if case in {'empty','empty_claimed_success'}:
            return RuntimeInputResult(case=='empty_claimed_success','no receipt',{})
        return RuntimeInputResult(case=='payload_false','bridge declined',{'ok':case=='bridge_false',
            'backend':'recording_only','dry_run':False,
            'metadata':{'input_issued':True} if case=='issued_failure' else {}})
    outcome=product(saved_graph(tmp_path),executor)
    assert outcome.result is not None,outcome.receipt
    receipt=outcome.result.input_results['action']
    assert receipt['ok'] is False
    assert outcome.result.data_outputs['action']['action_receipt']==receipt
    assert not outcome.result.ok and not outcome.receipt.ok
    if case in {'exception','empty','empty_claimed_success'}:
        assert receipt['backend']!='dry_run' and receipt['dry_run'] is False
        assert receipt['metadata']['input_issue_state']=='UNKNOWN'
    if case=='issued_failure':
        assert receipt['metadata']['input_issued'] is True
        assert receipt['metadata']['input_issue_state']=='ISSUED'


@pytest.mark.parametrize('spec,params',[('input.key_press',{'key':'x'}),('input.mouse_click',{'x':10,'y':20})])
@pytest.mark.parametrize('recovery',[False,True])
def test_final_admission_rejection_requires_explicit_recovery(tmp_path,spec,params,recovery):
    from automation_studio.services.input_service import InputService, InputRequest, DryRunInputBackend
    from automation_studio.input_ownership import InputOwnership
    class RecordingBackend(DryRunInputBackend):
        calls=0
        def execute(self,request):
            self.calls+=1
            return super().execute(request)
    backend=RecordingBackend(); service=InputService(); service.register_backend(backend)
    service=service.with_dispatch_validator(lambda request,now:{'ok':False,'admitted':False,'reason':'fixture_final_admission_denied'})
    ownership=InputOwnership()
    def executor(node,plan,recognition):
        assert ownership.acquire('fixture')
        try:
            r=service.execute(InputRequest(action=node.op,backend='dry_run',key='x',x=10,y=20))
            return RuntimeInputResult(r.ok,r.error,r.to_dict())
        finally:ownership.release_owner('fixture','fixture finished')
    outcome=product(saved_graph(tmp_path,spec,params,recovery='cancelled_before_issue' if recovery else None),executor)
    assert outcome.result is not None,outcome.receipt
    assert backend.calls==0
    assert ownership.current_owner is None
    receipt=outcome.result.input_results['action']
    assert not receipt['ok']
    from automation_studio.output_dispatch_lifecycle import output_dispatch_issued
    assert receipt['metadata']['output_dispatch_lifecycle']['phase']=='CANCELLED_BEFORE_ISSUE'
    assert output_dispatch_issued(receipt['metadata']) is False
    assert outcome.result.ok is recovery
    assert outcome.receipt.ok is recovery
    assert outcome.result.run_state==('completed' if recovery else 'failed')
    assert ('recovery' in outcome.result.visited) is recovery


@pytest.mark.parametrize('interrupt',['deadline','stop','cancel','external'])
def test_last_node_control_state_is_authoritative(tmp_path,interrupt):
    from automation_studio.runtime_plan.run_control import create_run_control
    control=create_run_control(run_timeout_ms=20 if interrupt=='deadline' else 0)
    event=threading.Event()
    if interrupt=='external':control.cancellation_event=event
    def executor(node,plan,recognition):
        if interrupt=='deadline':time.sleep(.04)
        elif interrupt=='stop':control.request_stop('fixture')
        elif interrupt=='cancel':control.request_cancel('fixture')
        else:event.set()
        return RuntimeInputResult(True,'recording-only issued',{'ok':True,'backend':'recording_only','dry_run':False,
            'metadata':{'input_issued':True}})
    outcome=product(saved_graph(tmp_path),executor,control=control)
    expected={'deadline':'timeout','stop':'stopped','cancel':'cancelled','external':'cancelled'}[interrupt]
    assert outcome.result is not None,outcome.receipt
    assert outcome.result.run_state==control.state==outcome.receipt.run_state==expected
    assert not outcome.result.ok and not outcome.receipt.ok
    assert outcome.receipt.terminal_reason!='canonical_product_run_completed'
    assert outcome.result.input_results['action']['metadata']['input_issued'] is True


def test_live_watcher_without_probe_cannot_use_authored_mock(tmp_path):
    outcome=product(saved_graph(tmp_path,'watcher.template_match',{'mock_hit':True},settings={'real_perception':True}))
    assert not outcome.receipt.ok
    if outcome.result is not None:
        assert not any(r.get('matched') for r in outcome.result.recognition_results.values())


@pytest.mark.parametrize('arity',[2,3])
def test_legitimate_executor_signatures_dispatch_once(tmp_path,arity):
    calls=[]
    def run(node,plan):
        calls.append(node.id)
        return RuntimeInputResult(True,'issued',{'ok':True,'backend':'recording_only','dry_run':False,
            'metadata':{'input_issued':True}})
    executor=run if arity==2 else lambda n,p,r:run(n,p)
    outcome=product(saved_graph(tmp_path),executor)
    assert outcome.receipt.ok and outcome.result.run_state=='completed'
    assert calls==['action']


def test_invalid_interface_fails_before_call_not_unknown_issue(tmp_path):
    calls=[]
    def executor():calls.append(1)
    outcome=product(saved_graph(tmp_path),executor)
    assert calls==[] and not outcome.receipt.ok
    assert outcome.result.input_results['action']['metadata']['input_issue_state']=='NOT_ISSUED'


@pytest.mark.parametrize('mode',['cleanup','finalizer','cleanup_deadline','cleanup_cancel'])
def test_product_finalization_reconciles_all_terminal_views(tmp_path,monkeypatch,mode):
    from types import SimpleNamespace
    from automation_studio import read_only_perception_product as perception
    from automation_studio.runtime_plan.run_control import create_run_control
    control=create_run_control(run_timeout_ms=20 if mode=='cleanup_deadline' else 0)
    event=threading.Event()
    control.cancellation_event=event
    calls=[]; observations=[]
    class Resource:
        def close(self):
            calls.append('close')
            if mode=='cleanup':raise RuntimeError('fixture cleanup failure')
            if mode=='cleanup_deadline':time.sleep(.04)
            if mode=='cleanup_cancel':event.set()
        def summary(self):return {}
    monkeypatch.setattr(perception,'materialize_read_only_perception_product',
        lambda *a,**k:SimpleNamespace(capture_runtime=None,model_runtime=Resource()))
    def finalizer(ok,**kwargs):
        observations.append((ok,kwargs['terminal_evidence']['run_state']))
        if mode=='finalizer':raise RuntimeError('fixture finalizer failure')
        return {'ok':True,'final_receipts':[]}
    outcome=product(saved_graph(tmp_path,'core.log',{'message':'complete node'}),
        services=RuntimeServiceBundle(strategy_terminal_finalizer=finalizer),
        control=control,
        run_timeout_ms=20 if mode=='cleanup_deadline' else None)
    expected='timeout' if mode=='cleanup_deadline' else 'cancelled' if mode=='cleanup_cancel' else 'failed'
    assert calls==['close']
    assert not outcome.receipt.ok and not outcome.result.ok
    assert outcome.result.run_state==outcome.run_control.state==outcome.receipt.run_state==expected
    assert outcome.result.run_control['state']==expected
    assert outcome.result.control_events[-1]['state']==expected
    if mode=='cleanup_cancel':assert outcome.receipt.terminal_control['cancel_requested'] is True
    finished=[e for e in outcome.runtime_events if e['event']=='run_finished']
    assert len(finished)==1 and finished[0]['state']==expected
    if mode!='finalizer':assert observations==[(False,expected)]


@pytest.mark.parametrize('mode',['hit','miss','error'])
def test_live_watcher_uses_actual_existing_template_probe(tmp_path,mode):
    from dataclasses import replace
    import numpy as np
    from PIL import Image
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.runtime_plan.headless_screen_capture import build_synthetic_screen_frame
    from automation_studio.runtime_plan.watcher_template_headless_routing import WatcherTemplateHeadlessProbeExecutor
    rgba=np.random.default_rng(417).integers(0,255,(48,64,4),dtype=np.uint8);rgba[:,:,3]=255
    Image.fromarray(rgba[12:24,8:20,:3][:,:,::-1],'RGB').save(tmp_path/'template.png')
    path=saved_graph(tmp_path,'watcher.template_match',{'threshold':.95,'mock_hit':True},settings={'real_perception':True})
    raw=json.loads(path.read_text())
    raw['nodes'] += [{'id':'tpl','spec':'resource.template_image','params':{'path':'template.png','threshold':.95}},
                     {'id':'cap','spec':'resource.capture_source','params':{'source':'screen'}}]
    raw['edges'] += [{'id':'t','kind':'resource','src_node':'tpl','src_port':'template','dst_node':'action','dst_port':'template'},
                     {'id':'c','kind':'resource','src_node':'cap','src_port':'capture_source','dst_node':'action','dst_port':'capture_source'}]
    path.write_text(json.dumps(raw),'utf-8')
    frame=replace(build_synthetic_screen_frame(),data=(rgba if mode!='miss' else np.zeros_like(rgba)).tobytes())
    compiled=compile_saved_blueprint_product(path)
    probe=WatcherTemplateHeadlessProbeExecutor(compiled.plan,project_root=tmp_path,frame=frame)
    def execute(node,plan):
        if mode=='error':raise RuntimeError('fixture capture/probe failed')
        return probe(node,plan)
    outcome=product(path,services=RuntimeServiceBundle(watcher_probe_executor=execute))
    assert outcome.result is not None,outcome.receipt
    assert outcome.receipt.ok is (mode=='hit')
    if mode!='error':
        assert outcome.result.recognition_results['action']['matched'] is (mode=='hit')


def test_explicit_self_check_keeps_simulation_separate(tmp_path):
    outcome=product(saved_graph(tmp_path,'watcher.template_match',{'mock_hit':True}),self_check=True)
    assert outcome.receipt.ok
    assert outcome.result.mode=='self_check'


def test_live_empty_probe_receipt_is_not_replaced_with_mock(tmp_path):
    from automation_studio.runtime_plan.runner import RuntimeProbeResult
    outcome=product(saved_graph(tmp_path,'watcher.template_match',{'mock_hit':True},settings={'real_perception':True}),
        services=RuntimeServiceBundle(watcher_probe_executor=lambda node,plan:RuntimeProbeResult(True,True,'no evidence',{})))
    assert not outcome.receipt.ok
    assert 'WATCHER_REAL_RECOGNITION_REQUIRED' in outcome.result.error
    assert not outcome.result.recognition_results


def test_rejection_cannot_follow_success_edge(tmp_path):
    def executor(node,plan,recognition):
        return RuntimeInputResult(False,'guard denied',{'ok':False,'backend':'recording_only','dry_run':False,
            'metadata':{'output_dispatch_lifecycle':{'phase':'CANCELLED_BEFORE_ISSUE','issued_at_monotonic':None}}})
    outcome=product(saved_graph(tmp_path,recovery='success'),executor)
    assert not outcome.receipt.ok
    assert outcome.result.visited==['action']
    assert outcome.result.trace[-1].outcome=='cancelled_before_issue'


@pytest.mark.parametrize('node_id,reason',[
    ('timeout_action','fixture rejected'),('deadline_exceeded_action','fixture rejected'),
    ('ordinary_action','fixture deadline_exceeded in diagnostic text')])
def test_rejected_input_text_cannot_create_a_timeout(tmp_path,node_id,reason):
    from automation_studio.services.input_service import InputService, InputRequest
    service=InputService().with_dispatch_validator(lambda request,now:{'ok':False,'admitted':False,'reason':reason})
    calls=[]
    def execute(node,plan,recognition):
        calls.append(node.id)
        result=service.execute(InputRequest(action=node.op,backend='dry_run',key='x'))
        return RuntimeInputResult(result.ok,result.error,result.to_dict())
    path=saved_graph(tmp_path)
    raw=json.loads(path.read_text());raw['entry_node']=node_id;raw['nodes'][0]['id']=node_id
    path.write_text(json.dumps(raw),'utf-8')
    outcome=product(path,execute,run_timeout_ms=0)
    assert calls==[node_id]
    assert outcome.run_control.run_timeout_ms==0
    assert outcome.result.trace[-1].outcome=='cancelled_before_issue'
    assert outcome.result.run_state==outcome.receipt.run_state==outcome.run_control.state=='failed'
    assert outcome.receipt.terminal_reason=='canonical_product_run_runner_failed'
    assert outcome.view_model.run_trace.terminal_explanation.timed_out is False
    assert all(cause.kind!='timeout' for cause in outcome.view_model.run_trace.failure_chain)


@pytest.mark.parametrize('handled',[False,True])
def test_explicit_node_timeout_keeps_its_semantics(tmp_path,handled):
    outcome=product(saved_graph(tmp_path,'logic.wait_until',
        {'mock_condition':False,'timeout_ms':2,'interval_ms':1},recovery='timeout' if handled else None),run_timeout_ms=0)
    assert outcome.run_control.run_timeout_ms==0
    assert outcome.result.trace[0].outcome=='timeout'
    assert outcome.receipt.ok is handled
    assert outcome.receipt.run_state==('completed' if handled else 'timeout')


@pytest.mark.parametrize('stage',['cleanup','finalizer'])
@pytest.mark.parametrize('succeeds',[False,True])
@pytest.mark.parametrize('detailed',[False,True])
def test_slow_product_finalization_never_publishes_early_success(tmp_path,monkeypatch,stage,succeeds,detailed):
    from types import SimpleNamespace
    from automation_studio import read_only_perception_product as perception
    from automation_studio.product_run_viewmodel import ProductRunViewProjector
    from automation_studio.runtime_plan.run_control import create_run_control
    entered=threading.Event();release=threading.Event();outcomes=[];errors=[]
    control=create_run_control()
    path=saved_graph(tmp_path,'core.log',{'message':'finished node'})
    store=ProductRunViewProjector(run_id=control.run_id,source_blueprint_path=str(path)).store
    def block_then_finish():
        entered.set()
        if not release.wait(5):raise RuntimeError('test did not release finalization')
        if not succeeds:raise RuntimeError('isolated finalization failure')
    class Resource:
        def close(self):
            if stage=='cleanup':block_then_finish()
        def summary(self):return {}
    monkeypatch.setattr(perception,'materialize_read_only_perception_product',
        lambda *a,**k:SimpleNamespace(capture_runtime=None,model_runtime=Resource()))
    def finalizer(ok,**kwargs):
        if stage=='finalizer':block_then_finish()
        return {'ok':True,'final_receipts':[]}
    def run():
        try:
            outcomes.append(run_canonical_product(CanonicalProductRunRequest(path),run_control=control,
                services=RuntimeServiceBundle(strategy_terminal_finalizer=finalizer),
                view_store=store,detailed_view_projection=detailed,runtime_event_callback=lambda e:None))
        except BaseException as exc:errors.append(exc)
    thread=threading.Thread(target=run);thread.start()
    try:
        assert entered.wait(3)
        # Let the real 50ms control observer drain while cleanup is suspended.
        time.sleep(.15)
        snapshot=store.snapshot()
        assert thread.is_alive() and not outcomes and not errors
        assert snapshot.terminal is False and snapshot.lifecycle_state!='SUCCEEDED'
        assert not snapshot.receipt_summary
        assert not snapshot.run_trace.terminal
        assert snapshot.run_trace.terminal_explanation.classification=='pending'
        assert snapshot.runner_status.status=='active'
        assert not any(e.event in {'run_finished','product_run_terminal'} for e in snapshot.run_trace.entries)
        if detailed:
            assert any(e.source_kind=='run_control_event' and e.event=='finished' for e in snapshot.run_trace.entries)
            assert not snapshot.runtime_topology.terminal
    finally:
        release.set();thread.join(3)
    assert not errors and len(outcomes)==1
    outcome=outcomes[0]
    assert outcome.receipt.ok is succeeds
    assert outcome.view_model.terminal and outcome.view_model.run_trace.terminal
    assert outcome.receipt.run_state==('completed' if succeeds else 'failed')


def test_unknown_bridge_issue_does_not_become_negative_diagnostic(tmp_path):
    from automation_studio.debug_surface_summary import build_debug_surface_summary
    def execute(node,plan,recognition):raise TypeError('after an attempted issue')
    outcome=product(saved_graph(tmp_path),execute)
    receipt=outcome.result.input_results['action']
    assert receipt['metadata']['input_issue_state']=='UNKNOWN'
    assert receipt['metadata']['input_issued'] is None
    summary=build_debug_surface_summary(outcome.result)
    assert summary['input_focus'][0]['controlled_real_input_real_dispatched'] is None
    assert summary['input_focus'][0]['input_issue_state']=='UNKNOWN'
    assert summary['input_focus'][0]['input_issued'] is None


@pytest.mark.parametrize('issued',[False,True])
def test_diagnostic_retains_explicit_dispatch_evidence(tmp_path,issued):
    from automation_studio.debug_surface_summary import build_debug_surface_summary
    def execute(node,plan,recognition):
        return RuntimeInputResult(False,'recording-only failure',{'ok':False,'backend':'recording_only','dry_run':False,
            'metadata':{'input_issue_state':'ISSUED' if issued else 'NOT_ISSUED','input_issued':issued,
                'controlled_real_input_dispatch_audit':{'real_input_dispatched':issued}}})
    outcome=product(saved_graph(tmp_path),execute)
    row=build_debug_surface_summary(outcome.result)['input_focus'][0]
    assert row['controlled_real_input_real_dispatched'] is issued
    assert row['input_issued'] is issued
