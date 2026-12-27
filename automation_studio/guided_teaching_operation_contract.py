from __future__ import annotations

"""Source-neutral Guided Teaching product-operation contract.

The operation identifiers below are the stable product vocabulary shared by
GTP1 projection, GTP3 Conversation proposal and GTP5 one-turn dispatch.  This
module owns no workflow, admission or execution authority.

``conversation_payload_mode`` describes whether a Conversation turn already has
enough typed payload to be dispatched without opening another product surface:

* ``none``: no explicit operation payload is required for the current bridge;
* ``conversation_start``: GTP3 may derive only a non-authoritative teaching goal ref
  and human-readable subject from the user's explicit start-teaching utterance;
* ``conversation_action``: GTP3 must resolve one supported action kind;
* ``external_product_input``: the operation needs typed data from its normal
  product surface (reference image, inspection bundle, etc.) and Conversation
  must not invent that data.

This explicit contract is intentionally fail-closed.  Adding a new product
operation therefore requires one deliberate contract entry instead of relying
on scattered UI/test literals.
"""

from dataclasses import dataclass


OP_START = "teaching_session_start"
OP_APPEND_EVIDENCE = "teaching_session_append_evidence"
OP_VISUAL_PROBE = "teaching_visual_probe"
OP_DEMONSTRATION_BEGIN = "teaching_demonstration_begin"
OP_DEMONSTRATION_HANDOFF = "teaching_demonstration_handoff"
OP_LEARNING_PROGRESS = "teaching_learning_progress"
OP_HUMAN_REVIEW_HANDOFF = "teaching_human_review_handoff"
OP_FAILURE_INSPECTION_PREPARE = "teaching_failure_inspection_prepare"
OP_FAILURE_CORRECTION_COMMIT = "teaching_failure_correction_commit"
OP_CORRECTION_VERIFY = "teaching_correction_verify"
OP_ACTION_ATTEMPT = "teaching_action_attempt"
OP_LEARNING_FEEDBACK_COMMIT = "teaching_learning_feedback_commit"
OP_SESSION_FINALIZE = "teaching_session_finalize"

CONVERSATION_PAYLOAD_NONE = "none"
CONVERSATION_PAYLOAD_START = "conversation_start"
CONVERSATION_PAYLOAD_ACTION = "conversation_action"
CONVERSATION_PAYLOAD_EXTERNAL = "external_product_input"


@dataclass(frozen=True)
class GuidedTeachingOperationSpec:
    operation: str
    display_label: str
    required_payload_fields: tuple[str, ...] = ()
    conversation_patterns: tuple[str, ...] = ()
    conversation_payload_mode: str = CONVERSATION_PAYLOAD_EXTERNAL
    conversation_direct_dispatch: bool = False
    actuation_context_required: bool = False


GUIDED_TEACHING_OPERATION_SPECS: dict[str, GuidedTeachingOperationSpec] = {
    OP_START: GuidedTeachingOperationSpec(
        operation=OP_START,
        display_label="开始教学",
        conversation_patterns=(
            r"开始教学", r"开始教", r"教你(?:一下|这个)?", r"进入教学模式", r"start teaching", r"teach you",
        ),
        required_payload_fields=("goal_ref",),
        conversation_payload_mode=CONVERSATION_PAYLOAD_START,
        conversation_direct_dispatch=True,
    ),
    OP_APPEND_EVIDENCE: GuidedTeachingOperationSpec(
        operation=OP_APPEND_EVIDENCE,
        display_label="补充参考证据",
        conversation_patterns=(
            r"这是参考(?:图|图片|证据)", r"把这个作为参考", r"补充参考(?:图|图片|证据)", r"add reference", r"use this as reference",
        ),
        required_payload_fields=("evidence_refs",),
    ),
    OP_VISUAL_PROBE: GuidedTeachingOperationSpec(
        operation=OP_VISUAL_PROBE,
        display_label="看看这个 / 视觉尝试",
        conversation_patterns=(
            r"看看这个", r"看这个", r"你能看到这个吗", r"能不能看到这个", r"找一下这个", r"(?<!确)认一下这个", r"look at this", r"find this",
        ),
        required_payload_fields=("reference_image_path",),
    ),
    OP_DEMONSTRATION_BEGIN: GuidedTeachingOperationSpec(
        operation=OP_DEMONSTRATION_BEGIN,
        display_label="看用户演示一遍",
        conversation_patterns=(
            r"我(?:来|先)?(?:给你)?演示(?!完|完成|已经完成)(?:一遍|一下)?",
            r"(?:你|コヨリ)?(?:先)?看我(?:操作|做)(?:一遍|一下)?",
            r"我(?:操作|做)(?:一遍|一下)[，, ]*(?:你)?看(?:着|一下)?",
            r"watch me do it",
            r"let me demonstrate",
        ),
        conversation_payload_mode=CONVERSATION_PAYLOAD_NONE,
        conversation_direct_dispatch=True,
    ),
    OP_DEMONSTRATION_HANDOFF: GuidedTeachingOperationSpec(
        operation=OP_DEMONSTRATION_HANDOFF,
        display_label="接收已完成的演示证据",
        conversation_patterns=(
            r"我(?:已经)?演示完(?:了)?",
            r"演示(?:已经)?完成(?:了)?",
            r"我(?:已经)?操作完(?:了)?",
            r"刚才(?:那遍|那次)演示(?:完了|完成了)",
            r"done demonstrating",
            r"demonstration is complete",
        ),
        conversation_payload_mode=CONVERSATION_PAYLOAD_NONE,
        conversation_direct_dispatch=True,
    ),
    OP_LEARNING_PROGRESS: GuidedTeachingOperationSpec(
        operation=OP_LEARNING_PROGRESS,
        display_label="查看当前学习进度",
        conversation_patterns=(
            r"你(?:现在)?学会(?:了)?吗",
            r"你学会了没",
            r"还要(?:我)?演示几遍",
            r"还要几遍",
            r"现在学到哪(?:了)?",
            r"现在(?:学习)?进度(?:怎么样)?",
            r"这次教学(?:现在)?到哪(?:了)?",
            r"what have you learned",
            r"how many demonstrations",
            r"learning progress",
        ),
        conversation_payload_mode=CONVERSATION_PAYLOAD_NONE,
        conversation_direct_dispatch=True,
    ),
    OP_HUMAN_REVIEW_HANDOFF: GuidedTeachingOperationSpec(
        operation=OP_HUMAN_REVIEW_HANDOFF,
        display_label="带我去处理当前人工审核",
        conversation_patterns=(
            r"带我去(?:做|处理)?审核",
            r"我(?:现在)?去审核",
            r"打开(?:当前)?审核",
            r"去(?:做|处理)?(?:人工)?审核",
            r"带我去下一步审核",
            r"take me to the review",
            r"open the review",
        ),
        conversation_payload_mode=CONVERSATION_PAYLOAD_NONE,
        conversation_direct_dispatch=True,
    ),
    OP_FAILURE_INSPECTION_PREPARE: GuidedTeachingOperationSpec(
        operation=OP_FAILURE_INSPECTION_PREPARE,
        display_label="检查刚才为什么失败",
        conversation_patterns=(
            r"看看(?:刚才)?哪里错了", r"为什么(?:刚才)?失败", r"检查(?:一下)?失败", r"检查哪里没认出来", r"diagnose", r"inspect failure",
        ),
        required_payload_fields=("probe_result",),
    ),
    OP_FAILURE_CORRECTION_COMMIT: GuidedTeachingOperationSpec(
        operation=OP_FAILURE_CORRECTION_COMMIT,
        display_label="确认人工纠正",
        conversation_patterns=(
            r"就是这个", r"对[，, ]*就是(?:这个|它)", r"这个才是", r"我标好了", r"我框好了", r"that's it", r"this is the one",
        ),
        required_payload_fields=("bundle_id",),
    ),
    OP_CORRECTION_VERIFY: GuidedTeachingOperationSpec(
        operation=OP_CORRECTION_VERIFY,
        display_label="重新观察并验证纠正",
        conversation_patterns=(
            r"再试一次", r"再看一次", r"重新看(?:一下)?", r"重新确认", r"验证(?:一下)?", r"再验证一次", r"try again", r"verify again",
        ),
        conversation_payload_mode=CONVERSATION_PAYLOAD_NONE,
        conversation_direct_dispatch=True,
    ),
    OP_ACTION_ATTEMPT: GuidedTeachingOperationSpec(
        operation=OP_ACTION_ATTEMPT,
        display_label="尝试刚教的动作",
        conversation_patterns=(
            r"双击(?:它|这个|一下)?", r"点击(?:它|这个|一下)?", r"点(?:它|这个|一下)", r"打开它", r"打开这个", r"double[ -]?click", r"click it",
        ),
        conversation_payload_mode=CONVERSATION_PAYLOAD_ACTION,
        conversation_direct_dispatch=True,
        actuation_context_required=True,
    ),
    OP_LEARNING_FEEDBACK_COMMIT: GuidedTeachingOperationSpec(
        operation=OP_LEARNING_FEEDBACK_COMMIT,
        display_label="记录已验证的学习反馈",
        conversation_patterns=(
            r"记住这次", r"记住这个(?:结果)?", r"保存(?:这次)?学习结果", r"记录(?:这次)?学习结果", r"学会这个", r"save learning", r"remember this result",
        ),
        required_payload_fields=("correction_verification",),
    ),
    OP_SESSION_FINALIZE: GuidedTeachingOperationSpec(
        operation=OP_SESSION_FINALIZE,
        display_label="结束当前教学",
        conversation_patterns=(
            r"结束教学", r"教学结束", r"完成教学", r"这次就到这里", r"finish teaching", r"end teaching",
        ),
        required_payload_fields=("outcome", "reason_code"),
    ),
}

GUIDED_TEACHING_PRODUCT_OPERATIONS = frozenset(GUIDED_TEACHING_OPERATION_SPECS)
GUIDED_TEACHING_CONVERSATION_DIRECT_DISPATCH_OPERATIONS = frozenset(
    operation
    for operation, spec in GUIDED_TEACHING_OPERATION_SPECS.items()
    if spec.conversation_direct_dispatch
)


def guided_teaching_operation_spec(operation: str) -> GuidedTeachingOperationSpec | None:
    return GUIDED_TEACHING_OPERATION_SPECS.get(str(operation or "").strip())


def guided_teaching_operation_label(operation: str) -> str:
    normalized = str(operation or "").strip()
    spec = guided_teaching_operation_spec(normalized)
    return spec.display_label if spec is not None else normalized


__all__ = [
    "OP_START",
    "OP_APPEND_EVIDENCE",
    "OP_VISUAL_PROBE",
    "OP_DEMONSTRATION_BEGIN",
    "OP_DEMONSTRATION_HANDOFF",
    "OP_LEARNING_PROGRESS",
    "OP_HUMAN_REVIEW_HANDOFF",
    "OP_FAILURE_INSPECTION_PREPARE",
    "OP_FAILURE_CORRECTION_COMMIT",
    "OP_CORRECTION_VERIFY",
    "OP_ACTION_ATTEMPT",
    "OP_LEARNING_FEEDBACK_COMMIT",
    "OP_SESSION_FINALIZE",
    "CONVERSATION_PAYLOAD_NONE",
    "CONVERSATION_PAYLOAD_START",
    "CONVERSATION_PAYLOAD_ACTION",
    "CONVERSATION_PAYLOAD_EXTERNAL",
    "GuidedTeachingOperationSpec",
    "GUIDED_TEACHING_OPERATION_SPECS",
    "GUIDED_TEACHING_PRODUCT_OPERATIONS",
    "GUIDED_TEACHING_CONVERSATION_DIRECT_DISPATCH_OPERATIONS",
    "guided_teaching_operation_spec",
    "guided_teaching_operation_label",
]
