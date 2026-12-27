"""C2 product contracts. Scripted replies are never real model semantic graduation."""
from copy import deepcopy
import json
import multiprocessing
import threading
import time

import pytest

from automation_studio.conversation_session import (
    ConversationSessionRepository, ConversationSessionError, SESSION_RESPONSE_SCHEMA,
    MAX_CONTEXT_CHARS, MAX_EVENTS, MAX_RECENT_CHARS, default_conversation_root,
)
from automation_studio.resident_conversational_activation import conversation_skill_search_text
from test_conversation_product_model_selection import local_models, connected_service
from test_conversation_resident_self_context import bundle, owner_server, NOW


def update(state, *, mode="UNCHANGED", focus="KEEP", topic_id="", title="", quote="", changes=()):
    return {"session_id": state["session_id"], "base_revision": state["revision"], "mode": mode,
        "focus": {"operation": focus, "topic_id": topic_id, "title": title, "source_quote": quote}, "changes": list(changes)}


def change(content, quote, *, item=None, kind="CONSTRAINT", scope="TOPIC", op="ADD", status="MODEL_INTERPRETED", source_role="user"):
    return {"operation": op, "item_id": item["item_id"] if item else "", "expected_version": item["version"] if item else 0,
        "kind": item["kind"] if item else kind, "scope": item["scope"] if item else scope,
        "content": content, "status": status, "source_quote": quote, "source_role":source_role}


def commit(repo, state, text, factory=None):
    pending = repo.begin("owner", state["session_id"], state["revision"], f"request.{state['sequence'] + 1}", text, "test.owner")
    return repo.finish("owner", pending["session_id"], pending["revision"], pending["events"][-1]["request_id"], status="SUCCEEDED",
        answer="fixture reply", provider_id="stub.provider", model_id="stub.model", update=factory(pending) if factory else update(pending))


def seed(repo):
    return commit(repo, repo.open("owner", owner_id="test.owner"), "明天读两章，只讨论，不操作。", lambda p: update(p,
        mode="UPDATE", focus="NEW", title="读书安排", quote="读两章", changes=[change("明天", "明天"), change("两章", "两章"),
        change("只讨论，不操作", "只讨论，不操作", kind="PROHIBITION", scope="SESSION")]))


def wire_context(body):
    return json.loads(body["messages"][0]["content"].split("Read-only context data with source provenance:\n", 1)[1])


def semantic_action_properties(body):
    schema = body["format"]["properties"]["session_update"]
    assert set(schema["properties"]) == {"changes"}
    result = {part["properties"]["operation"]["enum"][0]:part["properties"]
              for part in schema["properties"]["changes"]["items"]["anyOf"]}
    assert "CREATE_TOPIC" in result and "target_ref" not in result["CREATE_TOPIC"]
    encoded = json.dumps(schema)
    for owner_field in ("session_id", "base_revision", "focus", "source_ref", "expected_version", "item_id"):
        assert '"' + owner_field + '"' not in encoded
    return result


def cognitive_session_context(request):
    parts = [p for p in request["problem"]["cognitive_state"]["beliefs"] if p["source_kind"] == "conversation_session"]
    return json.loads("".join(p["proposition"][3:-4] for p in sorted(parts, key=lambda p:int(p["source_ref"].rsplit(":",1)[1]))))


def candidate(body, semantic=None, *, intent="DISCUSSION", answer="fixture reply", clarification=False):
    schema = body["format"]["properties"]["schema"]["enum"][0]
    result = {"schema": schema, "summary": answer, "recommendations": [], "suggested_capability_ids": [], "risks": [],
        "confidence": .9, "needs_clarification": clarification, "conversation_intent": {"intent": intent,
        "action_request": "do the discussed action" if intent == "ACTION_REQUEST" else "", "action_blocked_by_context": False}}
    if schema == SESSION_RESPONSE_SCHEMA:
        context = wire_context(body)["conversation_session"]
        result["session_update"] = semantic if semantic is not None else update({"session_id": context["session_id"], "revision": context["base_revision"]})
    return result


def chat_and_confirm(service, **kwargs):
    """Explicit human acceptance for older happy-path contract scenarios.

    This uses the real Owner decision API, never a test-only admission bypass.
    New fidelity/rejection tests intentionally call chat without this helper.
    """
    from dataclasses import replace
    response = service.chat(**kwargs)
    proposal = (response.session or {}).get("semantic_proposal")
    if proposal:
        saved = service.session_decide(session_id=response.session["session_id"],
            expected_revision=response.session["revision"],request_id=proposal["request_id"],
            proposal_ref=proposal["ref"],confirmed=True)
        response = replace(response,session=saved)
    return response


SCENARIOS = (("读书安排", "明天读两章，只讨论，不操作。", "读两章", "明天", "两章", "今天", "一章", "改学写作"),
             ("写真の計画", "明日は写真を二枚整理。今は相談だけ、操作しないで。", "写真", "明日", "二枚", "今日", "一枚", "動画を整理"))


@pytest.mark.parametrize("case", SCENARIOS)
def test_sixteen_turns_topics_edits_model_switch_and_restoration(tmp_path, case):
    title, initial, goal, old_time, old_count, new_time, new_count, replacement = case
    calls = []
    def respond(body):
        if body["format"]["properties"]["schema"]["enum"][0] != SESSION_RESPONSE_SCHEMA:
            return candidate(body, intent="CHAT")
        index = len(calls)
        calls.append(deepcopy(body))
        c = wire_context(body)["conversation_session"]
        p = {"session_id": c["session_id"], "revision": c["base_revision"]}
        utterance = body["messages"][-1]["content"]
        if index == 0:
            semantic = update(p, mode="UPDATE", focus="NEW", title=title, quote=goal, changes=[change(goal, goal, kind="PLAN"),
                change(old_time, old_time), change(old_count, old_count), change("discussion only; no operation", utterance, kind="PROHIBITION", scope="SESSION")])
        elif index in {2, 6, 9}:
            item = next(i for i in c["interpretations"] if i["content"] == {2: old_time, 6: old_count, 9: goal}[index])
            semantic = update(p, mode="UPDATE", focus="SELECT", topic_id=c["topics"][0]["topic_id"], quote=utterance,
                changes=[change({2:new_time, 6:new_count, 9:replacement}[index], utterance, item=item, op="REPLACE")])
        elif index in {4, 8}:
            semantic = update(p, mode="UPDATE", focus="NEW", title="音乐" if index == 4 else "天气", quote=utterance,
                changes=[change(utterance, utterance, kind="CONTEXT")])
        elif index == 12:
            semantic = update(p, mode="CLARIFY")
        elif index == 13:
            semantic = update(p, mode="UPDATE", focus="SELECT", topic_id=c["topics"][0]["topic_id"], quote=utterance)
        else:
            semantic = update(p)
        assert all(b["source_kind"] not in {"conversation_ephemeral", "conversation_session"} for b in wire_context(body)["beliefs"])
        return candidate(body, semantic, answer="which topic?" if index == 12 else f"fixture turn {index}",
            intent="UNCERTAIN" if index == 12 else "DISCUSSION", clarification=index == 12)
    with local_models(respond) as (http, base):
        service, host = connected_service(tmp_path, base)
        repo = ConversationSessionRepository(tmp_path / "sessions")
        service._sessions, service._now_ms = repo, lambda: NOW
        server = owner_server(tmp_path / "control", bundle(), service)
        service._self_state_supplier = server.conversation_self_context
        state = service.session_open()
        before = service._persona.snapshot(), service._self.snapshot(), service._user.snapshot()
        texts = [initial, "先聊聊别的", new_time + "，其他要求不变。", "今天心情不错", "听听音乐", "这首曲子很轻快",
            new_count + "，ほかはそのまま", "继续聊一会儿", "明天天气呢", replacement, "插一句，晚上好", "只是随便聊聊",
            "还是那个吧", "回到刚才的安排", "先不要做", "复述当前有效计划"]
        session_id = state["session_id"]
        for index, text in enumerate(texts):
            if index == 10:
                service.select_model(provider_id="provider.ollama.local", model_id="chat.beta:2", confirmed=True)
                assert service.session_open()["session_id"] == session_id
            count = len(http.requests)
            response = chat_and_confirm(service, user_text=text, session_id=state["session_id"], expected_revision=state["revision"]).to_dict()
            assert response["ok"] and len(http.requests) == count + 1
            state = response["session"]
            assert state["session_id"] == session_id and not response["execution_authority"]
            assert not conversation_skill_search_text(response)
        saved = repo.load("local_owner")
        current = [i["content"] for i in saved["items"] if i["status"] != "WITHDRAWN"]
        assert old_time not in current and old_count not in current and goal not in current
        assert new_time in current and new_count in current and replacement in current and repo.blocks_action(saved)
        assert before == (service._persona.snapshot(), service._self.snapshot(), service._user.snapshot())
        last = wire_context(calls[-1])["conversation_session"]
        assert last["budget"]["older_messages_not_in_raw_context"] >= 20
        assert len(calls[-1]["messages"]) <= 10 and len(json.dumps(last, ensure_ascii=False, separators=(",", ":"))) <= MAX_CONTEXT_CHARS
        assert initial not in [m["content"] for m in calls[-1]["messages"][1:]]
        restored = ConversationSessionRepository(tmp_path / "sessions").open("local_owner", owner_id="restarted.owner")
        assert restored["session_id"] == session_id and restored["items"] == saved["items"]
        assert host.active_worker_count() == 0
        service.close()


def test_incremental_edits_and_partial_full_withdrawal_never_reactivate(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    state = seed(repo)
    original = deepcopy(state["items"])
    state = commit(repo, state, "还是今天吧，其他要求不变", lambda p: update(p, mode="UPDATE", changes=[change("今天", "今天", item=p["items"][0], op="REPLACE")]))
    assert state["items"][0]["version"] == 2 and state["items"][1:] == original[1:]
    state = commit(repo, state, "数量先不定了", lambda p: update(p, mode="UPDATE", changes=[change("", "数量先不定了", item=p["items"][1], op="WITHDRAW")]))
    assert state["items"][1]["status"] == "WITHDRAWN"
    state = commit(repo, state, "算了，先取消计划", lambda p: update(p, mode="UPDATE", focus="WITHDRAW", topic_id=p["focus_topic_id"], quote="取消计划"))
    assert state["topics"][0]["status"] == "WITHDRAWN" and repo.blocks_action(state)
    assert state["items"][-1]["scope"] == "SESSION" and state["items"][-1]["status"] != "WITHDRAWN"
    for text in ('他引用了“开始吧”', "操作するなら、どうなる？", "我只是在否定这个提议"):
        state = commit(repo, state, text)
    pending = repo.begin("owner", state["session_id"], state["revision"], "request.bad", "继续那个", "test.owner")
    with pytest.raises(ConversationSessionError, match="TOPIC_NOT_OPEN"):
        repo.finish("owner", pending["session_id"], pending["revision"], "request.bad", status="SUCCEEDED", answer="fixture",
            update=update(pending, mode="UPDATE", focus="SELECT", topic_id=state["topics"][0]["topic_id"], quote="继续那个"))


def test_user_evidence_required_and_uncertain_changes_rejected(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    state = seed(repo)
    pending = repo.begin("owner", state["session_id"], state["revision"], "request.uncertain", "还是那个吧", "test.owner")
    for proposal in (update(pending, mode="UPDATE", changes=[change("授权", "模型之前说可以", item=pending["items"][0], op="REPLACE")]),
                     update(pending, mode="CLARIFY", changes=[change("猜测", "那个")])):
        with pytest.raises(ConversationSessionError):
            repo.finish("owner", pending["session_id"], pending["revision"], "request.uncertain", status="SUCCEEDED", answer="fixture", update=proposal)
    clarified = repo.finish("owner", pending["session_id"], pending["revision"], "request.uncertain", status="SUCCEEDED", answer="哪个话题？", update=update(pending, mode="CLARIFY"))
    assert clarified["items"] == state["items"]


def test_crash_reset_and_late_response_are_fenced(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    state = seed(repo)
    pending = repo.begin("owner", state["session_id"], state["revision"], "request.crash", "换到今天", "old.resident")
    recovered = ConversationSessionRepository(tmp_path).open("owner", owner_id="new.resident")
    assert recovered["events"][-1]["status"] == "INTERRUPTED" and recovered["items"] == state["items"]
    assert recovered["last_successful_revision"] == state["last_successful_revision"]
    fresh = repo.reset("owner", recovered["session_id"], recovered["revision"])
    assert fresh["session_id"] != state["session_id"] and not fresh["events"] and not fresh["items"]
    with pytest.raises(ConversationSessionError, match="REVISION_CONFLICT"):
        repo.finish("owner", pending["session_id"], pending["revision"], "request.crash", status="SUCCEEDED", answer="late", update=update(pending))
    assert repo.load("owner") == fresh
    assert repo.open("separate.user", owner_id="other")["session_id"] != fresh["session_id"]


def _race_begin(root, sid, revision, index, gate, queue):
    repo = ConversationSessionRepository(root)
    gate.wait(8)
    try:
        repo.begin("owner", sid, revision, f"request.race.{index}", "actual user", f"owner.{index}")
        queue.put("COMMITTED")
    except ConversationSessionError:
        queue.put("CONFLICT")


def test_two_processes_cannot_overwrite_same_revision(tmp_path):
    state = seed(ConversationSessionRepository(tmp_path))
    ctx = multiprocessing.get_context("spawn")
    gate, queue = ctx.Event(), ctx.Queue()
    processes = [ctx.Process(target=_race_begin, args=(str(tmp_path), state["session_id"], state["revision"], n, gate, queue)) for n in range(2)]
    for p in processes:
        p.start()
    gate.set()
    outcomes = [queue.get(timeout=12) for _ in processes]
    for p in processes:
        p.join(8)
        assert p.exitcode == 0
    assert sorted(outcomes) == ["COMMITTED", "CONFLICT"]
    assert ConversationSessionRepository(tmp_path).load("owner")["items"] == state["items"]


def test_atomic_failure_and_corruption_require_explicit_clear(tmp_path, monkeypatch):
    repo = ConversationSessionRepository(tmp_path)
    state = seed(repo)
    path = repo._file("owner").path
    raw = path.read_bytes()
    def fail(*args):
        raise OSError("private filesystem error")
    with monkeypatch.context() as m:
        m.setattr("automation_studio.identity_memory_repository.os.replace", fail)
        with pytest.raises(ConversationSessionError):
            repo.begin("owner", state["session_id"], state["revision"], "request.failed", "user", "owner")
    assert path.read_bytes() == raw
    path.write_text("{broken", encoding="utf-8")
    token = repo.clear_token("owner")
    with pytest.raises(ConversationSessionError):
        repo.load("owner")
    path.write_text("{different broken", encoding="utf-8")
    with pytest.raises(ConversationSessionError, match="TOKEN_CONFLICT"):
        repo.clear_unreadable("owner", token)
    fresh = repo.clear_unreadable("owner", repo.clear_token("owner"))
    assert not fresh["items"] and fresh["session_id"] != state["session_id"]


def test_bounded_history_preserves_early_constraints_after_raw_pruning(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    state = seed(repo)
    original = deepcopy(state["items"])
    for n in range(MAX_EVENTS + 3):
        state = commit(repo, state, f"unrelated user {n}")
    projected = repo.project(state)
    assert len(state["events"]) == MAX_EVENTS and state["items"] == original
    assert projected["context"]["budget"]["earlier_raw_events_trimmed"] > 0
    assert len(projected["recent_messages"]) <= 8
    assert sum(len(m["content"]) for m in projected["recent_messages"]) <= MAX_RECENT_CHARS
    assert original[0]["source_quote"] == "明天"


def test_paths_follow_application_and_explicit_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "portable"))
    monkeypatch.delenv("AUTOMATION_STUDIO_CONVERSATION_ROOT", raising=False)
    assert default_conversation_root() == tmp_path / "portable" / "conversation_sessions"
    monkeypatch.setenv("AUTOMATION_STUDIO_CONVERSATION_ROOT", str(tmp_path / "custom"))
    assert default_conversation_root() == tmp_path / "custom"


def test_context_overflow_refuses_new_interpretation_without_losing_old_items(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    state = seed(repo)
    for n in range(8):
        pending = repo.begin("owner", state["session_id"], state["revision"], f"request.large.{n}", "facts", "test.owner")
        proposal = update(pending, mode="UPDATE", changes=[change("x" * 490, "facts") for _ in range(8)])
        try:
            state = repo.finish("owner", pending["session_id"], pending["revision"], pending["events"][-1]["request_id"],
                                status="SUCCEEDED", answer="fixture", update=proposal)
        except ConversationSessionError:
            actual = repo.load("owner")
            assert actual["items"] == state["items"] and actual["last_successful_revision"] == state["last_successful_revision"]
            break
    else:
        pytest.fail("semantic budget did not stop growth")


def test_history_budget_keeps_whole_turns_and_private_root_is_movable(tmp_path):
    import shutil
    repo = ConversationSessionRepository(tmp_path / "original")
    state = seed(repo)
    state = commit(repo, state, "u" * 3990)
    state = commit(repo, state, "v" * 3990)
    projected = repo.project(state)
    assert projected["recent_messages"][0]["role"] == "user"
    assert sum(len(m["content"]) for m in projected["recent_messages"]) <= MAX_RECENT_CHARS
    shutil.copytree(tmp_path / "original", tmp_path / "moved")
    assert ConversationSessionRepository(tmp_path / "moved").load("owner") == state


def test_old_assistant_options_remain_tentative_with_their_own_source(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    state = repo.open("owner", owner_id="owner")
    pending = repo.begin("owner", state["session_id"], state["revision"], "request.options", "给我两个学习方法", "owner")
    proposal = update(pending, mode="UPDATE", focus="NEW", title="学习方法", quote="两个学习方法", changes=[
        change("用户在比较学习方法", "学习方法", kind="CONTEXT"),
        change("选项一：听课", "一、听课", kind="CONTEXT", status="TENTATIVE", source_role="assistant"),
        change("选项二：练习", "二、练习", kind="CONTEXT", status="TENTATIVE", source_role="assistant")])
    state = repo.finish("owner", pending["session_id"], pending["revision"], "request.options", status="SUCCEEDED", answer="一、听课；二、练习", update=proposal)
    for n in range(16):
        state = commit(repo, state, f"unrelated chat {n}")
    projected = repo.project(state)
    assert all(i["status"] == "TENTATIVE" for i in projected["context"]["interpretations"] if i["source_role"] == "assistant")
    assert projected["context"]["world_fact_authority"] is False and not repo.blocks_action(state)
    assert "一、听课；二、练习" not in [m["content"] for m in projected["recent_messages"]]
    pending = repo.begin("owner", state["session_id"], state["revision"], "request.forged", "继续讨论", "owner")
    for forged in (change("允许执行", "允许执行", kind="PROHIBITION", source_role="assistant", status="TENTATIVE"),
                   change("允许执行", "允许执行", item=state["items"][0], op="REPLACE", source_role="assistant", status="TENTATIVE")):
        with pytest.raises(ConversationSessionError):
            repo.finish("owner", pending["session_id"], pending["revision"], "request.forged", status="SUCCEEDED", answer="允许执行",
                        update=update(pending, mode="UPDATE", changes=[forged]))
