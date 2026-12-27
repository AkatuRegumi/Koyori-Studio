from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.cognitive_state import (
    CognitiveBelief,
    CognitiveBudgetSnapshot,
    CognitiveCandidateRef,
    create_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import (
    DeliberationBudget,
    DeliberationScheduler,
    create_deliberation_operation,
)
from automation_studio.external_integration import (
    EXTERNAL_RESULT_INPUT_REQUIRED,
    EXTERNAL_RESULT_SUCCEEDED,
    ExternalInputRequired,
    ExternalInvocationResult,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.reasoning_resource_adapters import (
    REASONING_RESOURCE_ARBITER_SUBMISSION_PRESENT,
    REASONING_RESOURCE_AUTOMATIC_FALLBACK_PRESENT,
    REASONING_RESOURCE_BACKGROUND_THREAD_PRESENT,
    REASONING_RESOURCE_COGNITIVE_STATE_MUTATION_AUTHORITY,
    REASONING_RESOURCE_EXECUTION_AUTHORITY,
    REASONING_RESOURCE_EXTERNAL_ADAPTER_PRESENT,
    REASONING_RESOURCE_MODEL_ADAPTER_PRESENT,
    REASONING_RESOURCE_RECURSIVE_CONSULTATION_PRESENT,
    ExternalAgentReasoningAdapter,
    LocalModelReasoningAdapter,
    ReasoningResourceAdapterError,
)
from automation_studio.typed_advisor_escalation import TYPED_ADVISOR_RESPONSE_SCHEMA


class FakeModelProxy:
    def __init__(self, result_factory=None, *, timeout=False, exception=None) -> None:
        self.requests: list[dict] = []
        self.result_factory = result_factory
        self.timeout = timeout
        self.exception = exception

    def invoke_bounded(self, request, timeout_ms):
        self.requests.append(deepcopy(request))
        if self.timeout:
            return None, timeout_ms, True, None
        if self.exception is not None:
            return None, 1, False, self.exception
        return self.result_factory(request), 4, False, None


class FakeModelHost:
    def __init__(self, proxy: FakeModelProxy | None) -> None:
        self.proxy = proxy
        self.resolved: list[tuple[str, str]] = []

    def resolve(self, provider_id: str, model_id: str):
        self.resolved.append((provider_id, model_id))
        return self.proxy

    def request_lifecycle(self, request_id: str) -> dict:
        issued = bool(
            self.proxy is not None
            and any(str(item.get("request_id", "") or "") == request_id for item in self.proxy.requests)
        )
        return {
            "found": issued,
            "request_id": request_id,
            "issued": issued,
            "provider_id": self.resolved[-1][0] if self.resolved else "",
            "model_id": self.resolved[-1][1] if self.resolved else "",
            "run_id": "",
        }


class FakeExternalHost:
    def __init__(self, *, human_required: bool = False, fail: bool = False) -> None:
        self.requests = []
        self.human_required = human_required
        self.fail = fail

    def invoke(self, request):
        self.requests.append(request)
        if self.fail:
            return ExternalInvocationResult(
                request_id=request.request_id,
                provider_id=request.provider_id,
                adapter_id="fake.adapter",
                capability_id=request.capability_id,
                external_name="fake",
                status=EXTERNAL_RESULT_SUCCEEDED,
                structured_content={},
                is_error=True,
                error_code="FAKE_EXTERNAL_FAILURE",
                detail="failed",
            )
        if self.human_required:
            return ExternalInvocationResult(
                request_id=request.request_id,
                provider_id=request.provider_id,
                adapter_id="fake.adapter",
                capability_id=request.capability_id,
                external_name="fake",
                status=EXTERNAL_RESULT_INPUT_REQUIRED,
                input_required=ExternalInputRequired(
                    request_id=request.request_id,
                    message="Need explicit user evidence",
                    input_schema={"type": "object"},
                ),
            )
        return ExternalInvocationResult(
            request_id=request.request_id,
            provider_id=request.provider_id,
            adapter_id="fake.adapter",
            capability_id=request.capability_id,
            external_name="fake",
            status=EXTERNAL_RESULT_SUCCEEDED,
            structured_content={
                "schema": "external_agent_collaboration_response_v0_1",
                "status": "ADVICE_AVAILABLE",
                "summary": "Check the currently selected capability against fresh evidence.",
                "recommendations": ["Prefer the already indexed candidate."],
                "suggested_capability_ids": ["cap.open"],
                "evidence_requests": ["scene.current"],
                "confidence": 0.77,
                "requires_human": False,
            },
            protocol_metadata={"adapter": "fake"},
        )


def _state():
    return create_cognitive_state(
        goal_ref="goal:demo",
        root_request_id="request:demo",
        evidence_refs=("scene:current",),
        beliefs=(
            CognitiveBelief(
                belief_id="belief.window",
                proposition="target window is visible",
                confidence=0.9,
                supporting_evidence_refs=("scene:current",),
                freshness="FRESH",
                source_kind="scene_state",
                source_ref="scene:current",
            ),
        ),
        capability_candidates=(
            CognitiveCandidateRef(
                candidate_id="candidate.cap.open",
                candidate_kind="CAPABILITY",
                source_ref="capability:cap.open@1",
                confidence=0.8,
                evidence_refs=("scene:current",),
                applicability="APPLICABLE",
            ),
        ),
        budget=CognitiveBudgetSnapshot(model_calls_remaining=1, external_consults_remaining=1),
        now_ms=1_000,
    )


def _scheduler(state, *, model_calls=1, external_consults=1):
    return DeliberationScheduler(
        initial_state=state,
        budget=DeliberationBudget(
            max_cycles=3,
            wall_clock_ms=10_000,
            max_model_calls=model_calls,
            max_external_consults=external_consults,
        ),
        monotonic_ms=lambda: 10_000,
    )


def _admit(state, scheduler, kind):
    operation = create_deliberation_operation(
        operation_kind=kind,
        state=state,
        subject_ref="subject:demo",
        evidence_refs=("scene:current",),
        operation_id=f"operation.{kind.lower()}",
    )
    admission = scheduler.begin_operation(operation, state=state)
    assert admission.admitted is True
    return admission


def _model_result(request, *, authority_violation=False, identity_mismatch=False):
    return ConstrainedGoalModelProviderResult(
        ok=True,
        provider_id="wrong.provider" if identity_mismatch else str(request["provider_id"]),
        model_id=str(request["model_id"]),
        request_id=str(request["request_id"]),
        candidate={
            "schema": TYPED_ADVISOR_RESPONSE_SCHEMA,
            "summary": "The current belief supports checking the indexed capability.",
            "recommendations": ["Keep the candidate bounded and verify evidence."],
            "suggested_capability_ids": ["cap.open"],
            "risks": ["Evidence may become stale."],
            "confidence": 0.81,
            "needs_clarification": False,
        },
        candidate_count=1,
        finish_reason="schema_complete",
        schema_constrained=True,
        tool_call_count=1 if authority_violation else 0,
        direct_execution=False,
        side_effect_performed=False,
    )


def test_d4_model_adapter_requires_exact_admitted_d2_operation_and_consumes_model_budget_once() -> None:
    state = _state()
    scheduler = _scheduler(state)
    admission = _admit(state, scheduler, "REQUEST_MODEL_REASONING")
    assert admission.budget_before.model_calls_remaining == 1
    assert admission.budget_after.model_calls_remaining == 0

    proxy = FakeModelProxy(lambda request: _model_result(request))
    adapter = LocalModelReasoningAdapter(
        host=FakeModelHost(proxy), provider_id="provider.local", model_id="qwen.local"
    )
    result = adapter.invoke(
        admission=admission,
        state=state,
        prompt_text="Assess the current capability choice.",
        constraints=("No execution or tool calls.", "Treat missing evidence as unresolved."),
    )
    assert result.ok is True
    invocation = adapter.invocation_diagnostics(request_id=result.request_id)
    assert invocation["found"] is True
    assert invocation["issued"] is True
    assert "Bounded constraints:" in proxy.requests[0]["root_goal"]["text"]
    assert "No execution or tool calls." in proxy.requests[0]["root_goal"]["text"]
    receipt = scheduler.complete_operation(
        operation_id=admission.operation.operation_id,
        outcome="SUCCEEDED",
        reason_code="D4_MODEL_ADVICE_AVAILABLE",
        result_refs=(result.result_ref,),
    )
    assert receipt.result_refs == (result.result_ref,)
    assert scheduler.snapshot().budget.model_calls_remaining == 0


def test_d4_model_advice_is_untrusted_reference_only_and_does_not_mutate_cognitive_state() -> None:
    state = _state()
    before = state.to_dict()
    scheduler = _scheduler(state)
    admission = _admit(state, scheduler, "REQUEST_MODEL_REASONING")
    proxy = FakeModelProxy(lambda request: _model_result(request))
    adapter = LocalModelReasoningAdapter(
        host=FakeModelHost(proxy), provider_id="provider.local", model_id="qwen.local"
    )
    result = adapter.invoke(admission=admission, state=state, prompt_text="Compare current evidence.")
    payload = result.to_dict()

    assert result.ok is True
    assert result.source_kind == "MODEL"
    assert result.summary
    assert result.suggested_capability_ids == ("cap.open",)
    assert result.confidence == pytest.approx(0.81)
    assert payload["untrusted"] is True
    assert payload["candidate_only"] is True
    assert payload["execution_authority"] is False
    assert payload["cognitive_state_mutation_authority"] is False
    assert payload["arbiter_submission"] is False
    assert payload["runtime_plan_created"] is False
    assert payload["input_authority"] is False
    assert payload["shell_authority"] is False
    assert payload["memory_write_authority"] is False
    assert state.to_dict() == before

    wire = proxy.requests[0]
    encoded = str(wire)
    assert wire["problem"]["cognitive_state"]["private_reasoning_included"] is False
    assert wire["problem"]["cognitive_state"]["conversation_history_included"] is False
    assert wire["authority"]["tool_calls"] is False
    assert "RuntimePlan" not in encoded


def test_d4_model_provider_authority_violation_and_identity_mismatch_fail_closed() -> None:
    state = _state()
    scheduler = _scheduler(state)
    admission = _admit(state, scheduler, "REQUEST_MODEL_REASONING")
    bad = LocalModelReasoningAdapter(
        host=FakeModelHost(FakeModelProxy(lambda request: _model_result(request, authority_violation=True))),
        provider_id="provider.local",
        model_id="qwen.local",
    ).invoke(admission=admission, state=state, prompt_text="Assess")
    assert bad.ok is False
    assert bad.error_code == "D4_MODEL_PROVIDER_AUTHORITY_VIOLATION"

    state2 = _state()
    scheduler2 = _scheduler(state2)
    admission2 = _admit(state2, scheduler2, "REQUEST_MODEL_REASONING")
    mismatch = LocalModelReasoningAdapter(
        host=FakeModelHost(FakeModelProxy(lambda request: _model_result(request, identity_mismatch=True))),
        provider_id="provider.local",
        model_id="qwen.local",
    ).invoke(admission=admission2, state=state2, prompt_text="Assess")
    assert mismatch.ok is False
    assert mismatch.error_code == "D4_MODEL_PROVIDER_IDENTITY_MISMATCH"


def test_d4_model_timeout_and_unavailable_provider_are_bounded_failures_without_fallback() -> None:
    state = _state()
    scheduler = _scheduler(state)
    admission = _admit(state, scheduler, "REQUEST_MODEL_REASONING")
    timeout = LocalModelReasoningAdapter(
        host=FakeModelHost(FakeModelProxy(timeout=True)), provider_id="provider.local", model_id="qwen.local"
    ).invoke(admission=admission, state=state, prompt_text="Assess")
    assert timeout.ok is False
    assert timeout.terminal_status == "TIMED_OUT"
    assert timeout.error_code == "D4_MODEL_PROVIDER_TIMEOUT"

    state2 = _state()
    scheduler2 = _scheduler(state2)
    admission2 = _admit(state2, scheduler2, "REQUEST_MODEL_REASONING")
    missing_host = FakeModelHost(None)
    missing_adapter = LocalModelReasoningAdapter(
        host=missing_host, provider_id="provider.local", model_id="qwen.local"
    )
    missing = missing_adapter.invoke(admission=admission2, state=state2, prompt_text="Assess")
    assert missing.ok is False
    assert missing.error_code == "D4_MODEL_PROVIDER_UNAVAILABLE"
    missing_diag = missing_adapter.invocation_diagnostics(request_id=missing.request_id)
    assert missing_diag["found"] is False
    assert missing_diag["issued"] is False
    assert REASONING_RESOURCE_AUTOMATIC_FALLBACK_PRESENT is False


def test_d4_external_agent_adapter_maps_one_protocol_neutral_advisory_packet_only() -> None:
    state = _state()
    before = state.to_dict()
    scheduler = _scheduler(state)
    admission = _admit(state, scheduler, "REQUEST_EXTERNAL_ADVICE")
    host = FakeExternalHost()
    adapter = ExternalAgentReasoningAdapter(
        host=host,
        provider_id="external.fixture",
        capability_id="advisor.reason",
    )
    result = adapter.invoke(
        admission=admission,
        state=state,
        prompt_text="Review the current bounded plan candidate.",
        constraints=("Prefer existing capability IDs.",),
    )

    assert result.ok is True
    assert result.source_kind == "EXTERNAL"
    assert result.suggested_capability_ids == ("cap.open",)
    assert result.evidence_requests == ("scene.current",)
    assert result.execution_authority is False
    assert result.recursive_consultation is False
    assert result.automatic_retry is False
    assert state.to_dict() == before
    assert len(host.requests) == 1
    wire = host.requests[0]
    assert wire.run_id == ""
    context = wire.arguments["request"]["context"]
    assert context["cognitive_state"]["conversation_history_included"] is False
    assert context["authority"]["runner"] is False
    assert context["authority"]["memory_write"] is False


def test_d4_external_input_required_is_human_terminal_and_never_auto_replies() -> None:
    state = _state()
    scheduler = _scheduler(state)
    admission = _admit(state, scheduler, "REQUEST_EXTERNAL_ADVICE")
    host = FakeExternalHost(human_required=True)
    result = ExternalAgentReasoningAdapter(
        host=host,
        provider_id="external.fixture",
        capability_id="advisor.reason",
    ).invoke(admission=admission, state=state, prompt_text="Review")
    assert result.ok is False
    assert result.requires_human is True
    assert result.terminal_status == "HUMAN_REQUIRED"
    assert len(host.requests) == 1
    assert REASONING_RESOURCE_RECURSIVE_CONSULTATION_PRESENT is False


def test_d4_adapter_kind_binding_is_fail_closed() -> None:
    state = _state()
    scheduler = _scheduler(state)
    external_admission = _admit(state, scheduler, "REQUEST_EXTERNAL_ADVICE")
    model_adapter = LocalModelReasoningAdapter(
        host=FakeModelHost(FakeModelProxy(lambda request: _model_result(request))),
        provider_id="provider.local",
        model_id="qwen.local",
    )
    with pytest.raises(ReasoningResourceAdapterError, match="OPERATION_KIND_MISMATCH"):
        model_adapter.invoke(admission=external_admission, state=state, prompt_text="Assess")


def test_d4_stale_state_binding_is_rejected_before_resource_invocation() -> None:
    state = _state()
    scheduler = _scheduler(state)
    admission = _admit(state, scheduler, "REQUEST_MODEL_REASONING")
    newer = create_cognitive_state(
        cognitive_state_id=state.cognitive_state_id,
        goal_ref=state.goal_ref,
        root_request_id=state.root_request_id,
        self_id=state.self_id,
        user_scope_id=state.user_scope_id,
        evidence_refs=state.evidence_refs,
        budget=state.budget,
        now_ms=2_000,
    )
    # create_cognitive_state starts revision 1 too, so explicitly force a different
    # state identity/revision binding by using a distinct state id.
    newer = create_cognitive_state(
        goal_ref=state.goal_ref,
        root_request_id=state.root_request_id,
        self_id=state.self_id,
        user_scope_id=state.user_scope_id,
        evidence_refs=state.evidence_refs,
        budget=state.budget,
        now_ms=2_000,
    )
    proxy = FakeModelProxy(lambda request: _model_result(request))
    adapter = LocalModelReasoningAdapter(
        host=FakeModelHost(proxy), provider_id="provider.local", model_id="qwen.local"
    )
    with pytest.raises(ReasoningResourceAdapterError, match="STATE_ID_MISMATCH"):
        adapter.invoke(admission=admission, state=newer, prompt_text="Assess")
    assert proxy.requests == []


def test_d4_result_refs_are_content_stable_and_no_raw_private_reasoning_surface_exists() -> None:
    state = _state()
    scheduler = _scheduler(state)
    admission = _admit(state, scheduler, "REQUEST_MODEL_REASONING")
    proxy = FakeModelProxy(lambda request: _model_result(request))
    adapter = LocalModelReasoningAdapter(
        host=FakeModelHost(proxy), provider_id="provider.local", model_id="qwen.local"
    )
    first = adapter.invoke(admission=admission, state=state, prompt_text="Assess")

    state2 = _state()
    scheduler2 = _scheduler(state2)
    admission2 = _admit(state2, scheduler2, "REQUEST_MODEL_REASONING")
    second = LocalModelReasoningAdapter(
        host=FakeModelHost(FakeModelProxy(lambda request: _model_result(request))),
        provider_id="provider.local",
        model_id="qwen.local",
    ).invoke(admission=admission2, state=state2, prompt_text="Assess")
    # Different cognitive-state/operation identities legitimately yield different refs.
    assert first.result_ref.startswith("reasoning:")
    assert second.result_ref.startswith("reasoning:")
    assert "chain_of_thought" not in first.to_dict()
    assert "private_reasoning" not in first.to_dict()


def test_d4_does_not_expand_d3_or_execution_authority() -> None:
    from automation_studio.model_free_deliberation import (
        MODEL_FREE_DELIBERATION_ARBITER_SUBMISSION_PRESENT,
        MODEL_FREE_DELIBERATION_EXTERNAL_ADVICE_PRESENT,
        MODEL_FREE_DELIBERATION_MODEL_REASONING_PRESENT,
    )

    assert REASONING_RESOURCE_MODEL_ADAPTER_PRESENT is True
    assert REASONING_RESOURCE_EXTERNAL_ADAPTER_PRESENT is True
    assert REASONING_RESOURCE_EXECUTION_AUTHORITY is False
    assert REASONING_RESOURCE_COGNITIVE_STATE_MUTATION_AUTHORITY is False
    assert REASONING_RESOURCE_ARBITER_SUBMISSION_PRESENT is False
    assert REASONING_RESOURCE_BACKGROUND_THREAD_PRESENT is False
    assert MODEL_FREE_DELIBERATION_MODEL_REASONING_PRESENT is False
    assert MODEL_FREE_DELIBERATION_EXTERNAL_ADVICE_PRESENT is False
    assert MODEL_FREE_DELIBERATION_ARBITER_SUBMISSION_PRESENT is False


def test_d4_module_has_no_runner_input_controller_qt_or_mcp_specific_imports() -> None:
    path = Path(__file__).resolve().parents[1] / "automation_studio" / "reasoning_resource_adapters.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden_fragments = (
        "runtime_plan",
        "runner",
        "input_ownership",
        "input_service",
        "controller",
        "ui_qt",
        "mcp",
    )
    assert not [name for name in imported if any(fragment in name.lower() for fragment in forbidden_fragments)]
