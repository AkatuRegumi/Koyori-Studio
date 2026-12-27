"""Item target contract and bounded real-candidate capture; model fixtures labeled separately."""
from test_conversation_session_c2 import chat_and_confirm
import json
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.conversation_session import ConversationSessionRepository, ConversationSessionError, item_target_ref, session_update_schema

from test_conversation_product_model_selection import connected_service, local_models
from test_conversation_session_product import attach
from test_conversation_session_c2 import candidate, wire_context, semantic_action_properties
from test_conversation_user_source_provenance import proposal, item


def target_change(c, content, *, old=None, kind="CONSTRAINT", scope="TOPIC", operation="ADD"):
    return {"operation":operation, "target_ref":old["target_ref"] if old else "NEW",
        "kind":old["kind"] if old else kind, "scope":old["scope"] if old else scope, "content":content,
        "status":"MODEL_INTERPRETED", "source_ref":c["current_turn"]["user_source_ref"]}


def target_projection(state):
    c = ConversationSessionRepository.project(state)["context"]
    for target in c["interpretations"]:
        target["target_ref"] = item_target_ref(state, target)
    return c


def test_empty_snapshot_schema_cannot_nominate_a_nonexistent_version(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    s = repo.open("owner", owner_id="fixture")
    p = repo.begin("owner", s["session_id"], s["revision"], "request.1", "new plan", "fixture")
    c = target_projection(p)
    schema = session_update_schema(s["session_id"], p["revision"], c["current_turn"], c["interpretations"], [])
    change = schema["properties"]["changes"]["items"]["properties"]
    assert change["operation"]["enum"] == ["ADD"] and change["target_ref"]["enum"] == ["NEW"]
    assert "item_id" not in change and "expected_version" not in change
    assert schema["properties"]["focus"]["properties"]["operation"]["enum"] == ["KEEP", "NEW"]


@pytest.mark.parametrize("scene", ["learning schedule", "weekend garden"])
def test_owner_targets_create_replace_and_overlapping_topic_withdrawal(tmp_path, scene):
    repo = ConversationSessionRepository(tmp_path)
    s = repo.open("owner", owner_id="fixture")
    p = repo.begin("owner", s["session_id"], s["revision"], "request.1", scene, "fixture")
    c = target_projection(p)
    s = repo.finish("owner", s["session_id"], p["revision"], "request.1", status="SUCCEEDED", answer="fixture",
        update=proposal(c, mode="UPDATE", focus="NEW", title=scene, changes=[target_change(c,"tomorrow"),target_change(c,"two units")]))
    original = deepcopy(s)
    p = repo.begin("owner", s["session_id"], s["revision"], "request.2", "change timing", "fixture")
    c = target_projection(p)
    s = repo.finish("owner", s["session_id"], p["revision"], "request.2", status="SUCCEEDED", answer="fixture",
        update=proposal(c, mode="UPDATE", changes=[target_change(c,"today",old=c["interpretations"][0],operation="REPLACE")]))
    assert [i["content"] for i in s["items"]] == ["today","two units"]
    assert s["items"][0]["version"] == 2 and s["items"][1] == original["items"][1]
    p = repo.begin("owner", s["session_id"], s["revision"], "request.3", "cancel plan", "fixture")
    c = target_projection(p)
    versions = {i["item_id"]:i["version"] for i in s["items"]}
    s = repo.finish("owner", s["session_id"], p["revision"], "request.3", status="SUCCEEDED", answer="fixture",
        update=proposal(c, mode="UPDATE", focus="WITHDRAW",topic_id=c["focus_topic_id"],
            changes=[target_change(c,"",old=i,operation="WITHDRAW") for i in c["interpretations"]]))
    assert all(i["status"]=="WITHDRAWN" and i["version"]==versions[i["item_id"]]+1 for i in s["items"])
    assert not repo.project(s)["context"]["interpretations"]
    assert repo.describe(s)["semantic_state"]["last_receipt"]["status"] == "APPLIED"


def test_stale_target_is_not_rebound_to_the_latest_version(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    s = repo.open("owner", owner_id="fixture")
    p = repo.begin("owner",s["session_id"],s["revision"],"request.1","plan","fixture")
    c = target_projection(p)
    s = repo.finish("owner",s["session_id"],p["revision"],"request.1",status="SUCCEEDED",answer="ok",
        update=proposal(c,mode="UPDATE",focus="NEW",title="plan",changes=[target_change(c,"tomorrow")]))
    p = repo.begin("owner",s["session_id"],s["revision"],"request.2","today","fixture")
    c = target_projection(p)
    old = deepcopy(c["interpretations"][0])
    s = repo.finish("owner",s["session_id"],p["revision"],"request.2",status="SUCCEEDED",answer="ok",
        update=proposal(c,mode="UPDATE",changes=[target_change(c,"today",old=old,operation="REPLACE")]))
    p = repo.begin("owner",s["session_id"],s["revision"],"request.3","stale","fixture")
    c = target_projection(p)
    before = repo._file("owner").path.read_bytes()
    with pytest.raises(ConversationSessionError, match="C2_ITEM_TARGET_REF_NOT_FOUND"):
        repo.finish("owner",s["session_id"],p["revision"],"request.3",status="SUCCEEDED",answer="ok",
            update=proposal(c,mode="UPDATE",changes=[target_change(c,"old overwrite",old=old,operation="REPLACE")]))
    assert repo._file("owner").path.read_bytes() == before


def test_real_cas_race_after_target_resolution_does_not_fill_a_newest_version(tmp_path, monkeypatch):
    repo = ConversationSessionRepository(tmp_path)
    s = repo.open("owner",owner_id="fixture")
    p = repo.begin("owner",s["session_id"],s["revision"],"request.seed","plan","fixture")
    c = target_projection(p)
    s = repo.finish("owner",s["session_id"],p["revision"],"request.seed",status="SUCCEEDED",answer="ok",
        update=proposal(c,mode="UPDATE",focus="NEW",title="plan",changes=[target_change(c,"old time")]))
    p = repo.begin("owner",s["session_id"],s["revision"],"request.old","old request","fixture")
    c = target_projection(p)
    old_candidate = proposal(c,mode="UPDATE",changes=[target_change(c,"stale overwrite",old=c["interpretations"][0],operation="REPLACE")])
    original_write = repo._write
    competing, winner = [False], []
    def race_write(state, expected):
        if not competing[0]:
            competing[0] = True
            stop = repo.finish("owner",s["session_id"],p["revision"],"request.old",status="CANCELLED")
            newer = repo.begin("owner",s["session_id"],stop["revision"],"request.new","new owner instruction","fixture")
            now = target_projection(newer)
            winner.append(repo.finish("owner",s["session_id"],newer["revision"],"request.new",status="SUCCEEDED",answer="ok",
                update=proposal(now,mode="UPDATE",changes=[target_change(now,"winner time",old=now["interpretations"][0],operation="REPLACE")])))
        return original_write(state,expected)
    monkeypatch.setattr(repo,"_write",race_write)
    with pytest.raises(ConversationSessionError,match="C2_SESSION_REVISION_CONFLICT"):
        repo.finish("owner",s["session_id"],p["revision"],"request.old",status="SUCCEEDED",answer="ok",update=old_candidate)
    assert repo.load("owner")==winner[0]
    assert repo.load("owner")["items"][0]["content"]=="winner time"


SCENARIOS = [
    ("读书安排", "重新约定：明天读两章，只讨论。", "明天", "两章", "今天只读一章，其他不变。", "今天", "一章"),
    ("周末步行", "新安排：周六走四公里，先商量。", "周六", "四公里", "换到周日，两公里就好。", "周日", "两公里"),
]


@pytest.mark.parametrize("scene", SCENARIOS)
def test_formal_worker_uses_published_targets_with_old_uncommitted_history(tmp_path, scene):
    title, first, before_time, before_quantity, edit, after_time, after_quantity = scene
    calls = []
    def respond(body):
        c = wire_context(body)["conversation_session"]
        actions = semantic_action_properties(body)
        if c["interpretations"]:
            assert set(actions["REPLACE"]["target_ref"]["enum"]) == {i["target_ref"] for i in c["interpretations"]}
        else:
            assert "REPLACE" not in actions
        n = len(calls)
        calls.append(c)
        if n == 0:
            assert not c["interpretations"] and not c["topics"] and set(actions) == {"CREATE_TOPIC"}
            p = proposal(c, mode="UPDATE", focus="NEW", title=title, changes=[target_change(c,title,kind="PLAN"),
                target_change(c,before_time), target_change(c,before_quantity)])
        elif n == 1:
            p = proposal(c,mode="UPDATE",changes=[target_change(c,after_time,old=next(i for i in c["interpretations"] if i["content"]==before_time),operation="REPLACE"),
                target_change(c,after_quantity,old=next(i for i in c["interpretations"] if i["content"]==before_quantity),operation="REPLACE")])
        elif n == 3:
            p = proposal(c,mode="UPDATE",focus="WITHDRAW",topic_id=c["focus_topic_id"],
                changes=[target_change(c,"",old=i,operation="WITHDRAW") for i in c["interpretations"]])
        elif n == 4:
            assert not c["interpretations"] and c["withdrawn_interpretations"]
            p = proposal(c,mode="UPDATE",focus="NEW",title="new plan",changes=[target_change(c,"new plan",kind="PLAN")])
        elif n == 5:
            p = proposal(c,mode="UPDATE",changes=[target_change(c,"bad target",old=c["interpretations"][0],operation="REPLACE")])
            p["changes"][0]["target_ref"] = "c2.item.nonexistent"
        else:
            p = proposal(c)
        return candidate(body,p,answer="fixture reply")
    with local_models(respond) as (http,base):
        service,_ = connected_service(tmp_path,base)
        state = attach(service,tmp_path)
        repo = service._sessions
        old = repo.begin("local_owner",state["session_id"],state["revision"],"request.old.failed","old historical plan",service._session_owner_id)
        old = repo.finish("local_owner",state["session_id"],old["revision"],"request.old.failed",status="FAILED",answer="old uncommitted plan",error_code="C2_ITEM_VERSION_CONFLICT")
        sid, rev = old["session_id"], old["revision"]
        for n,text in enumerate([first,edit,"聊聊今天的心情。","取消原安排。","重新建立一项计划。","不应猜测不存在的目标。"]):
            result = chat_and_confirm(service, user_text=text,session_id=sid,expected_revision=rev).to_dict()
            saved = repo.load("local_owner")
            active = [i for i in saved["items"] if i["status"]!="WITHDRAWN"]
            if n == 5:
                assert not result["ok"] and result["reason"]=="C2_ITEM_TARGET_REF_NOT_FOUND" and result["failure_stage"]=="TARGET"
                assert [i["content"] for i in active]==["new plan"]
            else:
                assert result["ok"] and not result["execution_authority"]
            if n == 0: assert len(active)==3
            if n == 1:
                assert [i["content"] for i in active]==[title,after_time,after_quantity]
                assert [i["version"] for i in active]==[1,2,2]
            if n == 2: assert result["session"]["semantic_state"]["last_receipt"]["status"]=="UNCHANGED"
            if n == 3: assert not active and len(saved["items"])==3
            if n == 4:
                assert len(active)==1 and active[0]["version"]==1
                assert active[0]["item_id"] not in {i["item_id"] for i in saved["items"] if i["status"]=="WITHDRAWN"}
            rev = saved["revision"]
        before = repo.load("local_owner")
        service.close()
        service,_ = connected_service(tmp_path,base)
        service._sessions = ConversationSessionRepository(tmp_path / "sessions")
        assert service.session_open()["semantic_state"]["active_items"]==1
        assert service._sessions.load("local_owner")==before
        assert len(http.requests)==6
        service.close()


def test_one_shot_capture_records_actual_wire_structure_without_private_text(tmp_path):
    def respond(body):
        c = wire_context(body)["conversation_session"]
        change = item(c, "PRIVATE_SEMANTICS", kind="PLAN")
        change.update(operation="REPLACE", item_id="item.PRIVATE_IDENTIFIER", expected_version=2)
        return candidate(body, proposal(c, mode="UPDATE", focus="NEW", title="PRIVATE_TOPIC", changes=[change]), answer="PRIVATE_REPLY")
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        s = attach(service, tmp_path)
        result = chat_and_confirm(service, user_text="PRIVATE_USER", session_id=s["session_id"], expected_revision=s["revision"], capture_item_diagnostics=True).to_dict()
        assert not result["ok"]
        capture = result["diagnostics"]["item_candidate"]
        assert capture["snapshot"]["items"] == []
        assert capture["candidate"]["changes"][0]["operation"] == "REPLACE"
        assert capture["candidate"]["changes"][0]["item_id"] == "item.0"
        assert capture["candidate"]["changes"][0]["expected_version"] == 2
        assert len(capture["raw_candidate_sha256"]) == 64 and capture["text_redacted"]
        assert "PRIVATE_" not in json.dumps(service.health()["last"])
        assert len(http.requests) == 1
        service.close()


def test_captured_real_gemma_noop_is_never_reported_as_an_applied_plan(tmp_path):
    fixture = json.loads((Path(__file__).parent / "fixtures" / "conversation_c2_gemma_legacy_noop.json").read_text(encoding="utf-8"))
    assert fixture["provenance"] == "REAL_GEMMA_LEGACY_NOOP_NOT_VERSION_FAILURE"
    assert fixture["model_id"] == "gemma3:12b" and fixture["worker_trace_verified"]
    captured = fixture["capture"]
    assert captured["snapshot"]["active_items"] == 0
    assert captured["candidate"]["mode"] == "UNCHANGED" and not captured["candidate"]["changes"]
    assert captured["raw_candidate_sha256"] == "09a156c47aafc03ba81ea9371db2720853b9bd428072e38978edb8d2f6b4b849"
    def respond(body):
        c = wire_context(body)["conversation_session"]
        p = deepcopy(captured["candidate"])
        # Only bind the redacted session envelope; preserve Gemma's operation.
        p.update(session_id=c["session_id"], base_revision=c["base_revision"])
        return candidate(body, p, answer="redacted real-output replay")
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        s = attach(service, tmp_path)
        result = chat_and_confirm(service, user_text="a new agreement, discussion only", session_id=s["session_id"], expected_revision=s["revision"]).to_dict()
        assert result["ok"] and not result["semantic_update_applied"] and not result["execution_authority"]
        assert result["session"]["semantic_state"]["last_receipt"]["status"] == "UNCHANGED"
        assert not service._sessions.load("local_owner")["items"] and len(http.requests) == 1
        service.close()


@pytest.mark.parametrize("scene", ["learning agreement", "household schedule"])
def test_real_gemma_missing_item_failure_replay_and_bounded_target_recovery(tmp_path, scene):
    fixture = json.loads((Path(__file__).parent / "fixtures" / "conversation_c2_gemma_item_failure.json").read_text(encoding="utf-8"))
    assert fixture["provenance"] == "REAL_GEMMA_LEGACY_ITEM_TARGET_FAILURE"
    assert fixture["model_id"] == "gemma3:12b" and fixture["worker_trace_verified"] and fixture["http_call_count"] == 1
    capture = fixture["capture"]
    assert not capture["snapshot"]["items"] and not capture["snapshot"]["topics"]
    assert capture["raw_candidate_sha256"] == "e7781396ae00d750cff71e4e256616bddfac39030e8a4f35b95519994bc880c5"
    actual = capture["candidate"]
    assert actual["changes"][0]["operation"] == "REPLACE" and actual["changes"][0]["expected_version"] == 1
    calls = []
    def respond(body):
        c = wire_context(body)["conversation_session"]
        n = len(calls)
        calls.append(c)
        if n == 0:
            props = body["format"]["properties"]["session_update"]["properties"]["changes"]["items"]["properties"]
            assert "item_id" in props and "target_ref" not in props
            p = deepcopy(actual)
            # Rebind redacted identities only; retain the real operation, unknown
            # target, version, kind and scope, without inventing an ideal output.
            p.update(session_id=c["session_id"], base_revision=c["base_revision"])
            p["changes"][0]["source_ref"] = c["current_turn"]["user_source_ref"]
        else:
            assert not c["interpretations"] and set(semantic_action_properties(body)) == {"CREATE_TOPIC"}
            p = proposal(c, mode="CLARIFY") if n == 1 else proposal(c, mode="UPDATE", focus="NEW", title=scene,
                changes=[target_change(c, scene, kind="PLAN")])
        return candidate(body, p, answer="sanitized replay" if n == 0 else "synthetic recovery", clarification=n == 1)
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        s = attach(service, tmp_path)
        failed = chat_and_confirm(service, user_text="modify the historical plan", session_id=s["session_id"], expected_revision=s["revision"],
            client_turn_id="turn.real-replay", capture_item_diagnostics=True, legacy_item_contract=True).to_dict()
        assert not failed["ok"] and failed["reason"] == "C2_ITEM_TARGET_NOT_FOUND" and failed["failure_stage"] == "TARGET"
        assert failed["answer"] == "sanitized replay" and not failed["semantic_update_applied"]
        assert not service._sessions.load("local_owner")["items"]
        assert failed["session"]["semantic_state"]["last_receipt"]["status"] == "REJECTED"
        clarified = chat_and_confirm(service, user_text="modify the historical plan", session_id=s["session_id"], expected_revision=failed["session"]["revision"],
            client_turn_id="turn.real-replay", retry_request_id=failed["request_id"]).to_dict()
        assert clarified["ok"] and not clarified["semantic_update_applied"], {k:clarified.get(k) for k in ("reason", "detail", "failure_stage")}
        saved = service._sessions.load("local_owner")
        assert saved["sequence"] == 1 and len(saved["events"][0]["attempts"]) == 1
        assert not saved["items"]
        created = chat_and_confirm(service, user_text="new explicit " + scene, session_id=s["session_id"], expected_revision=saved["revision"]).to_dict()
        assert created["ok"] and created["semantic_update_applied"] and not created["execution_authority"]
        active = service._sessions.load("local_owner")["items"]
        assert len(active) == 1 and active[0]["version"] == 1 and active[0]["content"] == scene
        assert active[0]["item_id"] != actual["changes"][0]["item_id"]
        assert len(http.requests) == 3
        service.close()
