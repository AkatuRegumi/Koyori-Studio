"""Isolated protocol evidence, never a real-model semantic graduation.

The real D4/MT2/GTP3 and Worker request builder are used. Only the model's HTTP
response and the demonstration recorder are doubles; no GPU or desktop input.
"""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from automation_studio.cognitive_state import create_cognitive_state, CognitiveBudgetSnapshot
from automation_studio.deliberation_operation_scheduler import (
    DeliberationScheduler, DeliberationBudget, create_deliberation_operation,
)
from automation_studio.guided_teaching_conversation_mode import (
    GuidedTeachingConversationModeService, _model_advice_diagnostics,
)
from automation_studio.guided_teaching_model_intent_proposal import GuidedTeachingModelIntentProposalService
from automation_studio.guided_teaching_operation_contract import (
    OP_DEMONSTRATION_BEGIN, OP_LEARNING_PROGRESS, OP_VISUAL_PROBE,
)
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.guided_teaching_turn_dispatch import (
    GuidedTeachingTurnDispatchBridgeService, GuidedTeachingTurnDispatchError,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.reasoning_resource_adapters import LocalModelReasoningAdapter
from automation_studio.reasoning_resource_adapters import _strict_typed_advisor_response, ReasoningResourceAdapterError
from automation_studio.typed_advisor_escalation import (
    advisor_response_schema, validate_advisor_summary_enum, TypedAdvisorEscalationError,
)
from provider_workers import ollama_goal_model_worker as worker


class Projection:
    def __init__(self, *, subject="打开面板", completed=0):
        self.payload = {
            "available": True, "found": True, "session_id": "teaching.isolated",
            "session_revision": 0, "projection_hash": "sha256:isolated.current",
            "teaching_subject": subject, "stage": "READY_TO_TRY", "classroom_state": "ACTIVE",
            "required_human_input": {"required": True, "kind": "reference_image_or_teaching_instruction"},
            "learning_progress": {"completed_demonstration_number": completed},
            "next_step_options": [
                {"operation": op, "reason_code": "isolated", "human_input_required": op != OP_LEARNING_PROGRESS,
                 "admission_authority": False, "execution_authority": False}
                for op in (OP_DEMONSTRATION_BEGIN, OP_VISUAL_PROBE, OP_LEARNING_PROGRESS)
            ],
        }

    def snapshot(self, *, session_id=""):
        return deepcopy(self.payload)


class WorkerHost:
    def __init__(self, monkeypatch, *, summary, clarify=False):
        self.monkeypatch = monkeypatch
        self.candidate = {
            "schema": "typed_advisor_response_v0_1", "summary": summary,
            "recommendations": [], "suggested_capability_ids": [], "risks": [],
            "confidence": 0.73, "needs_clarification": clarify,
        }
        self.requests = []
        self.http_requests = []
        self.after_inference = None

    def resolve(self, provider_id, model_id):
        return self

    def request_lifecycle(self, request_id):
        found = any(r["request_id"] == request_id for r in self.requests)
        return {"found": found, "issued": found, "completed": found, "elapsed_ms": 1}

    def invoke_bounded(self, request, timeout_ms):
        self.requests.append(deepcopy(request))
        envelope = {"schema": worker.WORKER_REQUEST_SCHEMA, "provider_id": request["provider_id"],
                    "model_id": request["model_id"], "request": request, "settings": {}}
        emitted = []

        def http(url, payload, timeout):
            self.http_requests.append(deepcopy(payload))
            return {"done": True, "done_reason": "stop", "message": {"content": json.dumps(self.candidate)}}

        with self.monkeypatch.context() as m:
            m.setattr(worker.sys, "stdin", SimpleNamespace(buffer=BytesIO(json.dumps(envelope).encode())))
            m.setattr(worker, "_http_post_json", http)
            m.setattr(worker, "_emit", emitted.append)
            assert worker._main() == 0
        assert len(emitted) == 1
        data = emitted[0]
        result = ConstrainedGoalModelProviderResult(**{
            k: v for k, v in data.items() if k != "schema"
        })
        if self.after_inference:
            self.after_inference()
        return result, 1, False, None


class Recorder:
    def __init__(self):
        self.calls = []

    def begin(self, **kwargs):
        self.calls.append(kwargs)
        return {"ok": True, "reason": "ISOLATED_RECORDER_ONLY"}


def chain(monkeypatch, *, summary=OP_DEMONSTRATION_BEGIN, clarify=False, subject="打开面板", completed=0):
    projection = Projection(subject=subject, completed=completed)
    host = WorkerHost(monkeypatch, summary=summary, clarify=clarify)
    adapter = LocalModelReasoningAdapter(host=host, provider_id="isolated.provider", model_id="isolated.model")
    mt2 = GuidedTeachingModelIntentProposalService(model_reasoning_adapter=adapter)
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection, turn_admission_service=turns, model_intent_proposal_service=mt2,
    )
    recorder = Recorder()
    bridge = GuidedTeachingTurnDispatchBridgeService(
        projection_service=projection, turn_admission_service=turns, conversation_mode_service=conversation,
        actuation_context_service=None, teaching_session_service=None, visual_probe_service=None,
        failure_inspection_service=None, correction_verification_service=None, action_teaching_service=None,
        learning_feedback_service=None, demonstration_observation_service=recorder,
    )
    return projection, host, turns, conversation, recorder, bridge


@pytest.mark.parametrize("text,subject,completed", [
    ("接下来由我亲自操作给你看，请先跟着观察", "展开工具面板", 0),
    ("我想把刚才的操作再做一遍给你学习", "收起侧栏", 1),
])
def test_two_demonstration_intents_reach_gtp2_but_not_recorder_without_explicit_dispatch(monkeypatch, text, subject, completed):
    projection, host, turns, conversation, recorder, bridge = chain(monkeypatch, subject=subject, completed=completed)
    result = conversation.submit_turn(turn_id="isolated.demo", user_text=text, session_id="teaching.isolated")
    assert result["admitted"] is True
    assert result["admitted_operation"] == OP_DEMONSTRATION_BEGIN
    assert recorder.calls == []
    assert bridge.status()["dispatch_receipt_count"] == 0
    assert len(host.requests) == len(host.http_requests) == 1
    content = host.http_requests[0]["messages"][-1]["content"]
    assert host.http_requests[0]["format"]["properties"]["summary"]["enum"] == [
        OP_DEMONSTRATION_BEGIN, OP_VISUAL_PROBE, OP_LEARNING_PROGRESS, "NO_MATCH",
    ]
    for expected in (text, subject, "READY_TO_TRY", "ACTIVE", "看用户演示一遍", "看看这个 / 视觉尝试", "查看当前学习进度"):
        assert expected in content
    for instruction in ("human_input_required=true", "demonstration performed by the USER",
                        "do not default to the first option", "GTP2 remains", "GTP5 remains"):
        assert instruction in content
    diag = conversation.status()["last_model_call"]
    assert diag["advice"]["summary_option"] == OP_DEMONSTRATION_BEGIN
    assert diag["advice"]["needs_clarification"] is False
    assert diag["advice"]["confidence"] == 0.73
    assert diag["current_user_sha256"] == sha256(text.encode()).hexdigest()
    assert diag["advice"]["request_sha256"].startswith("sha256:")
    assert diag["advice"]["response_sha256"].startswith("sha256:")
    receipt = bridge.dispatch(turn_id="isolated.demo")
    assert receipt["dispatch_ok"] is True
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["source_turn_id"] == "isolated.demo"
    assert receipt["actuation_context_used"] == {}


@pytest.mark.parametrize("summary", ["NO_MATCH", OP_DEMONSTRATION_BEGIN])
def test_clarification_even_with_a_valid_selected_option_is_not_dispatch_authority(monkeypatch, summary):
    _, host, turns, conversation, recorder, bridge = chain(monkeypatch, summary=summary, clarify=True)
    text = "接着弄那个"
    result = conversation.submit_turn(turn_id="isolated.ambiguous", user_text=text, session_id="teaching.isolated")
    assert result["admitted"] is False
    assert result["model_invocation_outcome"] == "MODEL_CLARIFICATION_REQUIRED"
    diag = conversation.status()["last_model_call"]
    assert diag["terminal_status"] == "HUMAN_REQUIRED"
    assert diag["advice"]["needs_clarification"] is True
    assert diag["advice"]["summary_kind"] == ("NO_MATCH" if summary == "NO_MATCH" else "CURRENT_OPTION")
    assert turns.status()["recorded_turn_count"] == 0
    with pytest.raises(GuidedTeachingTurnDispatchError, match="GTP5_ADMITTED_TURN_REQUIRED"):
        bridge.dispatch(turn_id="isolated.ambiguous")
    assert recorder.calls == []
    assert len(host.http_requests) == 1


def test_cancel_does_not_infer_or_record(monkeypatch):
    _, host, turns, conversation, recorder, bridge = chain(monkeypatch)
    result = conversation.submit_turn(turn_id="isolated.cancel", user_text="先别继续了", session_id="teaching.isolated")
    assert result["admitted"] is False
    assert result["proposal_source"] == "deterministic_safety_stop"
    assert host.requests == []
    assert turns.status()["recorded_turn_count"] == 0
    assert recorder.calls == []


def test_free_text_candidate_is_hashed_not_exposed_in_status(monkeypatch):
    secret = "private-example-content-not-an-operation"
    _, _, _, conversation, _, _ = chain(monkeypatch, summary=secret)
    result = conversation.submit_turn(turn_id="isolated.other", user_text="处理一下", session_id="teaching.isolated")
    assert result["admitted"] is False
    status = conversation.status()
    assert secret not in json.dumps(status)
    diag = status["last_model_call"]["advice"]
    # The new enum rejects this in the Worker, before a typed D4 advisory
    # exists. Do not pretend an unavailable rejected payload was retained.
    assert diag["summary_kind"] == "UNAVAILABLE"
    assert diag["summary_option"] == ""
    assert "summary_sha256" not in diag


def test_state_change_during_model_call_still_rejects_gtp2(monkeypatch):
    projection, host, turns, conversation, recorder, bridge = chain(monkeypatch)
    host.after_inference = lambda: projection.payload.update(projection_hash="sha256:changed")
    result = conversation.submit_turn(turn_id="isolated.stale", user_text="请看我完整操作一次", session_id="teaching.isolated")
    assert result["admitted"] is False
    assert "GTP2_PROJECTION_STALE_OR_MISMATCH" in result["reason"]
    assert turns.status()["recorded_turn_count"] == 0
    assert recorder.calls == []


def test_diagnostic_whitelist_drops_arbitrary_fields_and_invalid_scalars():
    raw = {"model_advice_diagnostics": {
        "summary_kind": [], "summary_option": "private-text", "confidence": 10**1000,
        "needs_clarification": "false", "option_count": -1, "recent_context_count": 100,
        "summary_sha256": "not-a-hash", "raw_response": "private-text",
    }}
    diagnostic = _model_advice_diagnostics(raw, [])
    assert diagnostic["summary_kind"] == "UNAVAILABLE"
    assert diagnostic["summary_option"] == ""
    assert diagnostic["confidence"] is None
    assert diagnostic["needs_clarification"] is None
    assert "private-text" not in json.dumps(diagnostic)


@pytest.mark.parametrize("values", [
    [], ["same", "same"], [""], [" padded"], ["a\nb"], ["a\x7fb"], [False],
    "not-a-list", ["x" * 161], [str(i) for i in range(34)],
])
def test_summary_enum_bounds_reject_malformed_contracts_in_parent_and_worker(values):
    with pytest.raises(TypedAdvisorEscalationError):
        advisor_response_schema(summary_enum=values)
    with pytest.raises(ValueError):
        worker._advisor_response_json_schema({**advisor_response_schema(), "summary_enum": values})


def test_summary_enum_is_opt_in_copied_and_incompatible_with_conversation():
    default = advisor_response_schema()
    assert "summary_enum" not in default
    assert worker._advisor_response_json_schema(default)["properties"]["summary"] == {"type": "string"}
    conversation = advisor_response_schema(conversation=True)
    assert "summary_enum" not in conversation
    assert worker._advisor_response_json_schema(conversation)["properties"]["summary"] == {"type": "string"}
    values = [str(i) for i in range(33)]
    schema = advisor_response_schema(summary_enum=values)
    assert len(schema["summary_enum"]) == 33
    values[0] = "changed"
    assert schema["summary_enum"][0] == "0"
    with pytest.raises(TypedAdvisorEscalationError, match="MODE_INVALID"):
        advisor_response_schema(conversation=True, summary_enum=["x"])
    with pytest.raises(TypedAdvisorEscalationError, match="MODE_INVALID"):
        advisor_response_schema(session_context={}, summary_enum=["x"])
    with pytest.raises(ValueError, match="MODE_INVALID"):
        worker._advisor_response_json_schema({**conversation, "summary_enum": ["x"]})


@pytest.mark.parametrize("summary", ["开始教学", " " + OP_DEMONSTRATION_BEGIN, "teaching_session_start"])
def test_worker_and_parent_reject_nonmembers_even_with_schema_attestation(monkeypatch, summary):
    _, host, turns, conversation, recorder, _ = chain(monkeypatch, summary=summary)
    contract = advisor_response_schema(summary_enum=[OP_DEMONSTRATION_BEGIN, "NO_MATCH"])
    assert worker._advisor_response_mismatch(host.candidate, contract) == "summary_not_in_enum"
    with pytest.raises(ReasoningResourceAdapterError, match="SUMMARY_NOT_IN_ENUM"):
        _strict_typed_advisor_response(host.candidate, summary_enum=contract["summary_enum"])

    # A lying Provider skips Worker validation and claims schema_complete.
    # The actual D4 parent still rejects the non-member independently.
    def lying_provider(request, timeout_ms):
        host.requests.append(deepcopy(request))
        return ConstrainedGoalModelProviderResult(
            ok=True, provider_id=request["provider_id"], model_id=request["model_id"],
            request_id=request["request_id"], candidate=host.candidate, candidate_count=1,
            finish_reason="schema_complete", schema_constrained=True,
        ), 1, False, None
    monkeypatch.setattr(host, "invoke_bounded", lying_provider)
    result = conversation.submit_turn(turn_id="isolated.lying", user_text="请看我操作一遍", session_id="teaching.isolated")
    assert result["admitted"] is False
    assert result["model_error_code"] == "D4_MODEL_ADVISORY_INVALID"
    assert result["model_assisted_proposal"]["detail"] == "D4_MODEL_RESPONSE_SUMMARY_NOT_IN_ENUM"
    assert turns.status()["recorded_turn_count"] == 0
    assert recorder.calls == []


def test_no_match_without_clarification_is_still_not_an_operation(monkeypatch):
    _, _, turns, conversation, recorder, _ = chain(monkeypatch, summary="NO_MATCH", clarify=False)
    result = conversation.submit_turn(turn_id="isolated.no-match", user_text="这是个无关的问题", session_id="teaching.isolated")
    assert result["admitted"] is False
    assert result["model_invocation_outcome"] == "MODEL_NO_MATCH"
    assert turns.status()["recorded_turn_count"] == 0
    assert recorder.calls == []


def test_changed_options_change_generation_enum_and_cannot_reuse_old_id(monkeypatch):
    projection, host, turns, conversation, recorder, _ = chain(monkeypatch)
    first = conversation.preview(user_text="请看我操作一遍", session_id="teaching.isolated")
    assert first["ok"] is True
    projection.payload["next_step_options"] = [
        opt for opt in projection.payload["next_step_options"] if opt["operation"] != OP_DEMONSTRATION_BEGIN
    ]
    projection.payload["projection_hash"] = "sha256:new-options"
    second = conversation.preview(user_text="再看我操作一遍", session_id="teaching.isolated")
    assert second["ok"] is False
    assert OP_DEMONSTRATION_BEGIN in host.requests[0]["response_schema"]["summary_enum"]
    assert OP_DEMONSTRATION_BEGIN not in host.requests[1]["response_schema"]["summary_enum"]
    assert OP_DEMONSTRATION_BEGIN not in host.http_requests[-1]["format"]["properties"]["summary"]["enum"]
    assert turns.status()["recorded_turn_count"] == 0
    assert recorder.calls == []


def test_parent_ordinary_advisor_and_conversation_still_allow_natural_summary(monkeypatch):
    _, host, _, _, _, _ = chain(monkeypatch, summary="Ordinary natural advice.")
    assert _strict_typed_advisor_response(host.candidate)["summary"] == "Ordinary natural advice."
    conversational = {**host.candidate, "schema": "typed_advisor_conversation_response_v0_1",
                      "conversation_intent": {"intent": "CHAT", "action_request": "", "action_blocked_by_context": False}}
    assert _strict_typed_advisor_response(conversational, conversation=True)["summary"] == "Ordinary natural advice."
    assert worker._advisor_response_mismatch(host.candidate, advisor_response_schema()) == ""
    assert worker._advisor_response_mismatch(conversational, advisor_response_schema(conversation=True)) == ""


def reasoning_call(monkeypatch, summary):
    host = WorkerHost(monkeypatch, summary=summary)
    adapter = LocalModelReasoningAdapter(host=host, provider_id="isolated.provider", model_id="isolated.model")
    state = create_cognitive_state(goal_ref="isolated.goal", root_request_id="isolated.request",
                                   budget=CognitiveBudgetSnapshot(model_calls_remaining=1), now_ms=1000)
    scheduler = DeliberationScheduler(initial_state=state, budget=DeliberationBudget(max_cycles=1, max_model_calls=1, wall_clock_ms=1000))
    op = create_deliberation_operation(operation_kind="REQUEST_MODEL_REASONING", state=state, subject_ref="isolated")
    admission = scheduler.begin_operation(op, state=state)
    return host, adapter, {"admission": admission, "state": state, "prompt_text": "Isolated advice."}


def test_d4_default_request_is_unchanged_and_enum_is_in_request_identity(monkeypatch):
    host, adapter, kwargs = reasoning_call(monkeypatch, "Ordinary advice.")
    default = adapter.invoke(**kwargs)
    explicit_none = adapter.invoke(**kwargs, summary_enum=None)
    assert default.ok is True
    assert default.request_id == explicit_none.request_id
    assert host.requests[0] == host.requests[1]
    assert "summary_enum" not in host.requests[0]["response_schema"]
    host.candidate["summary"] = "one"
    first = adapter.invoke(**kwargs, summary_enum=["one", "NO_MATCH"])
    host.candidate["summary"] = "two"
    second = adapter.invoke(**kwargs, summary_enum=["two", "NO_MATCH"])
    assert first.ok and second.ok
    assert first.request_id != second.request_id
    assert first.request_sha256 != second.request_sha256


def test_d4_rejects_invalid_enum_or_conversation_mode_before_provider_issue(monkeypatch):
    host, adapter, kwargs = reasoning_call(monkeypatch, "Ordinary advice.")
    with pytest.raises(TypedAdvisorEscalationError):
        adapter.invoke(**kwargs, summary_enum=[])
    with pytest.raises(TypedAdvisorEscalationError, match="MODE_INVALID"):
        adapter.invoke(**kwargs, conversation=True, summary_enum=["one"])
    assert host.requests == []
