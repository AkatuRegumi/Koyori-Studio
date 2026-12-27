"""Scripted language/vision, real Owner/IPC/Qt and crop contracts; no Windows input or GPU."""
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import replace
import inspect
import json
from pathlib import Path
from types import SimpleNamespace
import time

import pytest

from automation_studio import resident_local_control as control
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
from automation_studio.services.window_service import RectInfo
from automation_studio.resident_visual_context import ResidentVisualContextService
from automation_studio.resident_consultation import ResidentConsultationService,ResidentConsultationProviderHost,ResidentConsultationProviderRegistry
from test_conversation_product_model_selection import local_models as http_models,connected_service
from test_conversation_session_product import attach
from test_conversation_session_c2 import candidate
from test_conversation_session_c2 import wire_context
from test_conversation_semantic_contract_convergence import semantic,create,user_item,withdraw
from test_conversation_resident_self_context import owner_server,bundle,NOW
from test_resident_product_r5a_visual_consultation_context import _Detached,_Payload
from test_product_window_target_binding_wb1 import _window,_MutableWindowService

SCENES=[("study window",(20,70,120)),("photo window",(150,40,10))]


@contextmanager
def local_models(candidate_factory, response_factory=None):
    def response(body):
        if response_factory is not None:
            return response_factory(body)
        if any(m.get("images") for m in body["messages"]):
            payload={"schema":"resident_consultation_answer_v0_1","answer":"fake vision answer","observations":["toy crop"],
                "inferences":[],"uncertainty":"","needs_clarification":False,"requested_evidence":[],"evidence_used":["bound_window"]}
        else:
            payload=candidate_factory(body)
        return {"message":{"content":json.dumps(payload)},"done":True}
    with http_models(lambda body:{},response_factory=response) as (http,base):
        original=http.RequestHandlerClass.do_POST
        def post(handler):
            if handler.path=="/api/show":
                handler.rfile.read(int(handler.headers["Content-Length"]))
                handler.reply({"capabilities":["completion","vision"]})
            else:original(handler)
        http.RequestHandlerClass.do_POST=post
        yield http,base


def setup_body(tmp_path,service,scene):
    title,color=scene
    windows=_MutableWindowService([replace(_window(81,title=title),rect=RectInfo(0,0,40,32),client_rect=RectInfo(2,2,32,26))])
    authority=ProductWindowTargetAuthority(window_service=windows,repository=WindowTargetProfileRepository(tmp_path/"target.json"))
    authority.bind_selected_hwnd(81)
    server=owner_server(tmp_path/"control",bundle(),service)
    server._host.resolve_window_target_lease=lambda role:authority.resolve_role_lease(role)
    server._host.validate_window_target_lease=authority.validate_runtime_lease
    captures=[]
    def paired():
        captures.append(len(captures)+1)
        manifest={"frame_id":captures[-1],"content_size":[40,32],"capture_region":[0,0,40,32],
                  "coordinate_space":"screen","pixel_format":"rgb8","backend_id":"isolated.toy"}
        scene={"fresh":True,"frame_id":captures[-1],"coordinate_space":"screen","perception":{"frame_manifest":manifest},
               "facts":{"other_window":"UNRELATED_PRIVATE_DESKTOP_FACT"}}
        return _Payload({"ok":True,"scene_state":scene}),_Detached(bytes(color)*1280,manifest)
    server._host.observe_environment_fresh_with_detached_visual_frame=paired
    visual=ResidentVisualContextService(server._host,SimpleNamespace(),state_dir=tmp_path)
    registry=ResidentConsultationProviderRegistry.from_dict({"schema":"resident_consultation_provider_registry_v0_1",
        "default":{"provider_id":"ollama.local","model_id":"chat.alpha:1"},"providers":[{
            "provider_id":"ollama.local","model_id":"chat.alpha:1",
            "worker_argv":[__import__('sys').executable,str(Path.cwd()/"provider_workers/ollama_resident_consultation_worker.py")],
            "settings":{"api_base_url":service._host.local_ollama_endpoint("provider.ollama.local")},
            "env_allowlist":[],"working_directory":str(Path.cwd()),"termination_grace_ms":50,"max_output_bytes":1048576}]})
    providers=ResidentConsultationProviderHost(registry,project_root=Path.cwd(),state_dir=tmp_path)
    server._consultation_service=ResidentConsultationService(visual,providers)
    server._device_health_admission_provider=lambda **kwargs:{"admitted":True,"reason":"ISOLATED_TEST_HEALTH"}
    service._now_ms=lambda:NOW
    service._self_state_supplier=server.conversation_self_context
    return server,authority,windows,captures,visual


def guard(reply):
    return {"session_id":reply.session["session_id"],"revision":reply.session["revision"],
            "request_id":reply.request_id,"user_scope_id":"local_owner"}


@pytest.mark.parametrize("scene",SCENES)
@pytest.mark.parametrize("semantic_outcome",["none","pending","rejected","rejected_chat"])
def test_qt_chat_then_explicit_bound_observation_without_skill_or_input(tmp_path,monkeypatch,scene,semantic_outcome):
    from PySide6.QtWidgets import QApplication,QMessageBox
    from PySide6.QtGui import QFont,QFontDatabase
    from automation_studio import resident_conversation_window as ui
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider,"is_available",lambda self:False)
    monkeypatch.setattr(global_hotkeys,"GlobalRuntimeHotkeyManager",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("no hooks")))
    app=QApplication.instance() or QApplication([]);turns=[]
    font=Path("C:/Windows/Fonts/msyh.ttc")
    if font.exists():
        families=QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(font)))
        if families:app.setFont(QFont(families[0],10))
    def respond(body):
        turns.append(body)
        changes=semantic()
        if semantic_outcome!="none" and len(turns)>1:
            items=wire_context(body)["conversation_session"]["interpretations"]
            # Redacted turn-44 structure: exact repeat plus unrelated withdrawal.
            changes=semantic({"operation":"REPLACE","target_ref":items[0]["target_ref"],"content":items[0]["content"]},withdraw(items[1]))
            if semantic_outcome in {"rejected","rejected_chat"}:
                topic=next(t for t in wire_context(body)["conversation_session"]["topics"] if t["topic_id"]==items[0]["topic_id"])
                changes=semantic({"operation":"REPLACE","target_ref":items[0]["target_ref"],"content":items[0]["content"]},
                    {"operation":"WITHDRAW","target_ref":topic["target_ref"]})
        return candidate(body,changes,intent="CHAT" if len(turns)==1 or semantic_outcome=="rejected_chat" else "OBSERVATION_REQUEST")
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path)
        if semantic_outcome!="none":
            repo=service._sessions;s=repo.load("local_owner")
            p=repo.begin("local_owner",s["session_id"],s["revision"],"seed","discuss two arrangements","fixture")
            repo.finish("local_owner",s["session_id"],p["revision"],"seed",status="SUCCEEDED",answer="historical plan recap",
                update=semantic(create(scene[0],user_item("plan remains current","PLAN"),user_item("old optional context","CONTEXT"))))
        server,authority,windows,captures,visual=setup_body(tmp_path,service,scene)
        server.start();actual_client=control.ResidentLocalControlClient;ops=[];responses=[]
        class Client:
            def __init__(self,*a,**k):self.client=actual_client(tmp_path/"control",timeout_s=12)
            def request(self,op,payload=None):
                ops.append((op,deepcopy(payload)))
                assert op not in {control.CONTROL_INSTALLED_SKILL_PREVIEW,control.CONTROL_INSTALLED_SKILL_INVOKE}
                if op in {control.CONTROL_KOYORI_CHAT,control.CONTROL_KOYORI_CHAT_HEALTH,control.CONTROL_KOYORI_CHAT_SESSION_OPEN,
                          control.CONTROL_KOYORI_CHAT_SESSION_HISTORY,control.CONTROL_KOYORI_CHAT_OBSERVE}:
                    result=self.client.request(op,payload)
                    if op==control.CONTROL_KOYORI_CHAT_OBSERVE:responses.append(result)
                    return result
                return {"ok":True,"result":{}}
        monkeypatch.setattr(ui,"ResidentLocalControlClient",Client)
        def drive(app):
            v=inspect.currentframe().f_back.f_locals
            def idle():
                end=time.monotonic()+12
                while (v["busy"]["value"] or not v["session_state"]["ready"]) and time.monotonic()<end:
                    app.processEvents();time.sleep(.002)
                assert not v["busy"]["value"] and v["session_state"]["ready"]
            def send(text):
                v["item_capture"].setChecked(True)
                v["input_box"].setPlainText(text);v["submit"]();idle()
            idle();send("let us talk about today")
            assert not captures and not v["installed_skill_action_frame"].isVisible()
            before=deepcopy(service._sessions.load("local_owner")["items"])
            send("inspect my selected window, no input")
            if semantic_outcome=="rejected_chat":
                # Actual Gemma CHAT failure relationship on the Qt failure path.
                # Opt-in hashes survive failure recovery without minting preview.
                assert not captures and not v["installed_skill_action_frame"].isVisible()
                assert "C2_SEMANTIC_TARGET_CONFLICT" in v["session_label"].text()
                assert "REJECTED" in v["session_label"].text()
                assert v["conversation_trace"]["ui_raw_matches_ca1"]
                assert not v["conversation_trace"]["observation_preview_admitted"]
                assert service._sessions.load("local_owner")["items"]==before
                assert not [op for op,p in ops if op==control.CONTROL_KOYORI_CHAT_OBSERVE]
                v["window"].close();return 0
            assert not captures and scene[0] in v["installed_skill_action_label"].text()
            assert "等待本次只读观察确认" in v["status"].text()
            v["window"].grab().save(str(tmp_path/"body_handoff_qt.png"))
            monkeypatch.setattr(QMessageBox,"question",lambda *a,**k:QMessageBox.No)
            v["installed_skill_execute"].click();idle();assert not captures
            send("inspect it now with my separate read-only consent")
            pending_state=deepcopy(service._sessions.load("local_owner"))
            assert bool(pending_state["events"][-1].get("semantic_proposal")) is (semantic_outcome=="pending")
            if semantic_outcome=="pending":assert v["session_state"]["semantic_proposal"]
            if semantic_outcome=="rejected":
                assert "REJECTED" in v["session_label"].text() and "C2_SEMANTIC_TARGET_CONFLICT" in v["session_label"].text()
                assert v["conversation_trace"]["ui_raw_matches_ca1"]
                assert v["conversation_trace"]["observation_preview_admitted"]
                assert v["session_state"]["revision"]==pending_state["revision"]
                assert v["session_state"]["retry_turn"]["request_id"]==pending_state["events"][-1]["request_id"]
            # Delayed previous preview cannot replace the current preview. A
            # miscorrelated chat payload is rejected even with the current UI generation.
            transcript=v["transcript"].toPlainText();pending=deepcopy(v["installed_skill_state"]["pending"])
            v["completed"]({"ok":True,"response":responses[0],"mode":"observation_preview",
                            "generation":v["current_request"]["generation"]-1})
            assert v["installed_skill_state"]["pending"]==pending
            v["completed"]({"ok":True,"response":{"ok":True,"result":pending["semantic_result"]},
                            "mode":"koyori_chat","user_text":"a different adjacent request",
                            "generation":v["current_request"]["generation"]})
            assert "请求标识不匹配" in v["status"].text()
            assert v["transcript"].toPlainText()==transcript
            assert service._sessions.load("local_owner")==pending_state
            monkeypatch.setattr(QMessageBox,"question",lambda *a,**k:QMessageBox.Yes)
            v["installed_skill_execute"].click();idle()
            assert captures==[1] and "fake vision answer" in v["transcript"].toPlainText(), str(responses[-1].get("result"))[:1200]
            assert "没有输入或技能执行" in v["execution_fact"].text()
            assert "已返回" in v["status"].text()
            assert service._sessions.load("local_owner")["items"]==before
            assert service._sessions.load("local_owner")==pending_state
            assert visual._store.summary()["artifact_count"]==1
            request=[p for op,p in ops if op==control.CONTROL_KOYORI_CHAT_OBSERVE and p.get("confirmed")][-1]
            assert not actual_client(tmp_path/"control").request(control.CONTROL_KOYORI_CHAT_OBSERVE,request)["ok"]
            assert captures==[1]
            if semantic_outcome=="rejected":
                assert v["history_retry"].isEnabled()
                v["history_retry"].click();v["submit"]();idle()
                retried=service._sessions.load("local_owner")
                assert retried["sequence"]==pending_state["sequence"]
                assert retried["items"]==before and captures==[1]
                assert retried["events"][-1]["attempts"][-1]["request_id"]==pending_state["events"][-1]["request_id"]
                assert scene[0] in v["installed_skill_action_label"].text()
            v["window"].close();return 0
        monkeypatch.setattr(QApplication,"exec",drive)
        try:assert ui.run_window(ui._parser().parse_args([]),tmp_path/"ui")==0
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("failure",["rebind","stale_session","health","unknown_frame","geometry","declined","cancel_before_capture","unmapped_coordinates"])
def test_readonly_confirmation_failures_never_invoke_or_fall_back(tmp_path,failure):
    with local_models(lambda body:candidate(body,semantic(),intent="OBSERVATION_REQUEST")) as (http,base):
        service,_=connected_service(tmp_path,base);s=attach(service,tmp_path)
        server,authority,windows,captures,visual=setup_body(tmp_path,service,SCENES[0])
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=12)
        reply=service.chat(user_text="inspect selected window",session_id=s["session_id"],expected_revision=s["revision"])
        body={"conversation_session_guard":guard(reply),"confirmed":False}
        preview=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
        assert preview["ok"] and not captures
        body.update(confirmed=True,window_lease=preview["result"]["window_lease"])
        if failure=="rebind":authority.unbind()
        elif failure=="stale_session":
            service.chat(user_text="new request supersedes it",session_id=s["session_id"],expected_revision=reply.session["revision"])
        elif failure=="health":server._device_health_admission_provider=lambda **k:{"admitted":False,"reason":"HEALTH_SENSOR_STALE"}
        elif failure=="unknown_frame":server._host.observe_environment_fresh_with_detached_visual_frame=lambda:(_Payload({"ok":False,"reason":"UNKNOWN"}),None)
        elif failure=="geometry":windows.windows[0]=replace(windows.windows[0],client_rect=RectInfo(1,1,8,6))
        elif failure=="unmapped_coordinates":
            original_pair=server._host.observe_environment_fresh_with_detached_visual_frame
            def unmapped():
                observation,detached=original_pair()
                observation.payload["scene_state"]["coordinate_space"]="window_client"
                detached.frame_manifest["coordinate_space"]="window_client"
                return observation,detached
            server._host.observe_environment_fresh_with_detached_visual_frame=unmapped
        elif failure=="cancel_before_capture":
            def cancel(**kwargs):
                service.cancel_active(reason="isolated cancel during admission")
                return {"admitted":True}
            server._device_health_admission_provider=cancel
        else:
            decline={"conversation_session_guard":guard(reply),"confirmed":False,"cancelled":True}
            assert client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,decline)["ok"]
        try:
            result=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            assert not result["ok"] or result["result"].get("ok") is not True
            assert not server._consultation_service.health().get("last",{}).get("ok")
            assert not service._sessions.load("local_owner")["items"]
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("scene",SCENES)
def test_closed_focus_requires_new_model_request_but_never_releases_session_prohibition(tmp_path,scene):
    from automation_studio.resident_conversational_activation import conversation_skill_search_text
    with local_models(lambda body:candidate(body,semantic(),intent="ACTION_REQUEST")) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);repo=service._sessions
        for restriction in (False,True):
            s=repo.load("local_owner");rid=f"seed.{restriction}"
            p=repo.begin("local_owner",s["session_id"],s["revision"],rid,"discuss, no input","fixture")
            items=[user_item(scene[0],"PLAN")]+([user_item("no computer input","PROHIBITION","SESSION")] if restriction else [])
            s=repo.finish("local_owner",s["session_id"],p["revision"],rid,status="SUCCEEDED",answer="seed",update=semantic(create(scene[0],*items)))
            t=repo.project(s)["context"]["topics"][-1]
            p=repo.begin("local_owner",s["session_id"],s["revision"],rid+".withdraw","cancel topic","fixture")
            s=repo.finish("local_owner",s["session_id"],p["revision"],rid+".withdraw",status="SUCCEEDED",answer="seed",update=semantic(withdraw(t)))
            assert repo.blocks_action(s)
            reply=service.chat(user_text="a new unrelated installed action",session_id=s["session_id"],expected_revision=s["revision"])
            assert bool(conversation_skill_search_text(reply.to_dict())) is (not restriction)
            if restriction:
                with pytest.raises(ValueError):service.with_session_proposal_guard(guard(reply),lambda:None)
            else:
                assert service.with_session_proposal_guard(guard(reply),lambda:"existing Owner")=="existing Owner"
        service.close()


@pytest.mark.parametrize("scene",SCENES)
def test_canonical_ollama_workers_send_only_new_bound_crop_after_confirmation(tmp_path,monkeypatch,scene):
    """Both production workers, substituted HTTP; still not a real model/Windows claim."""
    import base64,struct,sys
    def response(body):
        vision=any(m.get("images") for m in body["messages"])
        payload=({"schema":"resident_consultation_answer_v0_1","answer":"bounded current evidence","observations":["toy crop"],"inferences":[],
                  "uncertainty":"","needs_clarification":False,"requested_evidence":[],"evidence_used":["bound_window"]}
                 if vision else candidate(body,semantic(),intent="OBSERVATION_REQUEST"))
        return {"message":{"content":json.dumps(payload)},"done":True}
    with local_models(lambda body:{},response_factory=response) as (http,base):
        original=http.RequestHandlerClass.do_POST
        def post(handler):
            if handler.path=="/api/show":
                handler.rfile.read(int(handler.headers["Content-Length"]))
                handler.reply({"capabilities":["completion","vision"]})
            else:original(handler)
        monkeypatch.setattr(http.RequestHandlerClass,"do_POST",post)
        service,_=connected_service(tmp_path,base);s=attach(service,tmp_path)
        server,authority,windows,captures,visual=setup_body(tmp_path,service,scene)
        server._consultation_service.close()
        registry=ResidentConsultationProviderRegistry.from_dict({"schema":"resident_consultation_provider_registry_v0_1",
            "default":{"provider_id":"provider.ollama.local","model_id":"chat.alpha:1"},"providers":[{
                "provider_id":"provider.ollama.local","model_id":"chat.alpha:1",
                "worker_argv":[sys.executable,str(Path.cwd()/"provider_workers/ollama_resident_consultation_worker.py")],
                "settings":{"api_base_url":base},"env_allowlist":[],"working_directory":str(Path.cwd()),
                "termination_grace_ms":50,"max_output_bytes":1048576}]})
        host=ResidentConsultationProviderHost(registry,project_root=Path.cwd(),state_dir=tmp_path)
        server._consultation_service=ResidentConsultationService(visual,host)
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=12)
        try:
            reply=service.chat(user_text="inspect the explicitly selected client area",session_id=s["session_id"],expected_revision=s["revision"])
            body={"conversation_session_guard":guard(reply),"confirmed":False}
            preview=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            assert preview["ok"] and len(http.requests)==1 and not captures
            body.update(confirmed=True,window_lease=preview["result"]["window_lease"])
            result=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            assert result["ok"] and result["result"].get("ok"),str({k:result.get("result",{}).get(k) for k in ("reason","detail","visual_capability")})
            assert result["result"]["visual_evidence_roles"]==["bound_window"] and captures==[1]
            assert len(http.requests)==2
            messages=http.requests[-1]["messages"]
            images=[image for m in messages for image in m.get("images",[])]
            assert len(images)==1
            png=base64.b64decode(images[0]);assert struct.unpack(">II",png[16:24])==(30,24)
            assert "bound_window" in messages[-1]["content"] and "desktop_full" not in messages[-1]["content"]
            assert "UNRELATED_PRIVATE_DESKTOP_FACT" not in str(messages)
            assert not any(m["role"]=="assistant" for m in messages)
            assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{**body,"api_base_url":"http://untrusted.invalid"})["ok"]
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("intent",["CHAT","OBSERVATION_REQUEST","ACTION_REQUEST"])
def test_body_owner_rejects_cross_kind_or_chat_guards_before_dispatch(tmp_path,intent):
    with local_models(lambda body:candidate(body,semantic(),intent=intent)) as (http,base):
        service,_=connected_service(tmp_path,base);s=attach(service,tmp_path)
        server,authority,windows,captures,visual=setup_body(tmp_path,service,SCENES[0]);dispatched=[]
        server._installed_skill_invoke=lambda **kwargs:dispatched.append("skill") or {"delegated":True}
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=5)
        try:
            r=service.chat(user_text="scripted intent",session_id=s["session_id"],expected_revision=s["revision"])
            body={"text":"candidate","expected_entry_key":"fixture","expected_skill":{},"conversation_session_guard":guard(r)}
            result=client.request(control.CONTROL_INSTALLED_SKILL_INVOKE,body)
            assert result["ok"] is (intent=="ACTION_REQUEST")
            assert bool(dispatched) is (intent=="ACTION_REQUEST")
            if intent!="OBSERVATION_REQUEST":
                assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{"conversation_session_guard":guard(r),"confirmed":True})["ok"]
            assert not captures
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("mismatch",["endpoint","ambiguous","worker"])
def test_registry_namespace_adapter_never_changes_endpoint_model_or_worker(tmp_path,mismatch):
    import sys
    with local_models(lambda body:candidate(body,semantic(),intent="OBSERVATION_REQUEST")) as (http,base):
        service,_=connected_service(tmp_path,base);s=attach(service,tmp_path)
        server,authority,windows,captures,visual=setup_body(tmp_path,service,SCENES[0])
        providers=server._consultation_service._providers
        key=("ollama.local","chat.alpha:1");spec=providers._specs[key]
        if mismatch=="endpoint":providers._specs[key]=replace(spec,settings={"api_base_url":"http://127.0.0.1:1"})
        elif mismatch=="ambiguous":providers._specs[("another.local",key[1])]=replace(spec,provider_id="another.local")
        else:providers._specs[key]=replace(spec,worker_argv=(sys.executable,str(tmp_path/"untrusted.py")))
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=5)
        try:
            r=service.chat(user_text="inspect selected window",session_id=s["session_id"],expected_revision=s["revision"])
            body={"conversation_session_guard":guard(r),"confirmed":False}
            preview=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            assert preview["ok"]
            body.update(confirmed=True,window_lease=preview["result"]["window_lease"])
            assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)["ok"]
            assert not captures and len(http.requests)==1
        finally:server.close();server._consultation_service.close();visual.close();service.close()
