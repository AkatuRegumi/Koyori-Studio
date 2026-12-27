from __future__ import annotations

"""MT5 read-only teaching progress over existing learning-workflow owners.

This service does not create workflow truth.  It correlates the current Guided
Teaching demonstration lineage with the already-existing LS3 recurrence facts,
GR1 human review, HD12A lifecycle, HD12B grounding/verification projection,
DR4 review, HD12C admission projection, and the existing pure LWX1 workflow
projector.

No review is submitted, no Blueprint is authored, no verification is armed, no
canonical run is started, and no capability is admitted by this service.
"""

from copy import deepcopy
from typing import Any, Callable, Mapping

from automation_studio.human_demonstration_primitive_mapper import (
    human_demonstration_primitive_support_profile,
)
from automation_studio.learning_workflow_projection import (
    build_learning_workflow_projection,
    collect_learning_workflow_facets,
)
from automation_studio.learning_workflow_ui_model import build_learning_workflow_ui_model


GUIDED_TEACHING_LEARNING_PROGRESS_SCHEMA = "guided_teaching_learning_progress_v0_1"
GUIDED_TEACHING_HUMAN_REVIEW_HANDOFF_SCHEMA = "guided_teaching_human_review_handoff_v0_1"
GUIDED_TEACHING_HUMAN_REVIEW_HANDOFF_CONTRACT = (
    "read_only_exact_guided_teaching_to_existing_lwx1_lwx2_human_review_navigation_descriptor_"
    "grounding_candidate_or_verification_admission_inspector_desktop_shell_learning_control_center_"
    "existing_inspector_only_no_review_submit_no_blueprint_authoring_no_verification_arm_no_run_"
    "no_admission_no_second_workflow_truth_v0_2"
)
GUIDED_TEACHING_LEARNING_PROGRESS_CONTRACT = (
    "read_only_guided_teaching_progress_projection_over_exact_mt3_mt4_demonstration_lineage_"
    "existing_ls3_recurrence_gr1_review_hd12a_lifecycle_hd12b_candidate_dr4_review_hd12c_admission_"
    "and_existing_lwx1_projection_no_second_workflow_truth_no_review_authoring_run_or_promotion_authority_v0_1"
)

STAGE_NO_DEMONSTRATION = "NO_DEMONSTRATION"
STAGE_DEMONSTRATION_ACTIVE = "DEMONSTRATION_ACTIVE"
STAGE_COMMITTED_EVIDENCE_PENDING_HANDOFF = "COMMITTED_EVIDENCE_PENDING_HANDOFF"
STAGE_RECURRENCE_COLLECTING = "RECURRENCE_COLLECTING"
STAGE_RECURRENCE_NO_STABLE_CANDIDATE = "RECURRENCE_NO_STABLE_CANDIDATE"
STAGE_GROUNDING_REVIEW_REQUIRED = "GROUNDING_REVIEW_REQUIRED"
STAGE_LIFECYCLE_DERIVATION_PENDING = "LIFECYCLE_DERIVATION_PENDING"
STAGE_WORKFLOW_SUBJECT_READY = "WORKFLOW_SUBJECT_READY"
STAGE_WORKFLOW_SUBJECT_AMBIGUOUS = "WORKFLOW_SUBJECT_AMBIGUOUS"

HUMAN_REVIEW_INSPECTOR_ROUTES = frozenset(
    {"grounding_review", "candidate_review", "verification_admission"}
)
HUMAN_REVIEW_INSPECTOR_ROUTE_LABELS = {
    "grounding_review": "② 语义确认",
    "candidate_review": "③ 动作草稿审核",
    "verification_admission": "④ 验证与收录",
}


def _mapping(value: Any) -> dict[str, Any]:
    return deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _call_service(provider: Callable[[], Any] | None) -> Any | None:
    if provider is None:
        return None
    try:
        return provider()
    except Exception:
        return None


class GuidedTeachingLearningProgressService:
    def __init__(
        self,
        *,
        demonstration_observation_service: Any,
        learning_evidence_projection_provider: Callable[[], Any],
        grounding_review_provider: Callable[[], Any],
        learned_capability_lifecycle_provider: Callable[[], Any],
        candidate_verification_provider: Callable[[], Any],
        realization_review_provider: Callable[[], Any],
        admission_provider: Callable[[], Any],
    ) -> None:
        self._demonstration = demonstration_observation_service
        self._learning_evidence_projection_provider = learning_evidence_projection_provider
        self._grounding_review_provider = grounding_review_provider
        self._lifecycle_provider = learned_capability_lifecycle_provider
        self._candidate_verification_provider = candidate_verification_provider
        self._realization_review_provider = realization_review_provider
        self._admission_provider = admission_provider

    def status(self) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_LEARNING_PROGRESS_SCHEMA,
            "contract": GUIDED_TEACHING_LEARNING_PROGRESS_CONTRACT,
            "available": True,
            "read_only": True,
            "existing_lwx1_reused": True,
            "workflow_truth_store_created": False,
            "review_submission_authority": False,
            "blueprint_authoring_authority": False,
            "verification_arm_authority": False,
            "canonical_run_authority": False,
            "admission_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "capability_promotion_authority": False,
        }

    @staticmethod
    def _result(
        *,
        stage: str,
        assistant_message: str,
        teaching_session_id: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_LEARNING_PROGRESS_SCHEMA,
            "contract": GUIDED_TEACHING_LEARNING_PROGRESS_CONTRACT,
            "ok": True,
            "reason": "MT5_LEARNING_PROGRESS_PROJECTED",
            "stage": stage,
            "teaching_session_id": teaching_session_id,
            "assistant_message": assistant_message,
            **deepcopy(dict(payload or {})),
            "read_only": True,
            "automatic_followup": False,
            "review_submitted": False,
            "blueprint_materialized": False,
            "verification_armed": False,
            "canonical_run_submitted": False,
            "capability_promoted": False,
            "input_dispatched": False,
            "runner_invoked": False,
        }

    def snapshot(self, *, teaching_session_id: str) -> dict[str, Any]:
        session_id = _text(teaching_session_id)
        demo = _mapping(self._demonstration.status())
        if _text(demo.get("latest_teaching_session_id")) != session_id:
            return self._result(
                stage=STAGE_NO_DEMONSTRATION,
                assistant_message="这次教学还没有关联的人类演示证据。先让我看你演示一遍，我不会自动操作电脑。",
                teaching_session_id=session_id,
            )

        learning_session_id = _text(demo.get("latest_learning_session_id"))
        if bool(demo.get("guided_teaching_demonstration_armed", False)):
            hotkey = _text(demo.get("foreground_safe_completion_hotkey")) or "Ctrl+Alt+Shift+F10"
            batch_size = int(demo.get("automatic_recurrence_batch_size", 0) or 0)
            current_number = int(demo.get("current_demonstration_number", 0) or 0)
            remaining_after_current = int(demo.get("remaining_demonstrations_after_current", 0) or 0)

            # Older/lightweight demonstration surfaces may not expose the OC7
            # projection yet.  Read the same LS3 cohort truth from the exact
            # currently-armed LS1 provenance rather than inventing a UI counter.
            evidence = _call_service(self._learning_evidence_projection_provider)
            if (batch_size <= 0 or current_number <= 0) and evidence is not None:
                progress_reader = getattr(
                    evidence, "cohort_progress_for_learning_provenance", None
                )
                learning = _mapping(demo.get("learning_session"))
                provenance = _mapping(learning.get("provenance"))
                if callable(progress_reader) and provenance:
                    try:
                        recurrence = _mapping(
                            progress_reader(learning_provenance=provenance)
                        )
                    except Exception:
                        recurrence = {}
                    if bool(recurrence.get("found", False)):
                        batch_size = int(
                            recurrence.get("automatic_batch_size", 0) or 0
                        )
                        ready_count = int(
                            recurrence.get("ready_unconsumed_source_count", 0) or 0
                        )
                        current_number = (
                            min(batch_size, ready_count + 1)
                            if batch_size > 0
                            else 0
                        )
                        remaining_after_current = (
                            max(0, batch_size - current_number)
                            if batch_size > 0
                            else 0
                        )

            primitive_support = human_demonstration_primitive_support_profile()
            supported_labels = "、".join(
                str(item)
                for item in primitive_support.get(
                    "current_productized_atom_labels", []
                )
                if str(item or "").strip()
            )
            if current_number > 0 and batch_size > 0:
                progress_text = f"第 {current_number}/{batch_size} 遍"
                remaining_text = (
                    f"；这遍提交后若证据有效，还差 {remaining_after_current} 遍"
                    if remaining_after_current > 0
                    else "；这遍提交后本组演示数量就齐了"
                )
            else:
                progress_text = "这一遍"
                remaining_text = ""
            return self._result(
                stage=STAGE_DEMONSTRATION_ACTIVE,
                assistant_message=(
                    f"我正在观察{progress_text}演示{remaining_text}。"
                    f"完成后请保持目标窗口在前台并按 {hotkey} 提交；"
                    "不要切回对话让我结束录制。"
                    + (
                        f" 当前自动动作映射的主要范围是{supported_labels}；"
                        if supported_labels
                        else ""
                    )
                    + "提交后我会根据已经记录到的演示动作证据，告诉你是否出现当前还不支持自动学习的动作类型。"
                ),
                teaching_session_id=session_id,
                payload={
                    "learning_session_id": learning_session_id,
                    "foreground_safe_completion_hotkey": hotkey,
                    "current_demonstration_number": current_number,
                    "automatic_batch_size": batch_size,
                    "remaining_demonstrations_after_current": remaining_after_current,
                    "recurrence_progress_from_existing_ls3": bool(
                        current_number > 0 and batch_size > 0
                    ),
                    "primitive_support_guidance": primitive_support,
                },
            )

        evidence = _call_service(self._learning_evidence_projection_provider)
        if evidence is None:
            return self._result(
                stage=STAGE_COMMITTED_EVIDENCE_PENDING_HANDOFF,
                assistant_message="演示观察已经结束，但当前学习进度暂时读取不到；我不会猜测学习结果。",
                teaching_session_id=session_id,
                payload={"learning_session_id": learning_session_id},
            )

        source_lookup = getattr(evidence, "source_for_learning_session", None)
        cohort_progress = getattr(evidence, "cohort_progress", None)
        evidence_status_reader = getattr(evidence, "status", None)
        if not all(callable(item) for item in (source_lookup, cohort_progress, evidence_status_reader)):
            return self._result(
                stage=STAGE_COMMITTED_EVIDENCE_PENDING_HANDOFF,
                assistant_message="当前学习进度暂时无法完整读取；我不会猜测或另外造一套进度。",
                teaching_session_id=session_id,
                payload={"learning_session_id": learning_session_id},
            )

        source_result = _mapping(source_lookup(learning_session_id=learning_session_id))
        if not bool(source_result.get("found", False)):
            return self._result(
                stage=STAGE_COMMITTED_EVIDENCE_PENDING_HANDOFF,
                assistant_message="这一遍还没有出现在已提交的演示记录里。请先保持目标窗口在前台并完成提交。",
                teaching_session_id=session_id,
                payload={"learning_session_id": learning_session_id},
            )
        source = _mapping(source_result.get("source"))
        cohort_key = _text(source.get("cohort_key"))
        if not cohort_key:
            return self._result(
                stage=STAGE_COMMITTED_EVIDENCE_PENDING_HANDOFF,
                assistant_message="这一遍演示暂时还不能和当前这组重复演示可靠对应；我不会把别的任务证据混进来。",
                teaching_session_id=session_id,
                payload={"learning_session_id": learning_session_id, "episode_id": _text(source.get("episode_id"))},
            )

        cohort = _mapping(cohort_progress(cohort_key=cohort_key))
        batch_size = int(cohort.get("automatic_batch_size", 0) or 0)
        ready_count = int(cohort.get("ready_unconsumed_source_count", 0) or 0)
        latest_batch = _mapping(cohort.get("latest_batch"))
        review_request_id = _text(latest_batch.get("grounding_review_request_id"))

        shape: dict[str, Any] = {}
        shape_reader = getattr(
            evidence, "demonstration_shape_for_learning_session", None
        )
        if callable(shape_reader):
            try:
                shape = _mapping(
                    shape_reader(learning_session_id=learning_session_id)
                )
            except Exception:
                shape = {}
        primitive_support = human_demonstration_primitive_support_profile(
            list(shape.get("observed_atom_kinds", []) or [])
        )
        unsupported_labels = [
            str(item)
            for item in primitive_support.get(
                "observed_not_yet_productized_labels", []
            )
            if str(item or "").strip()
        ]
        observed_labels = [
            str(item)
            for item in primitive_support.get("observed_atom_labels", [])
            if str(item or "").strip()
        ]
        if unsupported_labels:
            primitive_guidance_text = (
                " 这一遍出现了当前自动动作映射还没有产品化的类型："
                + "、".join(unsupported_labels)
                + "；证据会保留，但不会被冒充成已支持技能。"
            )
        elif observed_labels:
            primitive_guidance_text = (
                " 这一遍的动作类型落在当前自动映射的动作族范围内："
                + "、".join(observed_labels)
                + "；这只说明动作类型在已支持范围内，不代表具体按键、目标或最终技能已经审核通过。"
            )
        else:
            primitive_guidance_text = (
                " 当前还没有足够的演示动作事实判断支持范围，我不会猜。"
            )

        if not latest_batch:
            remaining = max(0, batch_size - ready_count)
            return self._result(
                stage=STAGE_RECURRENCE_COLLECTING,
                assistant_message=(
                    f"第 {ready_count}/{batch_size} 遍独立演示已经收好，"
                    f"还需要 {remaining} 遍才能凑齐这一组重复演示。"
                    "每一遍都会独立记录，不会拿同一份证据重复凑数。"
                    + primitive_guidance_text
                ),
                teaching_session_id=session_id,
                payload={
                    "learning_session_id": learning_session_id,
                    "episode_id": _text(source.get("episode_id")),
                    "cohort_key": cohort_key,
                    "ready_recurrence_source_count": ready_count,
                    "completed_demonstration_number": ready_count,
                    "automatic_batch_size": batch_size,
                    "remaining_demonstrations_for_next_batch": remaining,
                    "batch_count": int(cohort.get("batch_count", 0) or 0),
                    "demonstration_shape": shape,
                    "primitive_support_guidance": primitive_support,
                },
            )

        if not review_request_id:
            return self._result(
                stage=STAGE_RECURRENCE_NO_STABLE_CANDIDATE,
                assistant_message=(
                    "这一组独立演示已经收齐，但还没有形成足够稳定、可以交给你确认的学习候选。"
                    "我不会把不稳定模式硬说成学会了；需要继续演示或检查现有证据。"
                ),
                teaching_session_id=session_id,
                payload={
                    "cohort_key": cohort_key,
                    "batch_id": _text(latest_batch.get("batch_id")),
                    "stable_core_count": int(latest_batch.get("stable_core_count", 0) or 0),
                },
            )

        grounding = _call_service(self._grounding_review_provider)
        if grounding is None or not callable(getattr(grounding, "request_snapshot", None)):
            return self._result(
                stage=STAGE_GROUNDING_REVIEW_REQUIRED,
                assistant_message="已经形成需要你确认的语义候选，但当前审核状态暂时读取不到；我不会替你批准。",
                teaching_session_id=session_id,
                payload={"grounding_review_request_id": review_request_id},
            )
        review = _mapping(grounding.request_snapshot(review_request_id))
        review_state = _text(review.get("state"))
        if review_state != "COMPLETED":
            return self._result(
                stage=STAGE_GROUNDING_REVIEW_REQUIRED,
                assistant_message=(
                    "这一组重复演示已经形成了可供确认的语义候选。"
                    "下一步需要你在学习审核页面明确确认、延后或拒绝；我不会替你做这个判断。"
                ),
                teaching_session_id=session_id,
                payload={
                    "cohort_key": cohort_key,
                    "batch_id": _text(latest_batch.get("batch_id")),
                    "grounding_review_request_id": review_request_id,
                    "grounding_review_state": review_state,
                    "grounding_review_item_count": int(review.get("review_item_count", 0) or 0),
                    "explicit_human_review_required": True,
                },
            )

        lifecycle = _call_service(self._lifecycle_provider)
        lookup = (
            getattr(lifecycle, "latest_snapshot_for_grounding_request", None)
            if lifecycle is not None
            else None
        )
        lifecycle_match = _mapping(lookup(review_request_id)) if callable(lookup) else {}
        lifecycle_snapshot = _mapping(lifecycle_match.get("latest_snapshot"))
        source_set_hash = _text(lifecycle_snapshot.get("source_set_hash"))
        if not source_set_hash or _text(lifecycle_snapshot.get("state")) != "READY":
            return self._result(
                stage=STAGE_LIFECYCLE_DERIVATION_PENDING,
                assistant_message=(
                    "你的语义确认已经完成，但后续学习候选还在准备中。"
                    "我会等待现有学习流程继续推进，不会另外造一套候选。"
                ),
                teaching_session_id=session_id,
                payload={
                    "grounding_review_request_id": review_request_id,
                    "lifecycle_matching_snapshot_count": int(
                        lifecycle_match.get("matching_snapshot_count", 0) or 0
                    ),
                },
            )

        candidate = _call_service(self._candidate_verification_provider)
        realization = _call_service(self._realization_review_provider)
        admission = _call_service(self._admission_provider)

        candidate_status_reader = (
            getattr(candidate, "status", None) if candidate is not None else None
        )
        candidate_pending_method = (
            getattr(candidate, "pending_grounding", None)
            if candidate is not None
            else None
        )
        realization_status_reader = (
            getattr(realization, "status", None) if realization is not None else None
        )
        admission_status_reader = (
            getattr(admission, "status", None) if admission is not None else None
        )
        admission_pending_method = (
            getattr(admission, "pending_admission", None)
            if admission is not None
            else None
        )

        facets = collect_learning_workflow_facets(
            learning_projection_reader=evidence_status_reader,
            grounding_reviews_reader=lambda: grounding.pending(limit=20),
            candidate_status_reader=(
                candidate_status_reader if callable(candidate_status_reader) else None
            ),
            candidate_pending_reader=(
                (
                    lambda: candidate_pending_method(
                        source_set_hash=source_set_hash
                    )
                )
                if callable(candidate_pending_method)
                else None
            ),
            realization_reviews_reader=(
                realization_status_reader
                if callable(realization_status_reader)
                else None
            ),
            admission_status_reader=(
                admission_status_reader if callable(admission_status_reader) else None
            ),
            admission_pending_reader=(
                (
                    lambda: admission_pending_method(
                        source_set_hash=source_set_hash
                    )
                )
                if callable(admission_pending_method)
                else None
            ),
            ambient_realization_reader=lambda: {},
        )
        workflow = build_learning_workflow_projection(facets)
        facet_health = _mapping(workflow.get("facet_health"))
        workflow_read_failures = [
            {
                "facet": name,
                "error": _text(_mapping(health).get("error")),
            }
            for name, health in sorted(facet_health.items())
            if isinstance(health, Mapping) and not bool(health.get("ok", False))
        ]
        if workflow_read_failures:
            return self._result(
                stage=STAGE_LIFECYCLE_DERIVATION_PENDING,
                assistant_message=(
                    "学习候选已经进入后续流程，但当前有一部分进度信息暂时读取不到；"
                    "我不会猜下一步。"
                ),
                teaching_session_id=session_id,
                payload={
                    "source_set_hash": source_set_hash,
                    "grounding_review_request_id": review_request_id,
                    "workflow_read_failures": workflow_read_failures,
                    "workflow": deepcopy(workflow),
                },
            )
        matching_subjects = [
            _mapping(item)
            for item in list(workflow.get("subjects", []) or [])
            if isinstance(item, Mapping)
            and _text(_mapping(item.get("linked_durable_facts")).get("source_set_hash"))
            == source_set_hash
        ]
        if len(matching_subjects) != 1:
            return self._result(
                stage=STAGE_WORKFLOW_SUBJECT_AMBIGUOUS,
                assistant_message=(
                    f"这批教学证据目前对应 {len(matching_subjects)} 个可能的学习候选。"
                    "为了不把别的能力当成这次教学，我不会替你自动选其中一个。"
                ),
                teaching_session_id=session_id,
                payload={
                    "source_set_hash": source_set_hash,
                    "grounding_review_request_id": review_request_id,
                    "matching_workflow_subject_count": len(matching_subjects),
                    "workflow_subject_selection_required": True,
                    "workflow": deepcopy(workflow),
                },
            )

        subject = matching_subjects[0]
        next_action = _mapping(subject.get("next_human_action"))
        mechanical_steps = [
            str(item)
            for item in list(subject.get("mechanical_steps_before_human_action", []) or [])
            if str(item or "").strip()
        ]
        current_stage = _text(subject.get("current_stage"))
        action_summary = _text(next_action.get("summary"))
        message = "这次教学已经进入后续学习流程。"
        if action_summary:
            message += " 下一步需要你完成一次人工确认。"
        if mechanical_steps:
            message += " 在你判断之前，系统还有一些自动准备工作；这些准备不会替你批准审核，也不会擅自发送真实输入。"

        return self._result(
            stage=STAGE_WORKFLOW_SUBJECT_READY,
            assistant_message=message,
            teaching_session_id=session_id,
            payload={
                "source_set_hash": source_set_hash,
                "grounding_review_request_id": review_request_id,
                "workflow_subject_id": _text(subject.get("workflow_subject_id")),
                "workflow_state": _text(subject.get("workflow_state")),
                "workflow_current_stage": current_stage,
                "next_human_action": next_action,
                "mechanical_steps_before_human_action": mechanical_steps,
                "blocking_reasons": list(subject.get("blocking_reasons", []) or []),
                "workflow": deepcopy(workflow),
                "workflow_subject": deepcopy(subject),
                "recommended_inspector_route": _text(
                    build_learning_workflow_ui_model(
                        workflow,
                        selected_subject_id=_text(subject.get("workflow_subject_id")),
                    ).get("next_action", {}).get("recommended_inspector_route")
                ),
                "human_review_handoff_available": _text(
                    build_learning_workflow_ui_model(
                        workflow,
                        selected_subject_id=_text(subject.get("workflow_subject_id")),
                    ).get("next_action", {}).get("recommended_inspector_route")
                ) in HUMAN_REVIEW_INSPECTOR_ROUTES,
                "existing_lwx1_projection_reused": True,
                "existing_lwx2_presenter_reused": True,
                "existing_dr_authoring_prerequisites_visible": True,
            },
        )


    def review_handoff(self, *, teaching_session_id: str) -> dict[str, Any]:
        """Project one exact existing human-review navigation handoff.

        This is presentation/navigation metadata only.  It never submits GR1/DR4
        review, creates a Blueprint, arms verification, starts a canonical run,
        or admits a capability.
        """

        progress = self.snapshot(teaching_session_id=teaching_session_id)
        stage = _text(progress.get("stage"))
        session_id = _text(progress.get("teaching_session_id")) or _text(teaching_session_id)

        def result(
            *,
            available: bool,
            assistant_message: str,
            workflow_subject_id: str = "",
            inspector_route: str = "",
            grounding_review_request_id: str = "",
            workflow: Mapping[str, Any] | None = None,
            workflow_subject_selection_required: bool = False,
        ) -> dict[str, Any]:
            return {
                "schema": GUIDED_TEACHING_HUMAN_REVIEW_HANDOFF_SCHEMA,
                "contract": GUIDED_TEACHING_HUMAN_REVIEW_HANDOFF_CONTRACT,
                "ok": True,
                "reason": (
                    "MT6_EXISTING_HUMAN_REVIEW_HANDOFF_READY"
                    if available
                    else "MT6_HUMAN_REVIEW_HANDOFF_NOT_READY"
                ),
                "teaching_session_id": session_id,
                "source_progress_stage": stage,
                "handoff_available": bool(available),
                "product_surface": "desktop_shell.learning_control_center",
                "task_guide_route": "continue_learning",
                "workflow_subject_id": _text(workflow_subject_id),
                "recommended_inspector_route": _text(inspector_route),
                "grounding_review_request_id": _text(grounding_review_request_id),
                "workflow_subject_selection_required": bool(workflow_subject_selection_required),
                "assistant_message": assistant_message,
                "workflow": deepcopy(dict(workflow or {})),
                "existing_lwx1_projection_reused": True,
                "existing_lwx2_presenter_reused": True,
                "existing_desktop_shell_learning_center_reused": True,
                "automatic_navigation_performed": False,
                "review_submitted": False,
                "human_judgment_fabricated": False,
                "blueprint_materialized": False,
                "verification_armed": False,
                "canonical_run_submitted": False,
                "admission_submitted": False,
                "capability_promoted": False,
                "runtime_plan_created": False,
                "runner_invoked": False,
                "input_dispatched": False,
                "automatic_followup": False,
            }

        if stage == STAGE_GROUNDING_REVIEW_REQUIRED:
            request_id = _text(progress.get("grounding_review_request_id"))
            grounding = _call_service(self._grounding_review_provider)
            pending_reader = getattr(grounding, "pending", None) if grounding is not None else None
            if not request_id or not callable(pending_reader):
                return result(
                    available=False,
                    assistant_message=(
                        "这次教学已经到了需要你做语义确认的阶段，但当前审核项暂时无法精确定位。"
                        "我不会替你新建另一份审核状态。"
                    ),
                    grounding_review_request_id=request_id,
                )
            pending = _mapping(pending_reader(limit=100))
            exact = [
                _mapping(item)
                for item in list(pending.get("pending_requests", []) or [])
                if isinstance(item, Mapping)
                and _text(item.get("request_id")) == request_id
            ]
            if len(exact) != 1:
                return result(
                    available=False,
                    assistant_message=(
                        "需要你确认的学习项已经存在，但当前无法唯一定位到这次教学对应的那一项；"
                        "我不会猜测或替你审核。"
                    ),
                    grounding_review_request_id=request_id,
                )
            evidence = _call_service(self._learning_evidence_projection_provider)
            evidence_status = (
                _mapping(evidence.status())
                if evidence is not None and callable(getattr(evidence, "status", None))
                else {}
            )
            workflow = build_learning_workflow_projection({
                "learning_projection": evidence_status,
                "grounding_reviews": {
                    "pending_request_count": 1,
                    "pending_requests": exact,
                },
                "candidate_status": {},
                "candidate_pending": {"source_set_hash": "", "candidate_count": 0, "candidates": []},
                "realization_reviews": {"records": []},
                "admission_status": {},
                "admission_pending": {"source_set_hash": "", "candidates": []},
                "ambient_realization": {},
            })
            matching = [
                _mapping(item)
                for item in list(workflow.get("subjects", []) or [])
                if isinstance(item, Mapping)
                and _text(_mapping(item.get("linked_durable_facts")).get("grounding_request_id"))
                == request_id
            ]
            if len(matching) != 1:
                return result(
                    available=False,
                    assistant_message=(
                        "当前学习流程无法唯一确定这次教学对应的审核项；"
                        "我不会把你带到另一个候选上。"
                    ),
                    grounding_review_request_id=request_id,
                    workflow=workflow,
                )
            subject_id = _text(matching[0].get("workflow_subject_id"))
            ui_model = build_learning_workflow_ui_model(
                workflow,
                selected_subject_id=subject_id,
            )
            route = _text(_mapping(ui_model.get("next_action")).get("recommended_inspector_route"))
            if route != "grounding_review":
                return result(
                    available=False,
                    assistant_message="当前学习页面没有把这次教学定位到语义确认步骤；我不会覆盖现有流程的判断。",
                    workflow_subject_id=subject_id,
                    grounding_review_request_id=request_id,
                    workflow=workflow,
                )
            return result(
                available=True,
                assistant_message=(
                    "已经定位到这次教学对应的语义确认页面。"
                    "你可以明确点击前往；打开后系统会再次读取最新学习状态再定位。"
                    "这里只负责带你过去，不会替你确认、延后或拒绝。"
                ),
                workflow_subject_id=subject_id,
                inspector_route=route,
                grounding_review_request_id=request_id,
                workflow=workflow,
            )

        if stage == STAGE_WORKFLOW_SUBJECT_READY:
            workflow = _mapping(progress.get("workflow"))
            subject_id = _text(progress.get("workflow_subject_id"))
            if not workflow or not subject_id:
                return result(
                    available=False,
                    assistant_message="当前学习候选的身份信息不完整；我不会只看显示文字去猜要审核哪一个。",
                )
            ui_model = build_learning_workflow_ui_model(
                workflow,
                selected_subject_id=subject_id,
            )
            route = _text(_mapping(ui_model.get("next_action")).get("recommended_inspector_route"))
            if route not in HUMAN_REVIEW_INSPECTOR_ROUTES:
                return result(
                    available=False,
                    assistant_message=(
                        "这次教学已经进入后续学习流程，但当前下一步还不是人工审核。"
                        "你可以问我“现在学到哪了”，我会按当前真实进度继续说明。"
                    ),
                    workflow_subject_id=subject_id,
                    inspector_route=route,
                    grounding_review_request_id=_text(progress.get("grounding_review_request_id")),
                    workflow=workflow,
                )
            route_label = HUMAN_REVIEW_INSPECTOR_ROUTE_LABELS[route]
            return result(
                available=True,
                assistant_message=(
                    f"已经定位到这次教学对应的{route_label}。"
                    "你可以明确点击前往；学习中心会按最新状态重新定位，而不是依赖旧页面提示。"
                    "我只负责导航，不会替你做审核决定。"
                ),
                workflow_subject_id=subject_id,
                inspector_route=route,
                grounding_review_request_id=_text(progress.get("grounding_review_request_id")),
                workflow=workflow,
            )

        if stage == STAGE_WORKFLOW_SUBJECT_AMBIGUOUS:
            workflow = _mapping(progress.get("workflow"))
            return result(
                available=False,
                assistant_message=(
                    "当前这批教学证据对应多个学习候选，我不能安全地替你选其中一个。"
                    "请到学习中心手动选择；我不会靠猜测跳到别的能力上。"
                ),
                grounding_review_request_id=_text(progress.get("grounding_review_request_id")),
                workflow=workflow,
                workflow_subject_selection_required=True,
            )

        return result(
            available=False,
            assistant_message=(
                "这次教学当前还没到需要人工审核的阶段。"
                "可以先问我“还要演示几遍 / 现在学到哪了”。"
            ),
            grounding_review_request_id=_text(progress.get("grounding_review_request_id")),
        )


__all__ = [
    "GUIDED_TEACHING_LEARNING_PROGRESS_SCHEMA",
    "GUIDED_TEACHING_LEARNING_PROGRESS_CONTRACT",
    "GUIDED_TEACHING_HUMAN_REVIEW_HANDOFF_SCHEMA",
    "GUIDED_TEACHING_HUMAN_REVIEW_HANDOFF_CONTRACT",
    "STAGE_NO_DEMONSTRATION",
    "STAGE_DEMONSTRATION_ACTIVE",
    "STAGE_COMMITTED_EVIDENCE_PENDING_HANDOFF",
    "STAGE_RECURRENCE_COLLECTING",
    "STAGE_RECURRENCE_NO_STABLE_CANDIDATE",
    "STAGE_GROUNDING_REVIEW_REQUIRED",
    "STAGE_LIFECYCLE_DERIVATION_PENDING",
    "STAGE_WORKFLOW_SUBJECT_READY",
    "STAGE_WORKFLOW_SUBJECT_AMBIGUOUS",
    "HUMAN_REVIEW_INSPECTOR_ROUTES",
    "GuidedTeachingLearningProgressService",
]
