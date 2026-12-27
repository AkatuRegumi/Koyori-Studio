"""Actual Host/Worker/IPC and offscreen Qt, isolated HTTP only; no live unload."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import json
import threading
import time

import pytest

from automation_studio import resident_local_control as control
from automation_studio.integrations.ollama_model_catalog import fetch_local_ollama_resident_models
from test_ca1_resident_conversational_activation import FakeHost, FakeInbox
from test_conversation_product_model_selection import connected_service
from test_conversation_session_c2 import candidate, wire_context
from test_conversation_session_product import attach
from test_conversation_user_source_provenance import proposal
from test_conversation_item_target_contract import target_change


@contextmanager
def ollama():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def reply(self, value, status=200):
            raw = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def do_GET(self):
            self.server.gets.append(self.path)
            if self.path == "/api/ps":
                mode = self.server.ps_mode
                if mode == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "/forbidden")
                    self.end_headers()
                elif mode == "error" or (mode == "readback_error" and self.server.unloads):
                    self.reply({"error":"fixture unavailable"},503)
                elif mode == "invalid": self.reply({"models":[{}]})
                else: self.reply({"models":[{"name":n,"size":4096,"size_vram":2048} for n in self.server.residents]})
            elif self.path == "/api/tags":
                self.reply({"models":[{"name":n} for n in ["chat.alpha:1","chat.beta:2"]]})
            else: self.reply({},404)
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show": self.reply({"capabilities":["completion"]})
            elif self.path == "/api/generate":
                self.server.unloads.append(body)
                self.server.entered.set()
                self.server.release.wait(6)
                if self.server.post_error: self.reply({"error":"fixture release failed"},503)
                else:
                    if not self.server.retain: self.server.residents.remove(body["model"])
                    self.reply({"done":True,"done_reason":"unload"})
            elif self.path == "/api/chat":
                self.server.chats.append(body)
                c = wire_context(body).get("conversation_session")
                self.reply({"done":True,"message":{"content":json.dumps(candidate(body,proposal(c) if c else None))}})
            else: self.reply({},404)
    http = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    http.residents = ["chat.alpha:1", "external:3"]
    http.gets, http.unloads, http.chats = [], [], []
    http.ps_mode, http.post_error, http.retain = "normal", False, False
    http.entered, http.release = threading.Event(), threading.Event()
    http.release.set()
    thread = threading.Thread(target=http.serve_forever,daemon=True)
    thread.start()
    try: yield http, f"http://127.0.0.1:{http.server_port}"
    finally:
        http.release.set()
        http.shutdown()
        http.server_close()
        thread.join(2)


def test_actual_ps_confirmation_release_readback_repeat_and_selected_identity(tmp_path):
    with ollama() as (http,base):
        service,host = connected_service(tmp_path,base)
        selected = service.health()["model_id"]
        rows = service.resident_models()
        assert rows["source"] == "ollama_api_ps" and rows["selected_resident"]
        assert rows["external_usage"] == "UNKNOWN" and not rows["external_clients_verified_idle"]
        assert rows["models"][0]["size_vram"] == 2048 and not http.chats
        for confirmed in [False, "true", 1, None]:
            with pytest.raises(ValueError,match="CONFIRMATION_REQUIRED"):
                service.release_resident_model(model_id=selected,confirmed=confirmed)
        assert not http.unloads
        result = service.release_resident_model(model_id="external:3",confirmed=True)
        assert result["status"] == "RELEASED" and result["readback_verified"]
        assert http.unloads == [{"model":"external:3","keep_alive":0,"stream":False}]
        assert http.gets[-2:] == ["/api/ps", "/api/ps"]
        repeated = service.release_resident_model(model_id="external:3",confirmed=True)
        assert repeated["status"] == "NOT_RESIDENT" and not repeated["request_sent"] and len(http.unloads) == 1
        unknown = service.release_resident_model(model_id="arbitrary-not-reported",confirmed=True)
        assert not unknown["request_sent"] and len(http.unloads) == 1
        service.release_resident_model(model_id=selected,confirmed=True)
        assert service.health()["model_id"] == selected and service.health()["selection_revision"] == 0
        assert not service.resident_models()["selected_resident"] and host.active_worker_count() == 0
        service.close()


@pytest.mark.parametrize("fault",["error","invalid","redirect","readback_error","post_error","retain"])
def test_http_failures_and_unconfirmed_readback_are_not_success(tmp_path,fault):
    with ollama() as (http,base):
        service,_ = connected_service(tmp_path,base)
        if fault in {"post_error","retain"}: setattr(http,fault,True)
        else: http.ps_mode = fault
        if fault in {"error","invalid","redirect"}:
            with pytest.raises(RuntimeError): service.release_resident_model(model_id="chat.alpha:1",confirmed=True)
            assert not http.unloads and "/forbidden" not in http.gets
        else:
            result = service.release_resident_model(model_id="chat.alpha:1",confirmed=True)
            assert not result["ok"]
            assert result["status"] == {"readback_error":"READBACK_FAILED","post_error":"REQUEST_FAILED","retain":"STILL_RESIDENT"}[fault]
            assert result["error"] or result.get("readback_error")
            assert len(http.unloads) == 1 and http.gets[-1] == "/api/ps"
        assert service.health()["model_id"] == "chat.alpha:1" and not service._releasing_model
        service.close()


def test_unreachable_endpoint_and_untrusted_registry_rejected(tmp_path):
    from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost, GoalModelProviderWorkerSpec
    with ollama() as (http,base): pass
    with pytest.raises(Exception): fetch_local_ollama_resident_models(base,timeout_s=.25)
    service,host = connected_service(tmp_path,"http://untrusted.invalid:11434")
    with pytest.raises(ValueError,match="LOCAL_BASE_URL_REQUIRED"): service.resident_models()
    service.close()
    spec = GoalModelProviderWorkerSpec(provider_id="p",model_id="m",worker_argv=("cmd.exe",),settings={"api_base_url":base})
    host = BoundedGoalModelProviderHost([spec])
    with pytest.raises(ValueError,match="NONLOCAL_MODEL_WORKER_FORBIDDEN"): host.local_resident_models("p")


def test_host_pre_worker_inflight_and_release_are_mutually_exclusive(tmp_path,monkeypatch):
    with ollama() as (http,base):
        service,host = connected_service(tmp_path,base)
        entered,release = threading.Event(),threading.Event()
        def before_worker(*args):
            entered.set()
            assert release.wait(5)
            return None,0,False,None
        monkeypatch.setattr(host,"_invoke_bounded",before_worker)
        spec = host._local_selection_template("provider.ollama.local")
        outcomes = []
        thread = threading.Thread(target=lambda:outcomes.append(host.invoke_bounded(spec,{},1000)))
        thread.start()
        try:
            assert entered.wait(2) and host.active_worker_count() == 0
            with pytest.raises(ValueError,match="INFERENCE_BUSY"):
                host.release_local_resident_model(spec.provider_id,spec.model_id,confirmed=True)
            assert not http.unloads
        finally: release.set(); thread.join(3)
        http.release.clear()
        thread = threading.Thread(target=lambda:outcomes.append(service.release_resident_model(model_id=spec.model_id,confirmed=True)))
        thread.start()
        try:
            assert http.entered.wait(3)
            assert host.local_resident_models(spec.provider_id)["known_host_busy"]
            blocked = host.invoke_bounded(spec,{},1000)
            assert "RELEASE_IN_PROGRESS" in str(blocked[3])
            with pytest.raises(ValueError,match="BUSY"): service.chat(user_text="wait")
            with pytest.raises(ValueError,match="BUSY"):
                service.select_model(provider_id=spec.provider_id,model_id="chat.beta:2",confirmed=True)
        finally: http.release.set(); thread.join(3)
        assert len(outcomes) == 2 and not host._inflight_invocations and not host._resident_model_release_active
        service.close()


class RuntimeHost(FakeHost):
    state = "IDLE"
    def health(self):
        return type("Health",(),{"to_dict":lambda unused:{"state":self.state,"active_run_id":"run.1" if self.state == "RUNNING" else ""}})()


class Consultation:
    active,workers = False,0
    def health(self): return {"active":self.active,"model_id":"consultation.pinned","provider_host":{"active_worker_count":self.workers}}


@contextmanager
def control_server(tmp_path,service):
    runtime,consultation = RuntimeHost(),Consultation()
    server = control.ResidentLocalControlServer(runtime,FakeInbox(),state_dir=tmp_path / "control",
        request_process_stop=lambda reason:None,started_at_ms=1,conversation_activation_service=service,consultation_service=consultation)
    server.start()
    try: yield server,control.ResidentLocalControlClient(tmp_path / "control",timeout_s=12),runtime,consultation
    finally: server.close()


@pytest.mark.parametrize("busy",["conversation","selection","runtime","consultation","worker","unknown","missing_usage"])
def test_control_known_occupancy_refuses_release_without_post(tmp_path,busy):
    with ollama() as (http,base):
        service,_ = connected_service(tmp_path,base)
        with control_server(tmp_path,service) as (server,client,runtime,consultation):
            if busy == "conversation": service._active = True
            elif busy == "selection": service._selecting = True
            elif busy == "runtime": runtime.state = "RUNNING"
            elif busy == "consultation": consultation.active = True
            elif busy == "worker": consultation.workers = 1
            elif busy == "missing_usage": consultation.health = lambda:{}
            else: consultation.health = lambda:(_ for _ in ()).throw(RuntimeError("unavailable"))
            result = client.request(control.CONTROL_KOYORI_CHAT_RELEASE_MODEL,{"model_id":"chat.alpha:1","confirmed":True})
            assert not result["ok"] and ("BUSY" in result["result"]["detail"] or "USAGE_UNKNOWN" in result["result"]["detail"])
            assert not http.unloads
            service._active,service._selecting = False,False
        service.close()


def test_control_strict_payload_confirmation_and_authenticated_release(tmp_path):
    with ollama() as (http,base):
        service,_ = connected_service(tmp_path,base)
        with control_server(tmp_path,service) as (_,client,_,_):
            for extra in [{"api_base_url":"http://evil.invalid"},{"worker_argv":["cmd"]},{"provider_id":"other"},{"prompt":"unload all"}]:
                assert not client.request(control.CONTROL_KOYORI_CHAT_RELEASE_MODEL,{"model_id":"chat.alpha:1","confirmed":True,**extra})["ok"]
            assert not client.request(control.CONTROL_KOYORI_CHAT_RELEASE_MODEL,{"model_id":"chat.alpha:1","confirmed":False})["ok"]
            assert not http.unloads
            listing = client.request(control.CONTROL_KOYORI_CHAT_RESIDENT_MODELS)["result"]
            assert not listing["product_occupancy"]["blocked"] and listing["external_usage"] == "UNKNOWN"
            released = client.request(control.CONTROL_KOYORI_CHAT_RELEASE_MODEL,{"model_id":"external:3","confirmed":True})
            assert released["ok"] and released["result"]["status"] == "RELEASED"
        service.close()


def test_control_release_blocks_new_model_requests_but_keeps_reads_and_cancel(tmp_path):
    with ollama() as (http,base):
        service,_ = connected_service(tmp_path,base)
        with control_server(tmp_path,service) as (_,client,_,_):
            outcomes = []
            http.release.clear()
            thread = threading.Thread(target=lambda:outcomes.append(client.request(control.CONTROL_KOYORI_CHAT_RELEASE_MODEL,
                {"model_id":"chat.alpha:1","confirmed":True})))
            thread.start()
            try:
                assert http.entered.wait(3)
                for operation in [control.CONTROL_CONSULT, control.CONTROL_KOYORI_CHAT_MODEL_SELECT,
                                  control.CONTROL_KOYORI_CHAT, control.CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL]:
                    result = client.request(operation,{})
                    assert not result["ok"] and result["reason"] == "OLLAMA_MODEL_RELEASE_IN_PROGRESS"
                assert client.request(control.CONTROL_KOYORI_CHAT_RESIDENT_MODELS)["ok"]
                assert client.request(control.CONTROL_KOYORI_CHAT_CANCEL)["ok"]
                assert not http.chats
            finally: http.release.set(); thread.join(3)
            assert outcomes[0]["result"]["status"] == "RELEASED"
        service.close()


def test_qt_residency_confirm_release_selection_switch_and_c2_context(tmp_path,monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from PySide6.QtWidgets import QApplication,QMessageBox
    from automation_studio import resident_conversation_window as ui
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider,"is_available",lambda self:False)
    monkeypatch.setattr(global_hotkeys,"GlobalRuntimeHotkeyManager",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("no hooks")))
    app = QApplication.instance() or QApplication([])
    decisions,confirmations = [QMessageBox.No],[]
    def confirm(*args): confirmations.append(args[2]); return decisions[0]
    monkeypatch.setattr(QMessageBox,"question",confirm)
    with ollama() as (http,base):
        service,host = connected_service(tmp_path,base)
        s = attach(service,tmp_path)
        repo = service._sessions
        pending = repo.begin("local_owner",s["session_id"],s["revision"],"request.seed","learning plan, discuss only",service._session_owner_id)
        c = repo.project(pending)["context"]
        s = repo.finish("local_owner",s["session_id"],pending["revision"],"request.seed",status="SUCCEEDED",answer="seed",
            update=proposal(c,mode="UPDATE",focus="NEW",title="learning",changes=[target_change(c,"two chapters",kind="PLAN")]))
        before = repo._file("local_owner").path.read_bytes()
        teaching = service.create_reasoning_adapter().resource_identity()
        with control_server(tmp_path,service) as (_,actual,runtime,consultation):
            class Client:
                def __init__(self,*a,**k): pass
                def request(self,op,payload=None):
                    if op in {control.CONTROL_KOYORI_CHAT_HEALTH,control.CONTROL_KOYORI_CHAT_MODEL_CATALOG,control.CONTROL_KOYORI_CHAT_MODEL_SELECT,
                              control.CONTROL_KOYORI_CHAT_RESIDENT_MODELS,control.CONTROL_KOYORI_CHAT_RELEASE_MODEL,control.CONTROL_KOYORI_CHAT,
                              control.CONTROL_KOYORI_CHAT_SESSION_OPEN,control.CONTROL_KOYORI_CHAT_SESSION_HISTORY}:
                        return actual.request(op,payload)
                    return {"ok":True,"result":{}}
            monkeypatch.setattr(ui,"ResidentLocalControlClient",Client)
            def drive(application):
                scope = inspect.currentframe().f_back.f_locals
                def idle():
                    end = time.monotonic()+8
                    while (scope["busy"]["value"] or not scope["session_state"]["ready"]) and time.monotonic()<end:
                        application.processEvents(); time.sleep(.002)
                    assert not scope["busy"]["value"] and scope["session_state"]["ready"]
                idle()
                assert scope["chat_model_manage"].isEnabled()
                scope["chat_model_manage"].click(); idle()
                assert scope["resident_model_select"].count() == 2 and "已驻留" in scope["chat_model_residency"].text()
                assert "无法确认" in scope["resident_models_warning"].text()
                scope["resident_model_select"].setCurrentIndex(1)
                scope["resident_model_release"].click()
                assert not http.unloads and "其他 Ollama" in confirmations[-1]
                decisions[0] = QMessageBox.Yes
                scope["resident_model_release"].click(); idle()
                assert len(http.unloads) == 1
                scope["resident_model_release"].click(); idle()
                assert len(http.unloads) == 2 and "当前未驻留" in scope["chat_model_residency"].text()
                assert scope["identity_state"]["model_id"] == "chat.alpha:1" and "chat.alpha:1" in scope["chat_model_current"].text()
                assert repo._file("local_owner").path.read_bytes() == before
                http.residents.append("external:3"); runtime.state = "RUNNING"
                scope["request_resident_models"](); idle()
                assert not scope["resident_model_release"].isEnabled() and "BUSY" in scope["resident_models_feedback"].text()
                runtime.state = "IDLE"
                scope["request_resident_models"](); idle()
                scope["resident_model_release"].click(); idle()
                scope["request_chat_models"](); idle()
                scope["chat_model_select"].setCurrentIndex(1)
                scope["switch_chat_model"](); idle()
                assert scope["identity_state"]["model_id"] == "chat.beta:2"
                assert repo._file("local_owner").path.read_bytes() == before
                scope["input_box"].setPlainText("continue this plan")
                scope["submit"](); idle()
                assert http.chats[-1]["model"] == "chat.beta:2"
                assert wire_context(http.chats[-1])["conversation_session"]["interpretations"][0]["content"] == "two chapters"
                assert repo.load("local_owner")["session_id"] == s["session_id"] and repo.load("local_owner")["items"] == s["items"]
                assert service.create_reasoning_adapter().resource_identity()["model_id"] == teaching["model_id"]
                assert consultation.health()["model_id"] == "consultation.pinned" and not host.active_worker_count()
                http.ps_mode = "error"
                scope["request_resident_models"](); idle()
                assert not scope["resident_model_release"].isEnabled() and "HTTP_ERROR" in scope["resident_models_feedback"].text()
                assert "尚未读取或状态已变化" in scope["chat_model_residency"].text()
                scope["window"].close()
                return 0
            monkeypatch.setattr(QApplication,"exec",drive)
            assert ui.run_window(ui._parser().parse_args([]),tmp_path / "ui") == 0
        service.close()
