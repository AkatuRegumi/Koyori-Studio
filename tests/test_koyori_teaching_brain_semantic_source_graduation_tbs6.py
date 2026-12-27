from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
from typing import Any

import pytest

from automation_studio.guided_teaching_conversation_mode import (
    GTP3_NEGATED_OR_CANCELLED,
    GuidedTeachingConversationModeService,
    _DETERMINISTIC_FAST_PATH_OPERATIONS,
)
from automation_studio.guided_teaching_operation_contract import (
    GUIDED_TEACHING_OPERATION_SPECS,
    OP_DEMONSTRATION_BEGIN,
    OP_LEARNING_PROGRESS,
    OP_START,
)
from automation_studio.guided_teaching_turn_admission import (
    GuidedTeachingTurnAdmissionService,
)
from automation_studio.guided_teaching_turn_dispatch import (
    GuidedTeachingTurnDispatchBridgeService,
    GuidedTeachingTurnDispatchError,
)
from automation_studio.teaching_session import TeachingSessionService


ROOT = Path(__file__).resolve().parents[1]


def _option(operation: str, *, human: bool = False) -> dict[str, Any]:
    return {
        "operation": operation,
        "reason_code": "tbs6.fixture",
        "human_input_required": human,
        "admission_authority": False,
        "execution_authority": False,
    }


class _Projection:
    def __init__(
        self,
        *,
        stage: str,
        options: list[dict[str, Any]],
        session_id: str = "teaching.tbs6",
        revision: int = 7,
    ) -> None:
        self.stage = stage
        self.options = deepcopy(options)
        self.session_id = session_id
        self.revision = revision
        self.generation = 1

    def snapshot(self, *, session_id: str = "") -> dict[str, Any]:
        found = self.stage != "NO_ACTIVE_SESSION"
        effective_session = self.session_id if found else ""
        return {
            "available": True,
            "found": found,
            "session_id": effective_session,
            "session_revision": self.revision if found else 0,
            "stage": self.stage,
            "classroom_state": "ACTIVE" if found else "IDLE",
            "projection_hash": (
                f"sha256:tbs6:{self.generation}:{self.stage}:"
                + ",".join(item["operation"] for item in self.options)
            ),
            "teaching_subject": "打开这个面板",
            "next_step_options": deepcopy(self.options),
            "required_human_input": {},
            "learning_progress": {},
            "demonstration_observation": {},
        }

    def advance(self, *, stage: str | None = None) -> None:
        self.generation += 1
        if self.stage != "NO_ACTIVE_SESSION":
            self.revision += 1
        if stage is not None:
            self.stage = stage


class _ContextualBrain:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    @staticmethod
    def _select(user_text: str, projection: dict[str, Any]) -> str:
        stage = str(projection.get("stage", "") or "")
        if stage == "NO_ACTIVE_SESSION":
            return OP_START
        if user_text in {
            "我再演示一遍",
            "这一轮我重新做给你看",
        }:
            return OP_DEMONSTRATION_BEGIN
        if user_text in {
            "刚才那遍算了吗？",
            "还差几次？",
            "前面那次有没有被记进学习进度？",
            "距离够用还缺多少轮？",
        }:
            return OP_LEARNING_PROGRESS
        if user_text in {
            "那我继续",
            "那我们接着往下走吧",
        }:
            return (
                OP_DEMONSTRATION_BEGIN
                if stage == "READY_TO_TRY"
                else OP_LEARNING_PROGRESS
            )
        return OP_LEARNING_PROGRESS

    def propose(
        self,
        *,
        user_text: str,
        projection: dict[str, Any],
        recent_context=None,
    ) -> dict[str, Any]:
        operation = self._select(user_text, projection)
        self.calls.append(
            {
                "user_text": user_text,
                "stage": projection["stage"],
                "options": [
                    item["operation"]
                    for item in projection["next_step_options"]
                ],
                "recent_context": deepcopy(list(recent_context or [])),
                "selected": operation,
            }
        )
        return {
            "resolved": True,
            "reason": "TBS6_MODEL_CONTEXTUAL_SELECTION",
            "proposed_operation": operation,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "user_facing_acknowledgement": "明白，你想继续这次教学。",
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_call_elapsed_ms": 4,
            "model_provider_elapsed_ms": 3,
            "model_provider_id": "provider.tbs6",
            "model_id": "model.tbs6",
            "model_request_id": f"request:{len(self.calls)}",
            "model_result_ref": f"reasoning:tbs6:{len(self.calls)}",
            "model_terminal_status": "ADVICE_AVAILABLE",
            "model_error_code": "",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


class _TimeoutBrain:
    def propose(self, *, user_text: str, projection: dict[str, Any], recent_context=None) -> dict[str, Any]:
        return {
            "resolved": False,
            "reason": "MT2_MODEL_TIMEOUT",
            "proposal_source": "model_assisted_exact_gtp1_option",
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": False,
            "model_call_timed_out": True,
            "model_call_cancelled": False,
            "model_call_elapsed_ms": 20_000,
            "model_provider_elapsed_ms": 15_000,
            "model_provider_id": "provider.tbs6",
            "model_id": "model.tbs6",
            "model_request_id": "request:timeout",
            "model_result_ref": "",
            "model_terminal_status": "TIMED_OUT",
            "model_error_code": "D4_MODEL_PROVIDER_TIMEOUT",
            "admission_performed": False,
            "operation_dispatch_performed": False,
        }


class _MutatingBrain(_ContextualBrain):
    def __init__(self, projection_owner: _Projection) -> None:
        super().__init__()
        self._projection_owner = projection_owner

    def propose(self, *, user_text: str, projection: dict[str, Any], recent_context=None) -> dict[str, Any]:
        result = super().propose(
            user_text=user_text,
            projection=projection,
            recent_context=recent_context,
        )
        self._projection_owner.advance()
        return result


def _conversation(
    projection: _Projection,
    brain: Any | None,
) -> tuple[GuidedTeachingTurnAdmissionService, GuidedTeachingConversationModeService]:
    turns = GuidedTeachingTurnAdmissionService(
        projection_service=projection  # type: ignore[arg-type]
    )
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=brain,
    )
    return turns, conversation


def _active_projection(
    *,
    stage: str = "READY_TO_TRY",
) -> _Projection:
    options = (
        [_option(OP_LEARNING_PROGRESS)]
        if stage == "OBSERVING_DEMONSTRATION"
        else [
            _option(OP_DEMONSTRATION_BEGIN, human=True),
            _option(OP_LEARNING_PROGRESS),
        ]
    )
    return _Projection(stage=stage, options=options)


def _assert_not_owned_by_product_conversation_regex(text: str) -> None:
    matches = [
        (operation, pattern)
        for operation, spec in GUIDED_TEACHING_OPERATION_SPECS.items()
        for pattern in spec.conversation_patterns
        if re.fullmatch(pattern, text.strip().lower(), flags=re.IGNORECASE)
        is not None
    ]
    assert matches == []


@pytest.mark.parametrize(
    ("text", "stage", "expected_operation"),
    [
        ("我教你怎么打开这个面板", "NO_ACTIVE_SESSION", OP_START),
        ("我再演示一遍", "READY_TO_TRY", OP_DEMONSTRATION_BEGIN),
        ("那我继续", "READY_TO_TRY", OP_DEMONSTRATION_BEGIN),
        ("刚才那遍算了吗？", "READY_TO_TRY", OP_LEARNING_PROGRESS),
        ("还差几次？", "READY_TO_TRY", OP_LEARNING_PROGRESS),
    ],
)
def test_tbs6_permanent_semantic_matrix_routes_ordinary_language_through_brain_then_gtp2(
    text: str,
    stage: str,
    expected_operation: str,
) -> None:
    projection = (
        _Projection(stage=stage, options=[_option(OP_START)], session_id="")
        if stage == "NO_ACTIVE_SESSION"
        else _active_projection(stage=stage)
    )
    brain = _ContextualBrain()
    turns, conversation = _conversation(projection, brain)

    result = conversation.submit_turn(
        turn_id=f"tbs6.matrix.{abs(hash((text, stage)))}",
        user_text=text,
        session_id=projection.session_id if stage != "NO_ACTIVE_SESSION" else "",
    )

    assert len(brain.calls) == 1
    assert result["admitted"] is True
    assert result["admitted_operation"] == expected_operation
    assert result["proposal_source"] == "model_assisted_exact_gtp1_option"
    assert result["model_invocation_outcome"] == "MODEL_RESULT_AVAILABLE"
    assert result["operation_dispatch_performed"] is False
    assert result["operation_invoked"] is False
    assert result["automatic_followup"] is False
    recorded = turns.snapshot(turn_id=result["turn_id"])
    assert recorded["found"] is True
    assert recorded["admitted_operation"] == expected_operation
    assert recorded["source_projection_hash"] == result["source_projection_hash"]


def test_tbs6_explicit_stop_remains_deterministic_safety_and_never_calls_brain_or_gtp2() -> None:
    projection = _active_projection()
    brain = _ContextualBrain()
    turns, conversation = _conversation(projection, brain)

    result = conversation.submit_turn(
        turn_id="tbs6.matrix.stop",
        user_text="先别继续了",
        session_id=projection.session_id,
    )

    assert brain.calls == []
    assert result["admitted"] is False
    assert result["reason"] == GTP3_NEGATED_OR_CANCELLED
    assert result["proposal_source"] == "deterministic_safety_stop"
    assert result["operation_dispatch_performed"] is False
    assert turns.snapshot(turn_id="tbs6.matrix.stop")["found"] is False


@pytest.mark.parametrize(
    ("text", "stage", "expected_operation"),
    [
        ("我想带你学一下怎样打开这个面板", "NO_ACTIVE_SESSION", OP_START),
        ("这一轮我重新做给你看", "READY_TO_TRY", OP_DEMONSTRATION_BEGIN),
        ("那我们接着往下走吧", "READY_TO_TRY", OP_DEMONSTRATION_BEGIN),
        ("前面那次有没有被记进学习进度？", "READY_TO_TRY", OP_LEARNING_PROGRESS),
        ("距离够用还缺多少轮？", "READY_TO_TRY", OP_LEARNING_PROGRESS),
    ],
)
def test_tbs6_unlisted_paraphrases_are_not_regex_owned_but_remain_model_resolvable(
    text: str,
    stage: str,
    expected_operation: str,
) -> None:
    _assert_not_owned_by_product_conversation_regex(text)
    projection = (
        _Projection(stage=stage, options=[_option(OP_START)], session_id="")
        if stage == "NO_ACTIVE_SESSION"
        else _active_projection(stage=stage)
    )
    brain = _ContextualBrain()
    _turns, conversation = _conversation(projection, brain)

    result = conversation.submit_turn(
        turn_id=f"tbs6.paraphrase.{abs(hash((text, stage)))}",
        user_text=text,
        session_id=projection.session_id if stage != "NO_ACTIVE_SESSION" else "",
    )

    assert len(brain.calls) == 1
    assert result["admitted"] is True
    assert result["admitted_operation"] == expected_operation
    assert result["proposal_source"] == "model_assisted_exact_gtp1_option"


def test_tbs6_same_phrase_changes_meaning_only_through_current_stage_context() -> None:
    brain = _ContextualBrain()

    ready_projection = _active_projection(stage="READY_TO_TRY")
    _ready_turns, ready = _conversation(ready_projection, brain)
    ready_result = ready.submit_turn(
        turn_id="tbs6.context.ready",
        user_text="那我继续",
        session_id=ready_projection.session_id,
    )

    observing_projection = _active_projection(stage="OBSERVING_DEMONSTRATION")
    _observing_turns, observing = _conversation(observing_projection, brain)
    observing_result = observing.submit_turn(
        turn_id="tbs6.context.observing",
        user_text="那我继续",
        session_id=observing_projection.session_id,
    )

    assert ready_result["admitted_operation"] == OP_DEMONSTRATION_BEGIN
    assert observing_result["admitted_operation"] == OP_LEARNING_PROGRESS
    assert brain.calls[-2]["user_text"] == brain.calls[-1]["user_text"] == "那我继续"
    assert brain.calls[-2]["stage"] == "READY_TO_TRY"
    assert brain.calls[-1]["stage"] == "OBSERVING_DEMONSTRATION"


def test_tbs6_model_unavailable_and_timeout_paths_fail_closed_without_admission_or_dispatch() -> None:
    projection = _active_projection()

    no_model_turns, no_model = _conversation(projection, None)
    unavailable = no_model.submit_turn(
        turn_id="tbs6.fail.unavailable",
        user_text="那我们接着往下走吧",
        session_id=projection.session_id,
    )
    assert unavailable["admitted"] is False
    assert unavailable["model_invocation_outcome"] == "MODEL_SERVICE_UNAVAILABLE"
    assert unavailable["user_failure_category"] == "MODEL_AVAILABILITY"
    assert unavailable["operation_dispatch_performed"] is False
    assert no_model_turns.snapshot(turn_id="tbs6.fail.unavailable")["found"] is False

    timeout_turns, timeout_conversation = _conversation(projection, _TimeoutBrain())
    timed_out = timeout_conversation.submit_turn(
        turn_id="tbs6.fail.timeout",
        user_text="还差多少轮才够？",
        session_id=projection.session_id,
    )
    assert timed_out["admitted"] is False
    assert timed_out["model_invocation_outcome"] == "MODEL_TIMEOUT"
    assert timed_out["model_invocation_timed_out"] is True
    assert timed_out["user_failure_category"] == "MODEL_AVAILABILITY"
    assert timed_out["operation_dispatch_performed"] is False
    assert timeout_turns.snapshot(turn_id="tbs6.fail.timeout")["found"] is False


def test_tbs6_gtp2_revalidates_projection_after_semantic_model_turn_before_admission() -> None:
    projection = _active_projection()
    brain = _MutatingBrain(projection)
    turns, conversation = _conversation(projection, brain)

    result = conversation.submit_turn(
        turn_id="tbs6.revalidation.gtp2",
        user_text="还差几次？",
        session_id=projection.session_id,
    )

    assert len(brain.calls) == 1
    assert result["admitted"] is False
    assert result["user_failure_category"] == "ADMISSION"
    assert "GTP2_PROJECTION_STALE_OR_MISMATCH" in result["reason"]
    assert result["operation_dispatch_performed"] is False
    assert turns.snapshot(turn_id="tbs6.revalidation.gtp2")["found"] is False


class _Progress:
    def __init__(self) -> None:
        self.calls = 0

    def snapshot(self, *, teaching_session_id: str) -> dict[str, Any]:
        self.calls += 1
        return {
            "ok": True,
            "reason": "TBS6_PROGRESS",
            "assistant_message": "还需要两遍演示。",
            "teaching_session_id": teaching_session_id,
            "input_dispatched": False,
            "runner_invoked": False,
        }


class _Forbidden:
    def __init__(self) -> None:
        self.calls = 0

    def __getattr__(self, name: str):
        def fail(*_args, **_kwargs):
            self.calls += 1
            raise AssertionError(f"query turn reached forbidden service: {name}")
        return fail


def _progress_dispatcher(
    projection: _Projection,
    turns: GuidedTeachingTurnAdmissionService,
    conversation: GuidedTeachingConversationModeService,
    progress: _Progress,
    forbidden: _Forbidden,
) -> GuidedTeachingTurnDispatchBridgeService:
    return GuidedTeachingTurnDispatchBridgeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        conversation_mode_service=conversation,
        actuation_context_service=forbidden,  # type: ignore[arg-type]
        teaching_session_service=TeachingSessionService(),
        visual_probe_service=forbidden,  # type: ignore[arg-type]
        failure_inspection_service=forbidden,  # type: ignore[arg-type]
        correction_verification_service=forbidden,  # type: ignore[arg-type]
        action_teaching_service=forbidden,  # type: ignore[arg-type]
        learning_feedback_service=forbidden,  # type: ignore[arg-type]
        learning_progress_service=progress,  # type: ignore[arg-type]
    )


def test_tbs6_progress_query_never_dispatches_action_and_gtp5_requires_exact_fresh_admission() -> None:
    projection = _active_projection()
    brain = _ContextualBrain()
    turns, conversation = _conversation(projection, brain)
    admitted = conversation.submit_turn(
        turn_id="tbs6.query.progress",
        user_text="还差几次？",
        session_id=projection.session_id,
    )

    assert admitted["admitted"] is True
    assert admitted["admitted_operation"] == OP_LEARNING_PROGRESS
    assert admitted["operation_dispatch_performed"] is False
    assert admitted["operation_invoked"] is False

    progress = _Progress()
    forbidden = _Forbidden()
    dispatcher = _progress_dispatcher(
        projection,
        turns,
        conversation,
        progress,
        forbidden,
    )

    with pytest.raises(GuidedTeachingTurnDispatchError, match="GTP5_ADMISSION_ID_MISMATCH"):
        dispatcher.dispatch(
            turn_id=admitted["turn_id"],
            expected_admission_id="teaching.turn.admission.wrong",
            expected_admission_content_hash=admitted["admission"]["admission_content_hash"],
        )
    assert progress.calls == 0
    assert forbidden.calls == 0

    receipt = dispatcher.dispatch(
        turn_id=admitted["turn_id"],
        expected_admission_id=admitted["admission_id"],
        expected_admission_content_hash=admitted["admission"]["admission_content_hash"],
    )
    assert receipt["dispatch_ok"] is True
    assert receipt["admitted_operation"] == OP_LEARNING_PROGRESS
    assert receipt["operation_invocation_count"] == 1
    assert receipt["operation_result"]["assistant_message"] == "还需要两遍演示。"
    assert progress.calls == 1
    assert forbidden.calls == 0


def test_tbs6_gtp5_revalidates_projection_again_immediately_before_explicit_dispatch() -> None:
    projection = _active_projection()
    brain = _ContextualBrain()
    turns, conversation = _conversation(projection, brain)
    admitted = conversation.submit_turn(
        turn_id="tbs6.revalidation.gtp5",
        user_text="刚才那遍算了吗？",
        session_id=projection.session_id,
    )
    assert admitted["admitted"] is True

    progress = _Progress()
    forbidden = _Forbidden()
    dispatcher = _progress_dispatcher(
        projection,
        turns,
        conversation,
        progress,
        forbidden,
    )
    projection.advance()

    with pytest.raises(GuidedTeachingTurnDispatchError, match="GTP5_ADMISSION_PROJECTION_STALE"):
        dispatcher.dispatch(
            turn_id=admitted["turn_id"],
            expected_admission_id=admitted["admission_id"],
            expected_admission_content_hash=admitted["admission"]["admission_content_hash"],
        )
    assert progress.calls == 0
    assert forbidden.calls == 0


def test_tbs6_source_contract_keeps_semantic_owner_model_first_and_deterministic_surface_tiny() -> None:
    assert _DETERMINISTIC_FAST_PATH_OPERATIONS == frozenset({OP_START})

    source = (
        ROOT / "automation_studio" / "guided_teaching_conversation_mode.py"
    ).read_text(encoding="utf-8")
    assert "model_first_ordinary_semantics" in source
    assert "single_current_option_is_not_user_intent" in source
    assert "GuidedTeachingTurnDispatchBridgeService" not in source
    assert "guided_teaching_action_teaching" not in source
    assert "runtime_plan.runner" not in source
