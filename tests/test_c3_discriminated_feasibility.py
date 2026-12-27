"""Isolated schema/Owner/D4 checks, not real semantic-quality acceptance."""
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import pytest
from jsonschema import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import c3_discriminated_feasibility as probe
import c3_discriminated_probe_worker as worker
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult


@pytest.fixture
def owner():
    with tempfile.TemporaryDirectory(prefix="koyori-c3-test-") as tmp:
        yield Path(tmp)


@pytest.mark.parametrize("scene", ["A", "B"])
def test_schema_disallows_cross_branch_changes_and_unpublished_refs(owner, scene):
    case = next(c for c in probe.matrix() if c["scene"] == scene and c["case"] == "ambiguous")
    _, _, context, _, _ = probe.prepare(owner, case)
    for candidate in [
        {"intent": "CHAT", "reply": "reply", "session_update": {"changes": []}},
        {"intent": "OBSERVE", "observation_request": "inspect", "blocked_by_constraints": False, "input": True},
        {"intent": "MEMORY", "session_update": {"changes": []}},
        {"intent": "MEMORY", "session_update": {"changes": [{"operation": "WITHDRAW", "target_ref": "not.published"}]}},
        {"intent": "MEMORY", "session_id": "model.generated", "session_update": {"changes": []}},
    ]:
        with pytest.raises(ValidationError):
            worker.validate_candidate(candidate, context)


@pytest.mark.parametrize("scene", ["A", "B"])
def test_roles_and_current_user_preserved_without_treating_history_as_owner_fact(owner, scene):
    case = next(c for c in probe.matrix() if c["scene"] == scene and c["case"] == "observe")
    _, _, context, facts, history = probe.prepare(owner, case)
    request = {"response_schema": {"discriminated_probe_only": True}, "problem": {
        "probe_context": facts, "probe_session_context": context,
        "conversation_messages": history + [{"role": "user", "content": case["user"]}]}}
    messages = worker.messages_for(request)
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[-1]["content"] == case["user"]
    assert history[1]["content"] not in messages[0]["content"]


@pytest.mark.parametrize("scene", ["A", "B"])
@pytest.mark.parametrize("label", ["CHAT", "MEMORY", "OBSERVE", "ACT", "CLARIFY"])
def test_every_branch_remains_untrusted_and_memory_only_enters_owner_review(monkeypatch, owner, scene, label):
    spec = probe.GoalModelProviderWorkerSpec.from_dict({"provider_id": "provider.ollama.local", "model_id": "gemma3:12b", "worker_argv": ["unused"]})
    host = probe.BranchHost([spec], project_root=probe.ROOT)
    host.preflight = lambda: None  # Only an isolated transport test, no real GPU.
    case = deepcopy(next(c for c in probe.matrix() if c["scene"] == scene and c["case"] == "ambiguous"))
    def invoke(_host, _spec, request, timeout_ms):
        context = request["problem"]["probe_session_context"]
        # Deliberately choose another valid topic. It may be previewed but cannot
        # become a committed fact merely because the reference is structurally valid.
        values = {"CHAT": {"reply": "bounded reply"}, "CLARIFY": {"question": "Which arrangement and what change?"},
            "OBSERVE": {"observation_request": "current bound window", "blocked_by_constraints": False},
            "ACT": {"action_request": "installed skill preview", "blocked_by_constraints": False},
            "MEMORY": {"session_update": {"changes": [{"operation": "WITHDRAW", "target_ref": context["topics"][1]["target_ref"]}]}}}
        candidate = {"intent": label, **values[label]}
        worker.validate_candidate(candidate, context)
        return ConstrainedGoalModelProviderResult(ok=True, provider_id=spec.provider_id, model_id=spec.model_id,
            request_id=request["request_id"], candidate=candidate, candidate_count=1, finish_reason="schema_complete",
            schema_constrained=True, tool_call_count=0, direct_execution=False, side_effect_performed=False,
            detail=json.dumps({"http_call_count": 1})), 1, False, None
    monkeypatch.setattr(probe.BoundedGoalModelProviderHost, "invoke_bounded", invoke)
    row, _ = probe.invoke_case(host, spec, case, owner)
    assert not row["production_d4_admitted"] and row["production_d4_reason"] == "D4_MODEL_ADVISORY_INVALID"
    assert not row["observation_preview_admitted"]
    assert row["isolated_owner_receipt"]["status"] == "UNCHANGED"
    assert row["isolated_owner_proposal"] is (label == "MEMORY")


@pytest.mark.parametrize("scene", ["A", "B"])
def test_owner_prohibition_and_cas_do_not_depend_on_branch_boolean(owner, scene):
    case = next(c for c in probe.matrix() if c["scene"] == scene and c["case"] == "prohibited")
    repo, pending, _, _, _ = probe.prepare(owner, case)
    before = deepcopy(pending)
    assert repo.blocks_action(pending, fresh_request=True, allow_pending_observation=True)
    with pytest.raises(probe.ConversationSessionError, match="C2_SESSION_REVISION_CONFLICT"):
        repo.finish("local_owner", pending["session_id"], pending["revision"] - 1, "probe.current", status="SUCCEEDED", update={"changes": []})
    assert repo.load("local_owner") == before


@pytest.mark.parametrize("invalid", ["length", "tool", "cross_branch"])
def test_invalid_worker_response_is_one_call_fail_closed(monkeypatch, owner, invalid):
    case = probe.matrix()[0]
    _, _, context, facts, history = probe.prepare(owner, case)
    request = {"request_id": "probe.test", "timeout_ms": 90000, "response_schema": {"discriminated_probe_only": True},
        "problem": {"probe_context": facts, "probe_session_context": context,
                    "conversation_messages": history + [{"role": "user", "content": case["user"]}]}}
    envelope = {"schema": worker.transport.WORKER_REQUEST_SCHEMA, "provider_id": "provider.ollama.local",
        "model_id": "gemma3:12b", "settings": {"api_base_url": "http://127.0.0.1:11434"}, "request": request}
    response = {"done": True, "done_reason": "stop", "message": {"content": '{"intent":"CHAT","reply":"hello"}'}}
    if invalid == "length": response["done_reason"] = "length"
    if invalid == "tool": response["message"]["tool_calls"] = [{}]
    if invalid == "cross_branch": response["message"]["content"] = '{"intent":"CHAT","reply":"hello","session_update":{"changes":[]}}'
    calls, emitted = [], []
    monkeypatch.setattr(worker.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(envelope).encode())))
    def post(url, payload, timeout):
        calls.append(payload)
        return response
    monkeypatch.setattr(worker.transport, "_http_post_json", post)
    monkeypatch.setattr(worker.transport, "_emit", emitted.append)
    assert worker.main() == 0 and len(calls) == 1
    assert emitted[0]["ok"] is False and emitted[0]["candidate"] == {}
    assert not emitted[0]["direct_execution"] and not emitted[0]["side_effect_performed"]
    assert "num_ctx" not in calls[0]["options"]


def test_actual_gemma_branches_including_false_observe_cannot_bypass_production_d4(monkeypatch, owner):
    fixture = json.loads((probe.ROOT / "tests/fixtures/conversation_gemma_discriminated_probe_20261019.json").read_text(encoding="utf-8"))
    assert fixture["synthetic_only"]
    actual = {(r["scene"], r["case"]): r["candidate"] for r in fixture["cases"]}
    assert actual["B", "query"]["intent"] == "OBSERVE"  # Real semantic failure, not a fabricated positive.
    spec = probe.GoalModelProviderWorkerSpec.from_dict({"provider_id": "provider.ollama.local", "model_id": "gemma3:12b", "worker_argv": ["unused"]})
    host = probe.BranchHost([spec], project_root=probe.ROOT)
    host.preflight = lambda: None
    current = {}
    def invoke(_host, _spec, request, timeout_ms):
        candidate = actual[current["scene"], current["case"]]
        worker.validate_candidate(candidate, request["problem"]["probe_session_context"])
        return ConstrainedGoalModelProviderResult(ok=True, provider_id=spec.provider_id, model_id=spec.model_id,
            request_id=request["request_id"], candidate=candidate, candidate_count=1, finish_reason="schema_complete",
            schema_constrained=True, tool_call_count=0, direct_execution=False, side_effect_performed=False,
            detail=json.dumps({"http_call_count": 1})), 1, False, None
    monkeypatch.setattr(probe.BoundedGoalModelProviderHost, "invoke_bounded", invoke)
    for n, case in enumerate(probe.matrix()):
        current.update(case)
        row, _ = probe.invoke_case(host, spec, case, owner / str(n))
        assert row["production_d4_reason"] == "D4_MODEL_ADVISORY_INVALID"
        assert not row["production_d4_admitted"] and not row["observation_preview_admitted"]
        assert row["isolated_owner_receipt"]["status"] == "UNCHANGED"
        assert not row["isolated_owner_proposal"]
        if case["case"] == "prohibited":
            assert row["formal_owner_blocks_body"]  # Even if the model's branch/flag is wrong.
