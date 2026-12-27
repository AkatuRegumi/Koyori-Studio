"""Native fixture build/launch and saved-Blueprint acceptance. Never dispatches input."""
from __future__ import annotations
import argparse
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from automation_studio.authorized_process_memory import process_identity
from automation_studio.blueprint_v2 import BlueprintV2Node as N,BlueprintV2Edge as E,load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService,CanonicalApplicationRunRequest,APPLICATION_MODE_READONLY_LIVE_PERCEPTION,APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
from tools.random_target_moveto_acceptance import prepare as prepare_navigation
from tools.layer6m_external_reactive_latency_benchmark import distribution

TITLE='Automation Studio Layer 6M External Reactive Latency Benchmark'
PROPERTY='Koyori.ReadOnly.JsonSnapshot.v1'
EXE=ROOT/'native/reactive_latency_benchmark_host/bin/Release/automation_reactive_latency_benchmark_host.exe'
ARM='ARM AUTHORIZED MEMORY CLICK'


def build_host():
    sources=[ROOT/'native/reactive_latency_benchmark_host/main.cpp',ROOT/'native/reactive_latency_benchmark_host/published_snapshot.h']
    if EXE.exists() and EXE.stat().st_mtime>=max(p.stat().st_mtime for p in sources):return EXE
    zig=os.environ.get('KOYORI_ZIG') or shutil.which('zig')
    if not zig:
        candidates=list((ROOT/'runs/build_tools').glob('zig-*/zig.exe'))
        zig=str(candidates[0]) if candidates else ''
    EXE.parent.mkdir(parents=True,exist_ok=True)
    if zig:
        env=dict(os.environ)
        for name,relative in [('ZIG_GLOBAL_CACHE_DIR','global_cache'),('ZIG_LOCAL_CACHE_DIR','local_cache'),('TEMP','temp'),('TMP','temp')]:
            folder=ROOT/'runs/build_tools'/relative;folder.mkdir(parents=True,exist_ok=True);env[name]=str(folder)
        subprocess.run([zig,'c++','-std=c++20','-target','x86_64-windows-gnu','-municode',str(sources[0]),'-o',str(EXE),'-luser32','-lgdi32','-ldwmapi','-lshell32','-O2'],cwd=ROOT,env=env,check=True)
    elif shutil.which('cmake'):
        build=ROOT/'runs/build_tools/host_cmake'
        subprocess.run(['cmake','-S',str(sources[0].parent),'-B',str(build)],check=True)
        subprocess.run(['cmake','--build',str(build),'--config','Release'],check=True)
    else:raise RuntimeError('C++ compiler required: use existing CMake/MSVC or set KOYORI_ZIG to a portable Zig executable.')
    return EXE


def find_host_window(pid,timeout=3.):
    u=C.WinDLL('user32',use_last_error=True);found=[]
    u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
    u.GetPropW.argtypes=[W.HWND,W.LPCWSTR];u.GetPropW.restype=W.HANDLE
    callback=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    @callback
    def visit(hwnd,_):
        current=W.DWORD();u.GetWindowThreadProcessId(hwnd,C.byref(current))
        if current.value==pid and u.GetPropW(hwnd,PROPERTY):found.append(int(hwnd))
        return True
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        u.EnumWindows(visit,0)
        if found:return found[0]
        time.sleep(.05)
    raise RuntimeError('Owned Host did not publish its opt-in window property')


def read_grant(pid,hwnd):
    # This tool launches only our explicitly opt-in Host. General product callers
    # must obtain the owner's explicit read permission before saving this config.
    return dict(pid=pid,window_hwnd=hwnd,**process_identity(pid),locator_property=PROPERTY,
        authorization='READ_ONLY_PUBLISHED_SNAPSHOT',layout=dict(schema='seqlock_utf8_json_v1',magic='KYO_RO_JSON_V1',abi_version=1,capacity=16384))


def prepare(output,grant,*,samples=3,budget_ms=180000):
    base=prepare_navigation(output/'base',backend='bound_foreground_pyautogui')
    bp=load_blueprint_v2(base['movement']['path']);bp.name='Authorized published-memory reactive click'
    bp.resources=[r for r in bp.resources if r.resource_type not in {'capture_source','capture_transport'}]
    for r in bp.resources:
        if r.resource_type=='window_binding':r.value.update(title_match=dict(mode='exact',value=TITLE),process_executable=Path(grant['exe_path']).name)
        if r.resource_type=='output_transport':r.value['settings']['post_action_pause_ms']=0
        if r.resource_type=='supervised_desktop_io_policy':r.value.update(allowed_actions=['mouse_click'],max_actions=samples,max_target_age_ms=500,max_total_duration_ms=budget_ms)
        if r.resource_type=='temporal_scene_profile':r.value.update(allow_spatial_reassociation=False,loss_tolerance_frames=0,identity_reacquisition={})
    observe=next(n for n in bp.nodes if n.id=='observe')
    observe.params.pop('capture_source_id',None)
    p=observe.params['perception_profile'];p.update(profile_id='memory_click',source_id='authorized_memory_click',coordinate_space='window_client')
    p.pop('capture_backend',None)
    p['observers']=[dict(observer_id='published_target',observer_type='structured_state_memory',params=dict(
        process=grant,provider_id='benchmark.click',provider_version='1',source_entity_id='target.',source_identity_match='prefix',
        entity_path='target',id_path='id',x_path='x',y_path='y',confidence_path='confidence',availability_path='available',
        coordinate_space='window_client',max_age_ms=500),output=dict(kind='entity_position',entity_role='target',entity_id='target'))]
    resource_nodes=[n for n in bp.nodes if n.spec.startswith('resource.') and n.id!='navigation_temporal_resource' and n.spec not in {'resource.game_control_profile','resource.capture_source','resource.capture_transport'}]
    bp.resources=[r for r in bp.resources if r.resource_type!='game_control_profile']
    # Keep the already-authored temporal resource node and existing resource edges.
    temporal_nodes=[n for n in bp.nodes if n.id=='navigation_temporal_resource']
    bp.nodes=[N('start','core.start'),observe,*resource_nodes,*temporal_nodes,
        N('gate','orchestrator.bounded_cycle_gate',params=dict(max_cycles=20000,max_elapsed_ms=budget_ms-1000)),
        N('target','target.from_scene_state',params=dict(require_exact_entity_evidence=True,max_issue_source_frame_age_ms=500)),
        N('id','data.object_get',params=dict(path='navigation.target_id')),
        N('last','variable.get',params=dict(name='last_target',value_type='string',default='')),
        N('different','logic.compare',params=dict(operator='!=',value_type='string')),N('new','logic.branch'),
        N('remember','variable.set',params=dict(name='last_target',value_type='string')),
        N('click','input.click_target',params=dict(hold_ms=50)),
        N('count','variable.add',params=dict(name='click_count',delta=1)),
        N('enough','logic.compare',params=dict(operator='>=',right=str(samples))),N('finish_gate','logic.branch'),
        N('wait','core.wait',params=dict(seconds=.01)),N('done','core.log',params=dict(message='Requested dispatch count completed; consult independent Host report for effects.')),
        N('failed','core.fail',params=dict(reason='Authorized memory click failed; no automatic retry.'))]
    keep={n.id for n in bp.nodes};bp.edges=[e for e in bp.edges if e.kind=='resource' and e.src_node in keep and e.dst_node=='observe']
    def edge(a,port,b,dest='exec_in',kind='exec'):bp.edges.append(E('e'+str(len(bp.edges)),kind,a,port,b,dest))
    for kind in ('output_transport','supervised_desktop_io_policy'):
        node=next(n for n in resource_nodes if n.spec=='resource.'+kind)
        edge(node.id,kind,'click',kind,'resource')
    edge('start','success','gate');edge('gate','continue','observe');edge('gate','completed','failed');edge('gate','failure','failed')
    edge('observe','success','target');edge('observe','failure','failed');edge('observe','scene_state','target','scene_state','data')
    edge('target','success','id');edge('target','failure','wait');edge('observe','scene_state','id','value','data')
    edge('id','success','last');edge('last','success','different');edge('id','value','different','left_value','data');edge('last','value','different','right_value','data')
    edge('different','success','new');edge('different','result','new','condition','data');edge('new','true','remember');edge('new','false','wait')
    edge('id','value','remember','value','data');edge('remember','success','click');edge('target','target','click','target','data')
    edge('click','success','count');edge('click','failure','failed');edge('click','cancelled_before_issue','failed');edge('count','success','enough');edge('count','value','enough','left_value','data')
    edge('enough','success','finish_gate');edge('enough','result','finish_gate','condition','data');edge('finish_gate','true','done');edge('finish_gate','false','wait');edge('wait','success','gate')
    for n in bp.nodes:
        if n.id not in ('start','observe','target','gate','click','new','finish_gate','done','failed') and not n.spec.startswith('resource.'):
            edge(n.id,'failure','failed')
    path=output/'memory_click_AWAITING_HUMAN_ARM.blueprint_v2.json';save_blueprint_v2(bp,path);compile_saved_blueprint_product(path)
    return path


def readonly_plan(path):
    bp=load_blueprint_v2(path);bp.settings.update(dry_run=True,real_input=False)
    bp.nodes=[n for n in bp.nodes if n.id in ('start','observe','done','failed') or n.spec.startswith('resource.')]
    ids={n.id for n in bp.nodes};bp.edges=[e for e in bp.edges if e.kind=='resource' and e.src_node in ids and e.dst_node=='observe']
    bp.edges.extend([E('ro_start','exec','start','success','observe','exec_in'),E('ro_done','exec','observe','success','done','exec_in'),E('ro_fail','exec','observe','failure','failed','exec_in')])
    target=path.with_name('memory_readonly.blueprint_v2.json');save_blueprint_v2(bp,target);compile_saved_blueprint_product(target);return target


def qpc_monotonic_anchor():
    """Map native QPC to existing receipt monotonic time, with measured bounds.

    Python versions may use GetTickCount64 for monotonic; do not pretend that
    its quantized timestamps are exact QPC ticks.
    """
    kernel=C.WinDLL('kernel32');counter=C.c_int64();frequency=C.c_int64()
    kernel.QueryPerformanceFrequency(C.byref(frequency))
    before=time.monotonic();kernel.QueryPerformanceCounter(C.byref(counter));after=time.monotonic()
    return dict(qpc=counter.value,frequency=frequency.value,monotonic=(before+after)/2,
        uncertainty_ms=(after-before)*500+time.get_clock_info('monotonic').resolution*1000)


def observation_timing(scene):
    observation=scene.get('observations',{}).get('published_target',{})
    source=observation.get('source_metadata',{}).get('structured_state',{})
    process=source.get('process',{})
    if not process:return None
    return dict(frame_id=scene['frame_id'],entity_id=source['entity_source_id'],sequence=source['sequence'],
        generation=source['generation'],matched=observation['matched'],
        producer_at_monotonic=source['observed_at_monotonic'],
        read_completed_monotonic=process['read_completed_monotonic'],
        production_to_read_ms=(process['read_completed_monotonic']-source['observed_at_monotonic'])*1000)


def timing_report(report,diagnostics,observations,anchor):
    """Native report is independent evaluation, never an observation input."""
    measured=[s for s in report.get('samples',[]) if not s.get('warmup')]
    by_target={f"target:target.{s['ordinal']}":s for s in measured}
    evidence_to_dispatch=[];dispatch_to_host=[];rows=[]
    for receipt in diagnostics.get('supervised_desktop_io',{}).get('receipts',[]):
        result=receipt.get('input_result',{});meta=result.get('metadata',{})
        target=meta.get('action_target',{}).get('metadata',{})
        sample=by_target.get(target.get('target_id'))
        if sample is None:continue
        dispatch=meta.get('input_dispatch_started_at_monotonic')
        observed=target.get('scene_observed_at_ms')
        row=dict(ordinal=sample['ordinal'],dispatch_id=meta.get('input_dispatch_id'),ok=result.get('ok'))
        if dispatch is not None and observed is not None:
            row['scene_publish_to_dispatch_ms']=dispatch*1000-observed
            evidence_to_dispatch.append(row['scene_publish_to_dispatch_ms'])
        if dispatch is not None and sample.get('responded'):
            received=anchor['monotonic']+(sample['input_qpc']-anchor['qpc'])/anchor['frequency']
            estimate=(received-dispatch)*1000
            row['dispatch_start_to_host_ms_estimate']=estimate
            row['mapping_uncertainty_ms']=anchor['uncertainty_ms']
            dispatch_to_host.append(estimate)
        rows.append(row)
    measured_ids={f"target.{s['ordinal']}" for s in measured}
    ages=[o['production_to_read_ms'] for o in observations if o['matched'] and o['entity_id'] in measured_ids]
    count=len(measured)
    all_requested=report.get('warmup_count',0)+report.get('sample_count',0)
    return dict(end_to_end_ms=distribution(s['latency_ms'] for s in measured if s['responded']),
        production_to_read_ms=distribution(ages),scene_publish_to_dispatch_ms=distribution(evidence_to_dispatch),
        dispatch_start_to_host_ms_estimate=distribution(dispatch_to_host),
        dispatch_boundary='supervised_input_dispatch_start_before_transport_preparation_not_mouse_down',
        qpc_monotonic_mapping=anchor,per_dispatch=rows,
        timeout_rate=sum(not s['responded'] for s in measured)/count if count else None,
        wrong_clicks_per_requested_trial=report.get('wrong_click_count',0)/all_requested if all_requested else None,
        duplicate_clicks_per_requested_trial=report.get('duplicate_click_count',0)/all_requested if all_requested else None,
        error_rate_denominator_requested_including_warmup=all_requested,
        error_counts_include_warmup=True,warmup_excluded_from_latency=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--samples',type=int,default=3)
    parser.add_argument('--warmup',type=int,default=0)
    parser.add_argument('--readonly',action='store_true',help='Stop after authorized process identity/evidence preflight; never ARM.')
    args=parser.parse_args()
    if not 1<=args.samples<=100 or not 0<=args.warmup<=20:parser.error('bounded samples 1..100 / warmup 0..20')
    out=ROOT/'runs/agent_checks/memory_click_acceptance'/('run_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid4().hex[:8]);out.mkdir(parents=True)
    exe=build_host();host_report=out/'host.json';total=args.samples+args.warmup
    host=subprocess.Popen([str(exe),'--click-memory-benchmark','--wait-for-start','--warmup',str(args.warmup),'--samples',str(args.samples),'--initial-delay-ms','500','--response-timeout-ms','5000','--linger-ms','1000','--output',str(host_report)],cwd=ROOT)
    try:
        hwnd=find_host_window(host.pid);grant=read_grant(host.pid,hwnd)
        print('Only this owned Host may receive clicks. HWND:',hwnd,'PID:',host.pid)
        print('Backend: bound_foreground_pyautogui; authored post_action_pause_ms=0.')
        # Worst case: one 5s timeout plus the existing 240ms interval per trial,
        # initial delay and a 10s start/cleanup margin. No unbounded run.
        budget_ms=max(20000,total*5240+10500)
        path=prepare(out,grant,samples=total,budget_ms=budget_ms)
        pre=CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(project_path=readonly_plan(path),execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION))
        (out/'readonly-result.json').write_text(json.dumps(dict(receipt=pre.receipt.to_dict(),diagnostics=pre.service_diagnostics,
            outputs=pre.result.data_outputs if pre.result else {},physical_input_count=0),default=str,indent=2),encoding='utf-8')
        if not pre.receipt.ok:raise RuntimeError(pre.receipt.error)
        scene=pre.result.data_outputs.get('observe',{}).get('scene_state',{})
        context=scene.get('perception',{}).get('observation_manifest',{})
        if scene.get('frame_id') or scene.get('perception',{}).get('frame_manifest'):
            raise RuntimeError('Pure memory preflight must not create a Capture frame')
        if context.get('kind')!='structured' or context.get('sources',{}).get('published_target',{}).get('process',{}).get('pid')!=host.pid:
            raise RuntimeError('Current authorized process observation required')
        observation=scene.get('observations',{}).get('published_target',{})
        if observation.get('reason')!='structured_state_target_unavailable':raise RuntimeError('Waiting Host did not supply a valid unavailable target snapshot: '+str(observation.get('reason')))
        print('Read-only preflight completed. Blueprint:',path)
        if args.readonly:return 0
        print('Move the Host window if desired. Physical action: left click 50ms, maximum',total,'clicks. Stop is preserved.')
        if input('Type '+ARM+' to authorize this session: ').strip()!=ARM:
            print('Not armed: zero input.');return 0
        # Fixture lifecycle start only; not a mouse/key event or target answer.
        user=C.WinDLL('user32',use_last_error=True);user.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
        if not user.PostMessageW(hwnd,0x8001,0,0):raise C.WinError(C.get_last_error())
        observations=[]
        def collect(scene):
            item=observation_timing(scene)
            if item is not None and len(observations)<20000:observations.append(item)
        service=CanonicalApplicationRunService()
        service.set_scene_state_projection_observer_factory(lambda _:collect)
        anchor=qpc_monotonic_anchor()
        outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
            max_steps=100000,run_timeout_ms=budget_ms,event_retention=10000),detailed_view_projection=False)
        if not outcome.receipt.ok and host.poll() is None:user.PostMessageW(hwnd,0x10,0,0)
        host.wait(timeout=5)
        report=json.loads(host_report.read_text(encoding='utf-8'))
        summary=dict(receipt=outcome.receipt.to_dict(),host=report,
            timing=timing_report(report,outcome.service_diagnostics,observations,anchor),
            observations=observations,diagnostics=outcome.service_diagnostics,
            runtime_events=outcome.runtime_events,
            outputs=outcome.result.data_outputs if outcome.result else {},
            latency_ms=distribution(s['latency_ms'] for s in report.get('samples',[]) if s.get('responded') and not s.get('warmup')),
            qualified=bool(outcome.receipt.ok and report.get('response_count')==total and report.get('wrong_click_count')==0
                and report.get('duplicate_click_count')==0 and report.get('dwmflush_failure_count')==0
                and report.get('mouse_down_count')==total and report.get('mouse_up_count')==total
                and report.get('mouse_button_down') is False
                and outcome.receipt.terminal_cleanup_receipt.get('terminal_input_release_confirmed')),
            measurement_scope='WINDOWS_OWNED_HOST_MOUSE_CLICK',provider_latency_is_not_reaction_time=True)
        (out/'result.json').write_text(json.dumps(summary,default=str,indent=2),encoding='utf-8')
        print(json.dumps(dict(qualified=summary['qualified'],latency_ms=summary['latency_ms'],report=str(out)),indent=2));return 0 if summary['qualified'] else 1
    finally:
        # Only the child launched here; never touches Resident or other windows.
        if host.poll() is None:
            owned=find_host_window(host.pid)
            user=C.WinDLL('user32');user.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
            user.PostMessageW(owned,0x10,0,0);host.wait(timeout=5)


if __name__=='__main__':raise SystemExit(main())
