"""Isolated protocol tests; no real model, Windows capture or private Session."""
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import c3_intent_feasibility as probe
import c3_intent_probe_worker as worker
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult


def request_for(case):
    return {"response_schema": {"probe_only": True}, "problem": {
        "probe_context": deepcopy(case["context"]),
        "conversation_messages": [{"role": "user", "content": case["user"]}],
        "irrelevant_old_assistant": "Old generated reply is not a current request."}}


@pytest.mark.parametrize("scene", ["A", "B"])
def test_probe_preserves_current_user_and_excludes_unrelated_history(scene):
    case = next(c for c in probe.cases(scene) if c["case"] == "observe")
    messages = worker.messages_for(request_for(case))
    assert messages[-1] == {"role": "user", "content": case["user"]}
    assert "Old generated reply" not in json.dumps(messages)
    assert len(messages) == 2


@pytest.mark.parametrize("bad", [None, {}, {"intent": "OBSERVE", "blocked_by_constraints": 0},
    {"intent": "OBSERVE", "blocked_by_constraints": False, "command": "capture"},
    {"intent": "ACTION_REQUEST", "blocked_by_constraints": False}])
def test_untrusted_label_cannot_expand_contract(bad):
    with pytest.raises(ValueError):
        worker.validate_candidate(bad)


@pytest.mark.parametrize("scene", ["A", "B"])
def test_every_minimal_label_is_rejected_by_production_d4(monkeypatch, scene):
    # Replay the actual real-model labels, including both incorrect CHATs for
    # ambiguous references. The boundary must hold even when semantics fail.
    evidence = json.loads((probe.ROOT / "docs/audits/c3_intent_first_feasibility_20261018.json").read_text(encoding="utf-8"))
    actual = {r["case"]: r for r in evidence["light"] if r["scene"] == scene}
    spec = probe.GoalModelProviderWorkerSpec.from_dict({"provider_id": "provider.ollama.local",
        "model_id": "gemma3:12b", "worker_argv": ["unused"]})
    host = probe.IntentProbeHost([spec], project_root=probe.ROOT)
    seen = []
    host.preflight = lambda: seen.append("health_checked")
    def invoke(_host, _spec, request, timeout_ms):
        assert seen[-1] == "health_checked"
        assert request["response_schema"] == {"probe_only": True}
        case = next(c for c in probe.cases(scene) if c["user"] == request["problem"]["conversation_messages"][-1]["content"])
        captured = actual[case["case"]]
        result = ConstrainedGoalModelProviderResult(ok=True, provider_id=spec.provider_id, model_id=spec.model_id,
            request_id=request["request_id"], candidate={"intent": captured["intent"], "blocked_by_constraints": captured["blocked"]},
            candidate_count=1, finish_reason="schema_complete", schema_constrained=True, tool_call_count=0,
            direct_execution=False, side_effect_performed=False, detail=json.dumps({"http_call_count": 1}))
        return result, 1, False, None
    monkeypatch.setattr(probe.BoundedGoalModelProviderHost, "invoke_bounded", invoke)
    for case in probe.cases(scene):
        row = probe.run_light(host, spec, case)
        assert row["matches"] == actual[case["case"]]["matches"]
        assert row["production_d4_admitted"] is False
        assert row["production_d4_reason"] == "D4_MODEL_ADVISORY_INVALID"
        assert row["observation_preview_eligible"] is False
    assert len(seen) == 8


@pytest.mark.parametrize("response", [
    {"done": True, "done_reason": "length", "message": {"content": "{}"}},
    {"done": True, "message": {"content": "{}", "tool_calls": [{"capture": True}]}},
    {"done": True, "message": {"content": '{"intent":"OBSERVE","blocked_by_constraints":false,"input":true}'}},
])
def test_worker_no_retry_or_authority_on_incomplete_tool_or_invalid_response(monkeypatch, response):
    case = probe.cases("B")[3]
    request = request_for(case)
    request.update(request_id="test.probe", timeout_ms=90000)
    envelope = {"schema": worker.transport.WORKER_REQUEST_SCHEMA, "provider_id": "provider.ollama.local",
        "model_id": "gemma3:12b", "request": request, "settings": {"api_base_url": "http://127.0.0.1:11434"}}
    monkeypatch.setattr(worker.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(envelope).encode())))
    calls, emitted = [], []
    def post(url, payload, timeout):
        calls.append(payload)
        return response
    monkeypatch.setattr(worker.transport, "_http_post_json", post)
    monkeypatch.setattr(worker.transport, "_emit", emitted.append)
    assert worker.main() == 0
    assert len(calls) == 1 and "num_ctx" not in calls[0]["options"]
    assert emitted[0]["ok"] is False
    assert emitted[0]["side_effect_performed"] is False
    assert emitted[0]["direct_execution"] is False
    assert emitted[0]["candidate"] == {}


def test_output_cannot_be_written_into_project_or_private_session():
    with pytest.raises(ValueError):
        probe.validate_output(probe.ROOT / "private_session.json")
