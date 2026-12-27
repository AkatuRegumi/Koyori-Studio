"""Two rendered test-window contents, real crop/PNG/Worker/HTTP/Owner, no GPU/capture proof."""
import base64
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import io
import inspect
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from automation_studio import resident_local_control as control
from automation_studio.resident_conversation_window import _read_visual_diagnostic_png
from automation_studio.services.window_service import RectInfo
from test_conversation_explicit_observation import product, confirmed_body
from test_conversation_body_handoff import SCENES
from test_resident_product_r5a_visual_consultation_context import _Detached, _Payload

TEXTS = ["WINDOW ALPHA\n今天的样本是树林。\n篮子里有九枚纽扣。\n标记：R82Z",
         "WINDOW BETA\n这是一张旅行便笺。\n下周整理四本画册。\n标记：T6NP"]


def packed(image):
    from PySide6.QtGui import QImage
    image=image.convertToFormat(QImage.Format_RGB888)
    raw=bytes(image.constBits())
    return b"".join(raw[y*image.bytesPerLine():y*image.bytesPerLine()+image.width()*3] for y in range(image.height()))


def screen(index):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QImage,QPainter,QColor,QFont,QFontDatabase
    app=QApplication.instance() or QApplication([])
    font=QFont("Microsoft YaHei",22)
    path=Path("C:/Windows/Fonts/msyh.ttc")
    if path.exists():
        families=QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(path)))
        if families:font=QFont(families[0],22)
    app.setFont(QFont(font.family(),10))
    image=QImage(899,501,QImage.Format_RGB888);image.fill(QColor("magenta"))
    painter=QPainter(image);painter.fillRect(37,53,721,361,QColor("white"));painter.setFont(font)
    painter.setPen(QColor("black"))
    for n,line in enumerate(TEXTS[index].splitlines()):painter.drawText(55,105+n*55,line)
    painter.end()
    return image, image.copy(37,53,721,361)


def install_screen(server,authority,windows,captures,index):
    image,expected=screen(index)
    left,top=(-121,83) if index==0 else (52,-90)
    windows.windows[0]=replace(windows.windows[0],rect=RectInfo(left,top,left+899,top+501),
        client_rect=RectInfo(left+37,top+53,left+758,top+414))
    authority.bind_selected_hwnd(81)
    def pair():
        captures.append(len(captures)+1)
        manifest={"frame_id":captures[-1],"coordinate_space":"screen","pixel_format":"rgb8",
            "content_size":[899,501],"capture_region":[left,top,899,501],"byte_size":899*501*3}
        return _Payload({"ok":True,"scene_state":{"fresh":True,"frame_id":captures[-1],
            "coordinate_space":"screen","perception":{"frame_manifest":manifest}}}),_Detached(packed(image),manifest)
    server._host.observe_environment_fresh_with_detached_visual_frame=pair
    return expected


@pytest.mark.parametrize("index", [0,1])
@pytest.mark.parametrize("diagnose", [False,True])
def test_exact_crop_pixels_survive_png_and_actual_http_images_field(tmp_path,monkeypatch,index,diagnose):
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from PySide6.QtGui import QImage
    with product(tmp_path,SCENES[index]) as (service,state,server,client,authority,windows,captures,visual,http):
        expected=install_screen(server,authority,windows,captures,index)
        before=deepcopy(service._sessions.load("local_owner"))
        p=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{"user_observation_request":{
            "session_id":state["session_id"],"revision":state["revision"],"diagnose_visual_input":diagnose},"confirmed":False})
        assert p["ok"] and not captures and not http.requests
        result=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,confirmed_body(p["result"]))
        assert result["ok"] and result["result"]["ok"],result
        r=result["result"]
        assert captures==[1] and len(http.requests)==1 and service._sessions.load("local_owner")==before
        body=http.requests[0]
        assert body["messages"][-1]["role"]=="user" and len(body["messages"][-1]["images"])==1
        assert all(line not in json.dumps([m["content"] for m in body["messages"]],ensure_ascii=False)
                   for line in TEXTS[index].splitlines())  # Never inject expected visible text into the prompt.
        sent=base64.b64decode(body["messages"][-1]["images"][0],validate=True)
        decoded=QImage.fromData(sent,"PNG")
        assert (decoded.width(),decoded.height())==(721,361) and packed(decoded)==packed(expected)
        expected.save(str(tmp_path/("rendered_model_input_"+str(index)+".png")))
        if diagnose:
            d=r["visual_input_diagnostic"]
            assert d["worker"]["verified"] and d["worker"]["http_call_count"]==1
            assert d["worker"]["images"][0]["png_sha256"]==sha256(sent).hexdigest()==d["artifact_sha256"]
            assert d["source_region_screen"]==dict(p["result"]["window_lease"]["client_rect"])
            assert _read_visual_diagnostic_png(tmp_path,d)==sent
            metadata=server._consultation_service.health()["last"]["visual_input_diagnostic"]
            assert "artifact" not in metadata and str(tmp_path) not in json.dumps(metadata)
            assert TEXTS[index] not in json.dumps(metadata,ensure_ascii=False)
            altered=deepcopy(d);altered["worker"]["images"][0]["sent_png_sha256"]="0"*64
            with pytest.raises(ValueError,match="IMAGE_MISMATCH"):_read_visual_diagnostic_png(tmp_path,altered)
            altered=deepcopy(d);altered["artifact"]["expires_at_ms"]=1
            with pytest.raises(ValueError,match="EXPIRED"):_read_visual_diagnostic_png(tmp_path,altered)
            altered=deepcopy(d);altered["artifact"]["path"]=str(tmp_path/"private_desktop.png")
            with pytest.raises((ValueError,OSError)):_read_visual_diagnostic_png(tmp_path,altered)
        else:
            assert "visual_input_diagnostic" not in r and "visual_input_diagnostic" not in server._consultation_service.health()["last"]


def test_worker_rechecks_exact_image_identity_before_http(tmp_path,monkeypatch):
    from provider_workers import ollama_resident_consultation_worker as worker
    from automation_studio.resident_visual_context import encode_rgb_png
    old=encode_rgb_png(20,20,bytes((1,2,3))*400)
    path=tmp_path/"image.png";path.write_bytes(encode_rgb_png(20,20,bytes((4,5,6))*400))
    envelope={"schema":worker.WORKER_REQUEST_SCHEMA,"provider_id":"test","model_id":"vision.test",
        "request":{"request_id":"probe","user_text":"describe visible content","visual_context_used":True},
        "settings":{},"authority":{},"visual_artifact":{"path":str(path),"sha256":sha256(old).hexdigest(),
            "byte_size":len(old),"width":20,"height":20}}
    monkeypatch.setattr(worker.sys,"stdin",SimpleNamespace(buffer=io.BytesIO(json.dumps(envelope).encode())))
    emitted=[];monkeypatch.setattr(worker,"_emit",emitted.append)
    monkeypatch.setattr(worker,"_post",lambda *a,**k:pytest.fail("mutated image must never be posted"))
    assert worker.main()==0 and not emitted[0]["ok"]
    assert "IMAGE_IDENTITY_MISMATCH" in emitted[0]["detail"]


def test_diagnostic_cannot_be_enabled_after_preview_or_by_chat_model(tmp_path):
    with product(tmp_path,SCENES[0]) as (service,state,server,client,authority,windows,captures,visual,http):
        p=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{"user_observation_request":{
            "session_id":state["session_id"],"revision":state["revision"]},"confirmed":False})
        body=confirmed_body(p["result"]);body["observation_guard"]["diagnose_visual_input"]=True
        assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)["ok"]
        assert not client.request(control.CONTROL_CONSULT,{"user_text":"read a window","diagnose_visual_input":True})["ok"]
        assert not captures and not http.requests


@pytest.mark.parametrize("mismatch", ["request", "model", "image_count", "image_hash"])
def test_invalid_worker_trace_is_a_protocol_failure_not_verified_evidence(tmp_path, monkeypatch, mismatch):
    with product(tmp_path, SCENES[0]) as (service, state, server, client, authority, windows, captures, visual, http):
        host = server._consultation_service._providers
        parse = host._parse_result
        def altered_trace(*args, **kwargs):
            result = parse(*args, **kwargs)
            trace = json.loads(result["detail"])
            if mismatch == "request": trace["request_id"] = "another.request"
            elif mismatch == "model": trace["response_model"] = "another.model"
            elif mismatch == "image_count": trace["image_count"] = 0
            else: trace["images"][0]["sent_png_sha256"] = "0" * 64
            result["detail"] = json.dumps(trace)
            return result
        monkeypatch.setattr(host, "_parse_result", altered_trace)
        before = deepcopy(service._sessions.load("local_owner"))
        preview = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, {"user_observation_request": {
            "session_id": state["session_id"], "revision": state["revision"], "diagnose_visual_input": True,
        }, "confirmed": False})
        result = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, confirmed_body(preview["result"]))
        assert not result["ok"] or not result["result"].get("ok")
        assert host.health()["protocol_failure_count"] == 1 and host.health()["completed_count"] == 0
        assert "visual_input_diagnostic" not in server._consultation_service.health()["last"]
        assert service._sessions.load("local_owner") == before


@pytest.mark.parametrize("index",[0,1])
def test_qt_diagnostic_is_one_shot_and_displays_only_the_transmitted_test_crop(tmp_path,monkeypatch,index):
    from PySide6.QtWidgets import QApplication,QMessageBox
    from automation_studio import resident_conversation_window as ui
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider,"is_available",lambda self:False)
    monkeypatch.setattr(global_hotkeys,"GlobalRuntimeHotkeyManager",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("no hooks")))
    app=QApplication.instance() or QApplication([])
    with product(tmp_path,SCENES[index]) as (service,state,server,client,authority,windows,captures,visual,http):
        install_screen(server,authority,windows,captures,index)
        actual=control.ResidentLocalControlClient
        class Client:
            def __init__(self,*a,**kw):self.client=actual(tmp_path/"control",timeout_s=12)
            def request(self,op,payload=None):
                if op in {control.CONTROL_KOYORI_CHAT_HEALTH,control.CONTROL_KOYORI_CHAT_SESSION_OPEN,
                    control.CONTROL_KOYORI_CHAT_SESSION_HISTORY,control.CONTROL_KOYORI_CHAT_OBSERVE,
                    control.CONTROL_KOYORI_CHAT_CANCEL,control.CONTROL_CONSULTATION_CANCEL}:
                    return self.client.request(op,payload)
                assert op != control.CONTROL_KOYORI_CHAT
                return {"ok":True,"result":{}}
        monkeypatch.setattr(ui,"ResidentLocalControlClient",Client)
        monkeypatch.setattr(QMessageBox,"question",lambda *a,**kw:QMessageBox.Yes)
        def drive(app):
            v=inspect.currentframe().f_back.f_locals
            def idle():
                end=time.monotonic()+12
                while (v['busy']['value'] or not v['session_state']['ready']) and time.monotonic()<end:
                    app.processEvents();time.sleep(.002)
                assert not v['busy']['value'] and v['session_state']['ready']
            idle();before=deepcopy(service._sessions.load('local_owner'))
            assert v['visual_diagnostic'].isEnabled()
            v['visual_diagnostic'].setChecked(True);v['observe_bound_window'].click();idle()
            assert not v['visual_diagnostic'].isChecked() and not captures
            assert v['installed_skill_state']['pending']['observation_guard']['diagnose_visual_input'] is True
            v['installed_skill_execute'].click();idle()
            assert captures==[1] and len(v['diagnostic_windows'])==1
            dialog=v['diagnostic_windows'][0];assert dialog.isVisible()
            dialog.grab().save(str(tmp_path/('diagnostic_dialog_'+str(index)+'.png')))
            assert 'artifact' not in v['conversation_trace']['visual_input_diagnostic']
            dialog.close();app.processEvents();assert not v['diagnostic_windows']
            v['observe_bound_window'].click();idle()
            assert 'diagnose_visual_input' not in v['installed_skill_state']['pending']['observation_guard']
            v['installed_skill_execute'].click();idle()
            assert captures==[1,2] and len(http.requests)==2 and not v['diagnostic_windows']
            assert service._sessions.load('local_owner')==before
            v['window'].close();return 0
        import time
        monkeypatch.setattr(QApplication,'exec',drive)
        assert ui.run_window(ui._parser().parse_args([]),tmp_path)==0
