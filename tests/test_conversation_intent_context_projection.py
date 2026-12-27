"""Projection safety only; scripted replies do not prove real-model reliability."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from automation_studio.resident_conversational_activation import conversation_observation_requested
from test_conversation_product_model_selection import connected_service, local_models
from test_conversation_session_product import attach
from test_conversation_session_c2 import candidate
from test_conversation_semantic_contract_convergence import semantic, create, user_item
from provider_workers import ollama_goal_model_worker as worker


@pytest.mark.parametrize("topic",["植物养护","设备维护"])
@pytest.mark.parametrize("intent",["CHAT","OBSERVATION_REQUEST"])
def test_exact_repeat_projection_keeps_owner_history_facts_sources_and_current_user(tmp_path,topic,intent):
    seen=[]
    def respond(body):
        seen.append(body)
        return candidate(body,semantic(),intent=intent)
    with local_models(respond) as (http,base):
        service,_=connected_service(tmp_path,base);attach(service,tmp_path);repo=service._sessions
        state=repo.load("local_owner")
        for n in range(4):
            request_id=f"seed.{n}"
            pending=repo.begin("local_owner",state["session_id"],state["revision"],request_id,
                topic+"只讨论安排，不执行。",service._session_owner_id)
            state=repo.finish("local_owner",state["session_id"],pending["revision"],request_id,status="SUCCEEDED",
                answer=topic+"仍是已保存的讨论安排，没有执行。",
                update=semantic(create(topic,user_item("保留这一项正式计划。","PLAN"))) if n==0 else semantic())
        before=deepcopy(state)
        question="检查当前已绑定目标，但先显示独立预览。"
        try:
            result=service.chat(user_text=question,session_id=state["session_id"],expected_revision=state["revision"],capture_item_diagnostics=True).to_dict()
            messages=seen[0]["messages"]
            assert [m["content"] for m in messages if m["role"]=="user"]==[topic+"只讨论安排，不执行。"]*4+[question]
            assert sum(m["role"]=="assistant" for m in messages)==1
            assert messages[-1]=={"role":"user","content":question}
            trace=result["diagnostics"]
            assert trace["history_duplicate_assistant_messages_removed"]==3
            assert trace["worker_current_user_sha256"]==sha256(question.encode()).hexdigest()
            assert trace["history_message_count"]==5 and trace["current_user_matches_worker"]
            context=json.loads(messages[0]["content"].split("Read-only context data with source provenance:\n",1)[1])
            assert context["execution_authority"] is False and context["private_reasoning_included"] is False
            assert context["conversation_session"]["execution_authority"] is False
            assert context["conversation_session"]["interpretations"][0]["content"]==before["items"][0]["content"]
            saved=repo.load("local_owner")
            assert saved["events"][:-1]==before["events"]
            assert saved["items"]==before["items"] and saved["topics"]==before["topics"]
            assert saved["events"][-1]["semantic_receipt"]["status"]=="UNCHANGED"
            assert conversation_observation_requested(result) is (intent=="OBSERVATION_REQUEST")
            assert not result["input_authority"] and not result["execution_authority"]
            assert len(http.requests)==1
        finally:service.close()


def test_projection_keeps_nonempty_evidence_near_matches_and_does_not_mutate_request():
    request={"problem":{"cognitive_state":{"beliefs":[],"hypotheses":[{"proposition":"formal evidence"}],
        "evidence_refs":["official.result.1"],"execution_authority":False,"private_reasoning_included":False,
        "open_questions":[],"active_investigation":None},"conversation_messages":[
            {"role":"assistant","content":"same reply"},{"role":"user","content":"keep restriction"},
            {"role":"assistant","content":"same reply "},{"role":"user","content":"keep restriction"},
            {"role":"assistant","content":"same reply"},{"role":"user","content":"current question"}]}}
    original=deepcopy(request)
    messages,trace=worker._conversation_messages(request,"system","caller","zh-CN")
    context=json.loads(messages[0]["content"].split("Read-only context data with source provenance:\n",1)[1])
    assert context["hypotheses"]==original["problem"]["cognitive_state"]["hypotheses"]
    assert context["evidence_refs"]==["official.result.1"] and context["execution_authority"] is False
    assert "open_questions" not in context and "active_investigation" not in context
    assert [m["content"] for m in messages if m["role"]=="assistant"]==["same reply ","same reply"]
    assert [m["content"] for m in messages if m["role"]=="user"]==["keep restriction","keep restriction","current question"]
    assert trace["history_duplicate_assistant_messages_removed"]==1 and request==original


def test_probe_output_cannot_target_private_repositories(tmp_path,monkeypatch):
    from tools import c3_real_intent_probe as probe
    allowed=tmp_path/"system_temp";allowed.mkdir()
    monkeypatch.setattr(probe.tempfile,"gettempdir",lambda:str(allowed))
    assert probe.validate_output(allowed/"koyori-c3-intent-test.json").parent==allowed
    for path in (tmp_path/"private_session.json",allowed/"private_session.json",allowed/"nested/koyori-c3-intent-test.json"):
        with pytest.raises(ValueError,match="PROBE_OUTPUT_MUST"):
            probe.validate_output(path)
