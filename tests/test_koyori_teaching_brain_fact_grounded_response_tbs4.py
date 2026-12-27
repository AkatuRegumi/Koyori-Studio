from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

import automation_studio.guided_teaching_model_intent_proposal as mt2
from automation_studio.guided_teaching_conversation_mode import (
    GuidedTeachingConversationModeService,
)
from automation_studio.guided_teaching_learning_progress import (
    STAGE_GROUNDING_REVIEW_REQUIRED,
    STAGE_RECURRENCE_COLLECTING,
    GuidedTeachingLearningProgressService,
)
from automation_studio.guided_teaching_operation_contract import OP_LEARNING_PROGRESS
from automation_studio.guided_teaching_turn_admission import GuidedTeachingTurnAdmissionService
from automation_studio.resident_conversation_window import (
    _compose_teaching_reply,
    _teaching_dispatch_assistant_message,
    _teaching_dispatch_failure_message,
)


FORBIDDEN_ORDINARY_TERMS = (
    "gtp",
    "runtimeplan",
    "runner",
    "lwx",
    "ls1",
    "ls3",
    "hd2",
    "hd3",
    "dr2",
    "grounding review",
    "workflow subject",
    "source_set",
    "cohort",
    "desktop shell",
    "admission_id",
    "operation_id",
    ".json",
)


@pytest.mark.parametrize(
    "acknowledgement",
    [
        "明白，已经替你打开并学会了。",
        "收到，已执行并验证通过。",
        "好的，我马上帮你点击并保存结果。",
        "我理解，Grounding Review 已完成并进入 LWX1。",
        "Got it, I executed and verified it.",
    ],
)
def test_tbs4_adversarial_model_acknowledgement_cannot_claim_product_facts(
    acknowledgement: str,
) -> None:
    assert mt2._safe_user_facing_acknowledgement(acknowledgement) == ""


def test_tbs4_intent_only_acknowledgement_is_allowed_but_remains_non_factual() -> None:
    acknowledgement = "明白，你想再演示一遍。"
    assert mt2._safe_user_facing_acknowledgement(acknowledgement) == acknowledgement


class _AckAdapter:
    def __init__(self, acknowledgement: str) -> None:
        self.acknowledgement = acknowledgement

    def invoke(self, **_kwargs):
        return SimpleNamespace(
            ok=True,
            source_kind="MODEL",
            result_ref="reasoning:tbs4.ack",
            request_id="request:tbs4.ack",
            request_issued=True,
            provider_id="provider.fixture",
            model_id="model.fixture",
            summary=OP_LEARNING_PROGRESS,
            recommendations=(self.acknowledgement,),
            confidence=0.9,
            requires_human=False,
            terminal_status="ADVICE_AVAILABLE",
            error_code="",
            detail="",
        )


def _ack_projection() -> dict:
    return {
        "available": True,
        "found": True,
        "session_id": "teaching.tbs4.ack",
        "session_revision": 2,
        "stage": "READY_TO_TRY",
        "classroom_state": "ACTIVE",
        "projection_hash": "sha256:tbs4-ack",
        "teaching_subject": "打开目标面板",
        "next_step_options": [
            {
                "operation": OP_LEARNING_PROGRESS,
                "reason_code": "fixture",
                "human_input_required": False,
                "admission_authority": False,
                "execution_authority": False,
            }
        ],
        "required_human_input": {},
        "learning_progress": {},
        "demonstration_observation": {},
    }


@pytest.mark.parametrize(
    ("acknowledgement", "expected"),
    [
        ("明白，你想看看现在学到哪了。", "明白，你想看看现在学到哪了。"),
        ("明白，已经替你打开并学会了。", ""),
    ],
)
def test_tbs4_mt2_integration_only_projects_safe_presentation_acknowledgement(
    acknowledgement: str,
    expected: str,
) -> None:
    service = mt2.GuidedTeachingModelIntentProposalService(
        model_reasoning_adapter=_AckAdapter(acknowledgement),
        now_ms=lambda: 1000,
        monotonic_ms=lambda: 1000,
    )
    result = service.propose(
        user_text="现在学到哪了？",
        projection=_ack_projection(),
    )
    assert result["resolved"] is True
    assert result["user_facing_acknowledgement"] == expected
    assert result["operation_dispatch_performed"] is False


def test_tbs4_dispatch_reply_keeps_real_product_message_as_factual_source() -> None:
    product_fact = "第 1/3 遍独立演示已经收好，还需要 2 遍。"
    assert (
        _teaching_dispatch_assistant_message(
            OP_LEARNING_PROGRESS,
            {"assistant_message": product_fact},
        )
        == product_fact
    )
    answer = _compose_teaching_reply("明白，你想看看现在学到哪了。", product_fact)
    assert product_fact in answer
    assert "明白，你想看看现在学到哪了。" in answer

    adversarial = _compose_teaching_reply("明白，已经替你打开并学会了。", product_fact)
    assert adversarial == product_fact
    assert "替你打开" not in adversarial
    assert "学会了" not in adversarial


def test_tbs4_dispatch_failure_message_distinguishes_admission_from_execution() -> None:
    category, message = _teaching_dispatch_failure_message(
        {"operation_invoked": False, "reason": "GTP5_ADMISSION_PROJECTION_STALE"}
    )
    assert category == "ADMISSION"
    assert "状态确认没有通过" in message
    assert "GTP5" not in message

    category, message = _teaching_dispatch_failure_message(
        {"operation_invoked": True, "reason": "GTP5_EXISTING_GT_OPERATION_RAISED"}
    )
    assert category == "EXECUTION"
    assert "实际处理没有成功" in message
    assert "GTP5" not in message


def test_tbs4_internal_product_message_is_not_forwarded_to_ordinary_ui() -> None:
    internal = "Grounding Review 已进入 LWX1 workflow subject；请查看 source_set。"
    presented = _teaching_dispatch_assistant_message(
        OP_LEARNING_PROGRESS,
        {"assistant_message": internal},
    )
    lowered = presented.lower()
    assert presented != internal
    assert not any(token in lowered for token in FORBIDDEN_ORDINARY_TERMS)


class _Projection:
    def snapshot(self, *, session_id: str = "") -> dict:
        return {
            "available": True,
            "found": True,
            "session_id": session_id or "teaching.tbs4",
            "session_revision": 4,
            "stage": "READY_TO_TRY",
            "classroom_state": "ACTIVE",
            "projection_hash": "sha256:tbs4",
            "next_step_options": [
                {
                    "operation": OP_LEARNING_PROGRESS,
                    "reason_code": "fixture",
                    "human_input_required": False,
                    "admission_authority": False,
                    "execution_authority": False,
                }
            ],
            "required_human_input": {},
        }


class _Proposal:
    def __init__(self, payload: dict) -> None:
        self.payload = deepcopy(payload)

    def propose(self, *, user_text: str, projection: dict, recent_context=None) -> dict:
        return deepcopy(self.payload)


def _conversation(proposal_payload: dict) -> GuidedTeachingConversationModeService:
    projection = _Projection()
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    return GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=_Proposal(proposal_payload),
    )


def test_tbs4_projection_unavailable_is_presented_as_admission_state_problem() -> None:
    class _UnavailableProjection:
        def snapshot(self, *, session_id: str = "") -> dict:
            return {"available": False}

    projection = _UnavailableProjection()
    turns = GuidedTeachingTurnAdmissionService(projection_service=projection)  # type: ignore[arg-type]
    conversation = GuidedTeachingConversationModeService(
        projection_service=projection,  # type: ignore[arg-type]
        turn_admission_service=turns,
        model_intent_proposal_service=None,
    )
    result = conversation.preview(user_text="继续", session_id="teaching.tbs4")
    assert result["user_failure_category"] == "ADMISSION"
    assert "当前教学状态暂时读取不到" in result["assistant_message"]
    assert "GTP3" not in result["assistant_message"]


def test_tbs4_model_availability_failure_is_distinct_from_understanding_failure() -> None:
    unavailable = _conversation(
        {
            "resolved": False,
            "reason": mt2.MT2_MODEL_PROPOSAL_FAILED,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "model_call_attempted": True,
            "model_call_issued": False,
            "model_call_completed": False,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_error_code": "D4_MODEL_PROVIDER_UNAVAILABLE",
        }
    ).preview(user_text="接着呢？", session_id="teaching.tbs4")
    assert unavailable["user_failure_category"] == "MODEL_AVAILABILITY"
    assert "教学模型" in unavailable["assistant_message"]
    assert "没有推进" in unavailable["assistant_message"]

    no_match = _conversation(
        {
            "resolved": False,
            "reason": mt2.MT2_MODEL_NO_MATCH,
            "proposal_source": "model_assisted_exact_gtp1_option",
            "model_call_attempted": True,
            "model_call_issued": True,
            "model_call_completed": True,
            "model_call_timed_out": False,
            "model_call_cancelled": False,
            "model_error_code": "",
        }
    ).preview(user_text="接着呢？", session_id="teaching.tbs4")
    assert no_match["user_failure_category"] == "UNDERSTANDING"
    assert "不能唯一理解" in no_match["assistant_message"]
    assert "D4_" not in no_match["assistant_message"]
    assert "MT2_" not in no_match["assistant_message"]


class _Demo:
    def status(self) -> dict:
        return {
            "latest_teaching_session_id": "teaching.tbs4.progress",
            "latest_learning_session_id": "learning.tbs4.progress",
            "guided_teaching_demonstration_armed": False,
        }


class _Evidence:
    def __init__(self, *, latest_batch: dict | None = None) -> None:
        self.latest_batch = dict(latest_batch or {})

    def source_for_learning_session(self, *, learning_session_id: str) -> dict:
        return {
            "found": True,
            "source": {
                "episode_id": "episode.tbs4",
                "learning_session_id": learning_session_id,
                "cohort_key": "cohort.tbs4",
                "state": "READY",
            },
        }

    def cohort_progress(self, *, cohort_key: str) -> dict:
        assert cohort_key == "cohort.tbs4"
        return {
            "automatic_batch_size": 3,
            "ready_unconsumed_source_count": 1,
            "batch_count": 1 if self.latest_batch else 0,
            "latest_batch": deepcopy(self.latest_batch),
        }

    def status(self) -> dict:
        return {}


class _Grounding:
    def request_snapshot(self, request_id: str) -> dict:
        return {
            "request_id": request_id,
            "state": "PENDING",
            "review_item_count": 1,
        }


def _progress(*, latest_batch: dict | None = None) -> GuidedTeachingLearningProgressService:
    return GuidedTeachingLearningProgressService(
        demonstration_observation_service=_Demo(),
        learning_evidence_projection_provider=lambda: _Evidence(latest_batch=latest_batch),
        grounding_review_provider=lambda: _Grounding(),
        learned_capability_lifecycle_provider=lambda: None,
        candidate_verification_provider=lambda: None,
        realization_review_provider=lambda: None,
        admission_provider=lambda: None,
    )


@pytest.mark.parametrize(
    "latest_batch, expected_stage",
    [
        (None, STAGE_RECURRENCE_COLLECTING),
        (
            {
                "batch_id": "batch.tbs4",
                "grounding_review_request_id": "review.tbs4",
                "stable_core_count": 1,
            },
            STAGE_GROUNDING_REVIEW_REQUIRED,
        ),
    ],
)
def test_tbs4_mt5_ordinary_progress_text_contains_facts_not_internal_vocabulary(
    latest_batch: dict | None,
    expected_stage: str,
) -> None:
    result = _progress(latest_batch=latest_batch).snapshot(
        teaching_session_id="teaching.tbs4.progress"
    )
    assert result["stage"] == expected_stage
    message = str(result["assistant_message"])
    lowered = message.lower()
    assert not any(token in lowered for token in FORBIDDEN_ORDINARY_TERMS)
    assert result["input_dispatched"] is False
    assert result["runner_invoked"] is False
    if expected_stage == STAGE_RECURRENCE_COLLECTING:
        assert "1/3" in message
        assert "还需要 2 遍" in message
    else:
        assert "语义候选" in message
        assert "我不会替你" in message


def test_tbs4_conversation_source_does_not_show_old_engineering_literals_in_ordinary_teaching_ui() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "resident_conversation_window.py").read_text(
        encoding="utf-8"
    )
    for literal in (
        'setPlaceholderText("选择正常 resource-only Blueprint v2 seed…")',
        '"正在校验 seed、OutputTransport 与当前显式 WindowTarget…"',
        '"Grounding Review"',
        '"已把 exact 学习审核 subject 交给 Desktop Shell',
        '"无法把导航请求交给 Desktop Shell',
    ):
        assert literal not in source
    assert "实际处理没有成功：" not in source
