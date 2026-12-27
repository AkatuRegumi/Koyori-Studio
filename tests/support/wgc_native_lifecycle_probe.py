"""Opt-in Windows subprocess probe, never a product/Runner/input entry point.

Creates only its own inactive static window. Emits lifecycle facts, not effect
receipts. The parent records native exit codes even if this process crashes.
"""
from __future__ import annotations

import argparse
import atexit
import ctypes
from ctypes import wintypes as w
import faulthandler
import hashlib
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
import threading
import time


class StaticWindow:
    def __init__(self, scenario):
        self.scenario = scenario
        self.ready, self.stop = threading.Event(), threading.Event()
        self.hwnd = 0
        self.error = ''
        self.thread = threading.Thread(target=self._run)

    def _run(self):
        u = ctypes.WinDLL('user32', use_last_error=True)
        u.CreateWindowExW.argtypes = [w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,ctypes.c_int,ctypes.c_int,
            ctypes.c_int,ctypes.c_int,w.HWND,w.HMENU,w.HINSTANCE,w.LPVOID]
        u.CreateWindowExW.restype = w.HWND
        u.DestroyWindow.argtypes = [w.HWND]
        u.UpdateWindow.argtypes = [w.HWND]
        u.PeekMessageW.argtypes = [ctypes.POINTER(w.MSG),w.HWND,w.UINT,w.UINT,w.UINT]
        try:
            title = 'Koyori isolated capture '+self.scenario+' '+str(os.getpid())
            self.hwnd = u.CreateWindowExW(0x08000000,'STATIC',title,0x10cf0000,
                120,120,500,280,None,None,None,None)
            if not self.hwnd: raise ctypes.WinError(ctypes.get_last_error())
            if self.scenario == 'menu':
                u.CreateWindowExW(0,'BUTTON','Resume',0x50000000,35,55,140,45,self.hwnd,None,None,None)
                u.CreateWindowExW(0,'BUTTON','Quit',0x50000000,210,55,140,45,self.hwnd,None,None,None)
            u.UpdateWindow(self.hwnd)
            self.ready.set()
            message = w.MSG()
            while not self.stop.is_set():
                while u.PeekMessageW(ctypes.byref(message),None,0,0,1):
                    u.TranslateMessage(ctypes.byref(message))
                    u.DispatchMessageW(ctypes.byref(message))
                self.stop.wait(.005)
        except Exception as exc:
            self.error = str(exc)
            self.ready.set()
        finally:
            if self.hwnd: u.DestroyWindow(self.hwnd)

    def __enter__(self):
        self.thread.start()
        assert self.ready.wait(5) and not self.error, self.error
        return self

    def __exit__(self,*_):
        self.stop.set(); self.thread.join(5)
        assert not self.thread.is_alive()


def emit(**value):
    print(json.dumps(value,ensure_ascii=False),flush=True)


def apartment_fact():
    ole=ctypes.WinDLL('ole32'); kind=ctypes.c_int(); qualifier=ctypes.c_int()
    hr=ole.CoGetApartmentType(ctypes.byref(kind),ctypes.byref(qualifier))
    k=ctypes.WinDLL('kernel32'); k.GetModuleHandleW.argtypes=[w.LPCWSTR]; k.GetModuleHandleW.restype=w.HMODULE
    return {'apartment_hresult':hex(hr&0xffffffff),'apartment':kind.value,'qualifier':qualifier.value,
        'wintypes_loaded':bool(k.GetModuleHandleW('WinTypes.dll'))}


def pin_mta_for_experiment():
    """A/B variable only; does not change SDK or global Windows settings."""
    api = ctypes.WinDLL('ole32')
    api.CoIncrementMTAUsage.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    api.CoIncrementMTAUsage.restype = ctypes.c_long
    cookie = ctypes.c_void_p()
    hr = api.CoIncrementMTAUsage(ctypes.byref(cookie))
    assert hr >= 0 and cookie.value, hex(hr & 0xffffffff)
    api.CoDecrementMTAUsage.argtypes = [ctypes.c_void_p]
    api.CoDecrementMTAUsage.restype = ctypes.c_long
    atexit.register(api.CoDecrementMTAUsage, cookie)
    return api,cookie


@contextmanager
def external_window(args):
    # A window in the capture process can itself retain a WinRT apartment and
    # mask the last-MTA teardown. The real Resident captures another process.
    command=[sys.executable,'-B','-m',__spec__.name,'--mode','window','--scenario',args.scenario,
        '--output',str(args.output/'window-host')]
    p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        text=True,encoding='utf-8',creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        value=json.loads(p.stdout.readline())
        assert value['stage']=='window' and value['pid']!=os.getpid(),value
        hwnd=value['hwnd']
        owner=w.DWORD()
        u=ctypes.WinDLL('user32'); u.GetWindowThreadProcessId.argtypes=[w.HWND,ctypes.POINTER(w.DWORD)]
        u.GetWindowThreadProcessId(hwnd,ctypes.byref(owner))
        assert owner.value==value['pid']
        yield type('OwnedWindow',(),{'hwnd':hwnd,'process':p})()
    finally:
        if p.stdin: p.stdin.close()
        p.wait(timeout=5)
        assert p.returncode==0,p.stderr.read()


def native_raw(window, samples, gap, release_unused, rotating_callers):
    def sample(index):
        from windows_capture import WindowsCapture
        emit(stage='raw.start',sample=index)
        capture=WindowsCapture(window_hwnd=window.hwnd,window_name=None,monitor_index=None,
            cursor_capture=False,draw_border=False)
        done=threading.Event(); observed={}
        @capture.event
        def on_frame_arrived(frame,control):
            if not done.is_set():
                observed.update(sdk_time=frame.timespan,width=frame.width,height=frame.height,
                    callback_qpc=time.perf_counter(),sdk_minus_callback_ms=(frame.timespan/10_000_000-time.perf_counter())*1000,
                    pixel_sha256=hashlib.sha256(frame.frame_buffer.tobytes()).hexdigest())
                done.set()
        @capture.event
        def on_closed(): pass
        control=capture.start_free_threaded()
        assert done.wait(5),'raw first frame timeout'
        control.stop(); assert control.is_finished(); control.wait()
        emit(stage='raw.closed',sample=index,**observed)
    for index in range(samples):
        if rotating_callers:
            errors=[]
            def call():
                try: sample(index)
                except BaseException as exc: errors.append(exc)
            caller=threading.Thread(target=call)
            caller.start(); caller.join(10)
            assert not caller.is_alive()
            if errors: raise errors[0]
        else: sample(index)
        if release_unused:
            ctypes.WinDLL('ole32').CoFreeUnusedLibrariesEx(0,0)
        time.sleep(gap)  # An explicit test interval, never a product workaround.
        emit(stage='raw.apartment',sample=index,**apartment_fact())


def provider(window, mode, samples):
    from automation_studio import wgc_window_capture as wgc
    from automation_studio.wgc_window_capture import ExplicitWgcCaptureProfile,WgcWindowCaptureProvider
    from automation_studio.services.window_service import WindowService
    def new():
        return WgcWindowCaptureProvider(window_hwnd=window.hwnd,
            profile=ExplicitWgcCaptureProfile(enabled=True,allow_real_capture=True),window_service=WindowService())
    p=new(); captures=[]
    try:
        if mode == 'callback-close':
            entered, release = threading.Event(), threading.Event()
            convert = p._frame_to_rgb_with_timing
            def blocked(frame):
                entered.set()
                assert release.wait(5)
                return convert(frame)
            p._frame_to_rgb_with_timing = blocked
            result = {}
            def sample():
                try: result['frame'] = p.capture_frame(frame_id=1,require_fresh_frame=True)
                except RuntimeError as exc: result['error'] = str(exc)
            capture_thread = threading.Thread(target=sample)
            close_thread = threading.Thread(target=p.close)
            try:
                capture_thread.start()
                assert entered.wait(5)
                close_thread.start()
                deadline=time.monotonic()+2
                while not p._closing:
                    assert time.monotonic()<deadline
                    time.sleep(.001)
            finally:
                release.set()
                capture_thread.join(6)
                if close_thread.ident: close_thread.join(6)
            assert not capture_thread.is_alive() and not close_thread.is_alive()
            assert 'frame' not in result and result.get('error'),result
            emit(stage='provider.callback-close',result=result)
            return
        for index in range(samples):
            emit(stage='provider.request',sample=index)
            requested_qpc=time.perf_counter()
            f=p.capture_frame(frame_id=index+1,require_fresh_frame=True)
            assert f.metadata['capture_health']['fresh_capture'] is True
            assert f.metadata['system_relative_time_100ns']/10_000_000 > requested_qpc
            assert 0 < f.captured_at_monotonic <= time.monotonic()
            captures.append(hashlib.sha256(f.data).hexdigest())
            emit(stage='provider.sampled',sample=index,sdk_time=f.metadata['system_relative_time_100ns'],
                captured_at=f.captured_at_monotonic,health=f.metadata['capture_health'],pixel_sha256=captures[-1])
            if mode=='destroyed':
                window.process.stdin.close(); window.process.stdin=None
                assert window.process.wait(timeout=5)==0
                try: p.capture_frame(frame_id=2,require_fresh_frame=True)
                except RuntimeError as exc: emit(stage='provider.destroyed-rejected',reason=str(exc))
                else: raise AssertionError('destroyed target accepted')
                return
            if mode=='different':
                p.close(); assert p.summary()['quiescent']
                if index+1<samples: p=new()
        assert len(set(captures))==1,'static window content unexpectedly changed'
    finally:
        p.close()
        s=p.summary()
        assert s['quiescent'] and not s['active_callback_count'] and not s['conversion_in_progress'],s
        emit(stage='provider.closed',quiescent=s['quiescent'],control_wait_completed=s['control_wait_completed'],
            process_mta_retained=wgc._process_mta_cookie is not None,**apartment_fact())


def observation(window, output, samples):
    from automation_studio.resident_environment_context import ResidentEnvironmentContext
    from automation_studio.services.window_service import WindowService
    root=Path(__file__).resolve().parents[2]
    v=json.loads((root/'examples/s4_reviewed_text_skill/delete_left_once.blueprint_v2.json').read_text(encoding='utf-8'))
    info=WindowService().window_info(window.hwnd)
    v['settings'].update(real_input=False,dry_run=True)
    for r in v['resources']:
        if r['resource_type']=='window_binding':
            r['value'].update(title_match={'mode':'exact','value':info.title},process_executable='')
        if r['resource_type']=='observer_profile':
            r['value']['observers'][0]['params']['region']={'x':0,'y':0,'width':info.client_rect.width,'height':info.client_rect.height}
    path=output/'isolated-observation.blueprint_v2.json'
    path.write_text(json.dumps(v,ensure_ascii=False),encoding='utf-8')
    env=ResidentEnvironmentContext(capture_window_service=WindowService())
    try:
        env.configure(mode='LOW_FREQUENCY',source_blueprint_path=path,low_frequency_interval_ms=60000)
        assert env._await_low_frequency_session_ready(timeout_s=15)
        deadline=time.monotonic()+15
        while not env.snapshot().observation_count:
            assert time.monotonic()<deadline,env.snapshot().last_error
            time.sleep(.01)
        for index in range(samples):
            emit(stage='resident.request',sample=index)
            result=env.observe_fresh_once()
            assert result.ok,result.to_dict()
            scene=result.scene_state
            assert scene['perception']['capture_health']['fresh_capture'] is True,result.to_dict()
            emit(stage='resident.sampled',sample=index,frame=scene['perception']['frame_manifest']['frame_id'],
                health=scene['perception']['capture_health'],text=scene.get('text',{}),
                manifest=scene['perception']['frame_manifest'],observed_at_ms=scene['observed_at_ms'],expires_at_ms=scene['expires_at_ms'])
    finally:
        env.close()
        emit(stage='resident.closed')


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--scenario',choices=('document','menu'),required=True)
    ap.add_argument('--mode',choices=('raw','provider','different','callback-close','destroyed','resident','window'),required=True)
    ap.add_argument('--samples',type=int,default=4)
    ap.add_argument('--pin-mta',action='store_true')
    ap.add_argument('--idle-gap',type=float,default=.15)
    ap.add_argument('--release-unused-com',action='store_true')
    ap.add_argument('--rotating-callers',action='store_true')
    args=ap.parse_args()
    ctypes.WinDLL('kernel32').SetErrorMode(0x0001 | 0x0002)
    args.output.mkdir(parents=True,exist_ok=False)
    with (args.output/'fault-stack.txt').open('w',encoding='utf-8') as fault:
        faulthandler.enable(file=fault,all_threads=True)
        if args.mode=='window':
            with StaticWindow(args.scenario) as window:
                emit(stage='window',pid=os.getpid(),hwnd=window.hwnd)
                sys.stdin.read(1)
            return
        keep=pin_mta_for_experiment() if args.pin_mta else None
        emit(stage='begin',pid=os.getpid(),scenario=args.scenario,mode=args.mode,experimental_mta=bool(keep))
        with external_window(args) as window:
            if args.mode=='raw': native_raw(window,args.samples,args.idle_gap,args.release_unused_com,args.rotating_callers)
            elif args.mode=='resident': observation(window,args.output,args.samples)
            else: provider(window,args.mode,args.samples)
        emit(stage='complete',physical_input=False,model_calls=0)


if __name__=='__main__': main()
