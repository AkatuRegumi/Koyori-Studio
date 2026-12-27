from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
from typing import Any

from automation_studio.guided_teaching_conversation_mode import (
    GuidedTeachingConversationModeService,
)
from automation_studio.guided_teaching_operation_contract import (
    GUIDED_TEACHING_OPERATION_SPECS,
    OP_LEARNING_PROGRESS,
)
from automation_studio.guided_teaching_turn_admission import (
    GuidedTeachingTurnAdmissionService,
)
import tools.koyori_final_closure_acceptance_exam as live_exam
from tools.koyori_final_closure_acceptance_exam import (
    TBS7_PROGRESS_SEMANTIC_PROBE,
    evaluate_real_semantic_progress_turn,
    evaluate_reasoning_alignment,
    evaluate_second_semantic_variation,
)


ROOT = Path(__file__).resolve().parents[1]


def _option(operation: str) -> dict[str, Any]:
    return {
        "operation": operation,
        "reason_code": "tbs7.fixture",
        "human_input_required": False,
        "admission_authority": False,
        "execution_authority": False,
    }


class _Projection:
    def __init__(self) -> None:
        self.session_id = "teaching.tbs7"
        self.revision = 7

    def snapshot(self, *, session_id: str = "") -> dict[str, Any]:
        return {
            "available": True,
            "found": True,
            "session_id": self.session_id,
            "session_revision": self.revision,
            "stage": "READY_TO_TRY",
            "classroom_state": "ACTIVE",
            "projection_hash": "sha256:tbs7:projection",
            "teaching_subject": "打开这个面板",
            "next_step_options": [_option(OP_LEARNING_PROGRESS)],
            "required_human_input": {},
            "learning_progress": {},
            "demonstration_observation": {},
        }


class _Model:
    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        option = projection["next_step_options"][0]
        return {
            "resolved": True,
            "reason": "TBS7_MODEL_RESULT",
            "proposed_operation": option["operation"],
            "proposal_source": "model_assisted_exact_gtp1_option",
            "option_reason_code": option["reason_code"],
            "human_input_required": option["human_input_required"],
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_call_elapsed_ms": 5,
            "model_provider_elapsed_ms": 4,
            "model_provider_id": "provider.tbs7",
            "model_id": "model.tbs7",
            "model_request_id": "request:tbs7",
            "model_result_ref": "reasoning:tbs7",
            "model_terminal_status": "ADVICE_AVAILABLE",
            "model_error_code": "",
            "user_facing_acknowledgement": "",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }

    def status(self) -> dict:
        return {
            "reasoning_resource": {
                "provider_id": "provider.tbs7",
                "model_id": "model.tbs7",
                "provider_host_instance_ref": "bounded-goal-model-host:tbs7",
            },
            "reasoning_resource_source": "shared_ca1_host_owned_d4_resource",
            "future_shared_resident_reasoning_profile_recommended": True,
        }


def test_tbs7_latest_turn_diagnostics_are_bounded_and_never_expose_raw_user_text() -> None:
    projection = _Projection()
    turns = GuidedTeachingTurnAdmissionService(
        projection_service=projection  # type: ignore[arg-type]
    )
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=_Model(),
    )

    result = conversation.submit_turn(
        turn_id="tbs7.live.progress",
        user_text=TBS7_PROGRESS_SEMANTIC_PROBE,
        session_id=projection.session_id,
    )
    assert result["admitted"] is True

    status = conversation.status()
    latest = status["latest_submitted_turn"]
    assert latest["turn_id"] == "tbs7.live.progress"
    assert latest["admitted_operation"] == OP_LEARNING_PROGRESS
    assert latest["user_text_hash"].startswith("sha256:")
    assert "user_text" not in latest
    assert "operation_payload_proposal" not in latest
    assert status["latest_submitted_turn_raw_user_text_exposed"] is False
    assert status["latest_submitted_turn_diagnostics_only"] is True
    assert status["operation_dispatch_performed"] is False
    assert status["runner_authority"] is False
    assert status["input_authority"] is False


def test_tbs7_typed_health_derives_alignment_from_actual_control_health_shape(monkeypatch) -> None:
    host_ref = "bounded-goal-model-host:typed-health"
    resource = {
        "provider_id": "provider.ollama.local",
        "model_id": "qwen2.5:7b-instruct",
        "registry_path": "config/phase11c_live_local_qwen_goal_model_provider_registry.json",
        "provider_host_instance_ref": host_ref,
    }

    class Client:
        def request(self, operation: str, payload=None):
            if operation == live_exam.CONTROL_HEALTH:
                result = {
                    "process_id": 456,
                    "koyori_chat": {"reasoning_resource": deepcopy(resource)},
                    "teaching_conversation_mode": {
                        "teaching_reasoning_resource": deepcopy(resource)
                    },
                }
            elif operation == live_exam.CONTROL_TEACHING_CONVERSATION_STATUS:
                result = {
                    "available": True,
                    "model_first_ordinary_teaching_semantics": True,
                    "submitted_turn_record_count": 0,
                    "latest_submitted_turn": {},
                    "last_model_call": {},
                    "teaching_reasoning_resource": deepcopy(resource),
                    "latest_submitted_turn_raw_user_text_exposed": False,
                }
            elif operation == live_exam.CONTROL_TEACHING_TURN_DISPATCH_STATUS:
                result = {"dispatch_receipt_count": 0}
            elif operation == live_exam.CONTROL_DEVICE_HEALTH_ADMISSION:
                result = {
                    "schema": "device_health_new_work_admission_v0_1",
                    "source": "DeviceHealthBodyService",
                    "workload": "brain_invoke",
                    "device": "",
                    "admitted": True,
                    "reason": "HEALTH_ADMITTED",
                    "fresh": True,
                }
            else:
                raise AssertionError(f"unexpected operation: {operation}")
            return {"ok": True, "result": result}

    monkeypatch.setattr(live_exam, "_client", lambda *_args, **_kwargs: Client())
    diagnostics = live_exam._teaching_live_diagnostics(Path("."))

    alignment = diagnostics["reasoning_resource_alignment"]
    assert alignment["available"] is True
    assert alignment["same_provider_host_instance"] is True
    assert alignment["same_provider_model"] is True
    assert alignment["same_registry"] is True
    assert alignment["teaching_reuses_ca1_host_owned_resource"] is True
    assert alignment["ca1"]["provider_id"] == "provider.ollama.local"
    assert alignment["teaching"]["model_id"] == "qwen2.5:7b-instruct"
    assert diagnostics["brain_invoke_admission"]["admitted"] is True
    assert diagnostics["brain_invoke_admission"]["reason"] == "HEALTH_ADMITTED"
    assert evaluate_reasoning_alignment(diagnostics)["ok"] is True


def test_tbs7_live_probe_is_not_a_product_regex_acceptance_sentence() -> None:
    matches = [
        (operation, pattern)
        for operation, spec in GUIDED_TEACHING_OPERATION_SPECS.items()
        for pattern in spec.conversation_patterns
        if re.fullmatch(
            pattern,
            TBS7_PROGRESS_SEMANTIC_PROBE.strip().lower(),
            flags=re.IGNORECASE,
        )
        is not None
    ]
    assert matches == []

    contract_source = (
        ROOT / "automation_studio" / "guided_teaching_operation_contract.py"
    ).read_text(encoding="utf-8")
    assert TBS7_PROGRESS_SEMANTIC_PROBE not in contract_source


def _diagnostics(
    *,
    count: int,
    request_id: str,
    turn_id: str,
    operation: str = OP_LEARNING_PROGRESS,
) -> dict[str, Any]:
    host_ref = "bounded-goal-model-host:fixture"
    return {
        "process_id": 123,
        "process_state": "RUNNING",
        "reasoning_resource_alignment": {
            "available": True,
            "teaching_reuses_ca1_host_owned_resource": True,
            "same_provider_host_instance": True,
            "same_provider_model": True,
            "same_registry": True,
            "consultation_is_separate_optional_surface": True,
            "ca1": {
                "provider_id": "provider.ollama.local",
                "model_id": "qwen2.5:7b-instruct",
                "registry_path": "config/ca1.json",
                "provider_host_instance_ref": host_ref,
            },
            "teaching": {
                "provider_id": "provider.ollama.local",
                "model_id": "qwen2.5:7b-instruct",
                "registry_path": "config/ca1.json",
                "provider_host_instance_ref": host_ref,
            },
        },
        "conversation": {
            "available": True,
            "model_first_ordinary_teaching_semantics": True,
            "submitted_turn_record_count": count,
            "latest_submitted_turn_raw_user_text_exposed": False,
            "latest_submitted_turn": {
                "turn_id": turn_id,
                "admitted": True,
                "admitted_operation": operation,
            },
            "last_model_call": {
                "outcome": "MODEL_RESULT_AVAILABLE",
                "attempted": True,
                "issued": True,
                "completed": True,
                "timed_out": False,
                "cancelled": False,
                "provider_id": "provider.ollama.local",
                "model_id": "qwen2.5:7b-instruct",
                "request_id": request_id,
                "result_ref": "reasoning:" + request_id,
                "terminal_status": "ADVICE_AVAILABLE",
                "error_code": "",
                "detail": "",
            },
            "teaching_reasoning_resource": {
                "provider_id": "provider.ollama.local",
                "model_id": "qwen2.5:7b-instruct",
                "provider_host_instance_ref": host_ref,
            },
        },
        "dispatch": {
            "dispatch_receipt_count": count,
            "latest": {
                "found": True,
                "turn_id": turn_id,
                "admitted_operation": operation,
                "operation_invocation_count": 1,
                "actuation_context_used": {},
            },
        },
    }


def test_tbs7_live_evaluators_require_shared_real_model_identity_exact_progress_dispatch_and_no_target_input() -> None:
    baseline = _diagnostics(
        count=4,
        request_id="request:before",
        turn_id="turn:before",
    )
    after = _diagnostics(
        count=5,
        request_id="request:progress",
        turn_id="turn:progress",
    )

    alignment = evaluate_reasoning_alignment(after)
    assert alignment["ok"] is True
    assert alignment["provider_id"] == "provider.ollama.local"
    assert alignment["model_id"] == "qwen2.5:7b-instruct"
    assert alignment["shared_ca1_teaching_host"] is True

    progress = evaluate_real_semantic_progress_turn(
        baseline,
        after,
        {"o_keydown_count": 3},
        {"o_keydown_count": 3},
    )
    assert progress["ok"] is True
    assert progress["admitted_operation"] == OP_LEARNING_PROGRESS
    assert progress["model_outcome"] == "MODEL_RESULT_AVAILABLE"
    assert progress["dispatch_operation"] == OP_LEARNING_PROGRESS
    assert progress["target_o_keydown_delta"] == 0
    assert progress["actuation_context_used"] == {}


def test_tbs7_live_evaluators_fail_if_query_sends_input_or_model_call_is_not_new() -> None:
    first = _diagnostics(
        count=5,
        request_id="request:same",
        turn_id="turn:first",
    )
    second = _diagnostics(
        count=6,
        request_id="request:same",
        turn_id="turn:second",
    )

    progress = evaluate_real_semantic_progress_turn(
        _diagnostics(
            count=4,
            request_id="request:before",
            turn_id="turn:before",
        ),
        first,
        {"o_keydown_count": 3},
        {"o_keydown_count": 4},
    )
    assert progress["ok"] is False
    assert progress["target_o_keydown_delta"] == 1

    variation = evaluate_second_semantic_variation(first, second)
    assert variation["ok"] is False
    assert variation["second_model_request_id"] == variation["first_model_request_id"]


def test_tbs7_query_no_input_baseline_is_captured_only_after_first_demo_checkpoint() -> None:
    source = (
        ROOT / "tools" / "koyori_final_closure_acceptance_exam.py"
    ).read_text(encoding="utf-8")

    checkpoint = "[TBS7 CHECK] After the FIRST Human Demonstration is complete"
    baseline = "target_before_query = _read_json(state_path)"
    query_prompt = "Now ask about progress in your own natural wording."

    assert checkpoint in source
    assert baseline in source
    assert query_prompt in source
    assert source.index(checkpoint) < source.index(baseline) < source.index(query_prompt)


def test_tbs7_examiner_remains_read_only_and_cannot_submit_teaching_or_runtime_input() -> None:
    source = (
        ROOT / "tools" / "koyori_final_closure_acceptance_exam.py"
    ).read_text(encoding="utf-8")

    assert "CONTROL_DEVICE_HEALTH_ADMISSION" in source
    assert "CONTROL_TEACHING_CONVERSATION_STATUS" in source
    assert "CONTROL_TEACHING_TURN_DISPATCH_STATUS" in source
    assert "CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT" in source

    forbidden = (
        "CONTROL_TEACHING_CONVERSATION_TURN",
        "CONTROL_TEACHING_TURN_ADMIT",
        "CONTROL_TEACHING_TURN_DISPATCH,",
        "CONTROL_RUN_COMMAND",
        "CONTROL_SUBMIT_SAVED_BLUEPRINT",
        "CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL",
        ".attempt(",
        ".dispatch(",
    )
    for token in forbidden:
        assert token not in source

    assert 'examiner_mutated_product_state": False' in source
    assert 'examiner_invoked_runner": False' in source
    assert 'examiner_dispatched_input": False' in source
