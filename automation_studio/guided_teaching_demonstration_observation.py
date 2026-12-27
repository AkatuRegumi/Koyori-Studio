from __future__ import annotations

"""MT3/MT4 Guided Teaching -> existing Human Demonstration learning bridge.

MT3 arms only the already-existing LS1 manual learning gate against the exact
product-owned WindowTarget runtime lease. LS2 then decides whether the existing
HD2 observer may record now or must wait for the target to become foreground.

MT4 deliberately does *not* stop a demonstration from Conversation. Existing
manual learning already has a foreground-safe completion control:
Ctrl+Alt+Shift+F10. That hotkey finishes LS2/HD2 while the exact target remains
foreground, so HD2 can acquire its final in-scope SceneState and commit the
episode without contaminating evidence with the Conversation window.

After that existing completion path has committed the episode into LS3, one
explicit Guided Teaching handoff turn may ask the existing LS3 owner to process
pending evidence once. This bridge creates no recorder, capture producer,
scheduler, RuntimePlan, Runner, Controller, input path, semantic truth, review,
Blueprint authoring, or capability-promotion authority.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Callable, Mapping

from automation_studio.learning_session_provenance import (
    LEARNING_PURPOSE_PRODUCT,
    LearningTargetIdentity,
)
from automation_studio.human_demonstration_primitive_mapper import (
    human_demonstration_primitive_support_profile,
)
from automation_studio.manual_learning_control_input import MANUAL_LEARNING_COMPLETE_HOTKEY
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.teaching_session import TeachingSessionService


GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_SCHEMA = "guided_teaching_demonstration_observation_v0_2"
GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_CONTRACT = (
    "exact_gt1_session_plus_current_validated_product_windowtarget_lease_to_existing_ls1_manual_gate_"
    "then_existing_ls2_hd2_observation_path_foreground_safe_completion_only_via_existing_reserved_hotkey_"
    "then_explicit_post_commit_handoff_to_existing_ls3_projection_owner_no_second_observer_capture_runtime_"
    "runner_controller_input_semantic_review_blueprint_or_capability_promotion_authority_v0_2"
)

MT3_WINDOW_TARGET_REQUIRED = "MT3_WINDOW_TARGET_REQUIRED"
MT3_WINDOW_TARGET_LEASE_INVALID = "MT3_WINDOW_TARGET_LEASE_INVALID"
MT3_LEARNING_SESSION_ALREADY_ARMED = "MT3_LEARNING_SESSION_ALREADY_ARMED"
MT3_LEARNING_ORCHESTRATION_UNAVAILABLE = "MT3_LEARNING_ORCHESTRATION_UNAVAILABLE"
MT3_TEACHING_SESSION_STALE = "MT3_TEACHING_SESSION_STALE"

MT4_FOREGROUND_SAFE_COMPLETION_REQUIRED = "MT4_FOREGROUND_SAFE_COMPLETION_REQUIRED"
MT4_LEARNING_SESSION_STILL_ARMED = "MT4_LEARNING_SESSION_STILL_ARMED"
MT4_COMMITTED_EVIDENCE_NOT_FOUND = "MT4_COMMITTED_EVIDENCE_NOT_FOUND"
MT4_LEARNING_EVIDENCE_PROJECTION_UNAVAILABLE = "MT4_LEARNING_EVIDENCE_PROJECTION_UNAVAILABLE"
MT4_DEMONSTRATION_IDENTITY_MISMATCH = "MT4_DEMONSTRATION_IDENTITY_MISMATCH"


class GuidedTeachingDemonstrationObservationError(RuntimeError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _stable_id(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}." + sha256(_canonical_json(dict(payload)).encode("utf-8")).hexdigest()[:24]


class GuidedTeachingDemonstrationObservationService:
    """Guided Teaching continuity over existing LS1/LS2/HD2/LS3 owners."""

    def __init__(
        self,
        *,
        teaching_session_service: TeachingSessionService,
        learning_session_service: Any,
        learning_orchestration_provider: Callable[[], Any],
        window_target_snapshot_provider: Callable[[], Mapping[str, Any]],
        window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any],
        learning_evidence_projection_provider: Callable[[], Any] | None = None,
    ) -> None:
        self._teaching = teaching_session_service
        self._learning = learning_session_service
        self._orchestration_provider = learning_orchestration_provider
        self._window_target_snapshot = window_target_snapshot_provider
        self._window_target_lease_validator = window_target_lease_validator
        self._learning_evidence_projection_provider = learning_evidence_projection_provider
        self._latest_teaching_session_id = ""
        self._latest_teaching_session_revision = -1
        self._latest_learning_session_id = ""
        self._latest_window_lease_id = ""
        self._latest_handoff_completed = False
        self._direct_begin_sequence = 0

    def _learning_evidence_projection(self) -> Any | None:
        provider = self._learning_evidence_projection_provider
        if provider is None:
            return None
        try:
            return provider()
        except Exception:
            return None

    def _source_snapshot(self, learning_session_id: str) -> dict[str, Any]:
        service = self._learning_evidence_projection()
        if service is None or not callable(getattr(service, "source_for_learning_session", None)):
            return {}
        try:
            value = service.source_for_learning_session(learning_session_id=learning_session_id)
        except Exception as exc:
            return {
                "found": False,
                "reason": f"{type(exc).__name__}:{exc}",
            }
        return dict(value) if isinstance(value, Mapping) else {}

    def _cohort_progress_for_learning_status(
        self,
        learning_status: Mapping[str, Any],
    ) -> dict[str, Any]:
        service = self._learning_evidence_projection()
        reader = (
            getattr(service, "cohort_progress_for_learning_provenance", None)
            if service is not None
            else None
        )
        provenance = learning_status.get("provenance")
        if not callable(reader) or not isinstance(provenance, Mapping) or not provenance:
            return {}
        try:
            value = reader(learning_provenance=provenance)
        except Exception:
            return {}
        return dict(value) if isinstance(value, Mapping) else {}

    def status(self) -> dict[str, Any]:
        try:
            learning = self._learning.status(refresh=False)
        except Exception as exc:
            learning = {"available": False, "reason": f"{type(exc).__name__}:{exc}"}
        learning = dict(learning) if isinstance(learning, Mapping) else {}
        current_learning_session_id = _text(learning.get("session_id"))
        learning_armed = bool(learning.get("armed", False))
        owned_armed = bool(
            self._latest_learning_session_id
            and learning_armed
            and current_learning_session_id == self._latest_learning_session_id
        )
        source = (
            self._source_snapshot(self._latest_learning_session_id)
            if self._latest_learning_session_id and not owned_armed
            else {}
        )
        committed_source_found = bool(source.get("found", False))
        active_recurrence = (
            self._cohort_progress_for_learning_status(learning)
            if owned_armed
            else {}
        )
        active_batch_size = int(active_recurrence.get("automatic_batch_size", 0) or 0)
        active_ready_count = int(active_recurrence.get("ready_unconsumed_source_count", 0) or 0)
        current_demonstration_number = (
            min(active_batch_size, active_ready_count + 1)
            if active_batch_size > 0
            else 0
        )
        remaining_after_current = (
            max(0, active_batch_size - current_demonstration_number)
            if active_batch_size > 0
            else 0
        )
        return {
            "schema": GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_SCHEMA,
            "contract": GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_CONTRACT,
            "available": True,
            "learning_session": deepcopy(learning),
            "latest_teaching_session_id": self._latest_teaching_session_id,
            "latest_teaching_session_revision": int(self._latest_teaching_session_revision),
            "latest_learning_session_id": self._latest_learning_session_id,
            "latest_window_lease_id": self._latest_window_lease_id,
            "guided_teaching_demonstration_armed": owned_armed,
            "foreground_safe_completion_required": owned_armed,
            "foreground_safe_completion_hotkey": MANUAL_LEARNING_COMPLETE_HOTKEY,
            "current_demonstration_number": current_demonstration_number,
            "automatic_recurrence_batch_size": active_batch_size,
            "remaining_demonstrations_after_current": remaining_after_current,
            "recurrence_progress_from_existing_ls3": bool(active_recurrence.get("found", False)),
            "committed_evidence_found": committed_source_found,
            "committed_evidence_source": deepcopy(source.get("source", {}))
            if committed_source_found
            else {},
            "evidence_handoff_ready": bool(
                self._latest_learning_session_id
                and not learning_armed
                and committed_source_found
                and not self._latest_handoff_completed
            ),
            "evidence_handoff_completed": bool(self._latest_handoff_completed),
            "conversation_may_stop_recording": False,
            "existing_ls1_manual_gate_reused": True,
            "existing_ls2_orchestrator_reused": True,
            "existing_hd2_observer_reused": True,
            "existing_ls3_projection_reused": self._learning_evidence_projection() is not None,
            "second_capture_producer": False,
            "second_input_observer": False,
            "input_dispatch_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "semantic_truth_authority": False,
            "grounding_review_authority": False,
            "blueprint_authoring_authority": False,
            "capability_promotion_authority": False,
            "automatic_execution": False,
        }

    def _exact_teaching_session(self, *, session_id: str, expected_session_revision: int) -> dict[str, Any]:
        snapshot = self._teaching.snapshot(session_id=session_id)
        if not bool(snapshot.get("found", False)):
            raise GuidedTeachingDemonstrationObservationError("MT3_TEACHING_SESSION_NOT_FOUND")
        session = snapshot.get("session")
        if not isinstance(session, Mapping):
            raise GuidedTeachingDemonstrationObservationError("MT3_TEACHING_SESSION_INVALID")
        data = dict(session)
        if int(data.get("session_revision", -1)) != int(expected_session_revision):
            raise GuidedTeachingDemonstrationObservationError(MT3_TEACHING_SESSION_STALE)
        if bool(data.get("terminal", False)):
            raise GuidedTeachingDemonstrationObservationError("MT3_TEACHING_SESSION_TERMINAL")
        return data

    def _validated_window_target(self) -> tuple[dict[str, Any], ResolvedRuntimeWindowLease]:
        raw = self._window_target_snapshot()
        snapshot = dict(raw) if isinstance(raw, Mapping) else {}
        runtime = snapshot.get("runtime_lease")
        if (
            snapshot.get("strict_binding") is not True
            or bool(snapshot.get("runtime_resolution_blocked", False))
            or int(snapshot.get("matched_window_count", 0) or 0) != 1
            or not _text(snapshot.get("active_profile_id"))
            or not isinstance(runtime, Mapping)
        ):
            raise GuidedTeachingDemonstrationObservationError(MT3_WINDOW_TARGET_REQUIRED)
        try:
            lease = ResolvedRuntimeWindowLease.from_dict(runtime)
        except Exception as exc:
            raise GuidedTeachingDemonstrationObservationError(
                f"{MT3_WINDOW_TARGET_LEASE_INVALID}:{type(exc).__name__}:{exc}"
            ) from exc
        if lease.profile_id != _text(snapshot.get("active_profile_id")) or int(lease.resolved_hwnd) <= 0:
            raise GuidedTeachingDemonstrationObservationError(MT3_WINDOW_TARGET_LEASE_INVALID)
        try:
            self._window_target_lease_validator(lease)
        except Exception as exc:
            raise GuidedTeachingDemonstrationObservationError(
                f"{MT3_WINDOW_TARGET_LEASE_INVALID}:{type(exc).__name__}:{exc}"
            ) from exc
        return snapshot, lease

    def begin(
        self,
        *,
        session_id: str,
        expected_session_revision: int,
        source_turn_id: str = "",
    ) -> dict[str, Any]:
        teaching = self._exact_teaching_session(
            session_id=_text(session_id),
            expected_session_revision=int(expected_session_revision),
        )
        window_snapshot, lease = self._validated_window_target()

        learning_before = self._learning.status(refresh=True)
        if bool(dict(learning_before or {}).get("armed", False)):
            raise GuidedTeachingDemonstrationObservationError(MT3_LEARNING_SESSION_ALREADY_ARMED)

        orchestration = self._orchestration_provider()
        if orchestration is None or not callable(getattr(orchestration, "reconcile_once", None)):
            raise GuidedTeachingDemonstrationObservationError(MT3_LEARNING_ORCHESTRATION_UNAVAILABLE)

        source_turn = _text(source_turn_id)
        if not source_turn:
            # Product GTP5 always supplies its admitted turn id.  The bounded
            # fallback exists only for direct service/test callers and still keeps
            # repeated begins independent within this process.
            self._direct_begin_sequence += 1
            source_turn = f"direct:{self._direct_begin_sequence}"
        learning_session_id = _stable_id(
            "guided.teaching.manual",
            {
                "teaching_session_id": _text(teaching.get("session_id")),
                "teaching_session_content_hash": _text(teaching.get("content_hash")),
                "window_lease_id": lease.lease_id,
                # Repeated demonstrations for the same teaching subject must remain
                # independent LS1/HD2 episodes so LS3 can form real recurrence.
                # The admitted GTP5 turn identity gives each conversational
                # demonstration a durable-distinct learning-session provenance.
                "source_turn_id": source_turn,
            },
        )
        target = LearningTargetIdentity(
            hwnd=int(lease.resolved_hwnd),
            process_id=int(lease.process_id),
            process_executable=lease.process_executable,
            window_binding_ref=lease.lease_id,
        )
        demonstration_intent = _text(teaching.get("teaching_subject")) or _text(teaching.get("goal_ref"))
        armed = False
        try:
            learning_result = self._learning.begin_manual(
                session_id=learning_session_id,
                target=target,
                demonstration_intent=demonstration_intent,
                purpose=LEARNING_PURPOSE_PRODUCT,
                policy_id="learning.manual.guided_teaching",
            )
            armed = True
            orchestration_result = orchestration.reconcile_once()
        except Exception:
            if armed:
                try:
                    if callable(getattr(orchestration, "prepare_learning_stop", None)):
                        orchestration.prepare_learning_stop(reason="guided_teaching_mt3_begin_failed")
                finally:
                    try:
                        self._learning.stop(reason="guided_teaching_mt3_begin_failed")
                    except Exception:
                        pass
            raise

        self._latest_teaching_session_id = _text(teaching.get("session_id"))
        self._latest_teaching_session_revision = int(teaching.get("session_revision", 0) or 0)
        self._latest_learning_session_id = learning_session_id
        self._latest_window_lease_id = lease.lease_id
        self._latest_handoff_completed = False

        learning_status = self._learning.status(refresh=True)
        orchestration_status = (
            orchestration.status(refresh_learning=False)
            if callable(getattr(orchestration, "status", None))
            else orchestration_result
        )
        orchestration_status = (
            dict(orchestration_status) if isinstance(orchestration_status, Mapping) else {}
        )
        recording = orchestration_status.get("human_demonstration_recording")
        recording = dict(recording) if isinstance(recording, Mapping) else {}
        eligibility = dict(learning_status.get("eligibility", {}) or {})
        recurrence_progress = self._cohort_progress_for_learning_status(learning_status)
        batch_size = int(recurrence_progress.get("automatic_batch_size", 0) or 0)
        ready_count = int(recurrence_progress.get("ready_unconsumed_source_count", 0) or 0)
        current_demonstration_number = (
            min(batch_size, ready_count + 1) if batch_size > 0 else 0
        )
        remaining_after_current = (
            max(0, batch_size - current_demonstration_number)
            if batch_size > 0
            else 0
        )
        primitive_support = human_demonstration_primitive_support_profile()
        supported_labels = "、".join(
            str(item)
            for item in primitive_support.get("current_productized_atom_labels", [])
            if str(item or "").strip()
        )
        if current_demonstration_number > 0 and batch_size > 0:
            progress_text = f"第 {current_demonstration_number}/{batch_size} 遍"
        else:
            progress_text = "这一遍"
        assistant_message = (
            f"开始了，我正在观察{progress_text}演示。"
            f"做完后请保持目标窗口在前台，并按 {MANUAL_LEARNING_COMPLETE_HOTKEY} 提交；"
            "不要切回对话让我结束录制。"
            + (
                f" 当前自动动作映射的主要范围是{supported_labels}；"
                if supported_labels
                else ""
            )
            + "这遍提交后我会根据已经生成的演示证据尽早告诉你是否出现了当前还不支持的动作类型。"
        )

        return {
            "schema": GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_SCHEMA,
            "contract": GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_CONTRACT,
            "ok": True,
            "reason": "MT3_MANUAL_DEMONSTRATION_OBSERVATION_ARMED",
            "assistant_message": assistant_message,
            "teaching_session_id": _text(teaching.get("session_id")),
            "teaching_session_revision": int(teaching.get("session_revision", 0) or 0),
            "teaching_subject": _text(teaching.get("teaching_subject")),
            "learning_session_id": learning_session_id,
            "source_turn_id": source_turn,
            "learning_state": _text(learning_status.get("state")),
            "evidence_acceptance_allowed": bool(eligibility.get("evidence_acceptance_allowed", False)),
            "human_demonstration_recording_active": bool(recording.get("active", False)),
            "waiting_for_exact_target_foreground": not bool(
                eligibility.get("evidence_acceptance_allowed", False)
            ),
            "foreground_safe_completion_required": True,
            "foreground_safe_completion_hotkey": MANUAL_LEARNING_COMPLETE_HOTKEY,
            "current_demonstration_number": current_demonstration_number,
            "automatic_recurrence_batch_size": batch_size,
            "remaining_demonstrations_after_current": remaining_after_current,
            "recurrence_progress_from_existing_ls3": bool(recurrence_progress.get("found", False)),
            "primitive_support_guidance": primitive_support,
            "conversation_may_stop_recording": False,
            "window_target_profile_id": _text(window_snapshot.get("active_profile_id")),
            "window_target_lease_id": lease.lease_id,
            "window_target_hwnd": int(lease.resolved_hwnd),
            "window_target_process_id": int(lease.process_id),
            "learning_result": deepcopy(dict(learning_result or {}))
            if isinstance(learning_result, Mapping)
            else {},
            "orchestration": deepcopy(orchestration_status),
            "existing_ls1_manual_gate_reused": True,
            "existing_ls2_orchestrator_reused": True,
            "existing_hd2_observer_reused": True,
            "second_capture_producer": False,
            "second_input_observer": False,
            "input_dispatched": False,
            "input_dispatch_authority": False,
            "runtime_plan_created": False,
            "runner_invoked": False,
            "controller_authority": False,
            "semantic_truth_promoted": False,
            "capability_promoted": False,
            "automatic_followup": False,
            "automatic_execution": False,
        }

    def handoff_committed_evidence(
        self,
        *,
        session_id: str,
        expected_session_revision: int,
    ) -> dict[str, Any]:
        teaching = self._exact_teaching_session(
            session_id=_text(session_id),
            expected_session_revision=int(expected_session_revision),
        )
        if (
            _text(teaching.get("session_id")) != self._latest_teaching_session_id
            or int(teaching.get("session_revision", -1)) != self._latest_teaching_session_revision
            or not self._latest_learning_session_id
        ):
            raise GuidedTeachingDemonstrationObservationError(
                MT4_DEMONSTRATION_IDENTITY_MISMATCH
            )

        learning = self._learning.status(refresh=True)
        if bool(dict(learning or {}).get("armed", False)):
            if _text(dict(learning or {}).get("session_id")) == self._latest_learning_session_id:
                raise GuidedTeachingDemonstrationObservationError(
                    f"{MT4_FOREGROUND_SAFE_COMPLETION_REQUIRED}:{MANUAL_LEARNING_COMPLETE_HOTKEY}"
                )
            raise GuidedTeachingDemonstrationObservationError(MT4_LEARNING_SESSION_STILL_ARMED)

        projection = self._learning_evidence_projection()
        if projection is None:
            raise GuidedTeachingDemonstrationObservationError(
                MT4_LEARNING_EVIDENCE_PROJECTION_UNAVAILABLE
            )
        source_lookup = getattr(projection, "source_for_learning_session", None)
        process_pending = getattr(projection, "process_pending_once", None)
        status_reader = getattr(projection, "status", None)
        recent_batches = getattr(projection, "recent_batches", None)
        if not all(callable(item) for item in (source_lookup, process_pending, status_reader, recent_batches)):
            raise GuidedTeachingDemonstrationObservationError(
                MT4_LEARNING_EVIDENCE_PROJECTION_UNAVAILABLE
            )

        before = source_lookup(learning_session_id=self._latest_learning_session_id)
        before = dict(before) if isinstance(before, Mapping) else {}
        if not bool(before.get("found", False)):
            raise GuidedTeachingDemonstrationObservationError(MT4_COMMITTED_EVIDENCE_NOT_FOUND)

        projection_result = process_pending()
        after = source_lookup(learning_session_id=self._latest_learning_session_id)
        after = dict(after) if isinstance(after, Mapping) else {}
        source = dict(after.get("source", {}) or {})
        projection_status = status_reader()
        projection_status = dict(projection_status) if isinstance(projection_status, Mapping) else {}

        consumed_batch_id = _text(source.get("consumed_batch_id"))
        batch: dict[str, Any] = {}
        if consumed_batch_id:
            batches_payload = recent_batches(limit=100)
            batches = list(dict(batches_payload or {}).get("batches", []) or [])
            batch = next(
                (
                    dict(item)
                    for item in batches
                    if isinstance(item, Mapping)
                    and _text(item.get("batch_id")) == consumed_batch_id
                ),
                {},
            )
        grounding_review_request_id = _text(batch.get("grounding_review_request_id"))
        self._latest_handoff_completed = True

        if grounding_review_request_id:
            next_stage = "EXISTING_GROUNDING_REVIEW_REQUIRED_BEFORE_REALIZATION_AUTHORING"
        elif consumed_batch_id:
            next_stage = "RECURRENCE_BATCH_HAS_NO_STABLE_GROUNDING_CANDIDATE"
        else:
            next_stage = "MORE_SAME_INTENT_DEMONSTRATIONS_REQUIRED_FOR_RECURRENCE_BATCH"

        batch_size = int(projection_status.get("automatic_batch_size", 0) or 0)
        cohort: dict[str, Any] = {}
        cohort_reader = getattr(projection, "cohort_progress", None)
        cohort_key = _text(source.get("cohort_key"))
        if cohort_key and callable(cohort_reader):
            try:
                value = cohort_reader(cohort_key=cohort_key)
                cohort = dict(value) if isinstance(value, Mapping) else {}
            except Exception:
                cohort = {}
        ready_count = int(cohort.get("ready_unconsumed_source_count", 0) or 0)
        if consumed_batch_id and batch_size > 0:
            completed_demonstration_number = batch_size
            remaining_demonstrations = 0
        else:
            completed_demonstration_number = ready_count
            remaining_demonstrations = (
                max(0, batch_size - ready_count) if batch_size > 0 else 0
            )

        shape: dict[str, Any] = {}
        shape_reader = getattr(projection, "demonstration_shape_for_learning_session", None)
        if callable(shape_reader):
            try:
                value = shape_reader(learning_session_id=self._latest_learning_session_id)
                shape = dict(value) if isinstance(value, Mapping) else {}
            except Exception:
                shape = {}
        primitive_support = human_demonstration_primitive_support_profile(
            list(shape.get("observed_atom_kinds", []) or [])
        )
        unsupported_labels = [
            str(item)
            for item in primitive_support.get("observed_not_yet_productized_labels", [])
            if str(item or "").strip()
        ]
        observed_labels = [
            str(item)
            for item in primitive_support.get("observed_atom_labels", [])
            if str(item or "").strip()
        ]

        if completed_demonstration_number > 0 and batch_size > 0:
            progress_text = (
                f"第 {completed_demonstration_number}/{batch_size} 遍已收好。"
            )
        else:
            progress_text = "这一遍演示已经收好。"
        if grounding_review_request_id:
            progress_text += " 这一组重复演示已经齐了，下一步进入现有人工 Grounding Review。"
        elif consumed_batch_id:
            progress_text += " 这一组重复演示已经齐了，但目前没有稳定候选；我不会把不稳定模式说成已经学会。"
        elif remaining_demonstrations > 0:
            progress_text += f" 还需要 {remaining_demonstrations} 遍同一教学意图的独立演示。"

        if unsupported_labels:
            support_text = (
                " 这遍里出现了当前自动动作映射还没有产品化的类型："
                + "、".join(unsupported_labels)
                + "。证据会保留，但我不会把它冒充成已经支持的技能。"
            )
        elif observed_labels:
            support_text = (
                " 这遍观察到的动作类型在当前自动映射的动作族范围内："
                + "、".join(observed_labels)
                + "。这只说明动作族进入现有 DR2 范围；具体按键、点击目标与跨遍一致性仍要按原有映射/审核规则判断。"
            )
        else:
            support_text = " 这遍暂时没有足够的 HD3 动作原子事实可用于支持范围提示，我不会猜。"

        assistant_message = progress_text + support_text

        return {
            "schema": GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_SCHEMA,
            "contract": GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_CONTRACT,
            "ok": True,
            "reason": "MT4_COMMITTED_DEMONSTRATION_EVIDENCE_HANDED_TO_EXISTING_LS3",
            "assistant_message": assistant_message,
            "teaching_session_id": self._latest_teaching_session_id,
            "teaching_session_revision": int(self._latest_teaching_session_revision),
            "learning_session_id": self._latest_learning_session_id,
            "episode_id": _text(source.get("episode_id")),
            "episode_content_hash": _text(source.get("episode_content_hash")),
            "source_state": _text(source.get("state")),
            "hd7_projection_hash": _text(source.get("hd7_projection_hash")),
            "cohort_key": _text(source.get("cohort_key")),
            "consumed_batch_id": consumed_batch_id,
            "grounding_review_request_id": grounding_review_request_id,
            "automatic_recurrence_batch_size": batch_size,
            "completed_demonstration_number": completed_demonstration_number,
            "remaining_demonstrations_for_next_batch": remaining_demonstrations,
            "recurrence_progress": deepcopy(cohort),
            "demonstration_shape": deepcopy(shape),
            "primitive_support_guidance": primitive_support,
            "next_product_stage": next_stage,
            "projection_result": deepcopy(dict(projection_result or {}))
            if isinstance(projection_result, Mapping)
            else {},
            "existing_ls3_projection_reused": True,
            "existing_grounding_review_path_preserved": True,
            "existing_realization_authoring_path_preserved": True,
            "foreground_safe_completion_was_external_existing_control": True,
            "foreground_safe_completion_hotkey": MANUAL_LEARNING_COMPLETE_HOTKEY,
            "recording_stop_performed_by_conversation": False,
            "semantic_truth_promoted": False,
            "grounding_review_auto_approved": False,
            "blueprint_materialized": False,
            "canonical_run_submitted": False,
            "capability_promoted": False,
            "runtime_plan_created": False,
            "runner_invoked": False,
            "input_dispatched": False,
            "automatic_followup": False,
            "automatic_execution": False,
        }


__all__ = [
    "GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_SCHEMA",
    "GUIDED_TEACHING_DEMONSTRATION_OBSERVATION_CONTRACT",
    "MT3_WINDOW_TARGET_REQUIRED",
    "MT3_WINDOW_TARGET_LEASE_INVALID",
    "MT3_LEARNING_SESSION_ALREADY_ARMED",
    "MT3_LEARNING_ORCHESTRATION_UNAVAILABLE",
    "MT3_TEACHING_SESSION_STALE",
    "MT4_FOREGROUND_SAFE_COMPLETION_REQUIRED",
    "MT4_LEARNING_SESSION_STILL_ARMED",
    "MT4_COMMITTED_EVIDENCE_NOT_FOUND",
    "MT4_LEARNING_EVIDENCE_PROJECTION_UNAVAILABLE",
    "MT4_DEMONSTRATION_IDENTITY_MISMATCH",
    "GuidedTeachingDemonstrationObservationError",
    "GuidedTeachingDemonstrationObservationService",
]
