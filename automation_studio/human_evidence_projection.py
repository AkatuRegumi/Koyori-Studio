from __future__ import annotations

"""PJF7 read-only human language + evidence projection.

The projection consumes already-produced canonical/product facts and derives a
human-facing summary, structured technical details and recovery hints.  The raw
source payload remains embedded unchanged in value semantics for advanced/audit
use.

This module never executes work, changes admission, mutates Project state, edits
Blueprints, selects a backend, captures pixels or dispatches input.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from types import MappingProxyType
from typing import Any, Mapping, Sequence


HUMAN_EVIDENCE_SCHEMA = "koyori_human_evidence_projection_v0_1"
HUMAN_EVIDENCE_CONTRACT = (
    "readonly_human_summary_structured_details_recovery_hints_over_existing_"
    "canonical_product_facts_raw_evidence_preserved_no_second_truth_no_runtime_"
    "plan_no_runner_no_capture_no_input_no_admission_mutation_no_backend_select_v0_1"
)

STATUS_SUCCESS = "SUCCESS"
STATUS_READY = "READY"
STATUS_IN_PROGRESS = "IN_PROGRESS"
STATUS_NEEDS_ATTENTION = "NEEDS_ATTENTION"
STATUS_STOPPED = "STOPPED"
STATUS_UNKNOWN = "UNKNOWN"

SOURCE_CANONICAL_RUN = "canonical_run"
SOURCE_GAMEPLAY_PREFLIGHT = "gameplay_preflight"
SOURCE_VERIFIED_GAMEPLAY_SKILL = "verified_gameplay_skill"

_LIFECYCLE_IN_PROGRESS = {
    "CREATED",
    "COMPILING",
    "MATERIALIZING",
    "READY",
    "RUNNING",
    "PAUSED",
    "STOPPING",
}


class HumanEvidenceProjectionError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return [_plain(item) for item in sorted(value, key=repr)]
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _plain(to_dict())
        except Exception:
            return repr(value)
    return repr(value)


def _human_value_text(value: Any) -> str:
    plain = _plain(value)
    if isinstance(plain, str):
        return plain
    return json.dumps(
        plain,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _verified_effect_text(
    verification: Mapping[str, Any],
    effect: Mapping[str, Any],
) -> str:
    path = _stable_text(verification.get("scene_path")) or _stable_text(
        effect.get("scene_path")
    )
    operator = _stable_text(verification.get("operator")) or _stable_text(
        effect.get("operator")
    )
    expected = (
        verification.get("expected")
        if "expected" in verification
        else effect.get("expected")
    )
    if not path:
        return ""

    predicate = operator
    if operator:
        predicate += " " + _human_value_text(expected)

    transition = bool(verification.get("transition")) or operator.startswith("delta_")
    before = verification.get("before_actual")
    after = verification.get("after_actual")
    actual = verification.get("actual")
    delta = verification.get("transition_delta")

    if transition and before is not None and after is not None:
        text = (
            f"{path}：{_human_value_text(before)} → {_human_value_text(after)}"
        )
        if delta is not None:
            text += f"（变化 {_human_value_text(delta)}）"
    else:
        observed_value = after if after is not None else actual
        if observed_value is None:
            return f"{path}（没有可显示的观测值）"
        text = f"{path}：{_human_value_text(observed_value)}"

    if predicate:
        text += f"；验证条件 {predicate}"
    return text


def _mappingish(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        pairs = list(value)
        if all(
            isinstance(item, (list, tuple)) and len(item) == 2
            for item in pairs
        ):
            return {
                str(item[0]): _plain(item[1])
                for item in pairs
            }
    return {}


def _canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        _plain(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _raw_digest(value: Mapping[str, Any]) -> str:
    return "sha256:" + sha256(_canonical_json_bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class HumanEvidenceAction:
    action_id: str
    label: str
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "label": self.label,
            "explanation": self.explanation,
        }


@dataclass(frozen=True, slots=True)
class HumanEvidenceProjection:
    source_kind: str
    status: str
    title: str
    summary: str
    next_actions: tuple[HumanEvidenceAction, ...] = ()
    technical_details: Mapping[str, Any] = field(default_factory=dict)
    raw_evidence: Mapping[str, Any] = field(default_factory=dict)
    raw_evidence_sha256: str = ""
    schema: str = HUMAN_EVIDENCE_SCHEMA
    contract: str = HUMAN_EVIDENCE_CONTRACT

    def __post_init__(self) -> None:
        if self.status not in {
            STATUS_SUCCESS,
            STATUS_READY,
            STATUS_IN_PROGRESS,
            STATUS_NEEDS_ATTENTION,
            STATUS_STOPPED,
            STATUS_UNKNOWN,
        }:
            raise HumanEvidenceProjectionError(
                f"HUMAN_EVIDENCE_STATUS_UNSUPPORTED:{self.status}"
            )
        technical = _plain(self.technical_details)
        raw = _plain(self.raw_evidence)
        if not isinstance(technical, dict):
            raise HumanEvidenceProjectionError(
                "HUMAN_EVIDENCE_TECHNICAL_DETAILS_OBJECT_REQUIRED"
            )
        if not isinstance(raw, dict):
            raise HumanEvidenceProjectionError(
                "HUMAN_EVIDENCE_RAW_OBJECT_REQUIRED"
            )
        object.__setattr__(
            self,
            "technical_details",
            MappingProxyType(technical),
        )
        object.__setattr__(
            self,
            "raw_evidence",
            MappingProxyType(raw),
        )
        expected = _raw_digest(raw)
        digest = _stable_text(self.raw_evidence_sha256)
        if digest and digest != expected:
            raise HumanEvidenceProjectionError(
                "HUMAN_EVIDENCE_RAW_DIGEST_MISMATCH"
            )
        object.__setattr__(self, "raw_evidence_sha256", expected)

    def to_dict(self, *, include_raw: bool = True) -> dict[str, Any]:
        payload = {
            "schema": self.schema,
            "contract": self.contract,
            "source_kind": self.source_kind,
            "status": self.status,
            "title": self.title,
            "summary": self.summary,
            "next_actions": [item.to_dict() for item in self.next_actions],
            "technical_details": _plain(self.technical_details),
            "raw_evidence_sha256": self.raw_evidence_sha256,
            "raw_evidence_available": True,
        }
        if include_raw:
            payload["raw_evidence"] = _plain(self.raw_evidence)
        return payload


_PREFLIGHT_MESSAGES: dict[str, tuple[str, str, str]] = {
    "WINDOW_TARGET_NOT_RESOLVED": (
        "当前游戏窗口还没有准备好",
        "Koyori 现在找不到可用的已绑定游戏窗口。",
        "重新绑定游戏窗口",
    ),
    "PRIVILEGE_LEVEL_MISMATCH": (
        "Koyori 与游戏的权限级别不一致",
        "当前权限级别无法安全地向这个游戏窗口发送输入。",
        "用与游戏匹配的权限重新启动 Koyori",
    ),
    "PP1_TARGET_PROFILE_MISMATCH": (
        "当前测试权限不是为这个游戏窗口准备的",
        "当前窗口与这次测试使用的目标配置不一致。",
        "重新创建或刷新本次测试权限",
    ),
    "PP1_TARGET_REVISION_MISMATCH": (
        "游戏窗口配置已经发生变化",
        "这次测试仍引用旧版本的目标配置。",
        "刷新目标并重新创建测试权限",
    ),
    "PP1_DISABLED": (
        "当前测试权限已关闭",
        "这份测试权限不能再用于开始本次测试。",
        "启用或重新创建测试权限",
    ),
    "OBSERVATION_NOT_CONFIGURED": (
        "还没有可用的观察配置",
        "Koyori 还不能从当前游戏中读取用于判断结果的 SceneState。",
        "配置并启用观察",
    ),
    "SESSION_PERMISSION_PROFILE_MISMATCH": (
        "本次测试引用了另一份权限配置",
        "测试请求与当前选择的权限配置不一致。",
        "刷新测试配置",
    ),
    "GAMEPLAY_GOALS_REQUIRED": (
        "还没有设置测试目标",
        "Koyori 不知道这次测试需要达成什么结果。",
        "添加一个测试目标",
    ),
    "GAMEPLAY_GOAL_IDS_NOT_UNIQUE": (
        "测试目标存在重复标识",
        "多个目标使用了相同的内部标识，无法安全区分。",
        "重新创建重复的目标",
    ),
    "GOAL_CAPABILITY_POOL_EMPTY": (
        "这个目标还没有可用技能",
        "当前目标没有选择任何可以尝试的已安装技能。",
        "为目标选择至少一个技能",
    ),
    "GOAL_CAPABILITY_OUTSIDE_PP1": (
        "选择的技能不在当前测试权限内",
        "当前权限没有允许这项技能用于本次测试。",
        "重新选择技能或刷新测试权限",
    ),
    "GOAL_SIDE_EFFECT_OUTSIDE_PP1": (
        "当前测试权限不允许这个动作类型",
        "目标需要的副作用类型超出了当前测试权限。",
        "调整测试权限或目标动作类型",
    ),
    "SESSION_BUDGET_OUTSIDE_PP1": (
        "本次测试的预算超过允许范围",
        "持续时间、动作次数或失败次数超出了当前权限。",
        "缩小测试预算",
    ),
    "PP1_ADMISSION_RESULT_MISSING": (
        "技能权限检查还没有完成",
        "至少一个技能还缺少本次测试所需的 admission 结果。",
        "刷新技能权限检查",
    ),
    "PP1_ADMISSION_REJECTED": (
        "至少一个技能目前不能用于这次测试",
        "现有 admission 明确拒绝了一个目标所需的技能。",
        "查看被拒绝技能并调整目标或权限",
    ),
}


def _preflight_blocker_text(error: Mapping[str, Any]) -> tuple[str, str, str]:
    code = _stable_text(error.get("code"))
    mapped = _PREFLIGHT_MESSAGES.get(code)
    if mapped is not None:
        return mapped
    detail = _stable_text(error.get("detail"))
    return (
        "还有一项准备工作没有完成",
        detail or "Koyori 返回了一个尚未映射到 C 端文案的检查结果。",
        "查看技术详情并处理该检查项",
    )


def project_gameplay_preflight_human_evidence(
    preflight: Mapping[str, Any] | None,
) -> HumanEvidenceProjection:
    raw = _mappingish(preflight or {})
    ready = raw.get("ready") is True
    errors = [
        _mappingish(item)
        for item in list(raw.get("errors", []) or [])
        if isinstance(item, Mapping)
    ]

    technical = {
        "ready": ready,
        "goal_count": int(raw.get("goal_count", 0) or 0),
        "window_target_status": _stable_text(raw.get("window_target_status")),
        "window_target_profile_id": _stable_text(
            raw.get("window_target_profile_id")
        ),
        "observation_mode": _stable_text(raw.get("observation_mode")),
        "permission_profile_id": _stable_text(
            raw.get("permission_profile_id")
        ),
        "permission_revision": int(raw.get("permission_revision", 0) or 0),
        "blockers": errors,
    }

    if ready:
        return HumanEvidenceProjection(
            source_kind=SOURCE_GAMEPLAY_PREFLIGHT,
            status=STATUS_READY,
            title="已经可以开始",
            summary=(
                "游戏窗口、观察、目标、技能权限和测试预算都已通过检查。"
                "现在可以开始一次测试。"
            ),
            next_actions=(
                HumanEvidenceAction(
                    "start_test",
                    "开始一次测试",
                    "继续使用现有 Player-1 / canonical execution 路径。",
                ),
            ),
            technical_details=technical,
            raw_evidence=raw,
        )

    if errors:
        primary_title, primary_summary, primary_action = _preflight_blocker_text(
            errors[0]
        )
        actions: list[HumanEvidenceAction] = [
            HumanEvidenceAction(
                "fix_primary_blocker",
                primary_action,
                "处理后重新运行“检查是否可以开始”。",
            )
        ]
        if len(errors) > 1:
            actions.append(
                HumanEvidenceAction(
                    "review_remaining_blockers",
                    f"再处理其余 {len(errors) - 1} 项",
                    "技术详情保留全部原始 blocker code 与 detail。",
                )
            )
        return HumanEvidenceProjection(
            source_kind=SOURCE_GAMEPLAY_PREFLIGHT,
            status=STATUS_NEEDS_ATTENTION,
            title=primary_title,
            summary=(
                primary_summary
                + (
                    f" 另外还有 {len(errors) - 1} 项需要处理。"
                    if len(errors) > 1
                    else ""
                )
            ),
            next_actions=tuple(actions),
            technical_details=technical,
            raw_evidence=raw,
        )

    return HumanEvidenceProjection(
        source_kind=SOURCE_GAMEPLAY_PREFLIGHT,
        status=STATUS_UNKNOWN,
        title="检查结果不完整",
        summary=(
            "这次检查没有明确表示已经准备好，也没有提供具体阻塞项。"
            "请查看技术详情后重新检查。"
        ),
        next_actions=(
            HumanEvidenceAction(
                "retry_preflight",
                "重新检查是否可以开始",
            ),
        ),
        technical_details=technical,
        raw_evidence=raw,
    )


def project_canonical_run_human_evidence(
    snapshot_payload: Mapping[str, Any] | None,
) -> HumanEvidenceProjection:
    raw = _mappingish(snapshot_payload or {})
    run = _mappingish(raw.get("run"))
    if not run and raw:
        run = raw

    lifecycle = _stable_text(run.get("lifecycle_state")).upper()
    terminal_reason = _stable_text(run.get("terminal_reason"))
    receipt = _mappingish(run.get("receipt_summary"))
    result = _mappingish(run.get("result_summary"))
    runner_status = _mappingish(run.get("runner_status"))
    receipt_phase = _stable_text(receipt.get("phase")).lower()
    receipt_error = _stable_text(receipt.get("error"))
    failure_provenance = _mappingish(receipt.get("failure_provenance"))
    failure_code = _stable_text(
        failure_provenance.get("error_code")
        or failure_provenance.get("code")
    )
    failure_detail = _stable_text(
        failure_provenance.get("error_detail")
        or failure_provenance.get("detail")
    )

    technical = {
        "run_id": _stable_text(run.get("run_id")),
        "lifecycle_state": lifecycle,
        "terminal_reason": terminal_reason,
        "source_blueprint_path": _stable_text(
            run.get("source_blueprint_path")
        ),
        "runner_status": runner_status,
        "receipt_phase": receipt_phase,
        "receipt_run_state": _stable_text(receipt.get("run_state")),
        "receipt_ok": receipt.get("ok"),
        "receipt_error": receipt_error,
        "identity_match": receipt.get("identity_match"),
        "standard_compiler": receipt.get("standard_compiler"),
        "unique_runner": receipt.get("unique_runner"),
        "second_runner": receipt.get("second_runner"),
        "failure_code": failure_code,
        "failure_detail": failure_detail,
        "result_summary": result,
    }

    if lifecycle == "SUCCEEDED":
        return HumanEvidenceProjection(
            source_kind=SOURCE_CANONICAL_RUN,
            status=STATUS_SUCCESS,
            title="操作已执行完成",
            summary=(
                "Koyori 的 canonical run 已成功结束。"
                "这表示动作执行链成功；游戏内语义效果仍以独立的后验观察/验证结果为准。"
            ),
            next_actions=(
                HumanEvidenceAction(
                    "inspect_effect",
                    "查看游戏效果是否已确认",
                    "Gameplay/Teaching 需要 fresh SceneState 或对应验证证据。",
                ),
            ),
            technical_details=technical,
            raw_evidence=raw,
        )

    if lifecycle == "CANCELLED":
        return HumanEvidenceProjection(
            source_kind=SOURCE_CANONICAL_RUN,
            status=STATUS_STOPPED,
            title="操作已停止",
            summary=(
                "这次运行已经终止，没有继续执行后续动作。"
                + (f" 原因：{terminal_reason}" if terminal_reason else "")
            ),
            next_actions=(
                HumanEvidenceAction(
                    "review_then_retry",
                    "确认当前游戏状态后再试",
                ),
            ),
            technical_details=technical,
            raw_evidence=raw,
        )

    if lifecycle == "FAILED":
        if receipt_phase == "compile":
            title = "这次操作还没有开始"
            summary = (
                "Saved Blueprint 没有通过标准编译，因此 Runner 没有开始执行。"
            )
            action = HumanEvidenceAction(
                "inspect_blueprint",
                "检查 Blueprint 配置",
                "技术详情中保留 exact compiler/failure code。",
            )
        elif receipt_phase == "materialization":
            title = "运行所需资源还没有准备好"
            summary = (
                "Blueprint 已进入运行准备阶段，但模型、绑定或其他运行资源没有成功 materialize。"
            )
            action = HumanEvidenceAction(
                "inspect_runtime_resources",
                "检查模型、绑定和资源状态",
            )
        else:
            title = "这次操作执行失败"
            summary = (
                "canonical run 已进入执行路径，但没有成功完成。"
                "请根据终止原因处理后再试。"
            )
            action = HumanEvidenceAction(
                "inspect_terminal_reason",
                "查看失败原因并重试",
            )
        exact = failure_detail or receipt_error or terminal_reason
        if exact:
            summary += f" 当前记录：{exact}"
        return HumanEvidenceProjection(
            source_kind=SOURCE_CANONICAL_RUN,
            status=STATUS_NEEDS_ATTENTION,
            title=title,
            summary=summary,
            next_actions=(action,),
            technical_details=technical,
            raw_evidence=raw,
        )

    if lifecycle in _LIFECYCLE_IN_PROGRESS:
        labels = {
            "CREATED": "任务已创建",
            "COMPILING": "正在准备 Blueprint",
            "MATERIALIZING": "正在准备运行资源",
            "READY": "运行已准备好",
            "RUNNING": "正在执行",
            "PAUSED": "运行已暂停",
            "STOPPING": "正在停止",
        }
        return HumanEvidenceProjection(
            source_kind=SOURCE_CANONICAL_RUN,
            status=STATUS_IN_PROGRESS,
            title=labels.get(lifecycle, "任务正在进行"),
            summary=(
                "当前 canonical run 还没有到终态。"
                "这里显示的是只读进度，不会改变执行。"
            ),
            next_actions=(),
            technical_details=technical,
            raw_evidence=raw,
        )

    return HumanEvidenceProjection(
        source_kind=SOURCE_CANONICAL_RUN,
        status=STATUS_UNKNOWN,
        title="运行状态暂时无法判断",
        summary=(
            "当前证据没有提供已知的 canonical lifecycle state。"
            "请刷新状态或查看技术详情。"
        ),
        next_actions=(
            HumanEvidenceAction("refresh", "刷新运行状态"),
        ),
        technical_details=technical,
        raw_evidence=raw,
    )


def project_verified_gameplay_skill_human_evidence(
    result_payload: Mapping[str, Any] | None,
) -> HumanEvidenceProjection:
    raw = _mappingish(result_payload or {})
    ok = raw.get("ok") is True
    stage = _stable_text(raw.get("stage"))
    reason = _stable_text(raw.get("reason"))
    run = _mappingish(raw.get("run"))
    verification = _mappingish(raw.get("postcondition_verification"))
    candidate = _mappingish(raw.get("candidate"))
    admission = _mappingish(raw.get("admission"))
    semantic = _mappingish(candidate.get("semantic_contract"))
    effect = _mappingish(semantic.get("effect_signature"))
    raw_preconditions = raw.get("precondition_verification")
    if not isinstance(raw_preconditions, (list, tuple)):
        raw_preconditions = candidate.get("precondition_verification")
    preconditions = [
        _mappingish(item)
        for item in list(raw_preconditions or [])
        if isinstance(item, Mapping)
    ]

    technical = {
        "ok": ok,
        "stage": stage,
        "reason": reason,
        "run_id": _stable_text(run.get("run_id")),
        "run_lifecycle_state": _stable_text(run.get("lifecycle_state")),
        "run_terminal_reason": _stable_text(run.get("terminal_reason")),
        "postcondition_observed": verification.get("observed"),
        "fresh_observation": verification.get("fresh_observation"),
        "verification_reason": _stable_text(verification.get("reason")),
        "verification_source_run_id": _stable_text(
            verification.get("source_run_id")
        ),
        "verification_scene_path": (
            _stable_text(verification.get("scene_path"))
            or _stable_text(effect.get("scene_path"))
        ),
        "verification_operator": (
            _stable_text(verification.get("operator"))
            or _stable_text(effect.get("operator"))
        ),
        "verification_expected": _plain(
            verification.get("expected")
            if "expected" in verification
            else effect.get("expected")
        ),
        "verification_actual": _plain(verification.get("actual")),
        "verification_before_actual": _plain(
            verification.get("before_actual")
        ),
        "verification_after_actual": _plain(
            verification.get("after_actual")
        ),
        "verification_transition_delta": _plain(
            verification.get("transition_delta")
        ),
        "verification_transition": bool(
            verification.get("transition", False)
        ),
        "candidate_id": _stable_text(candidate.get("candidate_id")),
        "candidate_status": _stable_text(candidate.get("status")),
        "capability_id": _stable_text(candidate.get("capability_id")),
        "display_name": _stable_text(candidate.get("display_name")),
        "body_action_ref": _stable_text(candidate.get("body_action_ref")),
        "physical_control": _stable_text(candidate.get("physical_control")),
        "effect_scene_path": _stable_text(effect.get("scene_path")),
        "effect_operator": _stable_text(effect.get("operator")),
        "effect_expected": _plain(effect.get("expected")),
        "precondition_verification": _plain(preconditions),
        "canonical_submission_performed": raw.get("canonical_submission_performed"),
        "human_review_required": raw.get("human_review_required"),
        "learned_capability_mutated": raw.get(
            "learned_capability_mutated"
        ),
        "admission": admission,
    }

    effect_text = _verified_effect_text(verification, effect)

    if ok and stage == "verified_pending_review":
        display = (
            _stable_text(candidate.get("display_name"))
            or _stable_text(candidate.get("capability_id"))
            or "这个动作"
        )
        return HumanEvidenceProjection(
            source_kind=SOURCE_VERIFIED_GAMEPLAY_SKILL,
            status=STATUS_SUCCESS,
            title="动作效果已验证",
            summary=(
                f"Koyori 已执行「{display}」，并在新的 SceneState 中确认了声明的游戏效果。"
                + (
                    f"\n验证前后：{effect_text}；条件已满足。"
                    if effect_text
                    else ""
                )
                + "\n已生成待审核技能候选，但还没有写入 LearnedCapability。"
            ),
            next_actions=(
                HumanEvidenceAction(
                    "review_verified_skill",
                    "审核并保存已验证技能",
                    "审核通过后才进入现有 LearnedCapability admission。",
                ),
            ),
            technical_details=technical,
            raw_evidence=raw,
        )

    if ok and stage == "admitted":
        display = (
            _stable_text(candidate.get("display_name"))
            or _stable_text(candidate.get("capability_id"))
            or "这个技能"
        )
        return HumanEvidenceProjection(
            source_kind=SOURCE_VERIFIED_GAMEPLAY_SKILL,
            status=STATUS_SUCCESS,
            title="技能已保存",
            summary=(
                f"「{display}」已经通过人工审核并进入现有 LearnedCapability 存储。"
            ),
            next_actions=(
                HumanEvidenceAction(
                    "reuse_skill",
                    "在 Gameplay 中使用这个技能",
                ),
            ),
            technical_details=technical,
            raw_evidence=raw,
        )

    if stage == "precondition_verification":
        failed = next(
            (item for item in preconditions if item.get("satisfied") is not True),
            {},
        )
        detail = ""
        if failed:
            path = _stable_text(failed.get("scene_path"))
            actual = _human_value_text(failed.get("actual"))
            expected = _human_value_text(failed.get("expected"))
            operator = _stable_text(failed.get("operator"))
            detail = (
                f"\n当前 fresh 观测：{path} = {actual}；"
                f"要求 {operator} {expected}。"
            )
        return HumanEvidenceProjection(
            source_kind=SOURCE_VERIFIED_GAMEPLAY_SKILL,
            status=STATUS_NEEDS_ATTENTION,
            title="动作前条件未满足",
            summary=(
                "Koyori 已取得新的 SceneState，但声明的动作前条件没有通过。"
                "因此这次没有提交 canonical run，也没有发送真实输入。"
                + detail
            ),
            next_actions=(
                HumanEvidenceAction(
                    "prepare_precondition",
                    "调整游戏状态后重新 Fresh Preview",
                    "先让动作前条件成立，再进行真实动作验证。",
                ),
            ),
            technical_details=technical,
            raw_evidence=raw,
        )

    if stage == "canonical_run":
        return HumanEvidenceProjection(
            source_kind=SOURCE_VERIFIED_GAMEPLAY_SKILL,
            status=STATUS_NEEDS_ATTENTION,
            title="动作没有成功执行",
            summary=(
                "这次验证在 canonical run 阶段失败，因此没有创建技能候选。"
                + (f" 当前记录：{reason}" if reason else "")
            ),
            next_actions=(
                HumanEvidenceAction(
                    "inspect_run_failure",
                    "查看运行失败原因并重试",
                ),
            ),
            technical_details=technical,
            raw_evidence=raw,
        )

    if stage == "postcondition_verification":
        verification_reason = (
            _stable_text(verification.get("reason")) or reason
        )
        return HumanEvidenceProjection(
            source_kind=SOURCE_VERIFIED_GAMEPLAY_SKILL,
            status=STATUS_NEEDS_ATTENTION,
            title="动作已执行，但游戏效果还没有被确认",
            summary=(
                "canonical 动作链已经完成，但 fresh SceneState 没有满足声明的后置条件，"
                "因此 Koyori 没有把它当成已验证技能。"
                + (
                    f"\n这次观测到：{effect_text}；条件未满足。"
                    if effect_text
                    else ""
                )
                + (
                    f"\n当前记录：{verification_reason}"
                    if verification_reason
                    else ""
                )
            ),
            next_actions=(
                HumanEvidenceAction(
                    "check_observation",
                    "检查观察结果和后置条件",
                ),
                HumanEvidenceAction(
                    "retry_verification",
                    "准备好目标后重新验证",
                ),
            ),
            technical_details=technical,
            raw_evidence=raw,
        )

    return HumanEvidenceProjection(
        source_kind=SOURCE_VERIFIED_GAMEPLAY_SKILL,
        status=(STATUS_SUCCESS if ok else STATUS_NEEDS_ATTENTION),
        title=("验证已完成" if ok else "这次验证没有完成"),
        summary=(
            "Koyori 已保留完整验证证据。"
            if ok
            else (
                "当前结果没有进入已知的成功阶段。"
                + (f" 当前记录：{reason}" if reason else "")
            )
        ),
        next_actions=(
            ()
            if ok
            else (
                HumanEvidenceAction(
                    "inspect_verification_details",
                    "查看技术详情后重试",
                ),
            )
        ),
        technical_details=technical,
        raw_evidence=raw,
    )


def render_human_summary_text(
    projection: HumanEvidenceProjection,
) -> str:
    lines = [
        projection.title,
        "",
        projection.summary,
    ]
    if projection.next_actions:
        lines.extend(["", "接下来可以："])
        for action in projection.next_actions:
            line = f"• {action.label}"
            if action.explanation:
                line += f" — {action.explanation}"
            lines.append(line)
    return "\n".join(lines)


def render_human_technical_text(
    projection: HumanEvidenceProjection,
) -> str:
    payload = {
        "status": projection.status,
        "source_kind": projection.source_kind,
        "raw_evidence_sha256": projection.raw_evidence_sha256,
        "technical_details": _plain(projection.technical_details),
        "next_actions": [item.to_dict() for item in projection.next_actions],
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )


def human_evidence_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "human_projection_authority": True,
        "canonical_fact_mutation_authority": False,
        "project_state_mutation_authority": False,
        "asset_mutation_authority": False,
        "admission_mutation_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }


__all__ = [
    "HUMAN_EVIDENCE_CONTRACT",
    "HUMAN_EVIDENCE_SCHEMA",
    "HumanEvidenceAction",
    "HumanEvidenceProjection",
    "HumanEvidenceProjectionError",
    "SOURCE_CANONICAL_RUN",
    "SOURCE_GAMEPLAY_PREFLIGHT",
    "SOURCE_VERIFIED_GAMEPLAY_SKILL",
    "STATUS_IN_PROGRESS",
    "STATUS_NEEDS_ATTENTION",
    "STATUS_READY",
    "STATUS_STOPPED",
    "STATUS_SUCCESS",
    "STATUS_UNKNOWN",
    "human_evidence_authority_facts",
    "project_canonical_run_human_evidence",
    "project_gameplay_preflight_human_evidence",
    "project_verified_gameplay_skill_human_evidence",
    "render_human_summary_text",
    "render_human_technical_text",
]
