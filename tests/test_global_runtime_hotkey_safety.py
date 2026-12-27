"""Win32 registration boundary, real Qt controls and canonical command routing.

Most cases substitute only User32 calls. The final Windows smoke calls the real
RegisterHotKey/UnregisterHotKey with temporary keys, without sending input or
launching a product run. No test claims physical foreground-game acceptance.
"""
import ctypes
from ctypes import wintypes
from dataclasses import replace
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace,MethodType

import pytest

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtWidgets import QApplication,QWidget
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtCore import QPoint
from automation_studio.ui_qt import global_hotkeys as hk
from automation_studio.ui_qt import main_window as main
from automation_studio.ui_qt.widgets.runtime_command_island import RuntimeCommandIsland
from automation_studio.ui_qt.windows.run_monitor_window import RunMonitorWindow


CONFIGS=[
    ["Ctrl+Alt+F6","Ctrl+Alt+F7","Ctrl+Alt+F8","Ctrl+Alt+Shift+F8","Ctrl+Alt+F9"],
    ["Num+8","Shift+Num+8","Num+9","Shift+Num+9","Ctrl+Alt+F7"],
]


def bindings(sequences):
    config=hk.runtime_hotkey_configuration_from_dict({"bindings":{
        b.action_id:{"enabled":True,"sequence":s} for b,s in zip(hk.DEFAULT_RUNTIME_HOTKEYS,sequences)}})
    return hk.runtime_hotkey_bindings_from_configuration(config)


class Function:
    def __init__(self,fn):self.fn=fn
    def __call__(self,*args):return self.fn(*args)


class User32:
    def __init__(self):
        self.errors={};self.release_errors={};self.active={};self.calls=[]
        self.RegisterHotKey=Function(self.register)
        self.UnregisterHotKey=Function(self.unregister)
    def register(self,hwnd,native_id,mods,vk):
        self.calls.append(("register",native_id,mods,vk))
        error=self.errors.get(native_id,0)
        if error:ctypes.set_last_error(error);return 0
        self.active[native_id]=(mods,vk);return 1
    def unregister(self,hwnd,native_id):
        self.calls.append(("unregister",native_id))
        error=self.release_errors.get(native_id,0)
        if error:ctypes.set_last_error(error);return 0
        if native_id not in self.active:ctypes.set_last_error(1419);return 0
        del self.active[native_id];return 1


@pytest.fixture
def native(monkeypatch):
    api=User32()
    original=getattr(ctypes,"WinDLL",None)
    def load(name,**kwargs):
        if name!="user32":return original(name,**kwargs)
        assert kwargs=={"use_last_error":True}
        return api
    monkeypatch.setattr(hk.sys,"platform","win32")
    monkeypatch.setattr(ctypes,"WinDLL",load,raising=False)
    monkeypatch.setattr(hk,"probe_process_integrity",lambda:{"probe_ok":True,"supported":True,"elevated":False,"integrity_name":"medium"})
    if not hasattr(ctypes,"set_last_error"):
        last=[0]
        monkeypatch.setattr(ctypes,"set_last_error",lambda n:last.__setitem__(0,n),raising=False)
        monkeypatch.setattr(ctypes,"get_last_error",lambda:last[0],raising=False)
    return api


def manager_for(sequences,*,prefer=True):
    app=QApplication.instance() or QApplication([])
    font=Path('C:/Windows/Fonts/msyh.ttc')
    if font.exists():
        families=QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(font)))
        if families:app.setFont(QFont(families[0],10))
    parent=QWidget()
    manager=hk.GlobalRuntimeHotkeyManager(app,parent,bindings=bindings(sequences),prefer_system_wide=prefer)
    return app,parent,manager


def harness(manager,*,live=True,running=False):
    w=SimpleNamespace(messages=[],calls=[],states=[],_global_hotkey_manager=manager,
        _runtime_document_binding=None,_runtime_worker_run_id="isolated.run",_runtime_worker=object(),
        _runtime_worker_stop_requested=False,_runtime_worker_cancel_requested=False,
        _runtime_worker_pause_requested=False,_runtime_worker_ui_state="running",_runtime_worker_label="isolated",
        window_target_product_client=SimpleNamespace(state_dir=Path("unused")))
    w.status=SimpleNamespace(showMessage=lambda message,*args:w.messages.append(message))
    w.runtime_debug=SimpleNamespace(append_log=lambda message:None)
    w.runtime_command_island=SimpleNamespace(live_test_enabled=lambda:live)
    w._runtime_worker_is_running=lambda:running
    w._set_runtime_worker_busy_ui=lambda **kwargs:w.states.append(kwargs)
    w.run_runtime_plan=lambda:w.calls.append("run")
    w.show_run_monitor_window=lambda:w.calls.append("monitor")
    w._invoke_runtime_worker_control=MethodType(main.ModularShellWindow._invoke_runtime_worker_control,w)
    for name in ("_handle_global_runtime_hotkey","toggle_runtime_worker_pause_resume","request_runtime_worker_stop",
                 "request_runtime_worker_cancel","request_runtime_worker_pause","request_runtime_worker_resume"):
        setattr(w,name,MethodType(getattr(main.ModularShellWindow,name),w))
    manager.triggered.connect(lambda action:w._handle_global_runtime_hotkey(action))
    return w


@pytest.mark.parametrize("sequences",CONFIGS)
@pytest.mark.parametrize("failed",[None,"runtime.stop","runtime.cancel","runtime.pause_resume"])
def test_per_key_error_scope_and_system_run_gate(native,sequences,failed,monkeypatch,tmp_path):
    app,parent,manager=manager_for(sequences)
    if failed:native.errors[next(b.native_id for b in manager.bindings if b.action_id==failed)]=1409
    w=harness(manager)
    try:
        snapshot=manager.register();rows={r['action_id']:r for r in snapshot['bindings']}
        assert len([c for c in native.calls if c[0]=="register"])==5
        assert all(c[2]&hk.MOD_NOREPEAT for c in native.calls if c[0]=="register")
        assert native.RegisterHotKey.restype==wintypes.BOOL
        if failed:
            assert rows[failed]['win32_error_code']==1409 and rows[failed]['native_attempted']
            assert rows[failed]['registered'] and not rows[failed]['system_wide']
            assert "[应用]" in hk.runtime_hotkey_binding_status(rows[failed])
        blocked=failed in {"runtime.stop","runtime.cancel"}
        manager._emit_triggered("runtime.run",source="system_wide")
        assert w.calls==([] if blocked else ["run"])
        if blocked:assert "已阻止" in w.messages[-1]
        # Dry-run and focused application fallback are still ordinary UI routes.
        w2=harness(manager,live=False);manager._emit_triggered("runtime.run",source="system_wide")
        assert w2.calls==["run"]
        hud=RuntimeCommandIsland();monitor=RunMonitorWindow()
        hud.set_hotkey_status(snapshot);hud._refresh_hotkey_menu();monitor.set_hotkey_status(snapshot)
        texts='\n'.join(a.text() for a in hud._hotkey_menu.actions())
        if failed:
            assert "Win32 1409" in texts and "Win32 1409" in monitor.hotkey_value.toolTip()
        if blocked:assert "已阻止" in texts and "已阻止" in hud.hotkey_button.toolTip()
        hud.show();app.processEvents();hud.grab().save(str(tmp_path/"hotkey_safety_qt.png"))
        hud._hotkey_menu.popup(QPoint(0,0));app.processEvents()
        hud._hotkey_menu.grab().save(str(tmp_path/'hotkey_menu_qt.png'));hud._hotkey_menu.hide()
        hud.close();monitor.close()
    finally:manager.close();parent.close();app.processEvents()


@pytest.mark.parametrize("code,category",[(1409,"HOTKEY_ALREADY_REGISTERED"),(1422,"INVALID_HOTKEY"),
    (87,"INVALID_HOTKEY"),(5,"ACCESS_DENIED"),(8,"WIN32_REGISTRATION_FAILED"),(0,"WIN32_REGISTRATION_FAILED")])
def test_win32_failure_captured_before_fallback_changes_last_error(native,code,category,monkeypatch):
    app,parent,manager=manager_for(CONFIGS[0])
    original=native.RegisterHotKey.fn
    def fail(hwnd,native_id,mods,vk):ctypes.set_last_error(code);return 0
    native.RegisterHotKey.fn=fail
    fallback=manager._register_qt_fallback
    def clobber(binding):
        result=fallback(binding);ctypes.set_last_error(12345);return result
    monkeypatch.setattr(manager,"_register_qt_fallback",clobber)
    try:
        snapshot=manager.register()
        assert all(r['win32_error_code']==code and r['error_code']==category for r in snapshot['bindings'])
    finally:manager.close();parent.close();app.processEvents()


def test_application_mode_invalid_sequence_disabled_and_native_api_failure(native,monkeypatch):
    app,parent,manager=manager_for(CONFIGS[1],prefer=False)
    try:
        s=manager.register();assert s['application_fallback_count']==5 and not native.calls
        w=harness(manager);manager._emit_triggered("runtime.run",source="application");assert w.calls==["run"]
        manager.reconfigure(bindings=(replace(manager.bindings[0],sequence="",native_virtual_key=0),
            replace(manager.bindings[1],enabled=False)),prefer_system_wide=True)
        rows=manager.status_snapshot()['bindings']
        assert not rows[0]['registered'] and rows[0]['error_code']=="NATIVE_SEQUENCE_UNSUPPORTED"
        assert not rows[1]['registered'] and rows[1]['backend']=="disabled"
        def unavailable(*args,**kwargs):raise OSError("isolated API failure")
        manager._user32=None;monkeypatch.setattr(ctypes,"WinDLL",unavailable)
        s=manager.reconfigure(bindings=bindings(CONFIGS[0]),prefer_system_wide=True)
        assert all(r['error_code']=="WIN32_API_UNAVAILABLE" and r['win32_error_code'] is None for r in s['bindings'])
    finally:manager.close();parent.close();app.processEvents()


def test_reregistration_remaps_and_ignores_old_queued_shortcuts_and_native_messages(native):
    app,parent,manager=manager_for(CONFIGS[0],prefer=False);received=[];manager.triggered.connect(received.append)
    try:
        manager.register();old=manager._qt_shortcuts[0]
        manager.reconfigure(bindings=bindings(CONFIGS[1]),prefer_system_wide=True)
        old.activated.emit();assert not received and not old.isEnabled()
        registered=set(native.active)
        manager.register();assert set(native.active)==registered
        assert len([c for c in native.calls if c[0]=="unregister"])==5
        run=manager.bindings[0];msg=wintypes.MSG();msg.message=hk.WM_HOTKEY;msg.wParam=run.native_id
        msg.lParam=hk.MOD_CONTROL | hk.MOD_ALT | (0x75<<16)  # Previous F6 mapping.
        assert not manager._native_filter.nativeEventFilter(b"windows_generic_MSG",ctypes.addressof(msg))[0]
        msg.lParam=run.native_modifiers | (run.native_virtual_key<<16)
        assert manager._native_filter.nativeEventFilter(b"windows_generic_MSG",ctypes.addressof(msg))[0]
        assert received==["runtime.run"]
        manager.close();assert not native.active and not manager.status_snapshot()['active']
        w=harness(manager);manager._emit_triggered("runtime.run",source="system_wide")
        assert not w.calls  # Late delivery after window/registration teardown.
    finally:manager.close();parent.close();app.processEvents()


def test_failed_release_does_not_replace_ownership_or_disable_existing_controls(native):
    app,parent,manager=manager_for(CONFIGS[0]);received=[];manager.triggered.connect(received.append)
    try:
        manager.register();old=manager.bindings
        native.release_errors[old[-1].native_id]=5
        snapshot=manager.reconfigure(bindings=bindings(CONFIGS[1]),prefer_system_wide=True)
        assert not snapshot['configuration_applied'] and manager.bindings==old
        assert not snapshot['system_run_safety']['ready']
        assert set(native.active)=={b.native_id for b in old}  # Old controls restored.
        manager._emit_triggered("runtime.stop",source="system_wide");assert received==["runtime.stop"]
        native.release_errors.clear();assert manager.reconfigure(bindings=bindings(CONFIGS[1]),prefer_system_wide=True)['configuration_applied']
    finally:native.release_errors.clear();manager.close();parent.close();app.processEvents()


@pytest.mark.parametrize("release_failure",[False,True])
def test_real_settings_dialog_apply_preserves_old_preferences_if_release_fails(native,monkeypatch,tmp_path,release_failure):
    from PySide6.QtWidgets import QDialog
    app,parent,manager=manager_for(CONFIGS[0]);manager.register();w=harness(manager)
    def configuration(sequences):
        return hk.runtime_hotkey_configuration_from_dict({'bindings':{
            b.action_id:{'enabled':True,'sequence':s} for b,s in zip(hk.DEFAULT_RUNTIME_HOTKEYS,sequences)}})
    before=configuration(CONFIGS[0]);after=configuration(CONFIGS[1])
    w.runtime_hotkey_store=hk.RuntimeHotkeyPreferenceStore(tmp_path/'hotkeys.json')
    w.runtime_hotkey_store.save(before);saved=w.runtime_hotkey_store.path.read_bytes()
    w.runtime_hotkey_configuration=before;w._global_hotkey_status=manager.status_snapshot()
    w._on_global_hotkey_status_changed=lambda s:setattr(w,'_global_hotkey_status',s)
    dialog=hk.RuntimeHotkeySettingsDialog(after,parent)
    monkeypatch.setattr(dialog,'exec',lambda:QDialog.DialogCode.Accepted)
    monkeypatch.setattr(main,'RuntimeHotkeySettingsDialog',lambda *args:dialog)
    if release_failure:native.release_errors[manager.bindings[-1].native_id]=5
    else:native.errors[manager.bindings[2].native_id]=1409
    try:
        main.ModularShellWindow.configure_global_runtime_hotkeys(w)
        if release_failure:
            assert w.runtime_hotkey_store.path.read_bytes()==saved and manager.bindings==bindings(CONFIGS[0])
            assert '未应用或保存' in w.messages[-1]
        else:
            assert w.runtime_hotkey_store.load()==after and manager.bindings==bindings(CONFIGS[1])
            assert '已阻止' in w.messages[-1] and not w._global_hotkey_status['system_run_safety']['ready']
    finally:native.release_errors.clear();manager.close();dialog.close();parent.close();app.processEvents()


@pytest.mark.parametrize("command",["stop","cancel"])
@pytest.mark.parametrize("accepted",[False,True])
def test_workbench_and_resident_control_owners_remain_separate(native,monkeypatch,command,accepted):
    app,parent,manager=manager_for(CONFIGS[0]);manager.register();w=harness(manager,running=True);calls=[]
    def canonical(run_id,cmd,**kwargs):
        calls.append((run_id,cmd));return SimpleNamespace(accepted=accepted,previous_state="running",current_state="running",reason="test")
    monkeypatch.setattr(main,"request_canonical_application_command",canonical)
    def resident(*args,**kwargs):
        calls.append(("resident.active",kwargs['command']));return {"active_run_found":True,"ok":accepted,"reason":"test"}
    monkeypatch.setattr(main,"request_active_resident_run_command",resident)
    try:
        # Losing registration while a Worker exists must not send any run command.
        native.errors[manager.bindings[2].native_id]=1409;manager.register();assert not calls
        manager._emit_triggered("runtime."+command,source="application")
        assert calls==[("isolated.run",command)] and bool(w.states) is accepted
        assert getattr(w,"_runtime_worker_"+command+"_requested")==accepted
        if accepted:assert "等待正式终态回执" in w.messages[-1]
        w._runtime_worker_is_running=lambda:False
        manager._emit_triggered("runtime."+command,source="system_wide")
        assert calls[-1]==("resident.active",command)
        # Pause/Resume never targets an unrelated Resident based on local flags.
        before=len(calls);manager._emit_triggered("runtime.pause_resume",source="system_wide")
        assert len(calls)==before and "没有正在运行" in w.messages[-1]
    finally:manager.close();parent.close();app.processEvents()


@pytest.mark.parametrize("command",["stop","cancel"])
def test_existing_canonical_run_survives_registration_change_and_cleans_up(native,monkeypatch,tmp_path,command):
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService,CanonicalApplicationRunRequest
    from automation_studio.product_run_viewmodel import LIFECYCLE_RUNNING,LIFECYCLE_CANCELLED
    from automation_studio.blueprint_v2 import BlueprintV2Project,BlueprintV2Node,save_blueprint_v2
    service=CanonicalApplicationRunService();project=tmp_path/"hotkey_wait.blueprint_v2.json"
    save_blueprint_v2(BlueprintV2Project(name="hotkey control test",entry_node="wait",
        nodes=[BlueprintV2Node(id="wait",spec="core.wait",params={"seconds":2.0})]),project)
    ticket=service.reserve(CanonicalApplicationRunRequest(project,requested_run_id="hotkey.test."+command))
    holder={};thread=threading.Thread(target=lambda:holder.setdefault("outcome",service.execute(ticket)),daemon=True)
    app,parent,manager=manager_for(CONFIGS[1]);manager.register();w=harness(manager,running=True)
    w._runtime_worker_run_id=ticket.run_id;monkeypatch.setattr(main,"request_canonical_application_command",service.command)
    thread.start()
    try:
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            s=service.snapshot(ticket.run_id)
            if s and s.lifecycle_state==LIFECYCLE_RUNNING:break
            time.sleep(.005)
        assert thread.is_alive(), getattr(getattr(holder.get('outcome'), 'receipt', None),'terminal_reason','no receipt')
        manager._emit_triggered("runtime.pause_resume",source="system_wide")
        assert w._runtime_worker_pause_requested
        manager._emit_triggered("runtime.pause_resume",source="system_wide")
        assert not w._runtime_worker_pause_requested
        native.errors[manager.bindings[2].native_id]=1409;manager.register()
        assert thread.is_alive() and not w._runtime_worker_stop_requested and not w._runtime_worker_cancel_requested
        manager._emit_triggered("runtime."+command,source="application")
        thread.join(5);assert not thread.is_alive()
        outcome=holder['outcome']
        assert outcome.run_id==ticket.run_id and outcome.unique_runner and not outcome.direct_runner_fallback
        assert not service.active_run_ids() and service.snapshot(ticket.run_id).lifecycle_state==LIFECYCLE_CANCELLED
        assert outcome.receipt.terminal_control['terminal']
        assert outcome.receipt.terminal_cleanup_receipt['cleanup_complete']
    finally:
        if thread.is_alive():service.command(ticket.run_id,"cancel");thread.join(5)
        manager.close();parent.close();app.processEvents()


@pytest.mark.skipif(sys.platform!="win32",reason="Real Windows User32 required")
def test_real_windows_registerhotkey_collision_readback_and_release():
    app,parent,manager=manager_for(["Ctrl+Alt+Shift+F19","Ctrl+Alt+Shift+F20","Ctrl+Alt+Shift+F21",
                                   "Ctrl+Alt+Shift+F22","Ctrl+Alt+Shift+F23"])
    stop=manager.bindings[2];ready=threading.Event();release=threading.Event();held={}
    def own_collision():
        api=ctypes.WinDLL("user32",use_last_error=True)
        api.RegisterHotKey.argtypes=[wintypes.HWND,ctypes.c_int,wintypes.UINT,wintypes.UINT];api.RegisterHotKey.restype=wintypes.BOOL
        api.UnregisterHotKey.argtypes=[wintypes.HWND,ctypes.c_int];api.UnregisterHotKey.restype=wintypes.BOOL
        ctypes.set_last_error(0)
        held['ok']=bool(api.RegisterHotKey(None,0xB110,stop.native_modifiers|hk.MOD_NOREPEAT,stop.native_virtual_key))
        held['error']=ctypes.get_last_error();ready.set()
        try:release.wait(10)
        finally:
            if held['ok']:api.UnregisterHotKey(None,0xB110)
    owner=threading.Thread(target=own_collision,daemon=True);owner.start()
    try:
        assert ready.wait(5)
        if not held['ok']:pytest.skip("Native temporary key unavailable, Win32 %s"%held['error'])
        snapshot=manager.register();row=next(r for r in snapshot['bindings'] if r['action_id']=="runtime.stop")
        assert row['native_attempted'] and row['win32_error_code']==1409 and not row['system_wide']
        assert not snapshot['system_run_safety']['ready']
        release.set();owner.join(5)
        snapshot=manager.register();row=next(r for r in snapshot['bindings'] if r['action_id']=="runtime.stop")
        assert row['native_registered'] and row['win32_error_code']==0
        assert manager.unregister() and not manager._registered_native_ids
    finally:release.set();owner.join(5);manager.close();parent.close();app.processEvents()
