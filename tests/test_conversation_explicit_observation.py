"""Real Owner/IPC/Qt with isolated HTTP and two toy windows; no Windows/GPU proof."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import inspect
from pathlib import Path
import time

import pytest

from automation_studio import resident_local_control as control
from automation_studio.resident_conversational_activation import OBSERVATION_REQUEST_TTL_MS
from test_conversation_body_handoff import SCENES, local_models, setup_body
from test_conversation_observation_routing import seed
from test_conversation_product_model_selection import connected_service
from test_conversation_session_product import attach
from test_conversation_semantic_contract_convergence import semantic, withdraw


@contextmanager
def product(tmp_path, scene, *, pending=True, prohibition=False):
    def no_chat_model(body):
        raise AssertionError("Explicit observation must not call the chat/intent model")
    with local_models(no_chat_model) as (http, base):
        service, _ = connected_service(tmp_path, base)
        attach(service, tmp_path)
        state = seed(service, scene, restriction=prohibition)
        repo = service._sessions
        if pending:
            p = repo.begin("local_owner",state["session_id"],state["revision"],"wrong.proposal","only a query","fixture")
            state = repo.finish("local_owner",state["session_id"],p["revision"],"wrong.proposal",status="SUCCEEDED",
                answer="untrusted historical plan answer", update=semantic(withdraw(repo.project(state)["context"]["topics"][0])),
                propose_only=True)
        server, authority, windows, captures, visual = setup_body(tmp_path, service, scene)
        server.start()
        client = control.ResidentLocalControlClient(tmp_path / "control", timeout_s=12)
        try:
            yield service, state, server, client, authority, windows, captures, visual, http
        finally:
            server.close(); server._consultation_service.close(); visual.close(); service.close()


def preview(client, state):
    return client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, {"user_observation_request": {
        "session_id":state["session_id"], "revision":state["revision"], "user_scope_id":"local_owner"}, "confirmed":False})


def confirmed_body(result):
    return {"observation_guard":deepcopy(result["observation_guard"]), "confirmed":True,
            "window_lease":deepcopy(result["window_lease"])}


@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize("pending", [False, True])
def test_user_ingress_one_canonical_visual_call_and_no_session_or_input_authority(tmp_path, scene, pending):
    with product(tmp_path, scene, pending=pending) as (service,state,server,client,authority,windows,captures,visual,http):
        before = deepcopy(service._sessions.load("local_owner"))
        file_hash = sha256(service._sessions._file("local_owner").path.read_bytes()).hexdigest()
        p = preview(client,state)
        assert p["ok"] and p["result"]["ready"] and not captures and not http.requests
        r = p["result"]; g = r["observation_guard"]
        assert r["observation_source"] == "EXPLICIT_USER" and g["owner_id"] == service._session_owner_id
        assert g["request_id"].startswith("ca1.observe.user.")
        assert g["expires_at_ms"] - g["created_at_ms"] == OBSERVATION_REQUEST_TTL_MS
        assert "intent" not in service._body_handoff  # No fabricated model OBSERVATION_REQUEST.
        # Repackaging the observation identity as an OC6 guard cannot admit input.
        with pytest.raises(ValueError, match="C2_BODY_INTENT_NOT_ADMITTED"):
            service.with_session_proposal_guard({k:g[k] for k in ("session_id","revision","request_id","user_scope_id")},
                lambda:pytest.fail("observation became action permission"), expected_intent="ACTION_REQUEST")
        body = confirmed_body(r)
        result = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
        assert result["ok"] and result["result"]["ok"], result
        receipt = result["result"]
        assert captures == [1] and len(http.requests) == 1
        assert receipt["visual_context_used"] and receipt["source_frame_id"] and receipt["evidence_created_at_ms"] > 0
        assert receipt["visual_evidence_roles"] == ["bound_window"] and receipt["answer"] == "fake vision answer"
        assert receipt["conversation_request_id"] == g["request_id"] and receipt["observation_source"] == "EXPLICIT_USER"
        assert not receipt["direct_input_authority"] and not receipt["direct_runner_authority"]
        assert service._sessions.load("local_owner") == before
        assert sha256(service._sessions._file("local_owner").path.read_bytes()).hexdigest() == file_hash
        assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)["ok"]  # Consumed, no replay.
        assert captures == [1] and not service.health()["active"]
        assert not client.request(control.CONTROL_INSTALLED_SKILL_INVOKE, {
            "text":"untrusted input", "expected_entry_key":"fixture", "expected_skill":{},
            "conversation_session_guard":g})["ok"]


@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize("failure", ["closed", "rebound", "foreign_lease", "expired", "health", "cancelled",
    "old_request", "session_cas", "owner_restart", "cancel_before_capture", "unknown_frame", "stale_frame", "foreign_frame", "cancel_during_inference"])
def test_user_observation_fail_closed_without_mutating_pending_memory(tmp_path,scene,failure):
    from test_resident_product_r5a_visual_consultation_context import _Payload
    with product(tmp_path, scene) as (service,state,server,client,authority,windows,captures,visual,http):
        p = preview(client,state); assert p["ok"]
        body = confirmed_body(p["result"])
        if failure == "closed": windows.windows.clear()
        elif failure == "rebound": authority.unbind(); authority.bind_selected_hwnd(81)
        elif failure == "foreign_lease": body["window_lease"]["lease_id"] = "foreign.lease"
        elif failure == "expired": service._now_ms = lambda:body["observation_guard"]["expires_at_ms"]+1
        elif failure == "health": server._device_health_admission_provider=lambda **k:{"admitted":False,"reason":"HEALTH_SENSOR_STALE"}
        elif failure == "cancelled":
            assert client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{
                "observation_guard":body["observation_guard"],"confirmed":False,"cancelled":True})["ok"]
        elif failure == "old_request": assert preview(client,state)["ok"]
        elif failure == "session_cas":
            service._sessions.begin("local_owner",state["session_id"],state["revision"],"new.turn","new current message","fixture")
        elif failure == "owner_restart":
            # Process-local tickets are deliberately not restorable after an epoch changes.
            service.close(); service._session_owner_id="ca1.owner.restarted"
        elif failure == "cancel_before_capture":
            def health(**k):
                service.cancel_active(reason="cancel at health admission")
                return {"admitted":True}
            server._device_health_admission_provider=health
        elif failure == "unknown_frame":
            server._host.observe_environment_fresh_with_detached_visual_frame=lambda:(_Payload({"ok":False,"reason":"UNKNOWN"}),None)
        elif failure in {"stale_frame", "foreign_frame"}:
            original_pair=server._host.observe_environment_fresh_with_detached_visual_frame
            def pair():
                observation, detached=original_pair()
                data=observation.to_dict()
                if failure == "stale_frame":data["scene_state"]["fresh"]=False
                else:data["scene_state"]["frame_id"]=999
                return _Payload(data),detached
            server._host.observe_environment_fresh_with_detached_visual_frame=pair
        else:
            original=server._consultation_service._providers.invoke
            def invoke(*a,**kw):
                result=original(*a,**kw)
                service.cancel_active(reason="cancel before late visual result")
                return result
            server._consultation_service._providers.invoke=invoke
        before = deepcopy(service._sessions.load("local_owner"))
        result = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
        assert not result["ok"] or result["result"].get("ok") is not True, result
        assert service._sessions.load("local_owner") == before
        assert not service.health()["active"]
        if failure not in {"unknown_frame", "stale_frame", "foreign_frame", "cancel_during_inference"}:
            assert not captures and not http.requests
        if failure != "cancel_during_inference": assert not http.requests


@pytest.mark.parametrize("scene", SCENES)
def test_user_prohibition_and_intake_shape_cannot_be_bypassed(tmp_path,scene):
    with product(tmp_path,scene,prohibition=True) as (service,state,server,client,authority,windows,captures,visual,http):
        before=deepcopy(state)
        p=preview(client,state)
        assert not p["ok"] and p["result"]["detail"] == "C3_OBSERVATION_BLOCKED_BY_SESSION"
        assert not captures and not http.requests and service._sessions.load("local_owner")==before
    with product(tmp_path/"clean",scene) as (service,state,server,client,authority,windows,captures,visual,http):
        request={"session_id":state["session_id"],"revision":state["revision"]}
        for body in [
            {"user_observation_request":request,"confirmed":True},
            {"user_observation_request":{**request,"model_id":"arbitrary"},"confirmed":False},
            {"user_observation_request":request,"conversation_session_guard":{},"confirmed":False},
            {"observation_guard":{"source":"EXPLICIT_USER","request_id":"invented"},"confirmed":True},
        ]:
            assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)["ok"]
        g=service.request_user_observation(**request)
        assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{
            "conversation_session_guard":g,"confirmed":False})["ok"]
        # Even a valid ticket plus a real lease cannot skip the preview step.
        lease=authority.resolve_role_lease("primary").to_dict()
        assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{
            "observation_guard":g,"confirmed":True,"window_lease":lease})["ok"]
        assert not captures and not http.requests


@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize("close_preview", [False, True])
def test_qt_explicit_button_preview_cancel_confirm_keeps_c2_pending_and_ignores_late_callback(tmp_path,monkeypatch,scene,close_preview):
    from PySide6.QtWidgets import QApplication,QMessageBox
    from PySide6.QtGui import QFont,QFontDatabase
    from automation_studio import resident_conversation_window as ui
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider,"is_available",lambda self:False)
    monkeypatch.setattr(global_hotkeys,"GlobalRuntimeHotkeyManager",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("no hooks")))
    app=QApplication.instance() or QApplication([])
    font=Path("C:/Windows/Fonts/msyh.ttc")
    if font.exists():
        families=QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(font)))
        if families:app.setFont(QFont(families[0],10))
    with product(tmp_path,scene) as (service,state,server,client,authority,windows,captures,visual,http):
        actual_client=control.ResidentLocalControlClient; ops=[]; responses=[]
        class Client:
            def __init__(self,*a,**kw):self.client=actual_client(tmp_path/"control",timeout_s=12)
            def request(self,op,payload=None):
                ops.append((op,deepcopy(payload)))
                if op in {control.CONTROL_KOYORI_CHAT_HEALTH,control.CONTROL_KOYORI_CHAT_SESSION_OPEN,
                    control.CONTROL_KOYORI_CHAT_SESSION_HISTORY,control.CONTROL_KOYORI_CHAT_OBSERVE,
                    control.CONTROL_KOYORI_CHAT_CANCEL,control.CONTROL_CONSULTATION_CANCEL}:
                    r=self.client.request(op,payload)
                    if op==control.CONTROL_KOYORI_CHAT_OBSERVE:responses.append(r)
                    return r
                assert op not in {control.CONTROL_KOYORI_CHAT,control.CONTROL_KOYORI_CHAT_SESSION_DECIDE,
                    control.CONTROL_INSTALLED_SKILL_PREVIEW,control.CONTROL_INSTALLED_SKILL_INVOKE}
                return {"ok":True,"result":{}}
        monkeypatch.setattr(ui,"ResidentLocalControlClient",Client)
        def drive(app):
            v=inspect.currentframe().f_back.f_locals
            def idle():
                end=time.monotonic()+12
                while (v["busy"]["value"] or not v["session_state"]["ready"]) and time.monotonic()<end:
                    app.processEvents();time.sleep(.002)
                assert not v["busy"]["value"] and v["session_state"]["ready"]
            idle(); before=deepcopy(service._sessions.load("local_owner"))
            assert v["session_state"]["semantic_proposal"]
            assert not v["consultation_mode"].isChecked() and v["observe_bound_window"].isEnabled()
            v["input_box"].setPlainText("unsent private draft stays untouched")
            v["observe_bound_window"].click();idle()
            assert not captures and not http.requests and scene[0] in v["installed_skill_action_label"].text()
            assert "主动点击" in v["installed_skill_action_label"].text()
            v["window"].grab().save(str(tmp_path/("explicit_preview_"+str(scene[1][0])+".png")))
            if close_preview:
                v["window"].close();return 0
            old_response=deepcopy(responses[-1]);old_guard=old_response["result"]["observation_guard"]
            monkeypatch.setattr(QMessageBox,"question",lambda *a,**kw:QMessageBox.No)
            v["installed_skill_execute"].click();idle()
            end=time.monotonic()+3
            while service._body_handoff and time.monotonic()<end:app.processEvents();time.sleep(.002)
            assert not captures and service._sessions.load("local_owner")==before
            v["observe_bound_window"].click();idle()
            new_pending=deepcopy(v["installed_skill_state"]["pending"])
            assert new_pending["observation_guard"]["request_id"] != old_guard["request_id"]
            v["completed"]({"ok":True,"response":old_response,"mode":"observation_preview",
                "generation":v["current_request"]["generation"]})
            assert not v["installed_skill_action_frame"].isVisible() and not captures
            v["observe_bound_window"].click();idle()
            monkeypatch.setattr(QMessageBox,"question",lambda *a,**kw:QMessageBox.Yes)
            v["installed_skill_execute"].click();idle()
            assert captures==[1] and len(http.requests)==1
            assert "fake vision answer" in v["transcript"].toPlainText() and "帧 1" in v["transcript"].toPlainText()
            assert v["input_box"].toPlainText()=="unsent private draft stays untouched"
            assert service._sessions.load("local_owner")==before and v["session_state"]["semantic_proposal"]
            assert v["session_state"]["revision"]==state["revision"]
            v["window"].grab().save(str(tmp_path/("explicit_"+str(scene[1][0])+".png")))
            # A cancelled generation must not leave its old confirmation visible
            # when a delayed result arrives, even if that result says success.
            v["observe_bound_window"].click();idle()
            client.request(control.CONTROL_KOYORI_CHAT_CANCEL,{"reason":"isolated late-callback cancellation"})
            v["current_request"]["generation"]+=1
            v["current_request"].update(mode="observation_result",cancel_requested=True)
            v["set_busy"](True)
            v["completed"]({"mode":"observation_result","generation":v["current_request"]["generation"],
                            "ok":True,"response":{"ok":True,"result":{"ok":True}}})
            assert not v["installed_skill_state"]["pending"] and not v["installed_skill_action_frame"].isVisible()
            assert "后续结果未被采用" in v["execution_fact"].text() and captures==[1]
            v["window"].close();return 0
        monkeypatch.setattr(QApplication,"exec",drive)
        assert ui.run_window(ui._parser().parse_args([]),tmp_path/"ui")==0
        assert service._body_handoff is None and not service.health()["active"]
        assert service._sessions.load("local_owner")==state
        if close_preview:
            assert not captures and not http.requests
