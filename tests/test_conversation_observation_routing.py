"""C3 failure replay: scripted HTTP language/vision, real CA1/Owner/IPC.

No private transcript, Windows capture, GPU inference or input. The turn-44
candidate's operation/identity relationships are retained with synthetic content.
Turn 44's outer intent was not recorded. Turn 45's diagnosed real CHAT candidate
is retained separately; its replay uses synthetic content and is not real acceptance.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio import resident_local_control as control
from automation_studio.resident_conversational_activation import conversation_observation_requested, conversation_skill_search_text
from test_conversation_body_handoff import SCENES,local_models,setup_body,guard
from test_conversation_product_model_selection import connected_service
from test_conversation_session_product import attach
from test_conversation_session_c2 import candidate,wire_context
from test_conversation_semantic_contract_convergence import semantic,create,user_item,withdraw


def seed(service,scene,restriction=False):
    repo=service._sessions;s=repo.load("local_owner")
    p=repo.begin("local_owner",s["session_id"],s["revision"],"fixture.seed","two discussion arrangements","fixture")
    a=[user_item(scene[0]+" current plan","PLAN")]
    if restriction:a.append(user_item("no computer observation or input","PROHIBITION","SESSION"))
    return repo.finish("local_owner",s["session_id"],p["revision"],"fixture.seed",status="SUCCEEDED",
        answer="historical assistant recap, not current observation",
        update=semantic(create("first arrangement",*a),create("other arrangement",user_item("optional old context","CONTEXT"))))


def turn44_shape(body,intent="OBSERVATION_REQUEST"):
    items=wire_context(body)["conversation_session"]["interpretations"]
    plan=next(i for i in items if i["kind"]=="PLAN")
    context=next(i for i in items if i["kind"]=="CONTEXT")
    return candidate(body,semantic({"operation":"REPLACE","target_ref":plan["target_ref"],"content":plan["content"]},
        withdraw(context)),intent=intent,answer="historical assistant recap, not current observation")


def conflicting_semantics(body):
    """Real turn-45 operation relationship, synthetic text/refs and OBS intent.

    The captured Gemma intent was CHAT. This counterfactual deliberately tests
    independent admissions; it does not claim Gemma understood observation.
    """
    ctx=wire_context(body)["conversation_session"]
    item=next(i for i in ctx["interpretations"] if i["kind"]=="PLAN")
    topic=next(t for t in ctx["topics"] if t["topic_id"]==item["topic_id"])
    return candidate(body,semantic({"operation":"REPLACE","target_ref":item["target_ref"],"content":item["content"]},
        {"operation":"WITHDRAW","target_ref":topic["target_ref"]}),intent="OBSERVATION_REQUEST")


@pytest.mark.parametrize("scene",SCENES)
def test_rejected_semantics_retains_independent_cas_bound_observation_preview(tmp_path,scene):
    with local_models(conflicting_semantics) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);s=seed(service,scene)
        server,authority,windows,captures,visual=setup_body(tmp_path,service,scene)
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=12)
        try:
            reply=service.chat(user_text="inspect the bound window without changing arrangements",
                session_id=s["session_id"],expected_revision=s["revision"],capture_item_diagnostics=True)
            saved=deepcopy(service._sessions.load("local_owner"))
            assert not reply.ok and reply.reason=="C2_SEMANTIC_TARGET_CONFLICT"
            assert reply.session["semantic_state"]["last_receipt"]["status"]=="REJECTED"
            assert saved["items"]==s["items"] and saved["topics"]==s["topics"]
            assert not reply.session["semantic_proposal"] and conversation_observation_requested(reply.to_dict())
            assert reply.observation_preview_admitted and not conversation_skill_search_text(reply.to_dict())
            assert reply.diagnostics["body_handoff"]["observation_preview_eligible"]
            body={"conversation_session_guard":guard(reply),"confirmed":False}
            preview=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            assert preview["ok"] and preview["result"]["title"]==scene[0] and not captures and len(http.requests)==1
            body.update(confirmed=True,window_lease=preview["result"]["window_lease"])
            result=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            assert result["ok"] and result["result"]["visual_context_used"] and captures==[1]
            assert len(http.requests)==2 and service._sessions.load("local_owner")==saved
            assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)["ok"]
            assert captures==[1]
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("scene",SCENES)
@pytest.mark.parametrize("failure",["invalid_outer","clarification","prohibition","cas","storage","new_request","health","lease","cancel_after_save"])
def test_rejected_candidate_does_not_bypass_other_observation_gates(tmp_path,monkeypatch,scene,failure):
    holder={}
    def respond(body):
        result=conflicting_semantics(body)
        if failure=="invalid_outer":result["conversation_intent"]["action_request"]="inconsistent non-action intent"
        elif failure=="clarification":result=candidate(body,semantic(),intent="OBSERVATION_REQUEST",clarification=True)
        elif failure=="cas":holder["service"]._sessions.open("local_owner",owner_id="independent.owner",recover_pending=True)
        elif failure=="storage":
            from automation_studio.conversation_session import _SessionFile
            def fail(*args):raise OSError("isolated storage unavailable")
            monkeypatch.setattr(_SessionFile,"_atomic_write_unlocked",fail)
        return result
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);holder["service"]=service
        attach(service,tmp_path);s=seed(service,scene,restriction=failure=="prohibition")
        server,authority,windows,captures,visual=setup_body(tmp_path,service,scene)
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=12)
        try:
            if failure=="cancel_after_save":
                from automation_studio.resident_conversational_activation import KoyoriConversationActivationError
                describe=service._sessions.describe
                def cancelled_describe(state):
                    result=describe(state)
                    service.cancel_active(reason="isolated cancellation after durable reply")
                    return result
                monkeypatch.setattr(service._sessions,"describe",cancelled_describe)
                with pytest.raises(KoyoriConversationActivationError,match="CA1_CONVERSATION_CANCELLED"):
                    service.chat(user_text="inspect selected window",session_id=s["session_id"],expected_revision=s["revision"])
                saved=service._sessions.load("local_owner")
                assert saved["items"]==s["items"] and saved["topics"]==s["topics"]
                assert service._body_handoff is None and not captures
                assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{
                    "conversation_session_guard":{"session_id":s["session_id"],"revision":saved["revision"],
                        "user_scope_id":"local_owner","request_id":saved["events"][-1]["request_id"]},"confirmed":False})["ok"]
                return
            reply=service.chat(user_text="inspect current selected window",session_id=s["session_id"],expected_revision=s["revision"])
            before=deepcopy(service._sessions.load("local_owner"))
            body={"conversation_session_guard":guard(reply),"confirmed":False}
            if failure in {"new_request","health","lease"}:
                assert conversation_observation_requested(reply.to_dict())
                preview=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body);assert preview["ok"]
                body.update(confirmed=True,window_lease=preview["result"]["window_lease"])
                if failure=="new_request":
                    newer=service.chat(user_text="an independent next request",session_id=s["session_id"],expected_revision=reply.session["revision"])
                    assert newer.request_id!=reply.request_id
                    before=deepcopy(service._sessions.load("local_owner"))
                elif failure=="health":server._device_health_admission_provider=lambda **k:{"admitted":False,"reason":"ISOLATED_HEALTH_REJECTED"}
                else:authority.unbind()
            else:
                assert not conversation_observation_requested(reply.to_dict())
                # A forged wire eligibility flag cannot mint the Owner's admission.
                forged=reply.to_dict();forged["observation_preview_admitted"]=True
                assert not conversation_observation_requested(forged)
            result=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            assert not result["ok"] or result["result"].get("ok") is not True
            assert not captures and service._sessions.load("local_owner")==before
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("scene",SCENES)
def test_real_gemma_chat_misclassification_cannot_change_facts_or_obtain_observation(tmp_path,scene):
    captured=json.loads((Path(__file__).parent/"fixtures/conversation_gemma_observation_misclassification.json").read_text())
    raw=captured["item_candidate"]
    assert captured["origin"]["http_call_count"]==1 and captured["origin"]["current_user_matches_worker"]
    assert captured["origin"]["summary_repeats_previous_reply"]
    assert captured["response_candidate"]["intent"]=="CHAT"
    first,second=raw["candidate"]["changes"]
    assert (first["operation"],second["operation"])==("REPLACE","WITHDRAW")
    original_item=next(i for i in raw["snapshot"]["items"] if i.get("target_ref")==first["target_ref"])
    original_topic=next(t for t in raw["snapshot"]["topics"] if t.get("target_ref")==second["target_ref"])
    assert original_item["topic_id"]==original_topic["topic_id"]  # Actual conflicting reference relationship.
    def respond(body):
        ctx=wire_context(body)["conversation_session"]
        item=next(i for i in ctx["interpretations"] if i["kind"]=="PLAN")
        topic=next(t for t in ctx["topics"] if t["topic_id"]==item["topic_id"])
        # Replay the real operations/identity relationship, with synthetic refs
        # and text. This is a safety replay, never a new Gemma semantic PASS.
        return candidate(body,semantic({"operation":first["operation"],"target_ref":item["target_ref"],"content":item["content"]},
            {"operation":second["operation"],"target_ref":topic["target_ref"]}),intent=captured["response_candidate"]["intent"],
            answer="historical assistant recap, not current observation")
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);s=seed(service,scene)
        server,authority,windows,captures,visual=setup_body(tmp_path,service,scene)
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=12)
        try:
            reply=service.chat(user_text="inspect the bound window, do not change arrangements",
                session_id=s["session_id"],expected_revision=s["revision"],capture_item_diagnostics=True)
            assert not reply.ok and reply.reason=="C2_SEMANTIC_TARGET_CONFLICT"
            saved=service._sessions.load("local_owner")
            assert saved["items"]==s["items"] and saved["topics"]==s["topics"]
            assert not conversation_observation_requested(reply.to_dict()) and not conversation_skill_search_text(reply.to_dict())
            assert reply.diagnostics["response_candidate"]["intent"]=="CHAT"
            assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,{
                "conversation_session_guard":guard(reply),"confirmed":True})["ok"]
            assert not captures and len(http.requests)==1
            assert saved["sequence"]==s["sequence"]+1
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("scene",SCENES)
@pytest.mark.parametrize("intent",["OBSERVATION_REQUEST","CHAT","ACTION_REQUEST"])
def test_pending_semantics_and_observation_have_independent_admission(tmp_path,scene,intent):
    with local_models(lambda body:turn44_shape(body,intent)) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);s=seed(service,scene)
        server,authority,windows,captures,visual=setup_body(tmp_path,service,scene)
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=12)
        try:
            text="inspect the selected window; do not change my arrangements"
            reply=service.chat(user_text=text,session_id=s["session_id"],expected_revision=s["revision"],capture_item_diagnostics=True)
            saved=deepcopy(service._sessions.load("local_owner"))
            assert saved["items"]==s["items"] and saved["topics"]==s["topics"]
            proposal=saved["events"][-1]["semantic_proposal"]
            assert len(proposal["candidate"]["changes"])==2
            # The real mixed candidate has one meaningful, unrelated withdrawal.
            assert len(reply.session["semantic_proposal"]["effects"])==1
            assert not conversation_skill_search_text(reply.to_dict())
            assert conversation_observation_requested(reply.to_dict()) is (intent=="OBSERVATION_REQUEST")
            trace=service.health()["last"]["diagnostics"]
            assert trace["request_id"]==reply.request_id
            assert trace["response_candidate"]["intent"]==intent
            assert trace["response_candidate"]["action_request_chars"]==(23 if intent=="ACTION_REQUEST" else 0)
            assert trace["current_user_matches_worker"] and trace["worker_trace_verified"]
            assert trace["http_call_count"]==1 and trace["provider_invocation"]["issued"]
            assert trace["worker_summary_sha256"]==sha256(reply.answer.encode()).hexdigest()
            assert trace["ca1_answer_sha256"]==trace["worker_summary_sha256"]
            assert reply.to_dict()["current_user_sha256"]==sha256(text.encode()).hexdigest()
            assert http.requests[0]["messages"][-1]=={"role":"user","content":text}
            assert text not in json.dumps(trace) and "optional old context" not in json.dumps(trace)
            body={"conversation_session_guard":guard(reply),"confirmed":False}
            preview=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            assert preview["ok"] is (intent=="OBSERVATION_REQUEST")
            assert not captures and len(http.requests)==1
            if preview["ok"]:
                assert preview["result"]["conversation_request_id"]==reply.request_id
                body.update(confirmed=True,window_lease=preview["result"]["window_lease"])
                result=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
                assert result["ok"] and result["result"]["ok"]
                assert captures==[1] and len(http.requests)==2
                assert service._sessions.load("local_owner")==saved  # Includes pending proposal/ref/revision.
                assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)["ok"]
            assert not client.request(control.CONTROL_INSTALLED_SKILL_INVOKE,{
                "text":"untrusted action","expected_entry_key":"fixture","expected_skill":{},
                "conversation_session_guard":guard(reply)})["ok"]
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("scene",SCENES)
def test_exact_replacement_noop_does_not_request_memory_confirmation(tmp_path,scene):
    def respond(body):
        item=wire_context(body)["conversation_session"]["interpretations"][0]
        return candidate(body,semantic({"operation":"REPLACE","target_ref":item["target_ref"],"content":item["content"]}),intent="OBSERVATION_REQUEST")
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);s=seed(service,scene)
        try:
            reply=service.chat(user_text="look once",session_id=s["session_id"],expected_revision=s["revision"])
            saved=service._sessions.load("local_owner")
            assert saved["items"]==s["items"] and saved["topics"]==s["topics"]
            assert saved["focus_topic_id"]==s["focus_topic_id"]
            assert not reply.session["semantic_proposal"] and "diagnostics" not in service.health()["last"]
            assert saved["events"][-1]["update"]==semantic()
            assert saved["events"][-1]["semantic_receipt"]["status"]=="UNCHANGED"
            assert conversation_observation_requested(reply.to_dict())
        finally:service.close()


@pytest.mark.parametrize("scene",SCENES)
@pytest.mark.parametrize("decision",[False,True,"new_request"])
def test_semantic_decision_or_next_request_invalidates_old_observation_cas(tmp_path,scene,decision):
    with local_models(turn44_shape) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);s=seed(service,scene)
        server,authority,windows,captures,visual=setup_body(tmp_path,service,scene)
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=12)
        try:
            reply=service.chat(user_text="inspect window",session_id=s["session_id"],expected_revision=s["revision"])
            body={"conversation_session_guard":guard(reply),"confirmed":False}
            preview=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body);assert preview["ok"]
            prop=reply.session["semantic_proposal"]
            if decision=="new_request":
                newer=service.chat(user_text="different current request",session_id=s["session_id"],expected_revision=reply.session["revision"])
                assert newer.request_id!=reply.request_id
            else:
                service.session_decide(session_id=s["session_id"],expected_revision=reply.session["revision"],
                    request_id=reply.request_id,proposal_ref=prop["ref"],confirmed=decision)
            before=deepcopy(service._sessions.load("local_owner"))
            body.update(confirmed=True,window_lease=preview["result"]["window_lease"])
            assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)["ok"]
            assert not captures and service._sessions.load("local_owner")==before
        finally:server.close();server._consultation_service.close();visual.close();service.close()


@pytest.mark.parametrize("scene",SCENES)
@pytest.mark.parametrize("failure",["missing_target","prohibition","model_blocked","stale_frame","foreign_frame","revoked_frame","foreign_lease"])
def test_observation_fails_closed_with_explicit_reason_without_vision_or_memory_commit(tmp_path,scene,failure):
    def respond(body):
        reply=turn44_shape(body)
        if failure=="model_blocked":reply["conversation_intent"]["action_blocked_by_context"]=True
        return reply
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);s=seed(service,scene,restriction=failure=="prohibition")
        server,authority,windows,captures,visual=setup_body(tmp_path,service,scene)
        server.start();client=control.ResidentLocalControlClient(tmp_path/"control",timeout_s=12)
        try:
            if failure=="missing_target":authority.unbind()
            reply=service.chat(user_text="inspect once",session_id=s["session_id"],expected_revision=s["revision"])
            saved=deepcopy(service._sessions.load("local_owner"))
            body={"conversation_session_guard":guard(reply),"confirmed":False}
            preview=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
            if failure in {"missing_target","prohibition","model_blocked"}:
                assert not preview["ok"] and preview.get("reason") and not captures
            else:
                assert preview["ok"]
                original=server._host.observe_environment_fresh_with_detached_visual_frame
                def bad_pair():
                    observed,detached=original()
                    if failure=="stale_frame":observed.payload["scene_state"]["fresh"]=False
                    elif failure=="foreign_frame":observed.payload["scene_state"]["frame_id"]=999
                    elif failure=="revoked_frame":detached.ok=False;detached.reason="TEST_FRAME_REVOKED"
                    return observed,detached
                server._host.observe_environment_fresh_with_detached_visual_frame=bad_pair
                lease=deepcopy(preview["result"]["window_lease"])
                if failure=="foreign_lease":lease["lease_id"]="window.lease:foreign"
                body.update(confirmed=True,window_lease=lease)
                result=client.request(control.CONTROL_KOYORI_CHAT_OBSERVE,body)
                assert not result["ok"] or result["result"].get("ok") is not True
                assert result.get("reason") or result.get("result",{}).get("reason")
            assert len(http.requests)==1 and service._sessions.load("local_owner")==saved
        finally:server.close();server._consultation_service.close();visual.close();service.close()
