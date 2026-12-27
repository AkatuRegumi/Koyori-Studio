"""Real bad-candidate shapes, scripted replies and explicit human UI decisions.

These are contract regressions, never a real Gemma semantic acceptance claim.
"""
from copy import deepcopy
import inspect
import json
from pathlib import Path
import time

import pytest

from automation_studio.conversation_session import ConversationSessionRepository, ConversationSessionError
from test_conversation_product_model_selection import connected_service, local_models
from test_conversation_session_product import attach
from test_conversation_session_c2 import candidate, wire_context
from test_conversation_semantic_contract_convergence import semantic,create,user_item,replace,withdraw
from test_conversation_resident_self_context import bundle,owner_server,NOW

SCENES = [
    ("piano","Wednesday piano 20 minutes","Thursday piano 20 minutes","photos","Saturday three photos"),
    ("exercise","Monday walking 15 minutes","Friday walking 15 minutes","garden","Sunday water four plants"),
]
CAPTURE = json.loads((Path(__file__).parent / "fixtures/conversation_c2_gemma_long_fidelity_failure.json").read_text())


def decide(service, receipt, confirmed):
    p = receipt["semantic_proposal"]
    return service.session_decide(session_id=receipt["session_id"],expected_revision=receipt["revision"],
        request_id=p["request_id"],proposal_ref=p["ref"],confirmed=confirmed)


@pytest.mark.parametrize("scene",SCENES)
def test_normal_qt_two_plans_bad_recaps_wrong_targets_review_restart_and_inventory(tmp_path,monkeypatch,scene):
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from PySide6.QtWidgets import QApplication,QMessageBox
    from PySide6.QtGui import QFont,QFontDatabase
    from automation_studio import resident_conversation_window as ui,resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider,"is_available",lambda self:False)
    monkeypatch.setattr(QMessageBox,"question",lambda *a,**k:QMessageBox.No)
    monkeypatch.setattr(global_hotkeys,"GlobalRuntimeHotkeyManager",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("no hooks")))
    app = QApplication.instance() or QApplication([])
    font_path=Path("C:/Windows/Fonts/msyh.ttc")
    if font_path.exists():
        families=QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(font_path)))
        if families: app.setFont(QFont(families[0],10))
    a,old,new,b,second = scene
    calls=[]
    def respond(body):
        if body["format"]["properties"]["schema"]["enum"][0]!="typed_conversation_session_response_v0_1": return candidate(body)
        c=wire_context(body)["conversation_session"]
        n=len(calls);calls.append(c)
        rows=c["interpretations"]
        ta=next((t for t in c["topics"] if t["title"]==a),None)
        tb=next((t for t in c["topics"] if t["title"]==b),None)
        if n==0: p=semantic(create(a,user_item(old,"PLAN")))
        elif n==1: p=semantic(create(b,user_item(second,"PLAN")))
        elif n==2:
            # Actual turn 32 CREATE during recap, with text redacted/rebound.
            action=deepcopy(CAPTURE["events"]["32"]["candidate"]["changes"][0])
            action.update(title=a,items=[user_item(old,"PLAN")]);p=semantic(action)
        elif n==3: p=semantic(replace(next(i for i in rows if i["topic_id"]==ta["topic_id"]),new))
        elif n in (4,6):
            # Actual turn 36/37 withdrawal shape. Model selects the valid but
            # semantically wrong A target for a question/cancellation of B.
            record=CAPTURE["events"]["36" if n==6 else "37"]["candidate"]["changes"][0]
            p=semantic({"operation":record["operation"],"target_ref":ta["target_ref"]})
        elif n==7: p=semantic(withdraw(tb))
        else: p=semantic()
        assert all(t["status"]=="OPEN" and "source_quote" not in t for t in c["topics"])
        assert all("content" not in t and "source_quote" not in t for t in c["withdrawn_topics"])
        assert all("source_quote" not in i for i in rows)
        assert all(m["content"].startswith("[Historical assistant utterance") for m in body["messages"][1:-1] if m["role"]=="assistant")
        if n==8:
            assert all(i["content"]!=second for i in rows)
        return candidate(body,p,answer="Model says it is already saved or cancelled (unverified)",clarification=n==5,
                         intent="UNCERTAIN" if n==5 else "DISCUSSION")
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);s=attach(service,tmp_path)
        repo=service._sessions
        def seed_turn(text,actions):
            current=repo.load("local_owner");rid="seed."+str(current["sequence"]+1)
            p=repo.begin("local_owner",current["session_id"],current["revision"],rid,text,service._session_owner_id)
            return repo.finish("local_owner",p["session_id"],p["revision"],rid,status="SUCCEEDED",answer="seed",update=semantic(*actions))
        seed=seed_turn("old discussed plan",[create("retired",user_item("OLD_WITHDRAWN_QUOTE","PLAN"))])
        old_topic=repo.project(seed)["context"]["topics"][0]
        seed=seed_turn("cancel old plan",[withdraw(old_topic)])
        for n in range(5): seed=seed_turn("past chat",[])
        original_id=seed["session_id"]
        actual_client=control.ResidentLocalControlClient
        for phase in range(2):
            if phase:
                service.close();service,_=connected_service(tmp_path,base)
                service._sessions=ConversationSessionRepository(tmp_path/"sessions")
            service._now_ms=lambda:NOW
            server=owner_server(tmp_path/"control",bundle(),service);server.start()
            service._self_state_supplier=server.conversation_self_context
            class Client:
                def __init__(self,*args,**kwargs): self.client=actual_client(tmp_path/"control",timeout_s=5)
                def request(self,operation,payload=None):
                    if operation in {control.CONTROL_KOYORI_CHAT,control.CONTROL_KOYORI_CHAT_HEALTH,control.CONTROL_KOYORI_CHAT_SESSION_OPEN,
                                     control.CONTROL_KOYORI_CHAT_SESSION_HISTORY,control.CONTROL_KOYORI_CHAT_SESSION_DECIDE}:
                        return self.client.request(operation,payload)
                    return {"ok":True,"result":{}}
            monkeypatch.setattr(ui,"ResidentLocalControlClient",Client)
            def drive(app):
                v=inspect.currentframe().f_back.f_locals
                def idle():
                    end=time.monotonic()+8
                    while (v["busy"]["value"] or not v["session_state"]["ready"]) and time.monotonic()<end:
                        app.processEvents();time.sleep(.002)
                    assert not v["busy"]["value"] and v["session_state"]["ready"]
                def send(text): v["input_box"].setPlainText(text);v["submit"]();idle()
                def choice(accept):
                    v["semantic_accept" if accept else "semantic_decline"].click();idle()
                def state(): return service._sessions.load("local_owner")
                idle();assert v["session_state"]["session_id"]==original_id
                if phase==0:
                    send("make first agreement, discussion only")
                    assert v["semantic_review"].isVisible() and "UNCHANGED" in v["session_label"].text()
                    v["window"].grab().save(str(tmp_path/"fidelity_review_qt.png"))
                    assert not any(i["status"]!="WITHDRAWN" for i in state()["items"])
                    assert "等待确认" in v["transcript"].toPlainText()
                    choice(True);assert old in v["session_facts"].toPlainText()
                    send("make separate second agreement");choice(True)
                    confirmed=deepcopy(state()["items"])
                    send("recap both agreements")
                    assert state()["items"]==confirmed and len(state()["topics"])==3
                    choice(False);assert state()["items"]==confirmed
                    send("change only the first agreement's time")
                    assert state()["items"]==confirmed
                    assert old in v["review_text"].toPlainText() and new in v["review_text"].toPlainText()
                    choice(True)
                    assert next(i for i in state()["items"] if i["content"]==second)==next(i for i in confirmed if i["content"]==second)
                    confirmed=deepcopy(state()["items"])
                    send("what arrangements are active?");assert state()["items"]==confirmed;choice(False)
                    send("change that one?")
                    assert not v["semantic_review"].isVisible() and state()["items"]==confirmed
                    send("cancel only the second agreement, keep first")
                    assert state()["items"]==confirmed and v["semantic_review"].isVisible()
                    proposal=v["session_state"]["semantic_proposal"]
                    assert new not in [i["content"] for i in proposal["after"]] and second in [i["content"] for i in proposal["after"]]
                    # Leave the wrong proposal unaccepted across window/Owner restart.
                else:
                    assert v["semantic_review"].isVisible()
                    choice(False)
                    stable=deepcopy(state()["items"])
                    service.select_model(provider_id="provider.ollama.local",model_id="chat.beta:2",confirmed=True)
                    assert state()["items"]==stable
                    send("cancel the explicitly identified second agreement")
                    assert second in v["review_text"].toPlainText();choice(True)
                    assert new in v["session_facts"].toPlainText() and second not in v["session_facts"].toPlainText()
                    stable=deepcopy(state()["items"])
                    send("which agreement remains?")
                    assert not v["semantic_review"].isVisible() and state()["items"]==stable
                    assert "OLD_WITHDRAWN_QUOTE" not in json.dumps(calls[-1])
                    assert state()["session_id"]==original_id
                v["window"].close();return 0
            monkeypatch.setattr(QApplication,"exec",drive)
            try: assert ui.run_window(ui._parser().parse_args([]),tmp_path/"ui")==0
            finally: server.close()
        assert len(http.requests)==10  # nine explicit turns plus one switch probe
        assert all(not service.session_open()[k] for k in ("execution_authority","automatic_long_term_memory"))
        service.close()


@pytest.mark.parametrize("decision",[True,False])
def test_pending_proposal_cas_supersession_replay_and_no_input(tmp_path,decision):
    def respond(body): return candidate(body,semantic(create("new",user_item("plan","PLAN"))))
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);s=attach(service,tmp_path)
        reply=service.chat(user_text="new agreement",session_id=s["session_id"],expected_revision=s["revision"]).to_dict()
        receipt=reply["session"];before=service._sessions.load("local_owner")
        assert receipt["semantic_proposal"] and not reply["semantic_update_applied"]
        assert reply["semantic_confirmation_pending"] and not reply["session_update_saved"]
        with pytest.raises(ConversationSessionError,match="EXPLICIT_SEMANTIC_DECISION_REQUIRED"):
            p=receipt["semantic_proposal"]
            service.session_decide(session_id=s["session_id"],expected_revision=receipt["revision"],
                request_id=p["request_id"],proposal_ref=p["ref"],confirmed="true")
        assert service._sessions.load("local_owner")==before
        from automation_studio.resident_conversational_activation import conversation_skill_search_text
        assert not conversation_skill_search_text(reply)
        newer=service.chat(user_text="another message supersedes the old review",session_id=s["session_id"],expected_revision=receipt["revision"])
        current=service._sessions.load("local_owner")
        with pytest.raises(ConversationSessionError,match="SEMANTIC_PROPOSAL_STALE"):
            old=receipt["semantic_proposal"]
            service.session_decide(session_id=s["session_id"],expected_revision=newer.session["revision"],
                request_id=old["request_id"],proposal_ref=old["ref"],confirmed=decision)
        with pytest.raises(ConversationSessionError,match="REVISION_CONFLICT"):
            decide(service,receipt,decision)
        assert service._sessions.load("local_owner")==current
        decided=decide(service,newer.session,decision)
        after=service._sessions.load("local_owner")
        with pytest.raises(ConversationSessionError,match="REVISION_CONFLICT"):
            decide(service,newer.session,decision)
        assert service._sessions.load("local_owner")==after
        assert bool(after["items"])==decision
        assert after["events"][-1]["semantic_decision"]["confirmed"]==decision
        assert not decided["execution_authority"] and len(http.requests)==2
        service.close()


@pytest.mark.parametrize("scene",SCENES)
def test_similar_topics_have_distinct_review_labels_and_no_latest_target_fallback(tmp_path,scene):
    _,old,new,_,second=scene
    calls=[]
    def respond(body):
        c=wire_context(body)["conversation_session"];n=len(calls);calls.append(c)
        p=semantic() if n==0 else semantic(replace(c["interpretations"][0 if n==1 else 1],new))
        return candidate(body,p,answer="which one?" if n==0 else "proposal",clarification=n==0)
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);s=attach(service,tmp_path);repo=service._sessions
        for n,content in enumerate((old,second)):
            state=repo.load("local_owner");rid="seed."+str(n)
            p=repo.begin("local_owner",state["session_id"],state["revision"],rid,"distinct agreement","fixture")
            state=repo.finish("local_owner",state["session_id"],p["revision"],rid,status="SUCCEEDED",answer="seed",
                update=semantic(create("same title",user_item(content,"PLAN"))))
        before=deepcopy(state["items"])
        ask=service.chat(user_text="change that one?",session_id=s["session_id"],expected_revision=state["revision"])
        assert ask.requires_clarification and not ask.session["semantic_proposal"] and repo.load("local_owner")["items"]==before
        wrong=service.chat(user_text="change the second one only",session_id=s["session_id"],expected_revision=ask.session["revision"])
        proposal=wrong.session["semantic_proposal"]
        assert proposal["effects"][0]["topic_number"]==1
        rejected=decide(service,wrong.session,False)
        assert repo.load("local_owner")["items"]==before
        correct=service.chat(user_text="explicitly the second numbered arrangement",session_id=s["session_id"],expected_revision=rejected["revision"])
        assert correct.session["semantic_proposal"]["effects"][0]["topic_number"]==2
        decide(service,correct.session,True)
        saved=repo.load("local_owner")
        assert saved["items"][0]==before[0] and saved["items"][1]["version"]==2 and saved["items"][1]["content"]==new
        assert len(http.requests)==3
        service.close()


def test_two_explicit_confirmation_writes_still_race_under_real_atomic_cas(tmp_path,monkeypatch):
    import threading
    repo=ConversationSessionRepository(tmp_path)
    s=repo.open("owner",owner_id="fixture")
    p=repo.begin("owner",s["session_id"],s["revision"],"request","plan","fixture")
    s=repo.finish("owner",s["session_id"],p["revision"],"request",status="SUCCEEDED",answer="proposal",
        update=semantic(create("topic",user_item("plan","PLAN"))),propose_only=True)
    before=deepcopy(s);ref=s["events"][-1]["semantic_proposal"]["ref"]
    barrier=threading.Barrier(2);load=repo.load;results=[]
    def synchronized(scope):
        state=load(scope)
        if threading.current_thread().name.startswith("confirm."): barrier.wait(4)
        return state
    monkeypatch.setattr(repo,"load",synchronized)
    def confirm():
        try:
            repo.resolve_proposal("owner",s["session_id"],s["revision"],"request",ref,confirmed=True)
            results.append("applied")
        except ConversationSessionError as exc: results.append(str(exc))
    threads=[threading.Thread(target=confirm,name=f"confirm.{n}") for n in range(2)]
    for thread in threads: thread.start()
    for thread in threads: thread.join(6)
    assert all(not thread.is_alive() for thread in threads)
    assert results.count("applied")==1 and results.count("C2_SESSION_REVISION_CONFLICT")==1
    saved=load("owner")
    assert len(saved["items"])==1 and saved["revision"]==before["revision"]+1
    assert saved["events"][-1]["semantic_receipt"]["status"]=="APPLIED"


def test_new_window_refuses_old_auto_commit_owner_without_a_model_call(tmp_path,monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from PySide6.QtWidgets import QApplication
    from automation_studio import resident_conversation_window as ui,resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider,"is_available",lambda self:False)
    monkeypatch.setattr(global_hotkeys,"GlobalRuntimeHotkeyManager",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("no hooks")))
    app=QApplication.instance() or QApplication([])
    with local_models() as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path)
        server=owner_server(tmp_path/"control",bundle(),service);server.start()
        actual_client=control.ResidentLocalControlClient
        class Client:
            def __init__(self,*a,**k): self.client=actual_client(tmp_path/"control",timeout_s=5)
            def request(self,operation,payload=None):
                if operation==control.CONTROL_KOYORI_CHAT_HEALTH:
                    value=self.client.request(operation,payload)
                    value["result"].pop("conversation_semantic_admission")
                    return value
                if operation==control.CONTROL_KOYORI_CHAT: raise AssertionError("old owner must not receive chat")
                return {"ok":True,"result":{}}
        monkeypatch.setattr(ui,"ResidentLocalControlClient",Client)
        def drive(app):
            v=inspect.currentframe().f_back.f_locals
            end=time.monotonic()+5
            while not v["session_state"]["supported"] and time.monotonic()<end:
                app.processEvents();time.sleep(.002)
            assert not v["send"].isEnabled() and not v["session_state"]["ready"]
            assert "重启" in v["session_label"].text()
            assert not http.requests
            v["window"].close();return 0
        monkeypatch.setattr(QApplication,"exec",drive)
        try: assert ui.run_window(ui._parser().parse_args([]),tmp_path/"ui")==0
        finally: server.close();service.close()


@pytest.mark.parametrize("scene",SCENES)
def test_qt_ambiguous_hypothetical_recaps_declined_and_stale_decisions(tmp_path,monkeypatch,scene):
    """Even a plausible, legal but wrong model target cannot bypass review."""
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from PySide6.QtWidgets import QApplication
    from automation_studio import resident_conversation_window as ui,resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider,"is_available",lambda self:False)
    monkeypatch.setattr(global_hotkeys,"GlobalRuntimeHotkeyManager",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("no hooks")))
    app=QApplication.instance() or QApplication([])
    _,old,new,_,second=scene
    calls=[];decisions=[]
    def respond(body):
        c=wire_context(body)["conversation_session"];n=len(calls);calls.append(c)
        if n in (0,1,2): p=semantic(replace(c["interpretations"][0],new))
        elif n==3: p=semantic(withdraw(c["topics"][0]))
        elif n in (4,6): p=semantic(create("unrequested duplicate",user_item(old,"PLAN")))
        else: p=semantic()
        return candidate(body,p,answer="Already changed (model assertion, not an Owner fact)")
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);repo=service._sessions
        # Similar targets stay identifiable among seven saved plans, without a latest-target guess.
        for n,content in enumerate((old,second,*(f"untouched prior arrangement {i}" for i in range(5)))):
            s=repo.load("local_owner");rid=f"seed.{n}"
            p=repo.begin("local_owner",s["session_id"],s["revision"],rid,"distinct agreement","fixture")
            repo.finish("local_owner",s["session_id"],p["revision"],rid,status="SUCCEEDED",answer="old incorrect assistant claim",
                        update=semantic(create("same title" if n<2 else f"prior {n}",user_item(content,"PLAN"))))
        before=deepcopy(repo.load("local_owner")["items"])
        service._now_ms=lambda:NOW
        server=owner_server(tmp_path/"control",bundle(),service);server.start()
        service._self_state_supplier=server.conversation_self_context
        actual_client=control.ResidentLocalControlClient
        class Client:
            def __init__(self,*a,**k): self.client=actual_client(tmp_path/"control",timeout_s=5)
            def request(self,operation,payload=None):
                if operation==control.CONTROL_KOYORI_CHAT_SESSION_DECIDE: decisions.append(deepcopy(payload))
                if operation in {control.CONTROL_KOYORI_CHAT,control.CONTROL_KOYORI_CHAT_HEALTH,
                                 control.CONTROL_KOYORI_CHAT_SESSION_OPEN,control.CONTROL_KOYORI_CHAT_SESSION_HISTORY,
                                 control.CONTROL_KOYORI_CHAT_SESSION_DECIDE}:
                    return self.client.request(operation,payload)
                return {"ok":True,"result":{}}
        monkeypatch.setattr(ui,"ResidentLocalControlClient",Client)
        def drive(app):
            v=inspect.currentframe().f_back.f_locals
            def idle(*,ready=True):
                end=time.monotonic()+8
                while (v["busy"]["value"] or (ready and not v["session_state"]["ready"])) and time.monotonic()<end:
                    app.processEvents();time.sleep(.002)
                assert not v["busy"]["value"]
                assert v["session_state"]["ready"] is ready
            def send(text): v["input_box"].setPlainText(text);v["submit"]();idle()
            def unchanged(): assert repo.load("local_owner")["items"]==before
            idle()
            for text in ("change that one; the target is ambiguous",
                         "what if it were tomorrow? I have not decided",
                         "only recap both plans; save nothing",
                         "cancel the second plan, keep the first"):
                send(text);unchanged()
                assert v["semantic_review"].isVisible()
                proposal=deepcopy(v["session_state"]["semantic_proposal"])
                assert proposal["effects"][0]["topic_number"]==1
                assert "安排 1" in v["review_text"].toPlainText() and "安排 2" in v["review_text"].toPlainText()
                v["semantic_decline"].click();idle();unchanged()
                assert decisions[-1]["proposal_ref"]==proposal["ref"] and decisions[-1]["confirmed"] is False
                assert "UNCHANGED" in v["session_label"].text() and "未采纳" in v["transcript"].toPlainText()
            send("recap again")
            obsolete=deepcopy(v["session_state"]["semantic_proposal"])
            send("ordinary chat supersedes the old proposal")
            unchanged();assert not v["semantic_review"].isVisible()
            assert repo.load("local_owner")["events"][-2]["semantic_decision"]["reason"]=="SUPERSEDED"
            # A real competing Owner decision advances CAS while this window still has the old preview.
            send("recap without creating anything")
            pending=service.session_open();decide(service,pending,False)
            unchanged();count=len(decisions)
            v["semantic_accept"].click();v["semantic_accept"].click();idle(ready=False)
            assert len(decisions)==count+1  # busy UI prevents the second click reaching IPC
            assert "C2_SESSION_REVISION_CONFLICT" in v["session_label"].text() and "未提交" in v["session_label"].text()
            assert not v["semantic_accept"].isEnabled() and not v["semantic_decline"].isEnabled()
            unchanged()
            v["session_refresh"].click();idle();unchanged()
            assert not v["semantic_review"].isVisible()
            with pytest.raises(ConversationSessionError,match="SEMANTIC_PROPOSAL_STALE"):
                latest=service.session_open()
                service.session_decide(session_id=latest["session_id"],expected_revision=latest["revision"],
                    request_id=obsolete["request_id"],proposal_ref=obsolete["ref"],confirmed=True)
            assert old in v["session_facts"].toPlainText() and second in v["session_facts"].toPlainText()
            assert new not in v["session_facts"].toPlainText()
            assert all(i["content"] in v["session_facts"].toPlainText() for i in before)
            assert not service.session_open()["execution_authority"]
            v["window"].close();return 0
        monkeypatch.setattr(QApplication,"exec",drive)
        try: assert ui.run_window(ui._parser().parse_args([]),tmp_path/"ui")==0
        finally: server.close();service.close()
        assert len(http.requests)==7
