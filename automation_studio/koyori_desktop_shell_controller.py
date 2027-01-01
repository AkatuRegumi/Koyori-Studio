from __future__ import annotations

"""Detachable desktop-shell lifecycle/status adapter for Koyori.

This module is intentionally *outside* the execution core.  It may discover,
start, stop, and observe the existing Resident product process and launch
existing user-facing Qt surfaces.  It owns no Blueprint compilation,
RuntimePlan construction, Runner, Capture, input dispatch, learned-knowledge
mutation, or model authority.
"""

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
from typing import Any, Mapping, Sequence

from automation_studio.background_work_diagnostics import observe_background_work

from automation_studio.resident_local_control import (
    CONTROL_ACTIVITY_LEDGER_QUERY,
    CONTROL_ACTIVITY_LEDGER_RECENT,
    CONTROL_ACTIVITY_LEDGER_STATUS,
    CONTROL_AUTHORED_SKILL_APPROVE,
    CONTROL_AUTHORED_SKILL_PROPOSE,
    CONTROL_PRACTICE_PERMISSION_STATUS,
    CONTROL_BODY_PROPRIOCEPTION,
    CONTROL_PRACTICE_PERMISSION_PROFILES,
    CONTROL_PRACTICE_PERMISSION_UPSERT,
    CONTROL_PRACTICE_PERMISSION_SET_ENABLED,
    CONTROL_PRACTICE_PERMISSION_EVALUATE,
    CONTROL_PRACTICE_SESSION_STATUS,
    CONTROL_PRACTICE_TASK_AGENDA_START,
    CONTROL_PRACTICE_TASK_AGENDA_STATUS,
    CONTROL_PRACTICE_TASK_AGENDA_STOP,
    CONTROL_PRACTICE_TASK_AGENDA_TAKEOVER,
    CONTROL_PRACTICE_TASK_AGENDA_EMERGENCY_STOP,
    CONTROL_PRACTICE_TASK_AGENDA_CONFIRM,
    CONTROL_PRACTICE_SESSION_START,
    CONTROL_PRACTICE_SESSION_PAUSE,
    CONTROL_PRACTICE_SESSION_RESUME,
    CONTROL_PRACTICE_SESSION_TAKEOVER,
    CONTROL_PRACTICE_SESSION_CANCEL,
    CONTROL_PRACTICE_SESSION_EMERGENCY_STOP,
    CONTROL_PRACTICE_EPISODE_STATUS,
    CONTROL_PRACTICE_EPISODE_RECENT,
    CONTROL_PRACTICE_EPISODE_QUERY,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT,
    CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY,
    CONTROL_FOREGROUND_CONTEXT,
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_GROUNDING_REVIEW_RECEIPT,
    CONTROL_GROUNDING_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT,
    CONTROL_DETERMINISTIC_BODY_ACTION_AUTHOR,
    CONTROL_BODY_VOCABULARY_CATALOG,
    CONTROL_BODY_VOCABULARY_IMPORT,
    CONTROL_BODY_VOCABULARY_REMOVE,
    CONTROL_BODY_VOCABULARY_RESOLVE,
    CONTROL_GAMEPLAY_IO_CATALOG,
    CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_TEMPORAL_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET,
    CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST,
    CONTROL_GAMEPLAY_SKILL_BINDING_STATUS,
    CONTROL_GAMEPLAY_SKILL_CANDIDATES,
    CONTROL_GAMEPLAY_SKILL_VERIFY,
    CONTROL_GAMEPLAY_SKILL_APPROVE,
    CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW,
    CONTROL_GAMEPLAY_TARGET_SKILL_INVOKE,
    CONTROL_GAMEPLAY_TARGET_SKILL_STATUS,
    CONTROL_GAMEPLAY_TARGET_SKILL_CANCEL,
    CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT,
    CONTROL_LEARNED_SKILL_LIBRARY_REVOKE,
    CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
    CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_AUTHORING_RESET,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CATALOG,
    CONTROL_LEARNING_PROJECTION_STATUS,
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT,
    CONTROL_COGNITION_BELIEF_EVALUATE,
    CONTROL_ENVIRONMENT_SNAPSHOT,
    CONTROL_CONFIGURE_OBSERVATION,
    CONTROL_WINDOW_TARGET_SNAPSHOT,
    CONTROL_WINDOW_TARGET_PROFILES,
    CONTROL_WINDOW_TARGET_BIND_SELECTED,
    CONTROL_WINDOW_TARGET_BIND_PROFILE,
    CONTROL_WINDOW_TARGET_RERESOLVE,
    CONTROL_WINDOW_TARGET_UNBIND,
    CONTROL_SUBMIT_SAVED_BLUEPRINT,
    CONTROL_RUN_SNAPSHOT,
    CONTROL_COMPLETED_RUN_SUMMARIES,
    CONTROL_RUN_COMMAND,
    CONTROL_HEALTH,
    CONTROL_HEALTH_SUMMARY,
    CONTROL_SAFETY_STATUS,
    CONTROL_RECOVER_SAFETY_QUARANTINE,
    CONTROL_OBSERVE_ONCE,
    CONTROL_OBSERVE_FRESH_ONCE,
    CONTROL_OBSERVE_ONCE_WITH_VISUAL,
    CONTROL_VISUAL_CURRENT,
    CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE,
    CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE,
    CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME,
    CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE,
    CONTROL_LEARNING_MANUAL_BEGIN,
    CONTROL_LEARNING_AMBIENT_BEGIN,
    CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS,
    CONTROL_LEARNING_STATUS,
    CONTROL_LEARNING_STOP,
    CONTROL_REGISTER_AUX_SURFACE,
    CONTROL_SHUTDOWN,
    CONTROL_UNREGISTER_AUX_SURFACE,
    ResidentLocalControlClient,
)
from automation_studio.learning_workflow_projection import (
    build_learning_workflow_projection,
    collect_learning_workflow_facets,
)
from automation_studio.learning_workflow_orchestration import (
    STEP_ARM_EXISTING_HD12B_VERIFICATION,
    STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT,
    LearningWorkflowOrchestrationError,
    build_learning_workflow_mechanical_plan,
    exact_workflow_subject,
)
from automation_studio.learning_workflow_resume_clarity import (
    is_ambiguous_learning_mutation_exception,
    verify_mechanical_mutation_commit,
)

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetIndexStore,
)
from automation_studio.koyori_project_context import (
    KoyoriProjectContextStore,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_WINDOW_TARGET,
)
from automation_studio.koyori_project_manifest import (
    load_koyori_project_manifest,
)
from automation_studio.project_observation_layer_stack import (
    delete_project_observation_layer,
    inspect_project_observation_layer_stack,
    set_project_observation_layer_enabled,
    upsert_project_meter_observation_layer,
    upsert_project_patch_template_observation_layer,
)
from automation_studio.replay_review_workbench import (
    commit_detached_rgb_hard_sample,
    resolve_replay_dataset_from_koyori_project,
)

from automation_studio.resident_product_process import (
    PROCESS_RUNNING,
    RESIDENT_COLD_START_TIMEOUT_S,
    RESIDENT_LOCK_OWNER_FILENAME,
    RESIDENT_STATUS_FILENAME,
    default_resident_state_dir,
    wait_for_resident_running,
    wait_for_resident_stopped,
)

DESKTOP_SHELL_CONTROLLER_SCHEMA = "koyori_desktop_shell_controller_v0_20"
DESKTOP_SHELL_CONTROLLER_CONTRACT = (
    "detachable_human_product_shell_adapter_over_existing_resident_lifecycle_and_typed_local_control_"
    "plus_manual_learning_target_selection_and_foreground_safe_hotkey_completion_"
    "plus_readonly_ambient_learning_configuration_start_stop_exact_eligibility_status_and_review_handoff_"
    "plus_complete_human_demonstration_grounding_candidate_review_verification_admission_and_semantic_reuse_control_surface_"
    "canonical_submission_only_no_blueprint_compilation_no_runtimeplan_no_direct_runner_no_capture_no_direct_input_"
    "no_registry_mutation_no_model_authority_plus_dr3_normal_blueprint_authoring_dr4_human_review_and_dr5_existing_hd12b_verification_handoff_"
    "plus_lwx1_readonly_source_neutral_learning_workflow_projection_over_existing_typed_controls_"
    "plus_lwx4_safe_exact_subject_mechanical_preparation_via_existing_typed_controls_no_new_authority_"
    "plus_lwx5_bounded_ambiguous_reply_reconciliation_from_exact_durable_lineage_no_automatic_retry_"
    "plus_cp1_readonly_activity_ledger_status_recent_and_lineage_query_over_resident_owned_projection_no_execution_authority_"
    "plus_pp1_typed_practice_permission_profile_authoring_and_policy_evaluation_no_execution_authority_"
    "plus_ap1_typed_supervised_practice_session_control_over_resident_owned_bounded_orchestration_plus_ap2_readonly_practice_episode_provenance_"
    "plus_lf1_readonly_practice_learning_feedback_recurrence_hard_sample_and_strategy_candidate_projection_no_local_enforcement_no_runner_authority_"
    "plus_g3_normal_user_practice_control_center_typed_remote_surface_no_new_execution_or_learning_authority_"
    "plus_tw1_existing_replay_and_synthetic_surface_launch_and_readonly_training_model_projection_"
    "plus_tw2_explicit_human_snapshot_freeze_and_training_start_via_existing_layer5h_training_runner_"
    "plus_tw3_explicit_human_modelresource_review_surface_delegated_to_dedicated_review_service_"
    "plus_tw4_explicit_approved_modelresource_observerprofile_saved_blueprint_binding_surface_delegated_to_dedicated_binding_service_"
    "plus_tw5_explicit_existing_binding_replace_or_unbind_lifecycle_surface_delegated_to_dedicated_lifecycle_service_"
    "plus_tw6_readonly_restart_safe_binding_readiness_and_typed_failure_diagnostics_surface_delegated_to_dedicated_diagnostics_service_"
    "plus_rm1_explicit_human_runtime_model_admit_revoke_surface_delegated_to_dedicated_admission_service_"
    "plus_oc9_project_selected_observation_windowtarget_and_learned_skill_readiness_explicit_process_session_player2_prepare_"
    "exact_windowtarget_rebind_no_internal_id_normal_user_requirement_no_new_player2_execution_authority_"
    "no_local_model_approval_no_local_observer_binding_no_local_binding_lifecycle_no_local_runtime_model_admission_authority_no_runtime_enforcement_v0_26"
)


@dataclass(frozen=True)
class KoyoriDesktopStatus:
    connected: bool
    process_state: str
    process_id: int
    started_at_ms: int
    updated_at_ms: int
    learning_state: str
    learning_mode: str
    learning_session_id: str
    learning_target_hwnd: int
    observation_state: str
    last_error: str
    status_age_ms: int
    process_alive: bool | None = None
    control_state: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "koyori_desktop_status_v0_1",
            "contract": DESKTOP_SHELL_CONTROLLER_CONTRACT,
            "connected": bool(self.connected),
            "process_state": str(self.process_state),
            "process_id": int(self.process_id),
            "started_at_ms": int(self.started_at_ms),
            "updated_at_ms": int(self.updated_at_ms),
            "learning_state": str(self.learning_state),
            "learning_mode": str(self.learning_mode),
            "learning_session_id": str(self.learning_session_id),
            "learning_target_hwnd": int(self.learning_target_hwnd),
            "observation_state": str(self.observation_state),
            "last_error": str(self.last_error),
            "status_age_ms": int(self.status_age_ms),
            "process_alive": self.process_alive,
            "control_state": self.control_state,
            "direct_runner_authority": False,
            "runtime_plan_generation_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "registry_mutation_authority": False,
            "model_authority": False,
        }


def _read_mapping(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(payload) if isinstance(payload, Mapping) else {}


def _process_identity_alive(pid: int, started_at_ms: int) -> bool | None:
    """OS evidence only; access denied is UNKNOWN, never a dead-process claim."""
    from automation_studio.resident_run_journal import os_process_identity_alive

    return os_process_identity_alive(pid, started_at_ms)


def _first_error(*payloads: Mapping[str, Any]) -> str:
    for payload in payloads:
        for key in ("last_error", "error", "reason"):
            value = str(payload.get(key, "") or "").strip()
            if value and value not in {"CONTROL_OK", "RUNNING", "LEARNING_SESSION_NOT_ARMED"}:
                return value
    return ""


class KoyoriDesktopShellController:
    """Small lifecycle/status facade used only by the detachable desktop shell."""

    def __init__(
        self,
        *,
        project_root: str | Path | None = None,
        state_dir: str | Path | None = None,
        koyori_project_manifest_path: str | Path | None = None,
        control_timeout_s: float = 0.35,
        lifecycle_read_timeout_s: float = 5.0,
        observation_control_timeout_s: float = 12.0,
        terminal_control_timeout_s: float = 6.0,
        authoritative_control_timeout_s: float = 8.0,
        mutation_reconcile_timeout_s: float = 4.0,
        mutation_reconcile_poll_s: float = 0.15,
    ) -> None:
        self.project_root = (
            Path(project_root).expanduser().resolve(strict=False)
            if project_root is not None
            else Path.cwd().resolve(strict=False)
        )
        self.state_dir = (
            Path(state_dir).expanduser().resolve(strict=False)
            if state_dir is not None
            else default_resident_state_dir(cwd=self.project_root)
        )
        self.koyori_project_manifest_path = (
            Path(koyori_project_manifest_path).expanduser().resolve(strict=False)
            if koyori_project_manifest_path is not None
            else None
        )
        # Bounded, disposable diagnostics only; never used for target admission.
        self._window_target_diagnostics: deque[dict[str, Any]] = deque(maxlen=64)
        self.control_timeout_s = max(0.1, float(control_timeout_s))
        # Candidate/admission reads are read-only, but they are not cheap health probes:
        # once HD10C exists they may load and validate durable HD10B/HD10C artifacts
        # and briefly wait behind the grounding service's mutation lock.  Keeping
        # these reads on the 350 ms transport budget causes false UI timeouts after
        # a successful grounding mutation.  Give only this bounded lifecycle-read
        # family a normal local-control budget; health/foreground/ordinary reads
        # remain fail-fast.
        self.lifecycle_read_timeout_s = max(self.control_timeout_s, float(lifecycle_read_timeout_s))
        # Observe Once is read-only, but it is a deliberately heavy product read:
        # an ON_DEMAND cycle may create a fresh WGC session, materialize an approved
        # model runtime, perform first-load YOLO initialization/inference, project
        # SceneState, and close the bounded observation session before replying.
        # Reusing the 350 ms ordinary-control budget produces a false shell timeout
        # while Resident is still correctly completing that one requested cycle.
        # Keep ordinary reads fail-fast and widen only this explicit observation.
        self.observation_control_timeout_s = max(
            self.control_timeout_s, float(observation_control_timeout_s)
        )
        self.terminal_control_timeout_s = max(self.control_timeout_s, float(terminal_control_timeout_s))
        # HD10C/HD10D/verification/admission controls are synchronous, durable
        # product mutations.  They may validate and recompute bounded projection
        # artifacts before replying, so the normal 350 ms read/control budget is
        # too short and can report a false UI failure after Resident has already
        # committed the authoritative mutation.  Keep read-only/ordinary controls
        # fail-fast and widen only this explicit product-authoring lifecycle.
        self.authoritative_control_timeout_s = max(
            self.control_timeout_s, float(authoritative_control_timeout_s)
        )
        self.mutation_reconcile_timeout_s = max(0.0, float(mutation_reconcile_timeout_s))
        self.mutation_reconcile_poll_s = max(0.01, float(mutation_reconcile_poll_s))
        self.status_path = self.state_dir / RESIDENT_STATUS_FILENAME
        self.lock_owner_path = self.state_dir / RESIDENT_LOCK_OWNER_FILENAME
        self.context_blueprint = self.project_root / "examples" / "koyori_resident_virtual_desktop_context.blueprint_v2.json"
        self._project_surface_processes: list[subprocess.Popen[Any]] = []

    def project_change_block_reason(self) -> str:
        """Read existing lifecycle owners; never stop work or recover permissions."""
        self._project_surface_processes = [
            child for child in self._project_surface_processes if child.poll() is None
        ]
        if self._project_surface_processes:
            return "请先保存并退出已打开的 Blueprint / 项目编辑窗口，再切换或关闭当前项目。"
        status = self.status()
        if not status.connected:
            if status.process_state in {"OFFLINE", "STOPPED"}:
                return ""
            return "暂时无法确认 Resident 的运行状态，请恢复连接后再切换或关闭项目。"
        try:
            health = self._request_result(CONTROL_HEALTH)
            host = health["host"]
            safety = host["canonical_safety"]
            if (
                host["active_run_id"] or host["run_thread_alive"]
                or host["state"] != "IDLE" or safety["active_run_count"] != 0
                or safety["active_run_ids"] or safety["quarantined"]
                or safety["state"] != "SAFE"
            ):
                return "当前任务仍在运行、暂停或等待终态清理，请先完成或停止任务，再切换或关闭项目。"
            if status.learning_state not in {"IDLE", "STOPPED", "DISARMED"}:
                return "当前教学或录制尚未结束，请先完成并保存，再切换或关闭项目。"
        except Exception:
            return "无法确认当前任务是否已结束，请刷新 Resident 状态后再切换或关闭项目。"
        return ""

    def activate_koyori_project(
        self,
        project_manifest_path: str | Path,
    ) -> dict[str, Any]:
        """Load one existing Koyori Project context for Project-aware surfaces.

        This changes only the desktop-shell consumer context. It never changes
        Resident execution state, WindowTarget binding, Project assets, RuntimePlan
        or Runner state.
        """

        manifest = load_koyori_project_manifest(project_manifest_path)
        index_document = KoyoriProjectAssetIndexStore(manifest).load()
        context = KoyoriProjectContextStore(manifest).load()
        self.koyori_project_manifest_path = manifest.manifest_path.resolve(
            strict=False
        )
        return {
            "project_id": manifest.manifest.project_id,
            "display_name": manifest.manifest.display_name,
            "manifest_path": str(self.koyori_project_manifest_path),
            "project_root": str(manifest.project_root),
            "manifest_revision": int(manifest.manifest.manifest_revision),
            "asset_index_revision": int(index_document.index.index_revision),
            "asset_count": len(index_document.index.assets),
            "relationship_count": len(index_document.index.relationships),
            "context_revision": int(context.context_revision),
            "context_selection_count": len(context.selections),
            "runtime_mutated": False,
            "window_target_mutated": False,
            "project_asset_mutated": False,
        }

    def clear_koyori_project(self) -> None:
        """Clear shell Project context only; no runtime/product truth is changed."""

        self.koyori_project_manifest_path = None

    def _player2_project_setup_inputs(self) -> dict[str, Any]:
        """Resolve exact Project-owned setup facts without changing runtime state."""

        if self.koyori_project_manifest_path is None:
            raise RuntimeError("KOYORI_PLAYER2_PROJECT_REQUIRED")
        manifest = load_koyori_project_manifest(self.koyori_project_manifest_path)
        context_store = KoyoriProjectContextStore(manifest)
        context = context_store.load()
        observation = context_store.resolve_selection(ROLE_OBSERVATION_BLUEPRINT)
        target = context_store.resolve_selection(ROLE_WINDOW_TARGET)
        if observation.status != "RESOLVED" or not observation.resolved_path:
            raise RuntimeError(
                "KOYORI_PLAYER2_PROJECT_OBSERVATION_UNRESOLVED:"
                + str(observation.status)
            )
        if target.status != "RESOLVED":
            raise RuntimeError(
                "KOYORI_PLAYER2_PROJECT_WINDOW_TARGET_UNRESOLVED:"
                + str(target.status)
            )

        index_document = KoyoriProjectAssetIndexStore(manifest).load()
        observation_asset = next(
            (
                item
                for item in index_document.index.assets
                if item.asset_id == observation.asset_id
            ),
            None,
        )
        target_asset = next(
            (
                item
                for item in index_document.index.assets
                if item.asset_id == target.asset_id
            ),
            None,
        )
        if observation_asset is None or target_asset is None:
            raise RuntimeError("KOYORI_PLAYER2_PROJECT_SELECTED_ASSET_NOT_INDEXED")
        identity = dict(target_asset.stable_identity.identity)
        if target_asset.stable_identity.identity_type != "window_target_profile":
            raise RuntimeError("KOYORI_PLAYER2_PROJECT_WINDOW_TARGET_IDENTITY_INVALID")
        profile_id = str(identity.get("profile_id", "") or "").strip()
        profile_revision = int(identity.get("profile_revision", 0) or 0)
        profile_hash = str(identity.get("content_hash", "") or "").strip()
        if (
            not profile_id
            or profile_revision < 1
            or not profile_hash.startswith("sha256:")
        ):
            raise RuntimeError("KOYORI_PLAYER2_PROJECT_WINDOW_TARGET_IDENTITY_INCOMPLETE")

        return {
            "project_id": manifest.manifest.project_id,
            "project_display_name": manifest.manifest.display_name,
            "context_revision": int(context.context_revision),
            "observation_path": str(
                Path(observation.resolved_path).resolve(strict=False)
            ),
            "observation_display_name": observation_asset.display_name,
            "window_target_display_name": target_asset.display_name,
            "window_target_profile_id": profile_id,
            "window_target_profile_revision": profile_revision,
            "window_target_profile_content_hash": profile_hash,
        }

    @staticmethod
    def _available_learned_skill_summaries(
        snapshot: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        """Project Library readiness without leaking capability/storage identities."""

        rows: list[dict[str, str]] = []
        raw_entries = snapshot.get("entries", [])
        if not isinstance(raw_entries, list):
            return rows
        for raw in raw_entries:
            if not isinstance(raw, Mapping):
                continue
            if str(raw.get("availability", "") or "") != "AVAILABLE":
                continue
            if raw.get("integrity_ok") is not True:
                continue
            display_name = str(raw.get("display_name", "") or "").strip()
            description = str(raw.get("description", "") or "").strip()
            rows.append(
                {
                    "display_name": display_name or "已安装技能",
                    "description": description,
                }
            )
        return rows

    def player2_normal_product_setup_preview(self) -> dict[str, Any]:
        """Read-only ordinary-user Player-2 readiness over existing product owners."""

        try:
            inputs = self._player2_project_setup_inputs()
        except Exception as exc:
            return {
                "schema": "koyori_player2_normal_product_setup_preview_v0_1",
                "ok": True,
                "ready_to_prepare": False,
                "status": "BLOCKED",
                "human_summary": "当前 Project 还没有完整的观察配置和游戏窗口选择。",
                "blockers": [f"{type(exc).__name__}: {exc}"],
                "resident_connected": bool(self.status().connected),
                "available_skill_count": 0,
                "available_skills": [],
                "live_input_permission_current_session": False,
                "explicit_process_session_permission_required": True,
                "human_takeover_priority": True,
                "player1_activity_priority": True,
                "fresh_observation_required": True,
                "automatic_fallback": False,
                "execution_started": False,
            }

        connected = bool(self.status().connected)
        blockers: list[str] = []
        warnings: list[str] = []
        exact_profile_available = False
        skill_summaries: list[dict[str, str]] = []
        runtime_status = _read_mapping(self.status_path) if connected else {}

        if connected:
            try:
                profiles = self.window_target_profiles()
                expected_profile_id = str(inputs["window_target_profile_id"])
                expected_revision = int(inputs["window_target_profile_revision"])
                expected_hash = str(inputs["window_target_profile_content_hash"])
                exact_profile_available = any(
                    str(item.get("profile_id", "") or "") == expected_profile_id
                    and int(item.get("profile_revision", 0) or 0)
                    == expected_revision
                    and str(item.get("content_hash", "") or "") == expected_hash
                    for item in profiles
                )
                if not exact_profile_available:
                    blockers.append(
                        "当前 Project 记录的游戏窗口身份与 Resident 的窗口配置不再一致。"
                    )
            except Exception as exc:
                blockers.append(
                    "暂时无法核验游戏窗口配置："
                    + f"{type(exc).__name__}: {exc}"
                )
            try:
                skill_summaries = self._available_learned_skill_summaries(
                    self.learned_skill_library_snapshot(limit=256)
                )
                if not skill_summaries:
                    blockers.append("当前没有可用且完整性通过的已安装技能。")
            except Exception as exc:
                blockers.append(
                    "暂时无法读取已安装技能："
                    + f"{type(exc).__name__}: {exc}"
                )
        else:
            warnings.append(
                "Resident 当前未运行；准备第二玩家时会启动新的 Resident，并在启动后重新核验窗口与技能。"
            )

        permission = bool(
            runtime_status.get("resident_player2_live_input_session_permission", False)
        )
        handoff_ready = bool(
            runtime_status.get("resident_player2_action_handoff_materialized", False)
        )
        yield_ready = bool(
            runtime_status.get(
                "resident_player2_observation_yield_handoff_materialized", False
            )
        )
        ready = not blockers
        return {
            "schema": "koyori_player2_normal_product_setup_preview_v0_1",
            "ok": True,
            "ready_to_prepare": bool(ready),
            "status": "READY_TO_PREPARE" if ready else "BLOCKED",
            "human_summary": (
                "当前 Project 已具备第二玩家准备条件。"
                if ready
                else "当前 Project 还不能安全进入第二玩家状态。"
            ),
            "project_name": str(inputs["project_display_name"]),
            "observation_name": str(inputs["observation_display_name"]),
            "window_target_name": str(inputs["window_target_display_name"]),
            "resident_connected": connected,
            "window_target_profile_exact": bool(
                exact_profile_available if connected else True
            ),
            "available_skill_count": len(skill_summaries),
            "available_skills": skill_summaries,
            "live_input_permission_current_session": permission,
            "player2_handoff_materialized": handoff_ready,
            "observation_yield_handoff_materialized": yield_ready,
            "explicit_process_session_permission_required": True,
            "permission_persists_across_restart": False,
            "human_takeover_priority": True,
            "player1_activity_priority": True,
            "unknown_player1_activity_blocks_player2": True,
            "fresh_observation_required": True,
            "canonical_unique_runner_required": True,
            "automatic_fallback": False,
            "automatic_retry": False,
            "warnings": warnings,
            "blockers": blockers,
            "execution_started": False,
        }

    def restart_resident_for_player2(
        self,
        *,
        timeout_s: float = 12.0,
    ) -> dict[str, Any]:
        """Explicitly prepare one Resident process-session for existing Player-2."""

        inputs = self._player2_project_setup_inputs()
        current = self.status()
        if current.connected:
            self.stop_resident(
                timeout_s=timeout_s,
                reason="desktop_shell_explicit_player2_prepare",
            )

        started = self.ensure_resident_running(
            timeout_s=timeout_s,
            player2_live_input_enabled=True,
            observation_blueprint=inputs["observation_path"],
        )
        if not started.connected:
            raise RuntimeError("KOYORI_PLAYER2_RESIDENT_NOT_CONNECTED_AFTER_START")

        try:
            profiles = self.window_target_profiles()
            expected_profile_id = str(inputs["window_target_profile_id"])
            expected_revision = int(inputs["window_target_profile_revision"])
            expected_hash = str(inputs["window_target_profile_content_hash"])
            exact_profile = next(
                (
                    dict(item)
                    for item in profiles
                    if str(item.get("profile_id", "") or "") == expected_profile_id
                    and int(item.get("profile_revision", 0) or 0)
                    == expected_revision
                    and str(item.get("content_hash", "") or "") == expected_hash
                ),
                None,
            )
            if exact_profile is None:
                raise RuntimeError(
                    "KOYORI_PLAYER2_PROJECT_WINDOW_TARGET_PROFILE_DRIFTED"
                )

            bound = self.bind_window_target_profile(expected_profile_id)
            active = (
                dict(bound.get("active_profile", {}) or {})
                if isinstance(bound, Mapping)
                else {}
            )
            if (
                not isinstance(bound, Mapping)
                or str(bound.get("status", "") or "") != "BOUND_RESOLVED"
                or str(bound.get("active_profile_id", "") or "")
                != expected_profile_id
                or int(active.get("profile_revision", 0) or 0)
                != expected_revision
                or str(active.get("content_hash", "") or "") != expected_hash
            ):
                raise RuntimeError(
                    "KOYORI_PLAYER2_PROJECT_WINDOW_TARGET_REBIND_FAILED"
                )

            skill_summaries = self._available_learned_skill_summaries(
                self.learned_skill_library_snapshot(limit=256)
            )
            if not skill_summaries:
                raise RuntimeError("KOYORI_PLAYER2_NO_AVAILABLE_INSTALLED_SKILL")

            deadline = time.monotonic() + min(max(0.5, float(timeout_s)), 3.0)
            runtime_status: dict[str, Any] = {}
            while time.monotonic() < deadline:
                runtime_status = _read_mapping(self.status_path)
                if (
                    bool(
                        runtime_status.get(
                            "resident_player2_live_input_session_permission",
                            False,
                        )
                    )
                    and bool(
                        runtime_status.get(
                            "resident_player2_action_handoff_materialized",
                            False,
                        )
                    )
                    and bool(
                        runtime_status.get(
                            "resident_player2_observation_yield_handoff_materialized",
                            False,
                        )
                    )
                ):
                    break
                time.sleep(0.05)
            if not bool(
                runtime_status.get(
                    "resident_player2_live_input_session_permission", False
                )
            ):
                raise RuntimeError(
                    "KOYORI_PLAYER2_PROCESS_SESSION_PERMISSION_NOT_ACTIVE"
                )
            if not bool(
                runtime_status.get(
                    "resident_player2_action_handoff_materialized", False
                )
            ):
                raise RuntimeError(
                    "KOYORI_PLAYER2_ACTION_HANDOFF_NOT_MATERIALIZED"
                )
            if not bool(
                runtime_status.get(
                    "resident_player2_observation_yield_handoff_materialized",
                    False,
                )
            ):
                raise RuntimeError(
                    "KOYORI_PLAYER2_OBSERVATION_YIELD_NOT_MATERIALIZED"
                )

            return {
                "schema": "koyori_player2_normal_product_setup_result_v0_1",
                "ok": True,
                "status": "PLAYER2_READY",
                "human_summary": "第二玩家已经准备好；你的键盘和鼠标始终拥有优先权。",
                "project_name": str(inputs["project_display_name"]),
                "observation_name": str(inputs["observation_display_name"]),
                "window_target_name": str(inputs["window_target_display_name"]),
                "available_skill_count": len(skill_summaries),
                "available_skills": skill_summaries,
                "live_input_permission_current_session": True,
                "permission_persists_across_restart": False,
                "human_takeover_priority": True,
                "player1_activity_priority": True,
                "unknown_player1_activity_blocks_player2": True,
                "fresh_observation_required": True,
                "canonical_unique_runner_required": True,
                "automatic_fallback": False,
                "automatic_retry": False,
                "direct_input_authority": False,
                "second_runner": False,
                "second_capture_producer": False,
            }
        except Exception as exc:
            cleanup_error = ""
            try:
                if self.status().connected:
                    self.stop_resident(
                        timeout_s=timeout_s,
                        reason="desktop_shell_player2_prepare_failed_cleanup",
                    )
            except Exception as cleanup_exc:
                cleanup_error = (
                    f"{type(cleanup_exc).__name__}: {cleanup_exc}"
                )
            if cleanup_error:
                raise RuntimeError(
                    "KOYORI_PLAYER2_PREPARE_FAILED_CLEANUP_UNCONFIRMED:"
                    f"prepare={type(exc).__name__}:{exc}:cleanup={cleanup_error}"
                ) from exc
            raise

    def _client(self) -> ResidentLocalControlClient:
        return ResidentLocalControlClient(self.state_dir, timeout_s=self.control_timeout_s)

    def _control_connected(self) -> bool:
        try:
            response = self._client().request(CONTROL_HEALTH_SUMMARY)
            expected_pid = int(_read_mapping(self.status_path).get("process_id", 0) or 0)
            if int(response.get("result", {}).get("process_id", 0) or 0) != expected_pid:
                return False
        except Exception:
            return False
        return bool(response.get("ok", False))

    @observe_background_work("desktop_shell.resident_ipc", counter="ipc_calls")
    def _request_result(
        self,
        operation: str,
        payload: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        client = self._client()
        # Most shell controls are intentionally fail-fast, but terminal learning
        # operations legitimately include HD2 observer shutdown, final fresh
        # SceneState acquisition, durable commit/abort, and LS1 teardown.  A
        # 350 ms socket timeout can therefore report a false UI failure while
        # Resident is still completing the exact requested stop.  Keep the
        # short default everywhere else and widen only the terminal operation.
        if timeout_s is not None and hasattr(client, "timeout_s"):
            client.timeout_s = max(float(getattr(client, "timeout_s", 0.1) or 0.1), float(timeout_s))
        response = client.request(str(operation), dict(payload or {}))
        if not bool(response.get("ok", False)):
            reason = str(response.get("reason", "CONTROL_REJECTED") or "CONTROL_REJECTED")
            result = response.get("result", {})
            raise RuntimeError(f"KOYORI_RESIDENT_CONTROL_REJECTED:{operation}:{reason}:{result!r}")
        result = response.get("result", {})
        if isinstance(result, Mapping):
            if operation in {
                CONTROL_WINDOW_TARGET_SNAPSHOT, CONTROL_WINDOW_TARGET_BIND_SELECTED,
                CONTROL_WINDOW_TARGET_BIND_PROFILE, CONTROL_WINDOW_TARGET_RERESOLVE,
                CONTROL_WINDOW_TARGET_UNBIND,
            }:
                self.record_window_target_diagnostic(str(operation), result,
                    always=operation != CONTROL_WINDOW_TARGET_SNAPSHOT)
            return dict(result)
        return {"value": result}

    def foreground_context(self, *, refresh: bool = True) -> dict[str, Any]:
        return self._request_result(CONTROL_FOREGROUND_CONTEXT, {"refresh": bool(refresh)})

    def activity_ledger_status(self, *, include_strategy_memory: bool = False) -> dict[str, Any]:
        """Read CP1 projection health; this never changes product execution state."""

        return self._request_result(
            CONTROL_ACTIVITY_LEDGER_STATUS,
            {"include_strategy_memory": True} if include_strategy_memory else {},
            timeout_s=self.lifecycle_read_timeout_s if include_strategy_memory else None,
        )

    def body_proprioception(self) -> dict[str, Any]:
        return self._request_result(CONTROL_BODY_PROPRIOCEPTION, {})

    def safety_recovery_status(self) -> dict[str, Any]:
        return self._request_result(CONTROL_SAFETY_STATUS, {})

    def recover_safety_quarantine(
        self,
        *,
        operator_confirmed: bool,
        expected_blocked_run_id: str = "",
        expected_host_epoch: str = "",
        operator_note: str = "",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_RECOVER_SAFETY_QUARANTINE,
            {
                "operator_confirmed": bool(operator_confirmed),
                "expected_blocked_run_id": str(expected_blocked_run_id or ""),
                "expected_host_epoch": str(expected_host_epoch or ""),
                "operator_note": str(operator_note or ""),
            },
        )

    def activity_ledger_recent(self, *, limit: int = 50) -> dict[str, Any]:
        return self._request_result(
            CONTROL_ACTIVITY_LEDGER_RECENT,
            {"limit": max(1, min(2048, int(limit)))},
        )

    def activity_ledger_query(
        self,
        *,
        query_kind: str,
        subject_ref: str,
        max_depth: int = 8,
        limit: int = 256,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_ACTIVITY_LEDGER_QUERY,
            {
                "query_kind": str(query_kind),
                "subject_ref": str(subject_ref),
                "max_depth": max(0, min(32, int(max_depth))),
                "limit": max(1, min(2048, int(limit))),
            },
        )

    def practice_permission_status(self) -> dict[str, Any]:
        """Read PP1 standing-permission policy health; never executes practice."""

        return self._request_result(CONTROL_PRACTICE_PERMISSION_STATUS, {})

    def practice_permission_profiles(self) -> list[dict[str, Any]]:
        result = self._request_result(CONTROL_PRACTICE_PERMISSION_PROFILES, {})
        profiles = result.get("profiles", [])
        return [dict(item) for item in profiles if isinstance(item, Mapping)] if isinstance(profiles, list) else []

    def upsert_practice_permission(
        self,
        *,
        profile: Mapping[str, Any],
        expected_profile_revision: int,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_PERMISSION_UPSERT,
            {
                "profile": dict(profile),
                "expected_profile_revision": int(expected_profile_revision),
            },
        )

    def set_practice_permission_enabled(
        self,
        *,
        profile_id: str,
        expected_profile_revision: int,
        enabled: bool,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_PERMISSION_SET_ENABLED,
            {
                "profile_id": str(profile_id),
                "expected_profile_revision": int(expected_profile_revision),
                "enabled": bool(enabled),
            },
        )

    def evaluate_practice_permission(
        self,
        *,
        profile_id: str,
        expected_profile_revision: int,
        capability_id: str,
        side_effect_policy: str,
        requested_budget: Mapping[str, Any],
        expected_profile_content_hash: str = "",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_PERMISSION_EVALUATE,
            {
                "profile_id": str(profile_id),
                "expected_profile_revision": int(expected_profile_revision),
                "expected_profile_content_hash": str(expected_profile_content_hash or ""),
                "capability_id": str(capability_id),
                "side_effect_policy": str(side_effect_policy),
                "requested_budget": dict(requested_budget),
            },
        )

    def practice_observer_ids(self) -> tuple[str, ...]:
        """Read enabled declarations only. Resident resolves active scope on each fresh frame."""
        from automation_studio.semantic_observation_product_contract import inspect_semantic_observation_blueprint

        snapshot = self.environment_snapshot()
        if not snapshot.get("source_blueprint_path"):
            raise ValueError("请先配置 Resident 观察源。")
        return inspect_semantic_observation_blueprint(
            snapshot["source_blueprint_path"], observation_layer_paths=snapshot["observation_layer_paths"],
        ).observer_ids

    def practice_task_agenda_status(self) -> dict[str, Any]:
        return self._request_result(CONTROL_PRACTICE_TASK_AGENDA_STATUS)

    def start_practice_task_agenda(self, *, plan, profile, operator_confirmed_real_input: bool, confirmed_reversible_experiment=None) -> dict[str, Any]:
        return self._request_result(CONTROL_PRACTICE_TASK_AGENDA_START, {
            **({"confirmed_reversible_experiment": confirmed_reversible_experiment} if confirmed_reversible_experiment is not None else {}),
            "project_id": plan["project_id"], "plan_id": plan["plan_id"], "plan_content_hash": plan["content_hash"],
            "permission_profile_id": profile["profile_id"], "expected_permission_revision": profile["profile_revision"],
            "expected_permission_content_hash": profile["content_hash"],
            "operator_confirmed_real_input": operator_confirmed_real_input}, timeout_s=5)

    def control_practice_task_agenda(self, *, agenda_id: str, command: str) -> dict[str, Any]:
        operations = {"stop": CONTROL_PRACTICE_TASK_AGENDA_STOP, "takeover": CONTROL_PRACTICE_TASK_AGENDA_TAKEOVER,
                      "emergency_stop": CONTROL_PRACTICE_TASK_AGENDA_EMERGENCY_STOP}
        return self._request_result(operations[command], {"agenda_id": agenda_id}, timeout_s=2)

    def confirm_practice_task_agenda(self, *, plan, pending, decision, note, operator_confirmed_resolution: bool):
        return self._request_result(CONTROL_PRACTICE_TASK_AGENDA_CONFIRM, {
            "project_id": plan["project_id"], "plan_id": plan["plan_id"], "plan_content_hash": plan["content_hash"],
            "item_id": pending["item_id"], "run_id": pending["run_id"], "receipt_hash": pending["receipt_hash"],
            "expected_history_revision": pending["history_revision"],
            "decision": decision, "note": note, "operator_confirmed_resolution": operator_confirmed_resolution},
            timeout_s=5)

    def practice_session_status(self) -> dict[str, Any]:
        """Read AP1 process-local practice-session status; never executes locally."""

        return self._request_result(CONTROL_PRACTICE_SESSION_STATUS, {})

    def start_practice_session(self, *, request: Mapping[str, Any]) -> dict[str, Any]:
        """Submit one bounded curriculum to the Resident-owned AP1 orchestrator."""

        return self._request_result(
            CONTROL_PRACTICE_SESSION_START,
            {"request": dict(request)},
        )

    def pause_practice_session(self, *, session_id: str) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_SESSION_PAUSE,
            {"session_id": str(session_id)},
        )

    def resume_practice_session(self, *, session_id: str) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_SESSION_RESUME,
            {"session_id": str(session_id)},
        )

    def takeover_practice_session(self, *, session_id: str) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_SESSION_TAKEOVER,
            {"session_id": str(session_id)},
        )

    def cancel_practice_session(self, *, session_id: str) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_SESSION_CANCEL,
            {"session_id": str(session_id)},
        )

    def emergency_stop_practice_session(self, *, session_id: str) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_SESSION_EMERGENCY_STOP,
            {"session_id": str(session_id)},
        )

    def practice_episode_status(self) -> dict[str, Any]:
        """Read AP2 AutonomousPracticeEpisode projection health."""

        return self._request_result(CONTROL_PRACTICE_EPISODE_STATUS, {})

    def practice_episode_recent(self, *, limit: int = 50) -> list[dict[str, Any]]:
        result = self._request_result(
            CONTROL_PRACTICE_EPISODE_RECENT,
            {"limit": max(1, min(500, int(limit)))},
        )
        records = result.get("records", [])
        return [dict(item) for item in records if isinstance(item, Mapping)] if isinstance(records, list) else []

    def query_practice_episodes(
        self,
        *,
        session_id: str = "",
        goal_spec_id: str = "",
        outcome_class: str = "",
        limit: int = 200,
        summary_only: bool = False,
        after_seq: int | None = None,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_EPISODE_QUERY,
            {
                "session_id": str(session_id or ""),
                "goal_spec_id": str(goal_spec_id or ""),
                "outcome_class": str(outcome_class or ""),
                **({"after_seq": after_seq} if after_seq is not None else {}),
                **({"summary_only": True} if summary_only else {}),
                "limit": max(1, min(1000, int(limit))),
            },
            # AP2 validates the durable episode store before filtering by session.
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def practice_learning_feedback_status(self) -> dict[str, Any]:
        """Read LF1 source-aware practice learning feedback health."""

        return self._request_result(CONTROL_PRACTICE_LEARNING_FEEDBACK_STATUS, {})

    def practice_learning_feedback_snapshot(self, *, limit: int = 200) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_LEARNING_FEEDBACK_SNAPSHOT,
            {"limit": max(1, min(1000, int(limit)))},
        )

    def query_practice_learning_feedback(
        self,
        *,
        feedback_kind: str = "",
        goal_spec_id: str = "",
        capability_id: str = "",
        limit: int = 200,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_PRACTICE_LEARNING_FEEDBACK_QUERY,
            {
                "feedback_kind": str(feedback_kind or ""),
                "goal_spec_id": str(goal_spec_id or ""),
                "capability_id": str(capability_id or ""),
                "limit": max(1, min(1000, int(limit))),
            },
        )

    def record_window_target_diagnostic(
        self, stage: str, snapshot: Mapping[str, Any], *, always: bool = False,
    ) -> None:
        """Retain actual response fields, never supplement them from older truth."""
        facts = {key: deepcopy(snapshot.get(key)) for key in (
            "status", "reason", "active_profile_id", "binding_generation",
            "window_generation", "runtime_lease", "resident_pid",
        )}
        previous = self._window_target_diagnostics[-1] if self._window_target_diagnostics else {}
        if not always and previous.get("snapshot") == facts:
            return
        self._window_target_diagnostics.append({
            "stage": str(stage), "read_at_monotonic": time.monotonic(),
            "state_dir": str(self.state_dir), "snapshot": facts,
        })

    def window_target_diagnostics(self) -> list[dict[str, Any]]:
        """Read-only troubleshooting history; no durable lease or target owner."""
        return deepcopy(list(self._window_target_diagnostics))

    def window_target_status(self) -> dict[str, Any]:
        """Read the Resident-owned product window-target authority snapshot."""

        return self._request_result(CONTROL_WINDOW_TARGET_SNAPSHOT, {})

    def window_target_profiles(self) -> list[dict[str, Any]]:
        result = self._request_result(CONTROL_WINDOW_TARGET_PROFILES, {})
        profiles = result.get("profiles", [])
        return [dict(item) for item in profiles if isinstance(item, Mapping)] if isinstance(profiles, list) else []

    def bind_window_target_selected(
        self,
        *,
        hwnd: int,
        profile_id: str = "",
        display_name: str = "",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_WINDOW_TARGET_BIND_SELECTED,
            {
                "hwnd": int(hwnd),
                "profile_id": str(profile_id or ""),
                "display_name": str(display_name or ""),
            },
        )

    def bind_window_target_profile(self, profile_id: str) -> dict[str, Any]:
        return self._request_result(
            CONTROL_WINDOW_TARGET_BIND_PROFILE,
            {"profile_id": str(profile_id or "")},
        )

    def reresolve_window_target(self) -> dict[str, Any]:
        return self._request_result(
            CONTROL_WINDOW_TARGET_RERESOLVE,
            {"reason": "explicit_desktop_shell_reresolve"},
        )

    def unbind_window_target(self) -> dict[str, Any]:
        return self._request_result(
            CONTROL_WINDOW_TARGET_UNBIND,
            {"reason": "explicit_desktop_shell_unbind"},
        )

    def register_auxiliary_surface(
        self,
        *,
        surface_id: str,
        hwnd: int,
        process_id: int = 0,
        role: str = "desktop_shell",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_REGISTER_AUX_SURFACE,
            {
                "surface_id": str(surface_id),
                "hwnd": int(hwnd),
                "process_id": max(0, int(process_id)),
                "role": str(role),
            },
        )

    def unregister_auxiliary_surface(self, surface_id: str) -> dict[str, Any]:
        return self._request_result(CONTROL_UNREGISTER_AUX_SURFACE, {"surface_id": str(surface_id)})

    def learning_status(self, *, refresh: bool = True) -> dict[str, Any]:
        return self._request_result(CONTROL_LEARNING_STATUS, {"refresh": bool(refresh)})

    def ambient_consolidation_status(self) -> dict[str, Any]:
        return self._request_result(CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS, {})

    def grounding_review_pending(self, *, limit: int = 20) -> dict[str, Any]:
        return self._request_result(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": max(1, min(100, int(limit)))})

    def grounding_review_receipt(self, *, request_id: str) -> dict[str, Any]:
        """Read the existing durable GR1/GR2 receipt for one exact review request."""
        return self._request_result(
            CONTROL_GROUNDING_REVIEW_RECEIPT,
            {"request_id": str(request_id)},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def submit_grounding_review(
        self,
        *,
        request_id: str,
        stable_recurrence_core_candidate_id: str,
        review_disposition: str,
        human_semantic_label: str = "",
        human_transition_description: str = "",
        human_before_state_description: str = "",
        human_after_state_description: str = "",
        human_notes: str = "",
    ) -> dict[str, Any]:
        disposition = str(review_disposition or "").strip().lower()
        if disposition not in {"grounded", "reject", "defer"}:
            raise ValueError("KOYORI_GROUNDING_REVIEW_DISPOSITION_INVALID")
        # Grounding review is an explicit durable human mutation.  Ambient GR2 may
        # atomically write a receipt/state pair and the downstream source-aware
        # lifecycle can briefly contend on the same durable repositories.  The
        # shell's 350 ms health/read budget can therefore report a false failure
        # after Resident has already committed the human decision.  Reuse the
        # existing bounded authoritative-mutation timeout instead of widening
        # ordinary shell reads.
        return self._request_result(
            CONTROL_GROUNDING_REVIEW_SUBMIT,
            {
                "request_id": str(request_id),
                "stable_recurrence_core_candidate_id": str(stable_recurrence_core_candidate_id),
                "review_disposition": disposition,
                "human_semantic_label": str(human_semantic_label or ""),
                "human_transition_description": str(human_transition_description or ""),
                "human_before_state_description": str(human_before_state_description or ""),
                "human_after_state_description": str(human_after_state_description or ""),
                "human_notes": str(human_notes or ""),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def learned_candidate_status(self) -> dict[str, Any]:
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def ambient_realization_candidates(
        self,
        *,
        source_set_hash: str = "",
        resolution_id: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if str(source_set_hash or "").strip():
            payload["source_set_hash"] = str(source_set_hash).strip()
        if str(resolution_id or "").strip():
            payload["resolution_id"] = str(resolution_id).strip()
        return self._request_result(
            CONTROL_AMBIENT_REALIZATION_CANDIDATES,
            payload,
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def author_ambient_realization_draft(
        self,
        *,
        source_capability_candidate_grounding_resolution_id: str,
        target_path: str | Path,
        primitive_family: str,
        primitive_params: Mapping[str, Any],
        human_reference: str = "koyori.desktop_shell.ambient_realization_correction",
        human_notes: str = "",
        source_set_hash: str = "",
        project_name: str = "",
        seed_blueprint_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Submit an explicit human primitive correction for a pure Ambient candidate.

        The shell only sends typed correction data to Resident.  It does not infer
        input, select NodeSpecs, write Blueprint objects, or gain execution authority.
        """
        payload: dict[str, Any] = {
            "source_capability_candidate_grounding_resolution_id": str(
                source_capability_candidate_grounding_resolution_id or ""
            ),
            "target_path": str(Path(target_path).expanduser().resolve(strict=False)),
            "source_set_hash": str(source_set_hash or ""),
            "project_name": str(project_name or ""),
            "human_primitive_correction": {
                "primitive_family": str(primitive_family or ""),
                "params": dict(primitive_params or {}),
                "human_reference": str(human_reference or ""),
                "human_notes": str(human_notes or ""),
            },
        }
        if seed_blueprint_path is not None and str(seed_blueprint_path).strip():
            payload["seed_blueprint_path"] = str(
                Path(seed_blueprint_path).expanduser().resolve(strict=False)
            )
        return self._request_result(
            CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT,
            payload,
            timeout_s=self.authoritative_control_timeout_s,
        )

    def author_deterministic_body_action(
        self,
        *,
        display_name: str,
        key: str,
        duration_s: float = 0.0,
        note: str = "",
    ) -> dict[str, Any]:
        """Author one explicit physical body action through Resident.

        The shell sends only bounded human-authored facts. Resident materializes
        and validates a normal Saved Blueprint v2. This surface does not promote a
        LearnedCapability and does not execute input.
        """
        return self._request_result(
            CONTROL_DETERMINISTIC_BODY_ACTION_AUTHOR,
            {
                "display_name": str(display_name or ""),
                "key": str(key or ""),
                "duration_s": float(duration_s),
                "note": str(note or ""),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def body_vocabulary_catalog(
        self,
        *,
        current_target_profile_id: str = "",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_BODY_VOCABULARY_CATALOG,
            {"current_target_profile_id": str(current_target_profile_id or "")},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def import_body_vocabulary_blueprint(
        self,
        *,
        blueprint_path: str | Path,
        target_profile_id: str = "",
        display_name: str = "",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_BODY_VOCABULARY_IMPORT,
            {
                "blueprint_path": str(Path(blueprint_path).expanduser().resolve(strict=False)),
                "target_profile_id": str(target_profile_id or ""),
                "display_name": str(display_name or ""),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def remove_body_vocabulary_entry(
        self,
        *,
        body_action_ref: str,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_BODY_VOCABULARY_REMOVE,
            {"body_action_ref": str(body_action_ref or "")},
            timeout_s=self.authoritative_control_timeout_s,
        )

    def resolve_body_action_ref(
        self,
        *,
        body_action_ref: str,
        current_target_profile_id: str = "",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_BODY_VOCABULARY_RESOLVE,
            {
                "body_action_ref": str(body_action_ref or ""),
                "current_target_profile_id": str(current_target_profile_id or ""),
            },
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def gameplay_io_catalog(self) -> dict[str, Any]:
        return self._request_result(
            CONTROL_GAMEPLAY_IO_CATALOG,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def author_gameplay_observation_profile(
        self,
        *,
        provider_id: str,
        source_kind: str | None = None,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
            {"provider_id": str(provider_id or ""),
             **({"source_kind": str(source_kind)} if source_kind is not None else {})},
            timeout_s=self.authoritative_control_timeout_s,
        )

    def author_gameplay_temporal_observation_profile(
        self, *, source_blueprint_path: str | Path,
        expected_source_blueprint_sha256: str,
        temporal_scene_profile: Mapping[str, Any],
    ) -> dict[str, Any]:
        return self._request_result(CONTROL_GAMEPLAY_IO_AUTHOR_TEMPORAL_OBSERVATION, {
            "source_blueprint_path": str(source_blueprint_path),
            "expected_source_blueprint_sha256": str(expected_source_blueprint_sha256),
            "temporal_scene_profile": dict(temporal_scene_profile),
        }, timeout_s=self.authoritative_control_timeout_s)

    def author_gameplay_meter_observation_profile(
        self,
        *,
        provider_id: str,
        measurement_key: str,
        target_rgb: Sequence[int],
        tolerance: int,
        sample_region: Mapping[str, Any],
        source_blueprint_path: str | Path | None = None,
    ) -> dict[str, Any]:
        payload = {
            "provider_id": str(provider_id or ""),
            "measurement_key": str(measurement_key or ""),
            "target_rgb": list(target_rgb),
            "tolerance": tolerance,
            "sample_region": dict(sample_region or {}),
        }
        if source_blueprint_path is not None and str(source_blueprint_path).strip():
            payload["source_blueprint_path"] = str(
                Path(source_blueprint_path).expanduser().resolve(strict=False)
            )
        return self._request_result(
            CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION,
            payload,
            timeout_s=self.authoritative_control_timeout_s,
        )

    def author_gameplay_meter_observation_layer(
        self,
        *,
        provider_id: str,
        measurement_key: str,
        target_rgb: Sequence[int],
        tolerance: int,
        sample_region: Mapping[str, Any],
        source_blueprint_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Author/update one Project Meter layer without cloning the Base Observation."""

        if self.koyori_project_manifest_path is None:
            raise RuntimeError(
                "KOYORI_PROJECT_CONTEXT_REQUIRED_FOR_OBSERVATION_LAYER_AUTHORING"
            )
        if source_blueprint_path is None or not str(source_blueprint_path).strip():
            raise RuntimeError(
                "OBSERVATION_LAYER_BASE_BLUEPRINT_REQUIRED"
            )
        result = upsert_project_meter_observation_layer(
            self.koyori_project_manifest_path,
            base_observation_path=source_blueprint_path,
            measurement_key=str(measurement_key or ""),
            target_rgb=tuple(int(item) for item in target_rgb),
            tolerance=int(tolerance),
            sample_region=dict(sample_region or {}),
        )
        payload = dict(result)
        payload["provider_id"] = str(provider_id or "")
        payload["project_manifest_path"] = str(
            self.koyori_project_manifest_path
        )
        payload["project_layer_authoring"] = True
        return payload

    def inspect_gameplay_observation_layer_stack(
        self,
        *,
        source_blueprint_path: str | Path,
    ) -> dict[str, Any]:
        if self.koyori_project_manifest_path is None:
            raise RuntimeError(
                "KOYORI_PROJECT_CONTEXT_REQUIRED_FOR_OBSERVATION_LAYER_MANAGEMENT"
            )
        return dict(
            inspect_project_observation_layer_stack(
                self.koyori_project_manifest_path,
                base_observation_path=source_blueprint_path,
            )
            or {}
        )

    def set_gameplay_observation_layer_enabled(
        self,
        *,
        source_blueprint_path: str | Path,
        layer_key: str,
        expected_layer_revision: int,
        enabled: bool,
    ) -> dict[str, Any]:
        if self.koyori_project_manifest_path is None:
            raise RuntimeError(
                "KOYORI_PROJECT_CONTEXT_REQUIRED_FOR_OBSERVATION_LAYER_MANAGEMENT"
            )
        return dict(
            set_project_observation_layer_enabled(
                self.koyori_project_manifest_path,
                base_observation_path=source_blueprint_path,
                layer_key=str(layer_key or ""),
                expected_layer_revision=int(expected_layer_revision),
                enabled=bool(enabled),
            )
            or {}
        )

    def delete_gameplay_observation_layer(
        self,
        *,
        source_blueprint_path: str | Path,
        layer_key: str,
        expected_layer_revision: int,
    ) -> dict[str, Any]:
        if self.koyori_project_manifest_path is None:
            raise RuntimeError(
                "KOYORI_PROJECT_CONTEXT_REQUIRED_FOR_OBSERVATION_LAYER_MANAGEMENT"
            )
        return dict(
            delete_project_observation_layer(
                self.koyori_project_manifest_path,
                base_observation_path=source_blueprint_path,
                layer_key=str(layer_key or ""),
                expected_layer_revision=int(expected_layer_revision),
            )
            or {}
        )

    def author_gameplay_patch_template_observation_layer(
        self,
        *,
        provider_id: str,
        template_key: str,
        template_rgb: Sequence[Sequence[Sequence[int]]],
        minimum_similarity: float = 0.98,
        anchor_tolerance: int = 24,
        search_region: Mapping[str, Any] | None = None,
        source_blueprint_path: str | Path | None = None,
        entity_role: str = "target",
    ) -> dict[str, Any]:
        """Author/update one Project Template layer without cloning the Base Observation."""

        if self.koyori_project_manifest_path is None:
            raise RuntimeError(
                "KOYORI_PROJECT_CONTEXT_REQUIRED_FOR_OBSERVATION_LAYER_AUTHORING"
            )
        if source_blueprint_path is None or not str(source_blueprint_path).strip():
            raise RuntimeError("OBSERVATION_LAYER_BASE_BLUEPRINT_REQUIRED")
        result = upsert_project_patch_template_observation_layer(
            self.koyori_project_manifest_path,
            base_observation_path=source_blueprint_path,
            template_key=str(template_key or ""),
            template_rgb=template_rgb,
            minimum_similarity=float(minimum_similarity),
            anchor_tolerance=int(anchor_tolerance),
            search_region=(
                dict(search_region)
                if isinstance(search_region, Mapping)
                else None
            ),
            entity_role=str(entity_role or "target"),
        )
        payload = dict(result)
        payload["provider_id"] = str(provider_id or "")
        payload["project_manifest_path"] = str(self.koyori_project_manifest_path)
        payload["project_layer_authoring"] = True
        return payload

    def author_gameplay_patch_template_observation_profile(
        self,
        *,
        provider_id: str,
        template_key: str,
        template_rgb: Sequence[Sequence[Sequence[int]]],
        minimum_similarity: float = 0.98,
        anchor_tolerance: int = 24,
        search_region: Mapping[str, Any] | None = None,
        source_blueprint_path: str | Path | None = None,
        entity_role: str = "target",
    ) -> dict[str, Any]:
        """Author one generic rgb_patch_template through the Resident product service."""

        payload: dict[str, Any] = {
            "provider_id": str(provider_id or ""),
            "template_key": str(template_key or ""),
            "template_rgb": [
                [
                    [int(channel) for channel in pixel]
                    for pixel in row
                ]
                for row in template_rgb
            ],
            "minimum_similarity": float(minimum_similarity),
            "anchor_tolerance": int(anchor_tolerance),
            "entity_role": str(entity_role or "target"),
        }
        if search_region is not None:
            payload["search_region"] = dict(search_region)
        if source_blueprint_path is not None and str(source_blueprint_path).strip():
            payload["source_blueprint_path"] = str(
                Path(source_blueprint_path).expanduser().resolve(strict=False)
            )
        return self._request_result(
            CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION,
            payload,
            timeout_s=self.authoritative_control_timeout_s,
        )

    def author_gameplay_dynamic_scene_entity_target(
        self,
        *,
        source_blueprint_path: str | Path,
        entity_id: str,
        entity_role: str,
        source_observer_ids: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Author a semantic fresh-SceneState dynamic target through Resident.

        Project-backed authoring composes the deterministic Observation Layer Stack
        in memory before the existing Saved Blueprint target mutation. Non-Project
        callers retain the legacy source-only compatibility route.
        """

        source_path = Path(source_blueprint_path).expanduser().resolve(strict=False)
        payload: dict[str, Any] = {
            "source_blueprint_path": str(source_path),
            "entity_id": str(entity_id or ""),
            "entity_role": str(entity_role or ""),
            "source_observer_ids": [
                str(item or "") for item in source_observer_ids
            ],
        }
        if self.koyori_project_manifest_path is not None:
            stack = inspect_project_observation_layer_stack(
                self.koyori_project_manifest_path,
                base_observation_path=source_path,
            )
            payload["observation_layer_paths"] = list(
                stack.get("layer_paths", []) or []
            )
        return self._request_result(
            CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET,
            payload,
            timeout_s=self.authoritative_control_timeout_s,
        )

    def add_gameplay_detection_hard_sample(
        self,
        *,
        frame_buffer: bytes | bytearray | memoryview,
        frame_width: int,
        frame_height: int,
        frame_stride: int,
        pixel_format: str,
        reason: str,
        visual_provenance: Mapping[str, Any],
        selected_detection: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Route one explicit Gameplay correction into the Project training dataset."""

        if self.koyori_project_manifest_path is None:
            raise RuntimeError("KOYORI_PROJECT_CONTEXT_REQUIRED_FOR_GAMEPLAY_HARD_SAMPLE")
        dataset_root = resolve_replay_dataset_from_koyori_project(
            self.koyori_project_manifest_path
        )
        return commit_detached_rgb_hard_sample(
            dataset_root,
            frame_buffer=frame_buffer,
            frame_width=int(frame_width),
            frame_height=int(frame_height),
            frame_stride=int(frame_stride),
            pixel_format=str(pixel_format),
            reason=str(reason or ""),
            visual_provenance=dict(visual_provenance or {}),
            selected_detection=dict(selected_detection or {}),
        )

    def inspect_gameplay_observation_blueprint(
        self,
        *,
        source_blueprint_path: str | Path,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION,
            {
                "source_blueprint_path": str(
                    Path(source_blueprint_path).expanduser().resolve(strict=False)
                )
            },
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def author_gameplay_output_test_variant(
        self,
        *,
        body_blueprint_path: str | Path,
        backend_id: str,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST,
            {
                "body_blueprint_path": str(
                    Path(body_blueprint_path).expanduser().resolve(strict=False)
                ),
                "backend_id": str(backend_id or ""),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def verified_gameplay_skill_binding_status(self) -> dict[str, Any]:
        return self._request_result(
            CONTROL_GAMEPLAY_SKILL_BINDING_STATUS,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def preview_gameplay_target_skills(self, *, target_ref: str = "") -> dict[str, Any]:
        return self._request_result(CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW,
            {"project_manifest_path": str(self.koyori_project_manifest_path or ""), "target_ref": target_ref},
            timeout_s=self.lifecycle_read_timeout_s)

    def invoke_gameplay_target_skill_once(self, *, preview_ref: str, skill_ref: str,
                                          operator_confirmed_real_input: bool = False) -> dict[str, Any]:
        return self._request_result(CONTROL_GAMEPLAY_TARGET_SKILL_INVOKE,
            {"project_manifest_path": str(self.koyori_project_manifest_path or ""),
             "preview_ref": preview_ref, "skill_ref": skill_ref,
             "operator_confirmed_real_input": operator_confirmed_real_input}, timeout_s=40.0)

    def gameplay_target_skill_status(self, *, preview_ref: str) -> dict[str, Any]:
        return self._request_result(CONTROL_GAMEPLAY_TARGET_SKILL_STATUS,
            {"preview_ref": preview_ref}, timeout_s=self.lifecycle_read_timeout_s)

    def cancel_gameplay_target_skill(self, *, preview_ref: str) -> dict[str, Any]:
        return self._request_result(CONTROL_GAMEPLAY_TARGET_SKILL_CANCEL,
            {"preview_ref": preview_ref}, timeout_s=self.terminal_control_timeout_s)

    def verified_gameplay_skill_candidates(self, *, limit: int = 100) -> dict[str, Any]:
        return self._request_result(
            CONTROL_GAMEPLAY_SKILL_CANDIDATES,
            {"limit": max(1, min(1000, int(limit)))},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def verify_gameplay_skill(
        self,
        *,
        body_action_ref: str,
        backend_id: str,
        capability_id: str,
        display_name: str,
        goal_intent: str,
        expected_postcondition: Mapping[str, Any],
        description: str = "",
        required_scene_preconditions: Sequence[Mapping[str, Any]] = (),
        operator_confirmed_real_input: bool = False,
        operator_confirmed_target_preparation: bool = False,
        run_wait_timeout_ms: int = 30_000,
        target_role: str = "",
        bound_target: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_GAMEPLAY_SKILL_VERIFY,
            {
                "body_action_ref": str(body_action_ref or ""),
                "backend_id": str(backend_id or ""),
                "capability_id": str(capability_id or ""),
                "display_name": str(display_name or ""),
                "description": str(description or ""),
                "goal_intent": str(goal_intent or ""),
                "expected_postcondition": dict(expected_postcondition or {}),
                "required_scene_preconditions": [
                    dict(item) for item in required_scene_preconditions
                ],
                "operator_confirmed_real_input": bool(operator_confirmed_real_input),
                "operator_confirmed_target_preparation": bool(
                    operator_confirmed_target_preparation
                ),
                "run_wait_timeout_ms": int(run_wait_timeout_ms),
                "target_role": target_role,
                **({"bound_target": dict(bound_target)} if bound_target is not None else {}),
            },
            timeout_s=max(
                self.authoritative_control_timeout_s,
                float(run_wait_timeout_ms) / 1000.0 + 10.0,
            ),
        )

    def verify_gameplay_teaching_candidate(self, *, blueprint_path, expected_blueprint_sha256,
            expected_target, requested_run_id, operator_confirmed_real_input=False):
        return self._request_result(CONTROL_GAMEPLAY_SKILL_VERIFY, {
            "teaching_blueprint_path": str(Path(blueprint_path).resolve()),
            "expected_blueprint_sha256": str(expected_blueprint_sha256), "expected_target": dict(expected_target),
            "requested_run_id": str(requested_run_id),
            "project_manifest_path": str(self.koyori_project_manifest_path or ""),
            "operator_confirmed_real_input": bool(operator_confirmed_real_input),
        }, timeout_s=140.0)

    def command_application_run(self, *, run_id, command, reason="explicit Gameplay skill practice control"):
        return self._request_result(CONTROL_RUN_COMMAND, {"run_id": str(run_id),
            "command": str(command), "reason": str(reason)}, timeout_s=self.terminal_control_timeout_s)

    def approve_verified_gameplay_skill(
        self,
        *,
        candidate_id: str,
        expected_candidate_hash: str,
        human_notes: str = "",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_GAMEPLAY_SKILL_APPROVE,
            {
                "candidate_id": str(candidate_id or ""),
                "expected_candidate_hash": str(expected_candidate_hash or ""),
                "human_notes": str(human_notes or ""),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def learned_skill_library_snapshot(self, *, limit: int = 256) -> dict[str, Any]:
        return self._request_result(
            CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT, {"limit": limit},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def revoke_learned_skill(
        self, *, capability_id: str, learned_capability_revision: str,
        expected_content_hash: str, expected_library_revision: int,
        human_confirmed: bool, reason: str = "",
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_LEARNED_SKILL_LIBRARY_REVOKE,
            {
                "capability_id": capability_id,
                "learned_capability_revision": learned_capability_revision,
                "expected_content_hash": expected_content_hash,
                "expected_library_revision": expected_library_revision,
                "human_confirmed": human_confirmed, "reason": reason,
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def author_demonstration_realization_draft(
        self,
        *,
        source_capability_candidate_grounding_resolution_id: str,
        target_path: str | Path,
        source_set_hash: str = "",
        project_name: str = "",
        seed_blueprint_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Ask Resident to close DR1/DR2 into one normal Saved Blueprint draft.

        Desktop Shell remains a thin typed control surface: it never sees the
        episode store, selects NodeSpecs, materializes Blueprint objects itself,
        or gains Runtime/Input authority.
        """

        payload: dict[str, Any] = {
            "source_capability_candidate_grounding_resolution_id": str(
                source_capability_candidate_grounding_resolution_id or ""
            ),
            "target_path": str(Path(target_path).expanduser().resolve(strict=False)),
            "source_set_hash": str(source_set_hash or ""),
            "project_name": str(project_name or ""),
        }
        if seed_blueprint_path is not None and str(seed_blueprint_path).strip():
            payload["seed_blueprint_path"] = str(
                Path(seed_blueprint_path).expanduser().resolve(strict=False)
            )
        return self._request_result(
            CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
            payload,
            timeout_s=self.authoritative_control_timeout_s,
        )

    def demonstration_realization_review_status(self) -> dict[str, Any]:
        return self._request_result(
            CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def pending_demonstration_realization_reviews(self) -> dict[str, Any]:
        return self._request_result(
            CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def submit_demonstration_realization_review(
        self,
        *,
        review_id: str,
        decision: str,
        human_notes: str = "",
    ) -> dict[str, Any]:
        normalized = str(decision or "").strip().lower()
        if normalized not in {"approve", "reject"}:
            raise ValueError("KOYORI_DEMONSTRATION_REALIZATION_REVIEW_DECISION_INVALID")
        return self._request_result(
            CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
            {
                "review_id": str(review_id or ""),
                "decision": normalized,
                "human_notes": str(human_notes or ""),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def learning_projection_status(self) -> dict[str, Any]:
        return self._request_result(CONTROL_LEARNING_PROJECTION_STATUS, {})

    def environment_snapshot(self, *, include_capture_policy: bool = False) -> dict[str, Any]:
        """Read the Resident-owned observation/yield state without mutating it."""
        return self._request_result(CONTROL_ENVIRONMENT_SNAPSHOT,
                                    {"include_capture_policy": True} if include_capture_policy else {})

    def observation_source_status(
        self, *, window_target: Mapping[str, Any] | None = None, force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Project Owner configuration, never a claim that capture has succeeded."""
        snapshot = self.environment_snapshot()
        key = json.dumps({k: snapshot.get(k) for k in (
            "source_blueprint_path", "configured_mode", "effective_mode", "configuration_revision",
            "configured_source_identity", "observation_layer_paths",
        )}, sort_keys=True)
        paths = [snapshot.get("source_blueprint_path"), *snapshot.get("observation_layer_paths", [])]
        for path in paths:
            try:
                stat = Path(path or "").stat()
                key += repr((stat.st_mtime_ns, stat.st_size))
            except OSError:
                key += "missing"
        cache = getattr(self, "_observation_source_readback", None)
        if force_refresh or cache is None or cache[0] != key:
            # Compilation and layer composition remain behind the existing Owner.
            inspected = self.environment_snapshot(include_capture_policy=True)
            catalog = self.gameplay_io_catalog()
            self._observation_source_readback = (key, inspected, catalog)
            snapshot = inspected
        else:
            inspected, catalog = cache[1:]
        policy = dict(inspected.get("capture_policy", {}) or {})
        provider = str(policy.get("provider_id", ""))
        descriptor = next((dict(row) for row in catalog.get("capture_providers", [])
                           if row.get("provider_id") == provider), {})
        target = dict(window_target if window_target is not None else self.window_target_status())
        bound = target.get("status") == "BOUND_RESOLVED" and bool(target.get("runtime_lease"))
        kind = str(policy.get("source_kind", ""))
        match = ("BOUND_PRIMARY" if bound and kind == "window_client" and policy.get("target_role") == "primary"
                 else "SCREEN_REGION_TARGET" if bound and kind == "virtual_desktop"
                 else "TARGET_REQUIRED" if policy else "UNKNOWN")
        return {
            **snapshot, "capture_policy": policy,
            "capture_policy_error": str(inspected.get("capture_policy_error", "")),
            "provider_descriptor": descriptor, "target_match": match,
            "window_target": target, "capture_verified_by_configuration": False,
        }

    def apply_observation_source(
        self, *, provider_id: str, source_kind: str,
        expected_configuration_revision: int, expected_window_lease: Mapping[str, Any],
        replace_semantic_configuration: bool = False,
    ) -> dict[str, Any]:
        """Explicit user apply: registered resource authoring → configure → Owner readback."""
        descriptor = next((row for row in self.gameplay_io_catalog().get("capture_providers", [])
                           if row.get("provider_id") == provider_id), None)
        if descriptor is None or source_kind not in descriptor.get("source_kinds", []):
            raise RuntimeError("OBSERVATION_SOURCE_NOT_REGISTERED")
        readiness = descriptor.get("readiness", {})
        if readiness.get("status") == "UNAVAILABLE":
            raise RuntimeError(str(readiness.get("reason") or "OBSERVATION_SOURCE_UNAVAILABLE"))
        if not expected_window_lease:
            raise RuntimeError("OBSERVATION_SOURCE_WINDOW_TARGET_REQUIRED")
        current = self.observation_source_status(force_refresh=True)
        current_path = current.get("source_blueprint_path")
        if not replace_semantic_configuration:
            semantic = bool(current.get("observation_layer_paths"))
            if current_path:
                semantic = semantic or bool(self.inspect_gameplay_observation_blueprint(
                    source_blueprint_path=current_path).get("observer_attached"))
            if semantic:
                raise RuntimeError("OBSERVATION_SEMANTIC_REPLACEMENT_CONFIRMATION_REQUIRED")
        authored = self.author_gameplay_observation_profile(provider_id=provider_id, source_kind=source_kind)
        if not all(authored.get(k) is True for k in ("ok", "standard_validation_ok", "standard_compile_preview_ok")):
            raise RuntimeError("OBSERVATION_SOURCE_AUTHORING_REJECTED")
        path = str(authored["blueprint_path"])
        configured = self.configure_observation(
            source_blueprint_path=path, mode="ON_DEMAND", observation_layer_paths=[],
            expected_configuration_revision=expected_configuration_revision, require_idle=True,
            expected_window_lease=expected_window_lease,
        )
        actual = self.observation_source_status(force_refresh=True)
        policy = actual.get("capture_policy", {})
        matched = (actual.get("configuration_revision") == configured.get("configuration_revision")
                   and actual.get("configured_mode") == "ON_DEMAND"
                   and str(actual.get("source_blueprint_path")) == str(configured.get("source_blueprint_path"))
                   and Path(actual.get("source_blueprint_path") or ".").resolve() == Path(path).resolve()
                   and policy.get("provider_id") == provider_id and policy.get("source_kind") == source_kind)
        return {"ok": bool(matched), "reason": "CONFIGURATION_APPLIED_READBACK_OK" if matched
                else "OBSERVATION_SOURCE_READBACK_MISMATCH", "actual": actual,
                "capture_started": False, "input_authority": False}

    def inspect_saved_resource(self, *, source_blueprint_path: str | Path, role: str) -> dict[str, Any]:
        """Offline standard resource checks; does not require a Project or Resident."""
        from automation_studio.gameplay_io_profiles import GameplayIOProfileService
        from automation_studio.nodes.builtin import default_registry
        from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
        if role == ROLE_OBSERVATION_BLUEPRINT:
            return GameplayIOProfileService(project_root=self.project_root, node_registry=default_registry()).inspect_observation_blueprint(
                source_blueprint_path=source_blueprint_path)
        compile_saved_blueprint_product(source_blueprint_path)
        return {"standard_compile_ok": True, "path": str(Path(source_blueprint_path).resolve()), "input_authority": False}

    def apply_saved_observation(
        self, *, source_blueprint_path: str | Path,
        expected_configuration_revision: int, expected_window_lease: Mapping[str, Any],
        observation_layer_paths: Sequence[str | Path] = (),
    ) -> dict[str, Any]:
        """Explicit full configuration replacement; no Project mutation or capture."""
        self.inspect_gameplay_observation_blueprint(source_blueprint_path=source_blueprint_path)
        configured = self.configure_observation(
            source_blueprint_path=source_blueprint_path, mode="ON_DEMAND",
            observation_layer_paths=observation_layer_paths,
            expected_configuration_revision=expected_configuration_revision,
            expected_window_lease=expected_window_lease, require_idle=True)
        actual = self.observation_source_status(force_refresh=True)
        matched = all(actual.get(key) == configured.get(key) for key in (
            "configuration_revision", "source_blueprint_path", "observation_layer_paths", "configured_mode"))
        return {"ok": matched, "actual": actual, "capture_started": False,
                "reason": "CONFIGURATION_APPLIED_READBACK_OK" if matched else "OBSERVATION_SOURCE_READBACK_MISMATCH"}

    def observe_once(self) -> dict[str, Any]:
        """Ask the existing Resident Host for one bounded read-only observation.

        The local-control transport gets a dedicated observation budget because a
        real ON_DEMAND WGC + approved-model cycle can legitimately outlive the
        ordinary fail-fast shell control timeout. Resident remains the only owner
        of Capture/model materialization and returns only after the exact cycle is
        closed.
        """
        return self._request_result(
            CONTROL_OBSERVE_ONCE,
            {},
            timeout_s=self.observation_control_timeout_s,
        )

    def observe_fresh_once(self) -> dict[str, Any]:
        """Ask the existing Resident observation authority for exactly one fresh SceneState.

        This is distinct from observe_once(): LOW_FREQUENCY observe_once may return
        the already-published latest observation, while authoring Fresh Preview
        requires a new Resident-owned provider cycle. No Capture/Runner/Input
        authority is transferred to the Shell.
        """
        return self._request_result(
            CONTROL_OBSERVE_FRESH_ONCE,
            {},
            timeout_s=self.observation_control_timeout_s,
        )

    def observe_once_with_visual(self) -> dict[str, Any]:
        """Return one exact Resident Observe cycle plus its detached PNG artifact.

        The Resident pairs SceneState and the copied CPU frame inside one existing
        observation session. The Shell receives only artifact metadata/path and no
        Capture/FrameLease ownership or raw pixel payload.
        """
        return self._request_result(
            CONTROL_OBSERVE_ONCE_WITH_VISUAL,
            {},
            timeout_s=self.observation_control_timeout_s,
        )

    def visual_current(self, *, refresh_observation: bool = True) -> dict[str, Any]:
        """Materialize one Resident-owned ephemeral visual artifact for read-only UI preview.

        This delegates to the already-existing CONTROL_VISUAL_CURRENT boundary.
        The Shell receives only the bounded artifact descriptor; it owns no
        Capture provider, FrameLease, RuntimePlan, Runner, or input authority.
        """

        return self._request_result(
            CONTROL_VISUAL_CURRENT,
            {"refresh_observation": bool(refresh_observation)},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def authoritative_visual_subscribe(
        self, *, consumer_id: str, continuous_fps: float | None = None, duration_s: float = 60.0,
        session_duration_s: float | None = None,
    ) -> dict[str, Any]:
        """Enable bounded latest-frame pixel projection for one read-only consumer."""

        payload: dict[str, Any] = {"consumer_id": str(consumer_id or "")}
        if continuous_fps is not None:
            payload.update(continuous_fps=continuous_fps, duration_s=duration_s)
            if session_duration_s is not None:
                payload["session_duration_s"] = session_duration_s
        return self._request_result(
            CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE,
            payload,
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def authoritative_visual_renew(self, *, consumer_id: str, duration_s: float = 120) -> dict[str, Any]:
        return self._request_result(CONTROL_AUTHORITATIVE_VISUAL_SUBSCRIBE,
            {"consumer_id": consumer_id, "renew": True, "duration_s": duration_s},
            timeout_s=self.lifecycle_read_timeout_s)

    def authoritative_visual_snapshot(self) -> dict[str, Any]:
        """Read only the current visual projection/control metadata.

        Raw pixels never cross the JSON control plane; the returned frame may
        carry only an opaque shared-memory payload_ref.
        """

        return self._request_result(
            CONTROL_AUTHORITATIVE_VISUAL_SNAPSHOT,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def authoritative_visual_overlay_snapshot(self) -> dict[str, Any]:
        """Read current accepted SceneState overlay metadata without observing."""

        return self._request_result(
            CONTROL_AUTHORITATIVE_VISUAL_OVERLAY_SNAPSHOT,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def authoritative_visual_demand_snapshot(self) -> dict[str, Any]:
        """Read product-owned visual demand / Resident perception pause state."""

        return self._request_result(
            CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def authoritative_visual_perception_pause(self) -> dict[str, Any]:
        """Request idle Resident perception downshift to ON_DEMAND.

        Product authority rejects this while a canonical active run owns perception.
        """

        return self._request_result(
            CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE,
            {},
            timeout_s=self.authoritative_control_timeout_s,
        )

    def authoritative_visual_perception_resume(self) -> dict[str, Any]:
        """Restore the exact pre-pause Resident observation configuration."""

        return self._request_result(
            CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME,
            {},
            timeout_s=self.authoritative_control_timeout_s,
        )

    def authoritative_visual_unsubscribe(self, *, consumer_id: str) -> dict[str, Any]:
        """Disable one visual consumer without touching capture/Runner lifetime."""

        return self._request_result(
            CONTROL_AUTHORITATIVE_VISUAL_UNSUBSCRIBE,
            {"consumer_id": str(consumer_id or "")},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def candidate_pending_grounding(self, *, source_set_hash: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if str(source_set_hash or "").strip():
            payload["source_set_hash"] = str(source_set_hash).strip()
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
            payload,
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def arm_approved_demonstration_realization_verification(
        self,
        *,
        review_id: str,
        blueprint_root: str | Path | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"review_id": str(review_id)}
        if blueprint_root is not None and str(blueprint_root).strip():
            payload["blueprint_root"] = str(
                Path(blueprint_root).expanduser().resolve(strict=False)
            )
        return self._request_result(
            CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM,
            payload,
            timeout_s=self.authoritative_control_timeout_s,
        )

    def submit_candidate_grounding(
        self,
        *,
        source_set_hash: str,
        source_capability_candidate_admission_assessment_id: str,
        source_capability_candidate_proposal_id: str,
        resolutions: Mapping[str, Any],
        authority_kind: str = "explicit_human_authoring",
        authority_reference: str = "koyori.desktop_shell.hd10c",
        evidence_refs: Sequence[str] = (),
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
            {
                "source_set_hash": str(source_set_hash),
                "source_capability_candidate_admission_assessment_id": str(
                    source_capability_candidate_admission_assessment_id
                ),
                "source_capability_candidate_proposal_id": str(source_capability_candidate_proposal_id),
                "authority_kind": str(authority_kind),
                "authority_reference": str(authority_reference),
                "evidence_refs": [str(item) for item in evidence_refs if str(item).strip()],
                "resolutions": dict(resolutions),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def reset_candidate_authoring(
        self,
        *,
        source_set_hash: str,
        reason: str = "pre_verification_contract_revision",
    ) -> dict[str, Any]:
        """Reset only HD10C/HD10D authoring before any verification run is armed.

        Raw demonstrations, recurrence evidence, HD10A/B candidate identity, and
        historical packet artifacts remain intact.  This is a product recovery
        surface for correcting an authoring contract before executable evidence
        exists; it is not a way to erase verification/admission history.
        """
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_AUTHORING_RESET,
            {
                "source_set_hash": str(source_set_hash),
                "reason": str(reason or "pre_verification_contract_revision"),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def submit_candidate_review(
        self,
        *,
        source_set_hash: str,
        source_capability_candidate_grounding_resolution_id: str,
        reviews: Mapping[str, Any],
        authority_kind: str = "explicit_human_review",
        authority_reference: str = "koyori.desktop_shell.hd10d.review",
        evidence_refs: Sequence[str] = (),
    ) -> dict[str, Any]:
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
            {
                "source_set_hash": str(source_set_hash),
                "source_capability_candidate_grounding_resolution_id": str(
                    source_capability_candidate_grounding_resolution_id
                ),
                "authority_kind": str(authority_kind),
                "authority_reference": str(authority_reference),
                "evidence_refs": [str(item) for item in evidence_refs if str(item).strip()],
                "reviews": dict(reviews),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def arm_candidate_verification(
        self,
        *,
        source_set_hash: str,
        source_capability_candidate_grounding_resolution_id: str,
        blueprint_path: str | Path,
        blueprint_root: str | Path | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "source_set_hash": str(source_set_hash),
            "source_capability_candidate_grounding_resolution_id": str(
                source_capability_candidate_grounding_resolution_id
            ),
            "blueprint_path": str(Path(blueprint_path).expanduser().resolve(strict=False)),
        }
        if blueprint_root is not None and str(blueprint_root).strip():
            payload["blueprint_root"] = str(Path(blueprint_root).expanduser().resolve(strict=False))
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
            payload,
            timeout_s=self.authoritative_control_timeout_s,
        )

    def disarm_candidate_verification(self, *, arm_id: str) -> dict[str, Any]:
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM,
            {"arm_id": str(arm_id)},
            timeout_s=self.authoritative_control_timeout_s,
        )

    def learned_capability_catalog(
        self,
        *,
        semantic_terms: Sequence[str] = (),
        side_effect_policy: str = "",
        max_results: int = 256,
    ) -> dict[str, Any]:
        """Read installed learned capabilities from the existing derived registry.

        This is a C-end discoverability projection only.  The registry remains
        derived from explicit LearnedBehaviorLibrary membership and this method
        has no mutation, promotion or execution authority.
        """

        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_CATALOG,
            {
                "semantic_terms": [str(item) for item in semantic_terms if str(item).strip()],
                "side_effect_policy": str(side_effect_policy or ""),
                "max_results": max(1, min(512, int(max_results))),
            },
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def admission_status(self) -> dict[str, Any]:
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
            {},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def pending_admission(self, *, source_set_hash: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if str(source_set_hash or "").strip():
            payload["source_set_hash"] = str(source_set_hash).strip()
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
            payload,
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def submit_admission(
        self,
        *,
        source_set_hash: str,
        source_hd10d_projection_hash: str,
        source_capability_candidate_verified_evidence_binding_id: str,
        decision: str,
        authority_kind: str = "explicit_human_approval",
        authority_reference: str = "koyori.desktop_shell.hd10e",
        evidence_refs: Sequence[str] = (),
        policy_id: str = "",
        policy_revision_or_hash: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        normalized = str(decision or "").strip().lower()
        if normalized not in {"approve", "reject"}:
            raise ValueError("KOYORI_ADMISSION_DECISION_INVALID")
        return self._request_result(
            CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
            {
                "source_set_hash": str(source_set_hash),
                "source_hd10d_projection_hash": str(source_hd10d_projection_hash),
                "source_capability_candidate_verified_evidence_binding_id": str(
                    source_capability_candidate_verified_evidence_binding_id
                ),
                "decision": normalized,
                "authority_kind": str(authority_kind),
                "authority_reference": str(authority_reference),
                "evidence_refs": [str(item) for item in evidence_refs if str(item).strip()],
                "policy_id": str(policy_id or ""),
                "policy_revision_or_hash": str(policy_revision_or_hash or ""),
                "note": str(note or ""),
            },
            timeout_s=self.authoritative_control_timeout_s,
        )

    def activate_semantic_reuse(
        self,
        *,
        goal_predicate: Mapping[str, Any],
        goal_intent: str,
        composition_family: str,
        side_effect_policy: str,
        goal_ref: str = "",
        root_request_id: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "goal_predicate": dict(goal_predicate),
            "goal_intent": str(goal_intent),
            "composition_family": str(composition_family),
            "side_effect_policy": str(side_effect_policy),
            "root_request_id": str(root_request_id or ""),
        }
        if str(goal_ref or "").strip():
            payload["goal_ref"] = str(goal_ref).strip()
        return self._request_result(CONTROL_COGNITION_SEMANTIC_COMPOSITION, payload)

    def configure_observation(
        self,
        *,
        source_blueprint_path: str | Path,
        mode: str = "ON_DEMAND",
        low_frequency_interval_ms: int | None = None,
        observation_layer_paths: Sequence[str | Path] | None = None,
        expected_configuration_revision: int | None = None,
        require_idle: bool | None = None,
        expected_window_lease: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "mode": str(mode or "ON_DEMAND"),
            "source_blueprint_path": str(
                Path(source_blueprint_path).expanduser().resolve(strict=False)
            ),
        }
        if low_frequency_interval_ms is not None:
            payload["low_frequency_interval_ms"] = int(low_frequency_interval_ms)
        if expected_configuration_revision is not None:
            payload["expected_configuration_revision"] = expected_configuration_revision
        if require_idle is not None:
            payload["require_idle"] = require_idle
        if expected_window_lease is not None:
            payload["expected_window_lease"] = dict(expected_window_lease)
        if observation_layer_paths is not None:
            payload["observation_layer_paths"] = [
                str(Path(item).expanduser().resolve(strict=False))
                for item in observation_layer_paths
            ]
        return self._request_result(
            CONTROL_CONFIGURE_OBSERVATION,
            payload,
            timeout_s=self.observation_control_timeout_s,
        )

    def admit_semantic_reuse(self) -> dict[str, Any]:
        return self._request_result(CONTROL_COGNITION_SEMANTIC_COMPOSITION_ADMIT, {})

    def evaluate_cognition_belief(
        self,
        *,
        hypotheses: Sequence[Mapping[str, Any]],
        scout_questions: Sequence[Mapping[str, Any]] = (),
        elapsed_ms: int = 0,
        commit_threshold: float = 0.85,
        inference_threshold: float = 0.70,
        hedge_goal_predicate: Mapping[str, Any] | None = None,
        observer_ids: Sequence[str] | None = None,
        goal_intent: str = "",
        composition_family: str = "verified_atomic_side_effect",
        side_effect_policy: str = "SEND_INPUT",
        permitted_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Read-only belief update and information-gain scouting evaluation over Resident fresh scene."""
        payload: dict[str, Any] = {
            "hypotheses": [dict(h) for h in hypotheses],
            "scout_questions": [dict(q) for q in scout_questions],
            "elapsed_ms": int(elapsed_ms),
            "commit_threshold": float(commit_threshold),
            "inference_threshold": float(inference_threshold),
            "composition_family": str(composition_family),
            "side_effect_policy": str(side_effect_policy),
        }
        if hedge_goal_predicate is not None:
            payload["hedge_goal_predicate"] = dict(hedge_goal_predicate)
        if observer_ids is not None:
            payload["observer_ids"] = [str(item) for item in observer_ids]
        if goal_intent:
            payload["goal_intent"] = str(goal_intent)
        if permitted_ids is not None:
            payload["permitted_ids"] = [str(item) for item in permitted_ids]
        return self._request_result(
            CONTROL_COGNITION_BELIEF_EVALUATE,
            payload,
            timeout_s=self.observation_control_timeout_s,
        )

    def active_run_ids(self) -> tuple[str, ...]:
        summary = self._request_result(CONTROL_HEALTH_SUMMARY, {})
        return tuple(summary["canonical_safety"]["active_run_ids"])

    def run_snapshot(self, *, run_id: str, summary_only: bool = False) -> dict[str, Any]:
        """Read one canonical run projection; never changes execution state."""
        return self._request_result(
            CONTROL_RUN_SNAPSHOT,
            {"run_id": str(run_id or ""), **({"summary_only": True} if summary_only else {})},
            timeout_s=self.lifecycle_read_timeout_s,
        )

    def completed_run_summaries(self) -> list[dict[str, Any]]:
        return self._request_result(
            CONTROL_COMPLETED_RUN_SUMMARIES, {}, timeout_s=self.lifecycle_read_timeout_s,
        )["runs"]

    def prepare_saved_run_review(self, *, run_id: str, capability_id: str) -> dict[str, Any]:
        return self._request_result(
            CONTROL_AUTHORED_SKILL_PROPOSE, {"run_ref": run_id, "capability_id": capability_id},
            timeout_s=self.authoritative_control_timeout_s,
        )

    def approve_saved_run_review(self, **review: Any) -> dict[str, Any]:
        return self._request_result(
            CONTROL_AUTHORED_SKILL_APPROVE, review, timeout_s=self.authoritative_control_timeout_s,
        )

    def submit_saved_blueprint(
        self,
        *,
        project_path: str | Path,
        approved_real_input: bool = False,
        request_id: str = "",
        resumed_from_run_id: str = "",
    ) -> dict[str, Any]:
        run: dict[str, Any] = {
            "source_surface": "koyori_desktop_shell",
            "requested_run_id": f"koyori-shell-{uuid.uuid4().hex[:16]}",
        }
        if approved_real_input:
            # UI expresses one explicit user request for live execution.  The
            # canonical application service resolves the Saved Blueprint's formal
            # input policy family (bounded / supervised / exact-one atomic
            # compatibility) and remains the only mode-selection authority.
            run.update(
                {
                    "execution_mode": "live_auto",
                    "operator_confirmed_real_input": True,
                    "operator_confirmed_target_preparation": True,
                    "emergency_stop_armed": True,
                    "human_takeover_priority": True,
                }
            )
        return self._request_result(
            CONTROL_SUBMIT_SAVED_BLUEPRINT,
            {
                "project_path": str(Path(project_path).expanduser().resolve(strict=False)),
                **({"resumed_from_run_id": resumed_from_run_id} if resumed_from_run_id else {}),
                "request_id": str(request_id or ""),
                "run": run,
            },
        )

    @staticmethod
    def build_hd10c_grounding_template(
        *,
        candidate: Mapping[str, Any],
        capability_id: str,
        intent_family: str,
        environment_contract_id: str,
        learning_scope_id: str,
        composition_family: str,
        scene_path: str,
        before_expected: Any,
        after_expected: Any,
        side_effect_policy: str,
    ) -> dict[str, Any]:
        """Build a human-reviewable HD10C payload body from explicit UI fields only."""
        policy = str(side_effect_policy or "").strip() or "SEND_INPUT"
        affordance = "bounded_ui_action" if policy == "SEND_INPUT" else "bounded_observation"
        intent = str(intent_family or "").strip()
        learning_scope = str(learning_scope_id or "").strip()
        applicability = {
            "environment_contract_id": str(environment_contract_id or "").strip(),
            "composition_family": str(composition_family or "").strip(),
            "allowed_goal_intents": [intent] if intent else [],
            "allowed_side_effect_policies": [policy],
            "action_affordance": {"kind": affordance},
        }
        # learning_scope_id is deliberately optional in the semantic applicability
        # contract.  Omitting it keeps restart-safe fresh Goal contexts from being
        # accidentally pinned to one historical Goal-derived scope.  The HD10C
        # normalizer rejects empty strings when a key is present, so never serialize
        # an empty optional key.
        if learning_scope:
            applicability["learning_scope_id"] = learning_scope
        return {
            "stable_capability_identity_assignment": {"capability_id": str(capability_id or "").strip()},
            "intent_family_and_signature_grounding": {
                "intent_family": intent,
                "intent_signature": {
                    "goal_intent": intent,
                    "environment_contract_id": str(environment_contract_id or "").strip(),
                },
            },
            # Learned capabilities are composed through the normal SC4 linear-exec
            # envelope.  Canonical Blueprint interface slots must bind to real
            # internal endpoints, so the default grounding must itself be
            # authorable through Blueprint Studio and reusable after restart.
            "typed_input_contract_grounding": {
                "ports": [{
                    "port_id": "start",
                    "direction": "input",
                    "edge_kind": "exec",
                    "port_type": "exec",
                    "required": True,
                    "multiple": False,
                }]
            },
            "typed_output_contract_grounding": {
                "ports": [{
                    "port_id": "completed",
                    "direction": "output",
                    "edge_kind": "exec",
                    "port_type": "exec",
                    "required": False,
                    "multiple": False,
                }]
            },
            "canonical_precondition_semantic_mapping": {
                "source_state_predicate_proposal_id": str(
                    candidate.get("candidate_precondition_state_predicate_proposal_id", "") or ""
                ),
                "predicate": {
                    "scene_path": str(scene_path or "").strip(),
                    "operator": "eq",
                    "expected": before_expected,
                    "require_fresh": True,
                },
            },
            "canonical_effect_semantic_mapping": {
                "source_state_predicate_proposal_id": str(
                    candidate.get("candidate_post_effect_state_predicate_proposal_id", "") or ""
                ),
                "effect": {
                    "kind": "verified_scene_state_transition",
                    "scene_path": str(scene_path or "").strip(),
                    "operator": "eq",
                    "expected": after_expected,
                },
            },
            "applicability_contract_grounding": {"applicability": applicability},
            "verification_contract_grounding": {
                "verification": {
                    "scene_path": str(scene_path or "").strip(),
                    "operator": "eq",
                    "expected": after_expected,
                    "require_fresh": True,
                    "settle_seconds": 0.05,
                }
            },
            "side_effect_policy_grounding": {"side_effect_policy": policy},
        }

    @staticmethod
    def build_hd10d_review_template(candidate: Mapping[str, Any]) -> dict[str, Any]:
        """Build only the existing explicit human HD10D review requirements."""
        signature = str(candidate.get("semantic_precondition_effect_signature_hash", "") or "").strip()
        if not signature:
            raise ValueError("KOYORI_HD10D_SIGNATURE_REQUIRED")
        reviews: dict[str, Any] = {
            "capability_boundary_verification": {
                "semantic_precondition_effect_signature_hash": signature,
                "decision": "verified_semantic_boundary",
                "reviewed_behavior_variant_count": int(candidate.get("behavior_correspondence_variant_count", 0) or 0),
                "action_count_used_for_boundary": False,
                "canonical_behavior_variant_selected": False,
                "counterevidence_preserved": True,
                "source_identity_ambiguity_preserved": True,
            },
            "capability_granularity_verification": {
                "semantic_precondition_effect_signature_hash": signature,
                "decision": "verified_semantic_granularity",
                "granularity_basis": "semantic_precondition_effect_signature",
                "action_count_based": False,
            },
        }
        if bool(candidate.get("source_identity_ambiguity_present", False)):
            reviews["source_identity_ambiguity_resolution_or_admission_policy_handling"] = {
                "source_identity_ambiguity_present": True,
                "disposition": "policy_handled_bounded_ambiguity",
                "source_identity_ambiguity_preserved": True,
                "resolved_source_subjects": [],
            }
        if bool(candidate.get("counterevidence_present", False)):
            reviews["counterevidence_review_or_admission_policy_handling"] = {
                "counterevidence_present": True,
                "disposition": "reviewed_accept_with_known_counterevidence",
                "counterevidence_preserved": True,
            }
        return reviews

    def graduation_pipeline_snapshot(self) -> dict[str, Any]:
        """Read-only aggregate for the detachable test shell; failures stay explicit per facet."""
        facets: dict[str, Any] = {}
        calls = (
            ("learning_projection", self.learning_projection_status),
            ("grounding_reviews", lambda: self.grounding_review_pending(limit=20)),
            ("candidate_status", self.learned_candidate_status),
            ("candidate_pending", self.candidate_pending_grounding),
            ("admission_status", self.admission_status),
            ("admission_pending", self.pending_admission),
        )
        for name, callback in calls:
            try:
                facets[name] = {"ok": True, "result": callback()}
            except Exception as exc:
                facets[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {
            "schema": "koyori_human_demonstration_control_snapshot_v0_1",
            "facets": facets,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "capture_authority": False,
            "direct_input_authority": False,
            "registry_mutation_authority": False,
        }

    def learning_workflow_projection(self) -> dict[str, Any]:
        """Derive LWX1 from existing read-only Resident typed controls only.

        The controller does not persist workflow state and does not infer completion
        from count deltas.  Each facet remains independently readable/failable; the
        pure projector consumes only the facts that were actually returned.
        """

        facets = collect_learning_workflow_facets(
            learning_projection_reader=self.learning_projection_status,
            grounding_reviews_reader=lambda: self.grounding_review_pending(limit=20),
            candidate_status_reader=self.learned_candidate_status,
            candidate_pending_reader=self.candidate_pending_grounding,
            realization_reviews_reader=self.demonstration_realization_review_status,
            admission_status_reader=self.admission_status,
            admission_pending_reader=self.pending_admission,
            ambient_realization_reader=self.ambient_realization_candidates,
        )
        return build_learning_workflow_projection(facets)

    def prepare_learning_workflow_mechanical_step(
        self,
        *,
        workflow_subject_id: str,
    ) -> dict[str, Any]:
        """Execute one LWX-projected mechanical step with no automatic retry.

        LWX5 treats a transport timeout/connection loss as an ambiguous reply, not
        as proof that the durable mutation failed.  In that case the exact subject
        is re-read for a bounded interval and the already-requested mutation is
        considered committed only when the expected durable lineage is visible.
        The original mutation is never re-submitted automatically.
        """

        before_projection = self.learning_workflow_projection()
        plan = build_learning_workflow_mechanical_plan(
            before_projection,
            workflow_subject_id=str(workflow_subject_id or ""),
            project_root=self.project_root,
        )
        steps = list(plan.get("steps", []) or [])
        before_subject = exact_workflow_subject(before_projection, workflow_subject_id)
        if not steps:
            return {
                "schema": "koyori_learning_workflow_mechanical_preparation_result_v0_2",
                "workflow_subject_id": str(workflow_subject_id or ""),
                "prepared": False,
                "reason": "NO_MECHANICAL_STEP_REQUIRED",
                "outcome_clarity": "NO_MUTATION_REQUIRED",
                "transport_reply_received": True,
                "durable_commit_confirmed": False,
                "recovered_from_durable_truth": False,
                "automatic_retry_performed": False,
                "safe_to_repeat_now": False,
                "plan": plan,
                "executed_step": {},
                "before_subject": before_subject,
                "after_subject": before_subject,
                "workflow_truth_store_created": False,
                "human_authority_crossed": False,
                "real_input_submitted": False,
                "admission_submitted": False,
            }
        if len(steps) != 1 or not isinstance(steps[0], Mapping):
            raise LearningWorkflowOrchestrationError(
                "LWX4_ONE_FRESH_MECHANICAL_STEP_PER_PREPARATION_REQUIRED"
            )

        step = dict(steps[0])
        step_id = str(step.get("step_id", "") or "")

        def submit_once() -> dict[str, Any]:
            if step_id == STEP_MATERIALIZE_NORMAL_BLUEPRINT_DRAFT:
                target_path = Path(str(step.get("target_path", "") or "")).expanduser().resolve(strict=False)
                if target_path.exists():
                    raise LearningWorkflowOrchestrationError(
                        "LWX4_DETERMINISTIC_DRAFT_TARGET_ALREADY_EXISTS_WITHOUT_PROJECTED_REVIEW"
                    )
                return self.author_demonstration_realization_draft(
                    source_set_hash=str(step.get("source_set_hash", "") or ""),
                    source_capability_candidate_grounding_resolution_id=str(
                        step.get("resolution_id", "") or ""
                    ),
                    target_path=target_path,
                )
            if step_id == STEP_ARM_EXISTING_HD12B_VERIFICATION:
                return self.arm_approved_demonstration_realization_verification(
                    review_id=str(step.get("review_id", "") or ""),
                    blueprint_root=self.project_root,
                )
            raise LearningWorkflowOrchestrationError(
                "LWX4_UNKNOWN_MECHANICAL_STEP_FAIL_CLOSED:" + step_id
            )

        mutation_result: dict[str, Any] = {}
        transport_error = ""
        transport_reply_received = True
        try:
            mutation_result = dict(submit_once() or {})
        except Exception as exc:
            if not is_ambiguous_learning_mutation_exception(exc):
                raise
            transport_reply_received = False
            transport_error = f"{type(exc).__name__}: {exc}"

        deadline = time.monotonic() + self.mutation_reconcile_timeout_s
        last_after_subject: dict[str, Any] = before_subject
        last_reconcile_error = ""
        while True:
            try:
                after_projection = self.learning_workflow_projection()
                after_subject = exact_workflow_subject(after_projection, workflow_subject_id)
                last_after_subject = after_subject
                verdict = verify_mechanical_mutation_commit(
                    before_subject=before_subject,
                    after_subject=after_subject,
                    step_id=step_id,
                )
                if bool(verdict.get("committed", False)):
                    return {
                        "schema": "koyori_learning_workflow_mechanical_preparation_result_v0_2",
                        "workflow_subject_id": str(workflow_subject_id or ""),
                        "prepared": True,
                        "reason": (
                            "MECHANICAL_STEP_PREPARED"
                            if transport_reply_received
                            else "MECHANICAL_STEP_COMMIT_RECOVERED_FROM_DURABLE_TRUTH"
                        ),
                        "outcome_clarity": (
                            "COMMITTED_REPLY_CONFIRMED"
                            if transport_reply_received
                            else "COMMITTED_DURABLE_RECOVERY"
                        ),
                        "transport_reply_received": transport_reply_received,
                        "transport_error": transport_error,
                        "durable_commit_confirmed": True,
                        "durable_commit_verdict": verdict,
                        "recovered_from_durable_truth": not transport_reply_received,
                        "automatic_retry_performed": False,
                        "safe_to_repeat_now": False,
                        "plan": plan,
                        "executed_step": step,
                        "mutation_result": mutation_result,
                        "before_subject": before_subject,
                        "after_subject": after_subject,
                        "workflow_truth_store_created": False,
                        "human_authority_crossed": False,
                        "real_input_submitted": False,
                        "admission_submitted": False,
                    }
                last_reconcile_error = str(verdict.get("reason", "") or "")
            except Exception as reconcile_exc:
                last_reconcile_error = f"{type(reconcile_exc).__name__}: {reconcile_exc}"

            if transport_reply_received:
                # A normal mutation reply must be immediately backed by durable
                # advancement; otherwise preserve the LWX4 fail-closed invariant.
                raise LearningWorkflowOrchestrationError(
                    "LWX5_REPLY_RECEIVED_BUT_DURABLE_WORKFLOW_DID_NOT_ADVANCE:"
                    + last_reconcile_error
                )
            if time.monotonic() >= deadline:
                break
            time.sleep(self.mutation_reconcile_poll_s)

        return {
            "schema": "koyori_learning_workflow_mechanical_preparation_result_v0_2",
            "workflow_subject_id": str(workflow_subject_id or ""),
            "prepared": False,
            "reason": "MUTATION_OUTCOME_UNCLEAR_AFTER_TRANSPORT_FAILURE",
            "outcome_clarity": "OUTCOME_UNCLEAR",
            "transport_reply_received": False,
            "transport_error": transport_error,
            "durable_commit_confirmed": False,
            "durable_commit_verdict": {
                "committed": False,
                "reason": last_reconcile_error or "DURABLE_ADVANCE_NOT_OBSERVED",
                "step_id": step_id,
            },
            "recovered_from_durable_truth": False,
            "automatic_retry_performed": False,
            "safe_to_repeat_now": False,
            "plan": plan,
            "executed_step": step,
            "mutation_result": {},
            "before_subject": before_subject,
            "after_subject": last_after_subject,
            "workflow_truth_store_created": False,
            "human_authority_crossed": False,
            "real_input_submitted": False,
            "admission_submitted": False,
        }

    @staticmethod
    def manual_learning_ui_state(status: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(status or {})
        armed = bool(payload.get("armed", False))
        mode = str(payload.get("mode", "") or "")
        state = str(payload.get("state", "") or "")
        session_id = str(payload.get("session_id", "") or "")

        provenance = payload.get("provenance", {})
        if not isinstance(provenance, Mapping):
            provenance = {}
        target = provenance.get("target_window_identity", {})
        if not isinstance(target, Mapping):
            target = {}
        target_hwnd = int(target.get("hwnd", 0) or 0)

        eligibility = payload.get("eligibility", {})
        if not isinstance(eligibility, Mapping):
            eligibility = {}
        eligibility_reason = str(eligibility.get("reason", "") or "")
        target_foreground_match = bool(eligibility.get("target_foreground_match", False))
        evidence_acceptance_allowed = bool(eligibility.get("evidence_acceptance_allowed", False))

        orchestration = payload.get("orchestration", {})
        if not isinstance(orchestration, Mapping):
            orchestration = {}
        recording = orchestration.get("human_demonstration_recording", {})
        if not isinstance(recording, Mapping):
            recording = {}
        recording_owned = bool(orchestration.get("manual_recording_owned", False))
        recording_active = bool(recording.get("active", False))
        input_event_count = int(recording.get("input_event_count", 0) or 0)
        scene_anchor_count = int(recording.get("scene_anchor_count", 0) or 0)

        if not armed:
            phase = "STOPPED"
            display = "未开始 · 当前没有手动学习 session"
        elif recording_owned and recording_active:
            phase = "RECORDING"
            display = f"正在录制 · 已记录输入 {input_event_count} · Scene anchors {scene_anchor_count}"
        elif evidence_acceptance_allowed and target_foreground_match:
            phase = "ARMED_ACTIVE"
            display = "已武装 · 目标已在前台，Resident 正在准备/启动演示记录"
        else:
            phase = "ARMED_PAUSED"
            reason = eligibility_reason or "WAITING_FOR_EXACT_TARGET_FOREGROUND"
            display = f"已武装 · 等待目标窗口前台 · {reason}"

        return {
            "armed": armed,
            "mode": mode,
            "state": state or phase,
            "phase": phase,
            "session_id": session_id,
            "target_hwnd": target_hwnd,
            "eligibility_reason": eligibility_reason,
            "target_foreground_match": target_foreground_match,
            "evidence_acceptance_allowed": evidence_acceptance_allowed,
            "recording_owned": recording_owned,
            "recording_active": recording_active,
            "input_event_count": input_event_count,
            "scene_anchor_count": scene_anchor_count,
            "display": display,
        }

    @staticmethod
    def ambient_learning_ui_state(status: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(status or {})
        armed = bool(payload.get("armed", False))
        mode = str(payload.get("mode", "") or "")
        state = str(payload.get("state", "") or "")
        session_id = str(payload.get("session_id", "") or "")

        eligibility = payload.get("eligibility", {})
        if not isinstance(eligibility, Mapping):
            eligibility = {}
        eligibility_reason = str(eligibility.get("reason", "") or "")
        evidence_acceptance_allowed = bool(eligibility.get("evidence_acceptance_allowed", False))
        foreground_process_executable = str(eligibility.get("foreground_process_executable", "") or "")
        user_idle_ms_raw = eligibility.get("user_idle_ms")
        user_idle_ms = None if user_idle_ms_raw is None else int(user_idle_ms_raw or 0)
        application_scope_allowed = bool(eligibility.get("application_scope_allowed", False))

        provenance = payload.get("provenance", {})
        if not isinstance(provenance, Mapping):
            provenance = {}
        policy = provenance.get("policy", {})
        if not isinstance(policy, Mapping):
            policy = {}
        idle_threshold_ms = int(policy.get("ambient_idle_threshold_ms", 0) or 0)
        allowed_apps = [str(item) for item in list(policy.get("allowed_process_executables", []) or [])]
        excluded_apps = [str(item) for item in list(policy.get("excluded_process_executables", []) or [])]
        excluded_tags = [str(item) for item in list(policy.get("excluded_scope_tags", []) or [])]

        orchestration = payload.get("orchestration", {})
        if not isinstance(orchestration, Mapping):
            orchestration = {}
        ambient_sample_count = int(orchestration.get("ambient_sample_count", 0) or 0)
        orchestration_reason = str(orchestration.get("last_reason", "") or "")
        second_capture_producer = bool(orchestration.get("second_capture_producer", False))
        input_dispatch_authority = bool(orchestration.get("input_dispatch_authority", False))
        runner_authority = bool(orchestration.get("runner_authority", False))

        consolidation = payload.get("ambient_consolidation", {})
        if not isinstance(consolidation, Mapping):
            consolidation = {}
        stable_pattern_count = int(consolidation.get("stable_pattern_count", 0) or 0)
        grounding_review_submitted_pattern_count = int(
            consolidation.get("grounding_review_submitted_pattern_count", 0) or 0
        )

        if not armed:
            phase = "STOPPED"
            display = "未开始 · 当前没有只读自动环境观察 session"
        elif mode != "autonomous_ambient":
            phase = "OCCUPIED_BY_OTHER_LEARNING_MODE"
            display = f"当前学习通道由 {mode or 'other'} 占用 · Ambient Learning 未启动"
        elif evidence_acceptance_allowed and state == "ACTIVE":
            phase = "ACTIVE"
            app_name = Path(foreground_process_executable).name or foreground_process_executable or "unknown-app"
            idle_text = "unknown" if user_idle_ms is None else f"{user_idle_ms // 1000}s"
            display = f"只读观察 ACTIVE · {app_name} · idle={idle_text} · samples={ambient_sample_count}"
        else:
            phase = "ARMED_PAUSED"
            display = f"已武装但暂停 · {eligibility_reason or 'AMBIENT_WAITING_FOR_ELIGIBILITY'}"

        return {
            "surface_kind": "ambient",
            "armed": armed,
            "mode": mode,
            "state": state or phase,
            "phase": phase,
            "session_id": session_id,
            "target_hwnd": 0,
            "eligibility_reason": eligibility_reason,
            "evidence_acceptance_allowed": evidence_acceptance_allowed,
            "foreground_process_executable": foreground_process_executable,
            "user_idle_ms": user_idle_ms,
            "application_scope_allowed": application_scope_allowed,
            "idle_threshold_ms": idle_threshold_ms,
            "allowed_process_executables": allowed_apps,
            "excluded_process_executables": excluded_apps,
            "excluded_scope_tags": excluded_tags,
            "ambient_sample_count": ambient_sample_count,
            "orchestration_reason": orchestration_reason,
            "stable_pattern_count": stable_pattern_count,
            "grounding_review_submitted_pattern_count": grounding_review_submitted_pattern_count,
            "second_capture_producer": second_capture_producer,
            "input_dispatch_authority": input_dispatch_authority,
            "runner_authority": runner_authority,
            "recording_active": False,
            "display": display,
        }

    def learning_status_for_ui(self, *, refresh: bool = True) -> dict[str, Any]:
        status = self.learning_status(refresh=refresh)
        if str(status.get("mode", "") or "") == "autonomous_ambient":
            return self.ambient_learning_ui_state(status)
        result = self.manual_learning_ui_state(status)
        result["surface_kind"] = "manual"
        return result

    def begin_ambient_learning(
        self,
        *,
        session_id: str,
        allowed_process_executables: Sequence[str],
        idle_threshold_ms: int,
        excluded_process_executables: Sequence[str] = (),
        excluded_scope_tags: Sequence[str] = (),
    ) -> dict[str, Any]:
        allowed = [str(item).strip() for item in allowed_process_executables if str(item).strip()]
        excluded = [str(item).strip() for item in excluded_process_executables if str(item).strip()]
        tags = [str(item).strip() for item in excluded_scope_tags if str(item).strip()]
        if not allowed:
            raise ValueError("KOYORI_AMBIENT_LEARNING_ALLOWLIST_REQUIRED")
        threshold = int(idle_threshold_ms)
        if threshold < 60_000 or threshold > 24 * 60 * 60 * 1000:
            raise ValueError("KOYORI_AMBIENT_LEARNING_IDLE_THRESHOLD_OUT_OF_RANGE")
        result = self._request_result(
            CONTROL_LEARNING_AMBIENT_BEGIN,
            {
                "session_id": str(session_id),
                "allowed_process_executables": allowed,
                "excluded_process_executables": excluded,
                "excluded_scope_tags": tags,
                "idle_threshold_ms": threshold,
                "purpose": "product_learning",
                "policy_id": "learning.ambient.default",
            },
        )
        if not bool(result.get("armed", False)):
            raise RuntimeError(f"KOYORI_AMBIENT_LEARNING_ARM_NOT_CONFIRMED:{result!r}")
        return result

    def begin_manual_learning(
        self,
        *,
        session_id: str,
        target: Mapping[str, Any],
        demonstration_intent: str = "",
    ) -> dict[str, Any]:
        hwnd = int(target.get("hwnd", 0) or 0)
        if hwnd <= 0:
            raise ValueError("KOYORI_MANUAL_LEARNING_TARGET_HWND_REQUIRED")
        result = self._request_result(
            CONTROL_LEARNING_MANUAL_BEGIN,
            {
                "session_id": str(session_id),
                "target_hwnd": hwnd,
                "target_process_id": max(0, int(target.get("process_id", 0) or 0)),
                "target_process_executable": str(target.get("process_executable", "") or ""),
                "window_binding_ref": str(target.get("window_binding_ref", "") or ""),
                "demonstration_intent": str(demonstration_intent or ""),
                "purpose": "product_learning",
                "policy_id": "learning.manual.default",
            },
        )
        if not bool(result.get("armed", False)):
            raise RuntimeError(f"KOYORI_MANUAL_LEARNING_ARM_NOT_CONFIRMED:{result!r}")
        return result

    def stop_learning(self, *, reason: str = "desktop_shell_explicit_stop") -> dict[str, Any]:
        return self._request_result(
            CONTROL_LEARNING_STOP,
            {"reason": str(reason)},
            timeout_s=self.terminal_control_timeout_s,
        )

    def complete_manual_learning_foreground_safe(self) -> dict[str, Any]:
        """Commit an active manual demonstration while its exact target is still foreground.

        The desktop shell is expected to invoke this from a system-wide hotkey,
        so focus never moves back to the shell. Resident LS1/LS2 remains the
        authority for exact-target eligibility and HD2 commit/abort semantics.
        """

        status = self.learning_status(refresh=True)
        if not bool(status.get("armed", False)):
            raise RuntimeError("KOYORI_MANUAL_LEARNING_NOT_ARMED")
        if str(status.get("mode", "") or "") != "manual_supervised":
            raise RuntimeError("KOYORI_MANUAL_LEARNING_MODE_REQUIRED")
        eligibility = status.get("eligibility", {})
        if not isinstance(eligibility, Mapping):
            eligibility = {}
        if not bool(eligibility.get("target_foreground_match", False)) or not bool(
            eligibility.get("evidence_acceptance_allowed", False)
        ):
            raise RuntimeError(
                "KOYORI_MANUAL_LEARNING_TARGET_NOT_FOREGROUND:"
                + str(eligibility.get("reason", "") or "")
            )
        orchestration = status.get("orchestration", {})
        if not isinstance(orchestration, Mapping):
            orchestration = {}
        recording = orchestration.get("human_demonstration_recording", {})
        if not isinstance(recording, Mapping):
            recording = {}
        if not bool(orchestration.get("manual_recording_owned", False)) or not bool(recording.get("active", False)):
            raise RuntimeError("KOYORI_MANUAL_RECORDING_NOT_ACTIVE")

        result = self.stop_learning(reason="desktop_shell_foreground_hotkey_complete")
        stop = result.get("orchestration_stop", {})
        if not isinstance(stop, Mapping):
            stop = {}
        terminal = str(stop.get("manual_recording_terminal_action", "") or "")
        if terminal != "committed":
            raise RuntimeError(f"KOYORI_MANUAL_LEARNING_NOT_COMMITTED:{terminal or 'unknown'}")
        return result

    def collect_home_status(self, *, auxiliary_hwnd: int = 0, registered_pid: int = 0) -> dict[str, Any]:
        """Detached presentation reads, called by the single-flight Qt worker.

        No capture/run/authorization is requested. Registering this existing Home
        HWND retains the original auxiliary-surface exclusion, once per process.
        """
        key = str(self.koyori_project_manifest_path or "")
        snapshot = self.status()
        bundle = {"project_key": key, "status": snapshot, "learning": {}, "foreground": {},
            "window_target": {}, "observation": {}, "navigation": {}, "safety": {}, "errors": {}, "registered_pid": registered_pid}
        if not snapshot.connected:
            return bundle
        def read(name, call):
            try:
                return call()
            except Exception as exc:
                bundle["errors"][name] = type(exc).__name__
                return {}
        if auxiliary_hwnd and registered_pid != snapshot.process_id:
            read("auxiliary_registration", lambda: self.register_auxiliary_surface(
                surface_id="koyori.desktop_shell.main", hwnd=auxiliary_hwnd, process_id=os.getpid(), role="desktop_shell"))
            if "auxiliary_registration" not in bundle["errors"]:
                bundle["registered_pid"] = snapshot.process_id
        bundle["safety"] = read("safety", self.safety_recovery_status)
        bundle["learning"] = read("learning", lambda: self.learning_status_for_ui(refresh=False))
        bundle["foreground"] = read("foreground", lambda: self.foreground_context(refresh=True))
        bundle["window_target"] = read("window_target", self.window_target_status)
        bundle["observation"] = read("observation", lambda: self.observation_source_status(window_target=bundle["window_target"]))
        from automation_studio.desktop_shell_navigation_request import consume_learning_review_navigation_request
        bundle["navigation"] = read("navigation", lambda: consume_learning_review_navigation_request(state_dir=self.state_dir))
        return bundle

    def status(self) -> KoyoriDesktopStatus:
        status = _read_mapping(self.status_path)
        owner = _read_mapping(self.lock_owner_path)
        process_state = str(status.get("process_state", "OFFLINE") or "OFFLINE")
        process_id = int(status.get("process_id", 0) or 0)
        started_at_ms = int(status.get("started_at_ms", 0) or 0)
        updated_at_ms = int(status.get("updated_at_ms", 0) or 0)
        identities_match = bool(
            process_state == PROCESS_RUNNING
            and process_id > 0
            and process_id == int(owner.get("process_id", -1) or -1)
            and started_at_ms > 0
            and started_at_ms == int(owner.get("started_at_ms", -1) or -1)
        )
        connected = bool(identities_match and self._control_connected())
        # A response for a previous process must never paint the replacement online.
        latest = _read_mapping(self.status_path)
        latest_owner = _read_mapping(self.lock_owner_path)
        if (latest.get("process_id"), latest.get("started_at_ms"), latest_owner.get("process_id"), latest_owner.get("started_at_ms")) != (
            status.get("process_id"), status.get("started_at_ms"), owner.get("process_id"), owner.get("started_at_ms")):
            identities_match = connected = False
        process_alive = True if connected else _process_identity_alive(process_id, started_at_ms)
        owner_pid = int(owner.get("process_id", 0) or 0)
        owner_alive = (_process_identity_alive(owner_pid, int(owner.get("started_at_ms", 0) or 0))
            if not connected and owner_pid > 0 and owner_pid != process_id else process_alive)
        # Missing/stale status must not offer a second start while the lock owner
        # is still present. Unknown OS access also cannot prove it is safe to start.
        if not connected and owner_pid > 0 and owner_alive is not False:
            process_alive = owner_alive

        learning = status.get("learning_orchestration", {})
        if not isinstance(learning, Mapping):
            learning = {}
        learning_session = learning.get("learning_session", {})
        if not isinstance(learning_session, Mapping):
            learning_session = {}
        provenance = learning_session.get("provenance", {})
        if not isinstance(provenance, Mapping):
            provenance = {}
        target_identity = provenance.get("target_window_identity", {})
        if not isinstance(target_identity, Mapping):
            target_identity = {}

        host = status.get("host", {})
        if not isinstance(host, Mapping):
            host = {}
        context = status.get("context", {})
        if not isinstance(context, Mapping):
            context = {}

        learning_state = str(learning_session.get("state", "") or "")
        learning_mode = str(learning_session.get("mode", "") or "")
        learning_session_id = str(learning_session.get("session_id", "") or "")
        learning_target_hwnd = int(target_identity.get("hwnd", 0) or 0)
        observation_state = str(
            context.get("observation_mode", "")
            or context.get("mode", "")
            or host.get("observation_mode", "")
            or ("ACTIVE" if connected else "OFFLINE")
        )
        last_error = _first_error(learning, host, context)
        age_ms = max(0, int(time.time() * 1000) - updated_at_ms) if updated_at_ms else 0

        control_state = "RESPONSIVE" if connected else "UNAVAILABLE"
        if not connected and process_state == PROCESS_RUNNING:
            if not identities_match:
                process_state = "IDENTITY_MISMATCH"
            elif process_alive is False:
                process_state = "STOPPED"
            else:
                process_state = "CONTROL_UNRESPONSIVE"
            control_state = process_state
        elif not connected and not status:
            process_state = "IDENTITY_MISMATCH" if owner_pid > 0 and owner_alive is not False else "OFFLINE"
            control_state = process_state

        return KoyoriDesktopStatus(
            connected=connected,
            process_state=process_state,
            process_id=process_id,
            started_at_ms=started_at_ms,
            updated_at_ms=updated_at_ms,
            learning_state=learning_state or "IDLE",
            learning_mode=learning_mode or "",
            learning_session_id=learning_session_id,
            learning_target_hwnd=learning_target_hwnd,
            observation_state=observation_state or ("ACTIVE" if connected else "OFFLINE"),
            last_error=last_error,
            status_age_ms=age_ms,
            process_alive=process_alive,
            control_state=control_state,
        )

    def _python_for_child(self, *, windowless: bool) -> Path:
        current = Path(sys.executable).resolve(strict=False)
        if os.name == "nt" and windowless:
            candidate = current.with_name("pythonw.exe")
            if candidate.exists():
                return candidate
        return current

    def resident_launch_command(
        self,
        *,
        player2_live_input_enabled: bool = False,
        observation_blueprint: str | Path | None = None,
    ) -> tuple[str, ...]:
        source = (
            Path(observation_blueprint).expanduser().resolve(strict=False)
            if observation_blueprint is not None
            else self.context_blueprint
        )
        if not source.is_file():
            raise FileNotFoundError(f"Resident context Blueprint not found: {source}")
        python_exe = self._python_for_child(windowless=True)
        command = [
            str(python_exe),
            "-m",
            "automation_studio.resident_product_process",
            "--observation-mode",
            "LOW_FREQUENCY",
            "--observation-blueprint",
            str(source),
            "--observation-interval-ms",
            "1000",
        ]
        if player2_live_input_enabled:
            command.append("--player2-live-input")
        return tuple(command)

    def ensure_resident_running(
        self,
        *,
        timeout_s: float = RESIDENT_COLD_START_TIMEOUT_S,
        player2_live_input_enabled: bool = False,
        observation_blueprint: str | Path | None = None,
    ) -> KoyoriDesktopStatus:
        current = self.status()
        if current.connected:
            if player2_live_input_enabled:
                payload = _read_mapping(self.status_path)
                if not bool(
                    payload.get(
                        "resident_player2_live_input_session_permission", False
                    )
                ):
                    raise RuntimeError(
                        "KOYORI_PLAYER2_PROCESS_SESSION_PERMISSION_RESTART_REQUIRED"
                    )
            return current
        if getattr(current, "process_alive", False) is not False or getattr(current, "process_state", "") in {
            "CONTROL_UNRESPONSIVE", "IDENTITY_MISMATCH"
        }:
            raise RuntimeError("KOYORI_RESIDENT_EXISTING_PROCESS_NOT_RESPONSIVE: use status/diagnostics; do not launch a duplicate")
        command = self.resident_launch_command(
            player2_live_input_enabled=player2_live_input_enabled,
            observation_blueprint=observation_blueprint,
        )
        kwargs: dict[str, Any] = {"cwd": str(self.project_root)}
        if os.name == "nt":
            kwargs["creationflags"] = int(
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
            )
        subprocess.Popen(list(command), **kwargs)
        wait_for_resident_running(self.state_dir, timeout_s=max(0.5, float(timeout_s)))
        result = self.status()
        if not result.connected:
            raise RuntimeError("KOYORI_RESIDENT_STARTED_BUT_CONTROL_NOT_REACHABLE")
        return result

    def stop_resident(self, *, timeout_s: float = 8.0, reason: str = "desktop_shell_explicit_stop") -> KoyoriDesktopStatus:
        before = self.status()
        if not before.connected:
            return before
        response = self._client().request(CONTROL_SHUTDOWN, {"reason": str(reason)})
        if not bool(response.get("ok", False)):
            raise RuntimeError(f"KOYORI_RESIDENT_SHUTDOWN_REJECTED:{response!r}")
        wait_for_resident_stopped(self.state_dir, timeout_s=max(0.5, float(timeout_s)))
        return self.status()

    def restart_resident(
        self,
        *,
        timeout_s: float = 10.0,
        player2_live_input_enabled: bool = False,
        observation_blueprint: str | Path | None = None,
    ) -> KoyoriDesktopStatus:
        if self.status().connected:
            self.stop_resident(
                timeout_s=timeout_s,
                reason="desktop_shell_explicit_restart",
            )
        return self.ensure_resident_running(
            timeout_s=timeout_s,
            player2_live_input_enabled=player2_live_input_enabled,
            observation_blueprint=observation_blueprint,
        )

    def _launch_module(self, module: str, args: Sequence[str] = ()) -> subprocess.Popen[Any]:
        python_exe = self._python_for_child(windowless=True)
        kwargs: dict[str, Any] = {"cwd": str(self.project_root)}
        if os.name == "nt":
            kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        child = subprocess.Popen([str(python_exe), "-m", str(module), *[str(item) for item in args]], **kwargs)
        if module not in {"automation_studio.resident_conversation_window", "automation_studio.resident_status_hud",
                          "automation_studio.ui_qt.computer_use_app"}:
            self._project_surface_processes = [
                item for item in self._project_surface_processes if item.poll() is None
            ]
            self._project_surface_processes.append(child)
        return child

    def launch_navigation_exam(self, *, variable_doors: bool):
        folder = self.project_root / "runs" / "navigation_exam" / uuid.uuid4().hex
        args = ["--scrolling", "--corridor", "--loot-trial", "--home-session", str(folder)]
        if variable_doors:
            args.append("--variable-doors")
        return folder, self._launch_module("tools.n1_a4_dungeon_host", args)

    def launch_blueprint_studio(self, project_path: str | Path | None = None) -> subprocess.Popen[Any]:
        args: list[str] = []
        if project_path is not None and str(project_path).strip():
            args.extend(["--project", str(Path(project_path).expanduser().resolve(strict=False))])
        return self._launch_module("automation_studio.ui_qt.app", args)

    def launch_conversation(self) -> subprocess.Popen[Any]:
        return self._launch_module("automation_studio.resident_conversation_window")

    def launch_status_hud(self) -> subprocess.Popen[Any]:
        return self._launch_module("automation_studio.resident_status_hud")

    def launch_computer_use(self) -> subprocess.Popen[Any]:
        return self._launch_module("automation_studio.ui_qt.computer_use_app")

    def launch_live_capture_label_workbench(self, project_root: str | Path) -> subprocess.Popen[Any]:
        root = Path(project_root).expanduser().resolve(strict=False)
        capture_blueprint = (
            self.project_root / "examples" / "koyori_training_live_virtual_desktop_capture.blueprint_v2.json"
        ).resolve(strict=False)
        if not capture_blueprint.is_file():
            raise FileNotFoundError(f"Training capture bootstrap Blueprint not found: {capture_blueprint}")
        return self._launch_module(
            "automation_studio.ui_qt.live_capture_label_mode",
            (
                "--project",
                str(root),
                "--capture-blueprint",
                str(capture_blueprint),
                "--fps",
                "10",
            ),
        )

    def launch_replay_review_workbench(
        self,
        project_root: str | Path | None = None,
    ) -> subprocess.Popen[Any]:
        if project_root is not None:
            root = Path(project_root).expanduser().resolve(strict=False)
            return self._launch_module(
                "automation_studio.ui_qt.replay_review_workbench",
                ("--project", str(root)),
            )
        if self.koyori_project_manifest_path is None:
            raise ValueError("KOYORI_PROJECT_CONTEXT_NOT_CONFIGURED")
        return self._launch_module(
            "automation_studio.ui_qt.replay_review_workbench",
            ("--koyori-project", str(self.koyori_project_manifest_path)),
        )

    def launch_track_assisted_annotation(self, project_root: str | Path) -> subprocess.Popen[Any]:
        root = Path(project_root).expanduser().resolve(strict=False)
        return self._launch_module("automation_studio.ui_qt.track_assisted_annotation", (str(root),))

    def launch_asset_importer(self, project_root: str | Path) -> subprocess.Popen[Any]:
        root = Path(project_root).expanduser().resolve(strict=False)
        args=(str(root),)
        if self.koyori_project_manifest_path:args+=('--koyori-project',str(self.koyori_project_manifest_path))
        return self._launch_module(
            "automation_studio.ui_qt.asset_importer",
            args,
        )

    def launch_synthetic_dataset_composer(self, project_root: str | Path) -> subprocess.Popen[Any]:
        root = Path(project_root).expanduser().resolve(strict=False)
        return self._launch_module("automation_studio.ui_qt.synthetic_dataset_composer", (str(root),))

    def background_work_diagnostics(self) -> dict[str, Any]:
        from automation_studio.resident_local_control import CONTROL_BACKGROUND_WORK_DIAGNOSTICS
        return self._request_result(CONTROL_BACKGROUND_WORK_DIAGNOSTICS)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": DESKTOP_SHELL_CONTROLLER_SCHEMA,
            "contract": DESKTOP_SHELL_CONTROLLER_CONTRACT,
            "project_root": str(self.project_root),
            "state_dir": str(self.state_dir),
            "koyori_project_manifest_path": (
                str(self.koyori_project_manifest_path)
                if self.koyori_project_manifest_path is not None
                else ""
            ),
            "koyori_project_context_loaded": (
                self.koyori_project_manifest_path is not None
            ),
            "context_blueprint": str(self.context_blueprint),
            "status": self.status().to_dict(),
            "resident_lifecycle_authority": True,
            "typed_local_control_only_for_resident_mutation": True,
            "manual_learning_product_control_surface": True,
            "foreground_safe_manual_learning_completion": True,
            "foreground_safe_completion_requires_system_wide_hotkey": True,
            "blueprint_studio_reused": True,
            "demonstration_realization_human_review_surface": True,
            "demonstration_realization_existing_hd12b_verification_handoff_surface": True,
            "conversation_surface_reused": True,
            "status_hud_reused": True,
            "training_models_product_surface": True,
            "training_models_asset_importer_surface": True,
            "training_models_synthetic_dataset_composer_surface": True,
            "training_models_projection_only": False,
            "training_models_human_controlled_training": True,
            "training_models_human_model_review_surface": True,
            "training_models_explicit_observer_profile_binding_surface": True,
            "training_models_explicit_binding_lifecycle_surface": True,
            "training_models_binding_readiness_diagnostics_surface": True,
            "training_models_runtime_model_admission_surface": True,
            "training_start_authority": True,
            "model_approval_authority": False,
            "observer_profile_binding_authority": False,
            "binding_lifecycle_authority": False,
            "runtime_model_admission_authority": False,
            "runtime_model_admission_enforcement_authority": False,
            "runtime_model_replacement_authority": False,
            "direct_runner_authority": False,
            "runtime_plan_generation_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "registry_mutation_authority": False,
            "model_authority": False,
        }


__all__ = [
    "DESKTOP_SHELL_CONTROLLER_SCHEMA",
    "DESKTOP_SHELL_CONTROLLER_CONTRACT",
    "KoyoriDesktopStatus",
    "KoyoriDesktopShellController",
]
