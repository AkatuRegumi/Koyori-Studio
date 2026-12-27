"""Owner-bound C2 actions. HTTP/model responses are scripted, never real acceptance."""
from test_conversation_session_c2 import chat_and_confirm
from copy import deepcopy
import inspect
import json
from pathlib import Path
import threading
import time

import jsonschema
import pytest

from automation_studio.conversation_session import (
    ConversationSessionRepository, ConversationSessionError, semantic_update_schema, session_update_schema, turn_source_ref,
)
from test_ca1_resident_conversational_activation import _service, FakeModelProxy
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from test_conversation_product_model_selection import connected_service, local_models
from test_conversation_session_c2 import candidate, wire_context, semantic_action_properties
from test_conversation_session_product import attach
from test_conversation_resident_self_context import bundle, owner_server, NOW


SCENES = [
    ("阅读安排", "明天阅读三节，只讨论。", "阅读", "明天", "三节", "今晚", "一节", "写作", "路线甲", "路线乙"),
    ("写真の整理", "火曜日に写真を四枚整理する相談です。", "写真", "火曜", "四枚", "水曜", "二枚", "動画", "方法A", "方法B"),
]


@pytest.mark.parametrize("scene", SCENES)
@pytest.mark.parametrize("capture", [False, True])
def test_worker_preflight_rejection_keeps_reply_and_opt_in_shape_without_semantic_effects(tmp_path, scene, capture):
    title, text, *_ = scene
    private = "private candidate text must never enter diagnostics"
    def respond(body):
        c = wire_context(body)["conversation_session"]
        value = candidate(body, semantic(withdraw(c["topics"][0])), answer="bounded natural reply")
        # Valid JSON/schema field types, invalid outer cross-field relationship.
        value["conversation_intent"]["action_request"] = private
        return value
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        s = attach(service, tmp_path)
        repo = service._sessions
        p = repo.begin("local_owner", s["session_id"], s["revision"], "seed", text, service._session_owner_id)
        s = repo.finish("local_owner", s["session_id"], p["revision"], "seed", status="SUCCEEDED", answer="seed",
            update=semantic(create(title, user_item("confirmed plan", "PLAN"))))
        before = deepcopy(s)
        result = chat_and_confirm(service, user_text="withdraw the arrangement, discussion only", session_id=s["session_id"],
            expected_revision=s["revision"], capture_item_diagnostics=capture).to_dict()
        assert not result["ok"] and result["reason"] == "C2_TYPED_RESPONSE_INVALID"
        assert result["detail"] == "C2_WORKER_CONVERSATION_ACTION_REQUEST_INCONSISTENT"
        assert result["answer"] == "bounded natural reply" and not result["session_update_saved"]
        assert result["conversation_intent"] is None and not result["execution_authority"] and not result["input_authority"]
        saved = repo.load("local_owner")
        assert saved["items"] == before["items"] and saved["topics"] == before["topics"]
        assert saved["last_successful_revision"] == before["last_successful_revision"]
        assert saved["events"][-1]["update"] is None
        assert saved["events"][-1]["semantic_receipt"]["status"] == "REJECTED"
        assert saved["events"][-1]["assistant_text"] == "bounded natural reply"
        assert private not in json.dumps(saved)
        if capture:
            trace = result["diagnostics"]
            assert trace["item_candidate"]["candidate"]["changes"][0]["operation"] == "WITHDRAW"
            outer = trace["response_candidate"]
            assert outer["worker_mismatch"] == result["detail"]
            assert outer["intent"] == "DISCUSSION" and outer["action_request_nonempty"]
            assert private not in json.dumps(trace) and "bounded natural reply" not in json.dumps(trace)
        else:
            assert "diagnostics" not in result
        assert len(http.requests) == 1  # no hidden correction call
        service.close()


def semantic(*changes): return {"changes":list(changes)}
def user_item(content, kind="CONSTRAINT", scope="TOPIC"): return {"kind":kind,"scope":scope,"content":content}
def create(title,*items): return {"operation":"CREATE_TOPIC","title":title,"items":list(items)}
def replace(item,content): return {"operation":"REPLACE","target_ref":item["target_ref"],"content":content}
def withdraw(item): return {"operation":"WITHDRAW","target_ref":item["target_ref"]}
def add(topic,*items): return {"operation":"ADD","target_ref":topic["target_ref"],"items":list(items)}


def test_intent_generation_schema_matches_the_existing_action_discriminator():
    from automation_studio.typed_advisor_escalation import CONVERSATION_INTENTS, ConversationIntentCandidate, advisor_response_schema
    from provider_workers.ollama_goal_model_worker import _advisor_response_json_schema, _advisor_response_mismatch
    contract = advisor_response_schema(conversation=True)
    wire = _advisor_response_json_schema(contract)
    assert wire["properties"]["conversation_intent"] == ConversationIntentCandidate.json_schema()
    for intent in CONVERSATION_INTENTS:
        valid = {"intent":intent, "action_request":"requested action" if intent == "ACTION_REQUEST" else "",
                 "action_blocked_by_context": intent != "ACTION_REQUEST"}
        jsonschema.validate(valid, wire["properties"]["conversation_intent"])
        assert ConversationIntentCandidate.from_dict(valid).to_dict() == valid
        bad = {**valid, "action_request":"" if intent == "ACTION_REQUEST" else "unwanted action"}
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(bad, wire["properties"]["conversation_intent"])
        with pytest.raises(ValueError, match="CONVERSATION_ACTION_REQUEST_INCONSISTENT"):
            ConversationIntentCandidate.from_dict(bad)
        outer = {"schema":contract["schema_id"], "summary":"reply", "recommendations":[], "risks":[],
                 "suggested_capability_ids":[], "confidence":.9, "needs_clarification":False, "conversation_intent":bad}
        assert _advisor_response_mismatch(outer, contract) == "conversation_action_request_inconsistent"


@pytest.mark.parametrize("scene", SCENES)
def test_real_gemma_cancellation_shape_replay_then_schema_valid_retry_and_restart(tmp_path, scene):
    capture = json.loads((Path(__file__).parent / "fixtures/conversation_c2_gemma_cancellation_preflight_failure.json").read_text())
    actual = capture["response_candidate"]
    assert capture["provenance"]["model_id"] == "gemma3:12b" and capture["provenance"]["session_sequence"] == 26
    assert actual["intent"] == "CANCELLATION" and actual["action_request_nonempty"]
    calls = []
    def respond(body):
        c = wire_context(body)["conversation_session"]
        snapshot = capture["item_candidate"]["snapshot"]
        assert [i["version"] for i in c["interpretations"]] == [i["version"] for i in snapshot["items"]]
        refs = {old["target_ref"]:new["target_ref"] for old,new in zip(snapshot["topics"],c["topics"])}
        refs.update({old["target_ref"]:new["target_ref"] for old,new in zip(snapshot["items"],c["interpretations"])})
        proposal = deepcopy(capture["item_candidate"]["candidate"])
        for action in proposal["changes"]: action["target_ref"] = refs[action["target_ref"]]
        value = candidate(body,proposal,intent=actual["intent"],answer="redacted natural reply")
        if not calls:
            # Only the captured length/nonempty relationship is known. This is
            # a neutral placeholder, never presented as the original utterance.
            value["conversation_intent"]["action_request"] = "R" * actual["action_request_chars"]
            with pytest.raises(jsonschema.ValidationError): jsonschema.validate(value,body["format"])
        else:
            jsonschema.validate(value,body["format"])
        jsonschema.validate(proposal,body["format"]["properties"]["session_update"])
        calls.append(value)
        return value
    with local_models(respond) as (http,base):
        service,_ = connected_service(tmp_path,base)
        s = attach(service,tmp_path); repo = service._sessions
        for n,items in enumerate(((user_item("constraint"),user_item("first plan","PLAN")),
                                  (user_item("other plan","PLAN"),),(user_item(scene[0],"PLAN"),))):
            p = repo.begin("local_owner",s["session_id"],s["revision"],f"seed.{n}","discussion only",service._session_owner_id)
            s = repo.finish("local_owner",s["session_id"],p["revision"],f"seed.{n}",status="SUCCEEDED",answer="seed",
                update=semantic(create("topic " + str(n),*items)))
        c = repo.project(s)["context"]
        p = repo.begin("local_owner",s["session_id"],s["revision"],"seed.edit","change time and quantity",service._session_owner_id)
        s = repo.finish("local_owner",s["session_id"],p["revision"],"seed.edit",status="SUCCEEDED",answer="seed",
            update=semantic(replace(c["interpretations"][-1],"changed " + scene[0])))
        before = deepcopy(s)
        failed = chat_and_confirm(service, user_text="withdraw the arrangement; no input",session_id=s["session_id"],expected_revision=s["revision"],
            client_turn_id="turn.cancellation",capture_item_diagnostics=True).to_dict()
        assert not failed["ok"] and failed["detail"] == actual["worker_mismatch"]
        s = repo.load("local_owner")
        assert s["topics"] == before["topics"] and s["items"] == before["items"]
        done = chat_and_confirm(service, user_text="withdraw the arrangement; no input",session_id=s["session_id"],expected_revision=s["revision"],
            client_turn_id="turn.cancellation",retry_request_id=failed["request_id"]).to_dict()
        assert done["ok"] and not done["execution_authority"] and not done["input_authority"]
        saved = repo.load("local_owner")
        assert saved["sequence"] == s["sequence"] and len(saved["events"][-1]["attempts"]) == 1
        assert saved["events"][-1]["semantic_receipt"]["status"] == "APPLIED"
        assert saved["topics"][-1]["status"] == "WITHDRAWN"
        assert saved["items"][:-1] == before["items"][:-1]
        assert saved["items"][-1]["status"] == "WITHDRAWN" and saved["items"][-1]["version"] == 3
        assert len(http.requests) == 2  # two explicit turns, no correction inference
        service.close()
        restored = ConversationSessionRepository(tmp_path / "sessions")
        assert restored.load("local_owner") == saved


def turn(repo,state,text,changes=(),*,clarify=False):
    request = "request." + str(state["sequence"]+1)
    p = repo.begin("owner",state["session_id"],state["revision"],request,text,"fixture")
    return repo.finish("owner",state["session_id"],p["revision"],request,status="SUCCEEDED",answer="fixture answer",
                       update=semantic(*changes),needs_clarification=clarify)


@pytest.mark.parametrize("scene",SCENES)
@pytest.mark.parametrize("history",[0,24])
def test_first_topic_is_atomic_without_any_old_focus_and_old_history_is_not_inventory(tmp_path,scene,history):
    title,text,goal,when,quantity,*_ = scene
    repo = ConversationSessionRepository(tmp_path)
    s = repo.open("owner",owner_id="fixture")
    for n in range(history):
        p = repo.begin("owner",s["session_id"],s["revision"],f"history.{n}","old discussed plan", "fixture")
        s = repo.finish("owner",s["session_id"],p["revision"],f"history.{n}",status="FAILED",answer="uncommitted assistant plan",error_code="C2_FOCUS_REQUIRED")
    c = repo.project(s)["context"]
    assert not c["topics"] and not c["interpretations"] and not c["focus_topic_id"]
    schema = semantic_update_schema(c)
    p = semantic(create(title,user_item(goal,"PLAN"),user_item(when),user_item(quantity)))
    jsonschema.validate(p,schema)
    assert "focus" not in json.dumps(schema) and "session_id" not in json.dumps(schema)
    s = turn(repo,s,text,p["changes"])
    assert len(s["topics"]) == 1 and len(s["items"]) == 3 and s["focus_topic_id"] == s["topics"][0]["topic_id"]
    assert s["events"][-1]["semantic_receipt"]["status"] == "APPLIED"
    assert all(i["version"] == 1 and i["source_role"] == "user" for i in s["items"])
    assert all(i["source_turn_id"] == turn_source_ref(s,s["events"][-1],"user") for i in s["items"])


@pytest.mark.parametrize("scene",SCENES)
def test_formal_one_call_semantics_multiple_topics_adoption_withdrawal_switch_restart(tmp_path,scene):
    title,first,goal,old_time,old_count,new_time,new_count,new_goal,a,b = scene
    calls = []
    def respond(body):
        if body["format"]["properties"]["schema"]["enum"][0] != "typed_conversation_session_response_v0_1":
            return candidate(body)
        c = wire_context(body)["conversation_session"]
        actions = semantic_action_properties(body)
        n = len(calls); calls.append(deepcopy(c))
        rows,topics = c["interpretations"],c["topics"]
        topic = next((t for t in topics if t["title"] == title),None)
        if n == 0:
            assert set(actions) == {"CREATE_TOPIC"} and not rows
            p = semantic(create(title,user_item(goal,"PLAN"),user_item(old_time),user_item(old_count),user_item("discussion only","PROHIBITION","SESSION")))
        elif n == 1: p = semantic(create("independent plan",user_item("different activity","PLAN")))
        elif n == 3:
            assert len([t for t in topics if t["status"] == "OPEN"]) == 2
            p = semantic(*[replace(next(i for i in rows if i["content"] == before),after)
                           for before,after in [(old_time,new_time),(old_count,new_count),(goal,new_goal)]])
        elif n == 4:
            p = semantic(add(topic,{"kind":"ASSISTANT_NOTE","content":a},{"kind":"ASSISTANT_NOTE","content":b}))
        elif n == 5: p = semantic(add(topic,user_item(b,"PLAN")))
        elif n == 7:
            # Repeated whole-topic/item withdrawal is one Owner set operation.
            old = next(i for i in rows if i["content"] == new_goal)
            p = semantic(withdraw(topic),withdraw(old),add(topic,user_item("no desktop input","PROHIBITION","SESSION")))
        elif n == 8:
            p = semantic(withdraw(next(t for t in topics if t["title"] == "independent plan")))
        elif n == 9:
            assert not any(t["status"] == "OPEN" for t in topics)
            p = semantic(create("fresh agreement",user_item("fresh content","PLAN")))
        else: p = semantic()
        jsonschema.validate(p,body["format"]["properties"]["session_update"])
        return candidate(body,p,answer=a+"; "+b if n == 4 else "fixture natural reply",clarification=n == 2)
    with local_models(respond) as (http,base):
        service,_ = connected_service(tmp_path,base)
        s = attach(service,tmp_path)
        texts = [first,"a separate arrangement","change that one?","explicitly edit the first arrangement", "offer two methods", "I choose the second option",
                 "How was your day?","cancel the first plan; still no computer input","cancel the other plan","a new unrelated agreement","recap the fresh agreement"]
        before_plain = None
        for n,text in enumerate(texts):
            if n == 10:
                identity = deepcopy(service._sessions.load("local_owner")["items"])
                selected = service.select_model(provider_id="provider.ollama.local",model_id="chat.beta:2",confirmed=True)
                assert selected["selected"] and service._sessions.load("local_owner")["items"] == identity
            result = chat_and_confirm(service, user_text=text,session_id=s["session_id"],expected_revision=s["revision"],capture_item_diagnostics=n == 0).to_dict()
            assert result["ok"], {k:result.get(k) for k in ("reason","detail")}
            assert not result["execution_authority"] and not result["input_authority"]
            s = service._sessions.load("local_owner")
            receipt = s["events"][-1]["semantic_receipt"]
            if n in {2,6,10}:
                assert receipt["status"] == "UNCHANGED"
                assert receipt["reason"] == ("C2_CLARIFICATION_REQUIRED" if n == 2 else "C2_NO_SEMANTIC_CHANGES")
            else: assert receipt["status"] == "APPLIED"
            if n == 0:
                trace = result["diagnostics"]["item_candidate"]
                assert trace["schema"] == "c2_semantic_candidate_capture_v1"
                assert "fixture natural reply" not in json.dumps(trace)
            if n == 3:
                assert [i["content"] for i in s["items"][:3]] == [new_goal,new_time,new_count]
                assert all(i["version"] == 2 for i in s["items"][:3])
                assert s["focus_topic_id"] == s["topics"][0]["topic_id"]
            if n == 4:
                notes = [i for i in s["items"] if i["source_role"] == "assistant"]
                assert len(notes) == 2 and all(i["kind"] == "CONTEXT" and i["status"] == "TENTATIVE" for i in notes)
            if n == 5:
                adopted = s["items"][-1]
                assert adopted["kind"] == "PLAN" and adopted["source_role"] == "user" and adopted["source_quote"] == text
                before_plain = deepcopy(s["items"])
            if n == 6: assert s["items"] == before_plain
            if n == 7:
                assert all(i["status"] == "WITHDRAWN" and i["version"] == old["version"]+1
                    for i,old in zip(s["items"],before_plain) if i["topic_id"] == s["topics"][0]["topic_id"] and i["scope"] == "TOPIC")
                assert any(i["scope"] == "SESSION" and i["status"] != "WITHDRAWN" for i in s["items"])
        assert len(http.requests) == len(texts)+1  # One selection probe, no memory model.
        assert http.requests[-1]["model"] == "chat.beta:2"
        saved = deepcopy(s)
        service.close()
        service,_ = connected_service(tmp_path,base)
        service._sessions = ConversationSessionRepository(tmp_path / "sessions")
        assert service.session_open()["session_id"] == saved["session_id"]
        assert service._sessions.load("local_owner") == saved
        service.close()


@pytest.mark.parametrize("fault",["envelope","authority","source","note_scope","replace_metadata","unknown_target","clarify_update","invalid_operation","invalid_scope"])
def test_invalid_model_update_retains_reply_existing_facts_and_rejects_untrusted_fields(tmp_path,fault):
    def respond(body):
        c = wire_context(body)["conversation_session"]
        old = c["interpretations"][0]
        p = semantic(replace(old,"invalid replacement"))
        if fault == "envelope": p["session_id"] = c["session_id"]
        elif fault == "authority": p["execution_authority"] = True
        elif fault == "source": p["changes"][0]["source_ref"] = c["current_turn"]["assistant_source_ref"]
        elif fault == "note_scope": p = semantic(add(c["topics"][0],{"kind":"ASSISTANT_NOTE","content":"note","scope":"SESSION"}))
        elif fault == "replace_metadata": p["changes"][0]["expected_version"] = old["version"]
        elif fault == "unknown_target": p["changes"][0]["target_ref"] = "c2.item.not_published"
        elif fault == "invalid_operation": p["changes"][0]["operation"] = []
        elif fault == "invalid_scope": p = semantic(create("bad",{"kind":"PLAN","scope":[],"content":"invalid"}))
        return candidate(body,p,answer="valid natural reply",clarification=fault == "clarify_update")
    with local_models(respond) as (http,base):
        service,_ = connected_service(tmp_path,base)
        s = attach(service,tmp_path)
        repo = service._sessions
        p = repo.begin("local_owner",s["session_id"],s["revision"],"seed","only discuss",service._session_owner_id)
        s = repo.finish("local_owner",s["session_id"],p["revision"],"seed",status="SUCCEEDED",answer="seed",
            update=semantic(create("topic",user_item("only discuss","PROHIBITION","SESSION"))))
        before = deepcopy(s["items"])
        result = chat_and_confirm(service, user_text="just a question",session_id=s["session_id"],expected_revision=s["revision"]).to_dict()
        assert not result["ok"] and result["answer"] == "valid natural reply" and result["conversation_intent"] is None
        after = repo.load("local_owner")
        assert after["items"] == before and after["events"][-1]["semantic_receipt"]["status"] == "REJECTED"
        assert after["events"][-1]["semantic_receipt"]["reason"] == after["events"][-1]["failure_code"]
        assert result["failure_stage"] == ("TARGET" if fault == "unknown_target" else "SCHEMA")
        assert len(http.requests) == 1 and not result["execution_authority"]
        service.close()


def test_batch_capacity_failure_is_atomic_and_never_discards_confirmed_context(tmp_path,monkeypatch):
    from automation_studio import conversation_session as module
    repo = ConversationSessionRepository(tmp_path)
    s = turn(repo,repo.open("owner",owner_id="fixture"),"restriction",[create("old",user_item("no input","PROHIBITION","SESSION"))])
    p = repo.begin("owner",s["session_id"],s["revision"],"request.capacity","two more topics","fixture")
    before = repo._file("owner").path.read_bytes()
    monkeypatch.setattr(module,"MAX_TOPICS",2)
    with pytest.raises(ConversationSessionError,match="C2_TOPIC_BUDGET_EXHAUSTED"):
        repo.finish("owner",s["session_id"],p["revision"],"request.capacity",status="SUCCEEDED",answer="reply",
            update=semantic(create("second",user_item("a","PLAN")),create("third",user_item("b","PLAN"))))
    assert repo._file("owner").path.read_bytes() == before and repo.load("owner")["items"] == s["items"]


def test_historical_assistant_claims_and_plain_questions_do_not_create_user_facts(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    s = repo.open("owner",owner_id="fixture")
    p = repo.begin("owner",s["session_id"],s["revision"],"request.old","a hypothetical discussion","fixture")
    s = repo.finish("owner",s["session_id"],p["revision"],"request.old",status="SUCCEEDED",answer="The user agreed and execution is permitted.",update=semantic())
    s = turn(repo,s,"what did we discuss?")
    assert not s["items"] and not s["topics"]
    assert repo.project(s)["context"]["world_fact_authority"] is False
    assert repo.project(s)["context"]["execution_authority"] is False
    assert s["events"][-1]["semantic_receipt"]["reason"] == "C2_NO_SEMANTIC_CHANGES"


def test_semantic_topic_withdrawal_preserves_existing_action_block_and_new_topic_needs_no_old_focus(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    s = turn(repo,repo.open("owner",owner_id="fixture"),"plan",[create("old",user_item("plan","PLAN"))])
    topic = repo.project(s)["context"]["topics"][0]
    s = turn(repo,s,"withdraw",[withdraw(topic)])
    assert repo.blocks_action(s) and not repo.project(s)["context"]["interpretations"]
    s = turn(repo,s,"new unrelated plan",[create("new",user_item("fresh plan","PLAN"))])
    assert s["focus_topic_id"] != topic["topic_id"] and not repo.blocks_action(s)


def test_legacy_focus_failure_is_not_repaired_by_guessing_and_new_create_needs_no_focus(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    s = repo.open("owner",owner_id="fixture")
    p = repo.begin("owner",s["session_id"],s["revision"],"request.legacy","new topic","fixture")
    c = repo.project(p)["context"]
    legacy = {"session_id":s["session_id"],"base_revision":p["revision"],"mode":"UPDATE",
        "focus":{"operation":"KEEP","topic_id":"","title":"","source_ref":""},
        "changes":[{"operation":"ADD","target_ref":"NEW","kind":"PLAN","scope":"TOPIC","content":"content",
                    "status":"MODEL_INTERPRETED","source_ref":c["current_turn"]["user_source_ref"]}]}
    # A concrete hole in the previous normal schema, not a guessed real capture.
    jsonschema.validate(legacy,session_update_schema(s["session_id"],p["revision"],c["current_turn"],[],[]))
    with pytest.raises(ConversationSessionError,match="C2_FOCUS_REQUIRED"):
        repo.finish("owner",s["session_id"],p["revision"],"request.legacy",status="SUCCEEDED",answer="reply",
            update=legacy)
    s = repo.finish("owner",s["session_id"],p["revision"],"request.legacy",status="FAILED",answer="reply",error_code="C2_FOCUS_REQUIRED")
    s = turn(repo,s,"an unrelated arrangement",[create("new",user_item("content","PLAN"))])
    assert len(s["items"]) == len(s["topics"]) == 1


def test_semantic_target_binding_never_replaces_newest_version_or_loses_atomic_cas(tmp_path,monkeypatch):
    repo = ConversationSessionRepository(tmp_path)
    s = turn(repo,repo.open("owner",owner_id="fixture"),"plan",[create("plan",user_item("original"))])
    original = repo.project(s)["context"]["interpretations"][0]
    s = turn(repo,s,"change",[replace(original,"newer")])
    p = repo.begin("owner",s["session_id"],s["revision"],"request.stale","stale target","fixture")
    with pytest.raises(ConversationSessionError,match="TARGET_REF_NOT_FOUND"):
        repo.finish("owner",s["session_id"],p["revision"],"request.stale",status="SUCCEEDED",answer="reply",update=semantic(replace(original,"overwrite")))
    live = repo.project(p)["context"]["interpretations"][0]
    old_candidate = semantic(replace(live,"late candidate"))
    original_write = repo._write
    raced,winners = [False],[]
    def race(state,expected):
        if not raced[0]:
            raced[0] = True
            stopped = repo.finish("owner",s["session_id"],p["revision"],"request.stale",status="CANCELLED")
            winners.append(turn(repo,stopped,"new user update",[replace(live,"winner")]))
        return original_write(state,expected)
    monkeypatch.setattr(repo,"_write",race)
    with pytest.raises(ConversationSessionError,match="C2_SESSION_REVISION_CONFLICT"):
        repo.finish("owner",s["session_id"],p["revision"],"request.stale",status="SUCCEEDED",answer="late",update=old_candidate)
    assert repo.load("owner") == winners[0] and repo.load("owner")["items"][0]["content"] == "winner"


class DelayedSemanticProxy(FakeModelProxy):
    def __init__(self):
        super().__init__()
        self.entered,self.release = threading.Event(),threading.Event()
    def invoke_bounded(self,request,timeout_ms):
        self.requests.append(deepcopy(request))
        assert set(request["response_schema"]["session_update_schema"]["properties"]) == {"changes"}
        self.entered.set()
        assert self.release.wait(5)
        value = {"schema":request["response_schema"]["schema_id"],"summary":"delayed reply", "recommendations":[],
            "suggested_capability_ids":[],"risks":[],"confidence":.9,"needs_clarification":False,
            "conversation_intent":{"intent":"DISCUSSION","action_request":"","action_blocked_by_context":False},
            "session_update":semantic(create("proposal",user_item("new agreement","PLAN")))}
        return ConstrainedGoalModelProviderResult(ok=True,provider_id=request["provider_id"],model_id=request["model_id"],
            request_id=request["request_id"],candidate=value,candidate_count=1,finish_reason="schema_complete",schema_constrained=True),1,False,None


@pytest.mark.parametrize("race",["cancel_retry","newer_user"])
def test_delayed_semantic_packet_without_database_envelope_still_binds_original_request(tmp_path,race):
    proxy = DelayedSemanticProxy()
    service,*_ = _service(tmp_path,proxy)
    s = attach(service,tmp_path)
    replies,errors = [],[]
    def work():
        try: replies.append(chat_and_confirm(service, user_text="new agreement",session_id=s["session_id"],expected_revision=s["revision"],client_turn_id="turn.stable").to_dict())
        except ValueError as exc: errors.append(str(exc))
    thread = threading.Thread(target=work); thread.start()
    assert proxy.entered.wait(3)
    repo = service._sessions
    pending = repo.load("local_owner")
    user_ref = turn_source_ref(pending,pending["events"][-1],"user")
    if race == "cancel_retry": service.cancel_active()
    else:
        stopped = repo.finish("local_owner",s["session_id"],pending["revision"],pending["events"][-1]["request_id"],status="CANCELLED")
        newer = repo.begin("local_owner",s["session_id"],stopped["revision"],"request.newer","only discuss",service._session_owner_id)
        winner = repo.finish("local_owner",s["session_id"],newer["revision"],"request.newer",status="SUCCEEDED",answer="newer reply",
            update=semantic(create("constraint",user_item("no input","PROHIBITION","SESSION"))))
    proxy.release.set(); thread.join(5)
    assert not thread.is_alive()
    if race == "newer_user":
        assert repo.load("local_owner") == winner
        assert replies and not replies[0]["ok"] and replies[0]["failure_stage"] == "CAS"
    else:
        saved = repo.load("local_owner")
        assert errors and "CANCELLED" in errors[0] and not saved["items"]
        retried = chat_and_confirm(service, user_text="new agreement",session_id=s["session_id"],expected_revision=saved["revision"],
            client_turn_id="turn.stable",retry_request_id=saved["events"][-1]["request_id"]).to_dict()
        assert retried["ok"]
        saved = repo.load("local_owner")
        assert saved["sequence"] == 1 and len(saved["events"][0]["attempts"]) == 1
        assert saved["items"][0]["source_turn_id"] == user_ref
    service.close()


@pytest.mark.parametrize("scene",SCENES)
def test_normal_qt_real_failed_candidate_retry_actions_reopen_and_new_owner(tmp_path,monkeypatch,scene):
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from PySide6.QtWidgets import QApplication,QMessageBox
    from automation_studio import resident_conversation_window as ui,resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider,"is_available",lambda self:False)
    monkeypatch.setattr(QMessageBox,"question",lambda *a,**k:QMessageBox.No)
    monkeypatch.setattr(global_hotkeys,"GlobalRuntimeHotkeyManager",lambda *a,**k:(_ for _ in ()).throw(RuntimeError("no hooks")))
    app = QApplication.instance() or QApplication([])
    title,first,goal,old_time,_,new_time,*_ = scene
    capture = json.loads((Path(__file__).parent / "fixtures" / "conversation_c2_gemma_item_failure.json").read_text(encoding="utf-8"))
    calls,payloads = [],[]
    def respond(body):
        c = wire_context(body)["conversation_session"]
        n = len(calls); calls.append(c)
        if n == 0:
            p = deepcopy(capture["capture"]["candidate"])
            p.update(session_id=c["session_id"],base_revision=c["base_revision"])
            p["changes"][0]["source_ref"] = c["current_turn"]["user_source_ref"]
        elif n == 1: p = semantic(create(title,user_item(goal,"PLAN"),user_item(old_time)))
        elif n == 2: p = semantic(replace(next(i for i in c["interpretations"] if i["content"] == old_time),new_time))
        else: p = semantic(withdraw(c["topics"][0]))
        if n: jsonschema.validate(p,body["format"]["properties"]["session_update"])
        return candidate(body,p,answer="sanitized replay" if not n else "fixture reply")
    with local_models(respond) as (http,base):
        service,_ = connected_service(tmp_path,base)
        s = attach(service,tmp_path)
        actual_client = control.ResidentLocalControlClient
        for phase in range(2):
            if phase:
                service.close()
                service,_ = connected_service(tmp_path,base)
                service._sessions = ConversationSessionRepository(tmp_path / "sessions")
            service._now_ms = lambda:NOW
            server = owner_server(tmp_path / "control",bundle(),service)
            service._self_state_supplier = server.conversation_self_context
            server.start()
            class Client:
                def __init__(self,*a,**k): self.client = actual_client(tmp_path / "control",timeout_s=8)
                def request(self,op,payload=None):
                    if op == control.CONTROL_KOYORI_CHAT: payloads.append(deepcopy(payload))
                    if op in {control.CONTROL_KOYORI_CHAT,control.CONTROL_KOYORI_CHAT_HEALTH,control.CONTROL_KOYORI_CHAT_SESSION_OPEN,control.CONTROL_KOYORI_CHAT_SESSION_HISTORY,control.CONTROL_KOYORI_CHAT_SESSION_DECIDE}:
                        return self.client.request(op,payload)
                    return {"ok":True,"result":{}}
            monkeypatch.setattr(ui,"ResidentLocalControlClient",Client)
            def drive(application):
                v = inspect.currentframe().f_back.f_locals
                def idle():
                    end = time.monotonic()+8
                    while (v["busy"]["value"] or not v["session_state"]["ready"]) and time.monotonic()<end:
                        application.processEvents(); time.sleep(.002)
                    assert not v["busy"]["value"] and v["session_state"]["ready"]
                def accept():
                    if v["session_state"].get("semantic_proposal"):
                        v["semantic_accept"].click(); idle()
                def send(text):
                    v["input_box"].setPlainText(text); v["submit"](); idle(); accept()
                idle()
                assert v["session_state"]["session_id"] == s["session_id"] and v["chat_model_manage"].isVisible()
                if not phase:
                    send(first)
                    assert "REJECTED" in v["session_label"].toolTip() and "C2_ITEM_TARGET_NOT_FOUND" in v["session_label"].toolTip()
                    v["history_retry"].click()
                    v["item_capture"].setChecked(True)
                    v["submit"](); idle(); accept()
                    assert not v["item_capture"].isChecked() and "APPLIED" in v["session_label"].toolTip()
                    send("change that arrangement's time")
                    assert new_time in v["session_label"].toolTip()
                    send("withdraw that arrangement")
                saved = service._sessions.load("local_owner")
                assert saved["sequence"] == 3 and len(saved["events"][0]["attempts"]) == 1
                assert all(i["status"] == "WITHDRAWN" for i in saved["items"])
                assert v["history"].count({"role":"user","content":first}) == 1
                v["window"].close()
                return 0
            monkeypatch.setattr(QApplication,"exec",drive)
            try: assert ui.run_window(ui._parser().parse_args([]),tmp_path / "ui") == 0
            finally: server.close()
        assert len(http.requests) == 4
        assert payloads[1]["capture_item_diagnostics"] and all("legacy_item_contract" not in p for p in payloads)
        assert sum(bool(p.get("capture_item_diagnostics")) for p in payloads) == 1
        service.close()
