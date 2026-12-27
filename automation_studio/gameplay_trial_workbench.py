from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""Real Gameplay Trial Workbench — current perception-backed Player-1 product surface.

The surface remains a detachable human projection over the already-existing
KoyoriDesktopShellController / Resident typed controls. RG0 established trial
setup/status without gameplay execution authority. RG1 adds only read-only live
evidence through the existing Resident visual-artifact boundary. V4.490 exposes
AP1's existing multi-goal request contract, PP1 skill allowlist and fail-closed
assembly preflight. V4.491 adds only read-only AP1/AP2 vertical-slice evidence
evaluation. V4.492 adds explicit existing-authority bootstrap for PP1 creation
and ProductWindowTarget-primary WGC observation. V4.493 adds the normal-user
LearnedCapability picker. V4.494 adds current-target eligibility. V4.495/V4.496
separate deterministic body vocabulary from LearnedCapability truth. V4.497
projects the existing CaptureProviderRegistry and OutputTransport authoring
catalog into explicit Gameplay Trial choices and materializes those choices as
normal Saved Blueprint resources. V4.498/V4.499 qualify foreground input and
Windows integrity parity. V4.500 adds an explicit human-reviewed bridge from one
Body Vocabulary primitive plus a freshly observed typed postcondition into the
existing source-neutral ReviewedLearnedCapability admission authority. Qt still
never captures pixels, dispatches input directly, mutates the Registry, or
automatically promotes a body key into gameplay semantics.

AP1 remains the bounded Player-1 orchestrator; SA1/SA2 remain the semantic
planning/admission path; canonical Saved Blueprint submission, RuntimePlan
compilation and the unique Runner remain unchanged. I/O selection chooses saved
resource facts, not executors. No gameplay scheduler, capture producer, direct
Qt input path, retry engine, automatic backend fallback, or second execution
truth is added.
"""

from copy import deepcopy
import json
from pathlib import Path
import time
from typing import Any, Mapping, Sequence

from automation_studio.practice_control_center import (
    PracticeControlCenterError,
    build_practice_goal_spec,
    build_practice_session_request_from_profile,
    parse_json_value,
    prefill_practice_permission_from_window_target,
)
from automation_studio.supervised_autonomous_practice import (
    PRACTICE_COMPLETION_BUDGET_BOUND,
    PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS,
    PRACTICE_SESSION_ALL_GOALS_SATISFIED,
    PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS,
)
from automation_studio.capability_eligibility_projection import (
    ELIGIBILITY_AVAILABLE,
    ELIGIBILITY_CONTEXT_UNAVAILABLE,
    ELIGIBILITY_INCOMPATIBLE,
    ELIGIBILITY_NEEDS_GOAL_CONTEXT,
)
from automation_studio.services.process_integrity import (
    PARITY_TARGET_HIGHER,
    project_process_integrity_parity,
)
from automation_studio.koyori_project_context import (
    load_project_context_store,
    ROLE_GAMEPLAY_BLUEPRINT,
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    ROLE_WINDOW_TARGET,
)
from automation_studio.koyori_project_workbench_context import (
    load_koyori_project_workbench_context,
)
from automation_studio.koyori_project_asset_adoption import (
    adopt_observation_blueprint,
    register_observation_blueprint,
    preview_project_blueprint_authoring,
    commit_project_blueprint_authoring,
)
from automation_studio.project_observation_layer_stack import (
    copy_project_observation_layers_to_base,
    inspect_project_observation_layer_stack,
)
from automation_studio.semantic_observation_product_contract import (
    inspect_semantic_observation_facts,
    project_semantic_predicate_preview,
    refresh_semantic_observation_projection,
    semantic_authoring_scene_path,
    semantic_fact_human_label,
)
from automation_studio.scene_state_postcondition_verification import normalize_scene_state_postcondition_contract
from automation_studio.human_evidence_projection import (
    project_canonical_run_human_evidence,
    project_gameplay_preflight_human_evidence,
    project_verified_gameplay_skill_human_evidence,
    render_human_summary_text,
)
from automation_studio.gameplay_canvas_authoring_actions import (
    commit_frozen_detection_dynamic_target_authoring,
    commit_frozen_detection_hard_sample_handoff,
    commit_frozen_region_meter_authoring,
    commit_frozen_region_meter_layer_authoring,
    commit_frozen_region_patch_template_authoring,
    commit_frozen_region_patch_template_layer_authoring,
)
from automation_studio.gameplay_canvas_authoring_ingress import (
    GameplayCanvasAuthoringIngressError,
)
from automation_studio.runtime_model_admission_product import (
    ADMISSION_ADMITTED,
    inspect_runtime_model_admission_context,
    submit_runtime_model_admission,
)
from automation_studio.model_resource_review_product import inspect_model_resource_review_context
from automation_studio.model_binding_readiness_product import inspect_model_binding_readiness
from automation_studio.gameplay_guided_progression import (
    ACTION_ADD_GOAL,
    ACTION_AUTHOR_BODY_ACTION,
    ACTION_CONFIGURE_OBSERVATION,
    ACTION_CREATE_PP1,
    ACTION_NONE,
    ACTION_OBSERVE_SCENE,
    ACTION_PREPARE_GOAL_MEASUREMENT,
    ACTION_OPEN_BODY_VOCABULARY,
    ACTION_RETURN_PROJECT_GUIDE,
    ACTION_RUN_PREFLIGHT,
    ACTION_START_PLAYER1,
    build_gameplay_guided_progression,
)


GAMEPLAY_TRIAL_WORKBENCH_SCHEMA = "real_gameplay_trial_workbench_rg0_v0_1"
GAMEPLAY_TRIAL_WORKBENCH_CONTRACT = (
    "detachable_rg0_human_gameplay_trial_setup_and_readonly_product_fact_projection_"
    "over_existing_windowtarget_observation_pp1_ap1_ap2_cp1_typed_controller_surface_"
    "existing_ap1_sa1_sa2_resident_canonical_runner_chain_only_no_runtimeplan_no_runner_"
    "no_capture_producer_no_direct_input_no_inputownership_no_semantic_planner_no_retry_"
    "no_backend_selection_no_gameplay_scheduler_no_second_execution_fact_v0_1"
)

GAMEPLAY_TRIAL_LIVE_EVIDENCE_SCHEMA = "real_gameplay_trial_live_evidence_rg1_v0_1"
GAMEPLAY_TRIAL_LIVE_EVIDENCE_CONTRACT = (
    "rg1_readonly_live_visual_evidence_projection_over_existing_resident_visual_current_"
    "ephemeral_png_artifact_and_existing_scenestate_no_qt_recapture_no_raw_pixels_"
    "no_framelease_escape_no_second_capture_producer_no_model_no_execution_no_input_"
    "no_runtimeplan_no_runner_no_semantic_planner_no_retry_v0_1"
)

GAMEPLAY_AUTHORITATIVE_VISUAL_SUBSCRIPTION_CONTRACT = (
    "gameplay_visual_consumers_reuse_one_resident_owned_observation_session_and_"
    "detached_same_frame_artifact_no_qt_capture_service_no_live_capture_label_session_"
    "no_second_gameplay_capture_producer_v0_1"
)

GAMEPLAY_SESSION_ASSEMBLY_SCHEMA = "real_gameplay_session_assembly_v0_1"
GAMEPLAY_SESSION_ASSEMBLY_CONTRACT = (
    "normal_user_multigoal_projection_over_existing_pp1_ap1_goal_specs_existing_skill_allowlist_"
    "existing_observation_windowtarget_and_permission_preflight_no_second_goal_protocol_no_runtime_"
    "no_runner_no_capture_no_input_no_semantic_planner_no_retry_v0_1"
)

REAL_GAME_VERTICAL_SLICE_EVIDENCE_SCHEMA = "real_game_vertical_slice_evidence_v0_1"
REAL_GAME_VERTICAL_SLICE_EVIDENCE_CONTRACT = (
    "readonly_graduation_projection_over_existing_ap1_session_and_ap2_episode_evidence_"
    "multigoal_terminal_satisfaction_multiple_canonical_actions_distinct_capabilities_exact_"
    "target_lineage_and_complete_provenance_no_execution_no_runtime_no_runner_no_capture_no_input_v0_1"
)

VERTICAL_SLICE_MIN_GOALS = 2
VERTICAL_SLICE_MIN_SUCCESSFUL_CANONICAL_ACTIONS = 2
VERTICAL_SLICE_MIN_DISTINCT_CAPABILITIES = 3

DEFAULT_TRIAL_BUDGET = {
    "max_session_duration_ms": 30_000,
    "max_actions": 1,
    "max_failures": 0,
}
DEFAULT_TRIAL_PACING_MS = 1_000

PRIMARY_WINDOW_WGC_OBSERVATION_RELATIVE_PATH = (
    "examples/koyori_primary_window_wgc_context.blueprint_v2.json"
)


def primary_window_wgc_observation_path() -> str:
    """Return the shipped ProductWindowTarget-primary WGC observation asset."""

    return str(
        (Path(__file__).resolve().parents[1] / PRIMARY_WINDOW_WGC_OBSERVATION_RELATIVE_PATH)
        .resolve(strict=False)
    )


class GameplayTrialWorkbenchError(ValueError):
    pass


def frozen_meter_pixel_rgb(frame: Any, x: int, y: int) -> tuple[int, int, int]:
    """Read one author-selected pixel from an already detached frozen RGB frame."""
    if str(frame.pixel_format).upper() != "RGB" or not 0 <= x < frame.width or not 0 <= y < frame.height:
        raise GameplayTrialWorkbenchError("Frozen RGB pixel is outside the frame")
    offset = y * frame.stride + x * 3
    pixel = frame.buffer[offset:offset + 3]
    if len(pixel) != 3:
        raise GameplayTrialWorkbenchError("Frozen RGB pixel buffer is incomplete")
    return tuple(int(channel) for channel in pixel)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _locator_key(value: Any) -> str:
    return _text(value).replace("\\", "/").casefold()


def _layer_fingerprint_map(value: Any) -> dict[str, str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return {}
    result: dict[str, str] = {}
    for raw in value:
        if not isinstance(raw, Mapping):
            continue
        item = dict(raw)
        path = _locator_key(item.get("path"))
        sha = _text(item.get("sha256"))
        if path and sha:
            result[path] = sha
    return result


def _pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _set_plain_text_preserving_view(
    widget: Any,
    text: str,
) -> None:
    """Update polling text without yanking the human back to the top."""

    rendered = str(text)
    if widget.toPlainText() == rendered:
        return
    scrollbar = widget.verticalScrollBar()
    hbar = widget.horizontalScrollBar()
    old_value = int(scrollbar.value())
    old_maximum = int(scrollbar.maximum())
    old_h = int(hbar.value())
    was_at_bottom = old_maximum > 0 and old_value >= old_maximum

    widget.setPlainText(rendered)

    # Restore viewport *after* setPlainText. Do not move the text cursor here:
    # QPlainTextEdit may auto-scroll a moved cursor back into view and undo
    # the human's reading position.
    if was_at_bottom:
        scrollbar.setValue(scrollbar.maximum())
    else:
        scrollbar.setValue(min(old_value, int(scrollbar.maximum())))
    hbar.setValue(min(old_h, int(hbar.maximum())))


def project_gameplay_workbench_defaults(
    project_manifest_path: str | Path,
) -> dict[str, Any]:
    """Read Project-selected Gameplay inputs without binding or configuring them."""

    snapshot = load_koyori_project_workbench_context(
        project_manifest_path,
        roles=(
            ROLE_OBSERVATION_BLUEPRINT,
            ROLE_GAMEPLAY_BLUEPRINT,
            ROLE_TRAINING_DATASET,
            ROLE_WINDOW_TARGET,
        ),
    )
    observation = snapshot.role(ROLE_OBSERVATION_BLUEPRINT)
    gameplay = snapshot.role(ROLE_GAMEPLAY_BLUEPRINT)
    training_dataset = snapshot.role(ROLE_TRAINING_DATASET)
    target = snapshot.role(ROLE_WINDOW_TARGET)
    target_identity = dict(target.stable_identity)
    store = load_project_context_store(project_manifest_path)
    index = store.asset_index_store.load().index
    selected_asset = next((item for item in index.assets if item.asset_id == observation.asset_id), None)
    if store.load().context_revision != snapshot.context_revision:
        raise GameplayTrialWorkbenchError("GAMEPLAY_PROJECT_CONTEXT_CHANGED")

    def resolved_path(item: Any) -> str:
        return (
            item.resolved_path
            if item.configured and item.status == "RESOLVED" and item.resolved_path
            else ""
        )

    return {
        "project_id": snapshot.project_id,
        "project_name": store.manifest_document.manifest.display_name,
        "project_root": snapshot.project_root,
        "context_revision": snapshot.context_revision,
        "observation_blueprint_asset_id": observation.asset_id,
        "observation_blueprint_ownership": selected_asset.locator.ownership if selected_asset else "",
        "observation_blueprint_configured": bool(observation.configured),
        "observation_blueprint_status": observation.status,
        "observation_blueprint_path": resolved_path(observation),
        "gameplay_blueprint_configured": bool(gameplay.configured),
        "gameplay_blueprint_status": gameplay.status,
        "gameplay_blueprint_path": resolved_path(gameplay),
        "training_dataset_configured": bool(training_dataset.configured),
        "training_dataset_status": training_dataset.status,
        "training_dataset_path": resolved_path(training_dataset),
        "window_target_configured": bool(target.configured),
        "window_target_asset_id": target.asset_id,
        "window_target_status": target.status,
        "window_target_profile_id": str(
            target_identity.get("profile_id", "") or ""
        ),
        "window_target_resolved_path": resolved_path(target),
    }


def inspect_project_recognition_source(project_manifest_path: str | Path) -> dict[str, Any]:
    """Project existing PJF selections and exact approved bindings; never author/admit.

    A capture-only Resident configuration must not hide a project's already
    saved recognition graph. Unresolved selections are not replaced by a scan,
    the latest training job, or the Resident's current source.
    """
    context = load_koyori_project_workbench_context(
        project_manifest_path, roles=(ROLE_MODEL_RESOURCE, ROLE_OBSERVATION_BLUEPRINT),
    )
    model_path = context.optional_resolved_path(ROLE_MODEL_RESOURCE)
    source_path = context.optional_resolved_path(ROLE_OBSERVATION_BLUEPRINT)
    if model_path is None or source_path is None:
        raise GameplayTrialWorkbenchError(
            "GAMEPLAY_RECOGNITION_PROJECT_RESOURCE_REQUIRED: 请在项目的训练与模型中选择获批模型及其 Observation。"
        )
    model = inspect_model_resource_review_context(model_path)
    if model["approval_status"] != "approved" or "yolo_detect" not in model["compatible_observer_types"]:
        raise GameplayTrialWorkbenchError("GAMEPLAY_RECOGNITION_APPROVED_YOLO_REQUIRED")
    context_admission = inspect_runtime_model_admission_context(source_path)
    readiness = inspect_model_binding_readiness(source_path)
    enabled_slots = {(r["observer_profile_id"], r["observer_id"])
        for r in readiness.get("bindings", []) if r.get("observer_enabled")
        and r.get("observer_type") == "yolo_detect" and r.get("status") == "ready"}
    rows = list(context_admission.get("bindings", []) or [])
    matching = [r for r in rows if r.get("observer_type") == "yolo_detect"
        and (r["observer_profile_id"], r["observer_id"]) in enabled_slots
        and r.get("model_resource_id") == model["model_resource_id"]
        and r.get("resource_revision") == model["resource_revision"]
        and r.get("artifact_sha256") == model["artifact_sha256"]]
    if not matching or any(r.get("binding_status") != "ready" for r in rows):
        raise GameplayTrialWorkbenchError(
            "GAMEPLAY_RECOGNITION_BINDING_NOT_READY: 项目模型尚未合法绑定到当前 Observation；请使用训练与模型中的视觉部署。"
        )
    return {
        "project_id": context.project_id, "context_revision": context.context_revision,
        "source_blueprint_path": str(source_path),
        "source_blueprint_sha256": context_admission["target_blueprint_sha256"],
        "model_blueprint_sha256": model["blueprint_sha256"],
        "model_resource_id": model["model_resource_id"],
        "resource_revision": model["resource_revision"],
        "artifact_sha256": model["artifact_sha256"],
        "class_names": list(model.get("class_names", []) or []),
        "bindings": [{k: r.get(k) for k in (
            "observer_profile_id", "observer_id", "model_resource_id", "resource_revision",
            "artifact_sha256", "binding_status", "admission_state", "admission_revision",
        )} for r in rows],
        "input_authority": False, "runner_authority": False,
    }


def _window_target_integrity_parity(
    window_target: Mapping[str, Any] | None,
) -> dict[str, Any]:
    target = dict(window_target or {})
    lease_raw = target.get("runtime_lease", {})
    lease = dict(lease_raw) if isinstance(lease_raw, Mapping) else {}
    try:
        process_id = int(lease.get("runtime_pid", 0) or 0)
    except (TypeError, ValueError):
        process_id = 0
    if process_id <= 0:
        return {}
    return project_process_integrity_parity(process_id)


def _pair_projection(value: Any) -> Any:
    """Normalize tuple/pair projections emitted by readonly run diagnostics."""

    if isinstance(value, Mapping):
        return {str(key): _pair_projection(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        items = list(value)
        if items and all(
            isinstance(item, (list, tuple)) and len(item) == 2
            for item in items
        ):
            keys = [str(item[0]) for item in items]
            if len(keys) == len(set(keys)):
                return {
                    str(item[0]): _pair_projection(item[1])
                    for item in items
                }
        return [_pair_projection(item) for item in items]
    return value


def project_gameplay_io_diagnostics(
    terminal_snapshot: Mapping[str, Any] | None,
    *,
    selected_capture_provider: str = "",
    selected_output_backend: str = "",
) -> dict[str, Any]:
    source = _pair_projection(dict(terminal_snapshot or {}))
    run = dict(source.get("run", {}) or {}) if isinstance(source, Mapping) else {}
    ownership = _pair_projection(run.get("input_ownership_summary", {}))
    ownership = dict(ownership or {}) if isinstance(ownership, Mapping) else {}
    details = _pair_projection(ownership.get("details", {}))
    details = dict(details or {}) if isinstance(details, Mapping) else {}
    input_result = _pair_projection(details.get("last_input_result", {}))
    input_result = dict(input_result or {}) if isinstance(input_result, Mapping) else {}
    metadata = _pair_projection(input_result.get("metadata", {}))
    metadata = dict(metadata or {}) if isinstance(metadata, Mapping) else {}
    lifecycle = _pair_projection(metadata.get("output_dispatch_lifecycle", {}))
    lifecycle = dict(lifecycle or {}) if isinstance(lifecycle, Mapping) else {}
    activation = _pair_projection(metadata.get("foreground_activation", {}))
    activation = dict(activation or {}) if isinstance(activation, Mapping) else {}
    preissue = _pair_projection(metadata.get("foreground_preissue_check", {}))
    preissue = dict(preissue or {}) if isinstance(preissue, Mapping) else {}
    stability = _pair_projection(metadata.get("foreground_stability", {}))
    stability = dict(stability or {}) if isinstance(stability, Mapping) else {}
    resolved = _pair_projection(input_result.get("resolved_window", {}))
    resolved = dict(resolved or {}) if isinstance(resolved, Mapping) else {}
    sendinput = _pair_projection(metadata.get("sendinput_scancode", {}))
    sendinput = dict(sendinput or {}) if isinstance(sendinput, Mapping) else {}
    native_events = [
        dict(item)
        for item in list(sendinput.get("events", []) or [])
        if isinstance(item, Mapping)
    ]
    pynput_probe = _pair_projection(metadata.get("pynput_compatibility_probe", {}))
    pynput_probe = (
        dict(pynput_probe or {})
        if isinstance(pynput_probe, Mapping)
        else {}
    )
    privilege_integrity = _pair_projection(metadata.get("process_integrity_parity", {}))
    privilege_integrity = (
        dict(privilege_integrity or {})
        if isinstance(privilege_integrity, Mapping)
        else {}
    )
    privilege_target_identity = _pair_projection(
        metadata.get("process_integrity_target_identity", {})
    )
    privilege_target_identity = (
        dict(privilege_target_identity or {})
        if isinstance(privilege_target_identity, Mapping)
        else {}
    )

    return {
        "schema": "gameplay_io_runtime_diagnostics_v0_1",
        "observation_input": {
            "selected_provider": _text(selected_capture_provider),
        },
        "output": {
            "selected_backend": _text(selected_output_backend),
            "actual_backend": _text(input_result.get("backend")),
            "transport_id": _text(metadata.get("output_transport_id")),
            "action": _text(input_result.get("action")),
            "key": _text(input_result.get("key")),
            "dispatch_phase": _text(lifecycle.get("phase")),
            "dispatch_detail": _text(lifecycle.get("detail")),
            "dispatch_ok": bool(input_result.get("ok", False)),
            "error": _text(input_result.get("error")),
            "requested_hold_ms": float(
                sendinput.get(
                    "requested_hold_ms",
                    pynput_probe.get("requested_hold_ms", 0.0),
                )
                or 0.0
            ),
            "native_issue": (
                {
                    "transport": "win32_sendinput_scancode",
                    "event_count": len(native_events),
                    "all_events_accepted": bool(
                        native_events
                        and all(
                            int(item.get("sent_count", 0) or 0) == 1
                            for item in native_events
                        )
                    ),
                    "events": native_events,
                }
                if sendinput
                else (
                    {
                        "transport": "pynput",
                        "event_count": int(pynput_probe.get("event_count", 0) or 0),
                        "all_events_accepted": (
                            bool(pynput_probe.get("all_events_completed", False))
                            if "all_events_completed" in pynput_probe
                            else None
                        ),
                        "events": list(pynput_probe.get("events", []) or []),
                        "probe": pynput_probe,
                    }
                    if pynput_probe
                    else {}
                )
            ),
        },
        "target": {
            "hwnd": int(input_result.get("hwnd", 0) or 0),
            "title": _text(input_result.get("window_title") or resolved.get("title")),
            "product_window_target_profile_id": _text(
                metadata.get("product_window_target_profile_id")
            ),
            "product_binding_generation": int(
                metadata.get("product_binding_generation", 0) or 0
            ),
            "product_window_generation": int(
                metadata.get("product_window_generation", 0) or 0
            ),
            "foreground_required": bool(input_result.get("requires_foreground", False)),
            "foreground_activated": bool(input_result.get("foreground_activated", False)),
            "foreground_policy": _text(
                activation.get("foreground_activation_mode")
                or activation.get("method")
            ),
            "foreground_activation_attempted": (
                bool(activation.get("activation_attempted", False))
                if activation
                else None
            ),
            "foreground_activation_api_called": (
                bool(activation.get("activation_api_called", False))
                if activation
                else None
            ),
            "foreground_activation_apis_called": (
                list(activation.get("activation_apis_called", []) or [])
                if activation
                else []
            ),
            "foreground_hwnd_before_issue": int(
                preissue.get(
                    "observed_hwnd",
                    activation.get("foreground_hwnd_after", 0),
                )
                or 0
            ),
            "foreground_activation_ok": bool(activation.get("ok", False)) if activation else None,
            "foreground_stable_ms": float(stability.get("applied_stable_ms", 0.0) or 0.0),
            "preissue_exact_hwnd_ok": bool(preissue.get("ok", False)) if preissue else None,
        },
        "privilege_integrity": {
            **privilege_integrity,
            "target_identity": privilege_target_identity,
        },
        "canonical_run": {
            "run_id": _text(run.get("run_id")),
            "state": _text(run.get("lifecycle_state")),
            "terminal_reason": _text(run.get("terminal_reason")),
            "result": _pair_projection(run.get("result_summary", {})),
        },
        "game_effect": {
            "status": "UNKNOWN",
            "note": "Transport completion proves dispatch completion, not that the game consumed the input.",
        },
    }


def _profile_by_id(
    profiles: Sequence[Mapping[str, Any]],
    profile_id: str,
) -> dict[str, Any]:
    exact = _text(profile_id)
    for item in profiles:
        if isinstance(item, Mapping) and _text(item.get("profile_id")) == exact:
            return deepcopy(dict(item))
    raise GameplayTrialWorkbenchError(f"PP1 profile not found: {exact or '<empty>'}")


def project_installed_capability_choices(
    payload: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Project installed registry matches plus read-only current-context eligibility."""

    source = deepcopy(dict(payload or {}))
    matches_raw = source.get("matches")
    matches = list(matches_raw or []) if isinstance(matches_raw, list) else []

    eligibility_raw = source.get("eligibility")
    eligibility = (
        deepcopy(dict(eligibility_raw))
        if isinstance(eligibility_raw, Mapping)
        else {}
    )
    eligibility_by_key: dict[str, dict[str, Any]] = {}
    for raw in list(eligibility.get("items", []) or []):
        if not isinstance(raw, Mapping):
            continue
        item = deepcopy(dict(raw))
        key = _text(item.get("entry_key"))
        if key:
            eligibility_by_key[key] = item

    choices: list[dict[str, Any]] = []
    for raw in matches:
        if not isinstance(raw, Mapping):
            continue
        entry_raw = raw.get("entry")
        if not isinstance(entry_raw, Mapping):
            continue
        entry = dict(entry_raw)
        capability_id = _text(entry.get("capability_id"))
        if not capability_id:
            continue
        entry_key = _text(entry.get("entry_key"))
        current = eligibility_by_key.get(entry_key, {})
        status = _text(current.get("status")) or ELIGIBILITY_CONTEXT_UNAVAILABLE
        selectable = bool(current.get("selectable_for_pp1", False))
        blocking_reasons = [
            _text(item)
            for item in list(current.get("blocking_reasons", []) or [])
            if _text(item)
        ]
        deferred_constraints = [
            deepcopy(dict(item))
            for item in list(current.get("deferred_constraints", []) or [])
            if isinstance(item, Mapping)
        ]
        display_name = _text(entry.get("display_name")) or capability_id
        description = _text(entry.get("description"))
        choices.append(
            {
                "entry_key": entry_key,
                "capability_id": capability_id,
                "display_name": display_name,
                "description": description,
                "intent_family": _text(entry.get("intent_family")),
                "intent_signature": deepcopy(dict(entry.get("intent_signature") or {}))
                if isinstance(entry.get("intent_signature"), Mapping)
                else {},
                "effect_signature": deepcopy(dict(entry.get("effect_signature") or {}))
                if isinstance(entry.get("effect_signature"), Mapping)
                else {},
                "applicability": deepcopy(dict(entry.get("applicability") or {}))
                if isinstance(entry.get("applicability"), Mapping)
                else {},
                "side_effect_policy": _text(entry.get("side_effect_policy")),
                "admission_state": _text(entry.get("admission_state")),
                "revision": _text(entry.get("revision")),
                "content_hash": _text(entry.get("content_hash")),
                "semantic_tags": [
                    _text(item)
                    for item in list(entry.get("semantic_tags", []) or [])
                    if _text(item)
                ],
                "role_tags": [
                    _text(item)
                    for item in list(entry.get("role_tags", []) or [])
                    if _text(item)
                ],
                "eligibility_status": status,
                "selectable_for_pp1": selectable,
                "eligibility_reasons": blocking_reasons,
                "deferred_constraints": deferred_constraints,
                "current_environment_contract_id": _text(
                    current.get("current_environment_contract_id")
                ),
                "final_goal_admission_required": bool(
                    current.get("final_goal_admission_required", True)
                ),
            }
        )

    status_order = {
        ELIGIBILITY_AVAILABLE: 0,
        ELIGIBILITY_NEEDS_GOAL_CONTEXT: 1,
        ELIGIBILITY_CONTEXT_UNAVAILABLE: 2,
        ELIGIBILITY_INCOMPATIBLE: 3,
    }
    choices.sort(
        key=lambda item: (
            status_order.get(_text(item.get("eligibility_status")), 99),
            _text(item.get("display_name")).casefold(),
            _text(item.get("capability_id")).casefold(),
            _text(item.get("revision")),
        )
    )
    selectable_count = sum(
        1 for item in choices if bool(item.get("selectable_for_pp1", False))
    )
    return {
        "schema": "gameplay_installed_capability_choices_v0_2",
        "available": bool(source.get("available", False)),
        "registry_revision": _text(source.get("registry_revision")),
        "source_library_revision": int(
            dict(source.get("registry") or {}).get("source_library_revision", 0) or 0
        )
        if isinstance(source.get("registry"), Mapping)
        else 0,
        "current_applicability_context": deepcopy(
            dict(source.get("current_applicability_context") or {})
        )
        if isinstance(source.get("current_applicability_context"), Mapping)
        else {},
        "choice_count": len(choices),
        "selectable_count": selectable_count,
        "choices": choices,
        "read_only": True,
        "second_registry_truth": False,
        "execution_authority": False,
        "promotion_authority": False,
    }

def project_gameplay_goal_options(
    installed_capabilities: Mapping[str, Any] | None,
    profile: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Project human-selectable Goals from installed verified capability semantics."""

    installed = deepcopy(dict(installed_capabilities or {}))
    permission = deepcopy(dict(profile or {}))
    permitted = {
        _text(item)
        for item in list(permission.get("capability_ids", []) or [])
        if _text(item)
    }
    options: list[dict[str, Any]] = []
    for raw in list(installed.get("choices", []) or []):
        if not isinstance(raw, Mapping):
            continue
        choice = deepcopy(dict(raw))
        capability_id = _text(choice.get("capability_id"))
        if (
            not capability_id
            or capability_id not in permitted
            or not bool(choice.get("selectable_for_pp1", False))
        ):
            continue

        effect = (
            deepcopy(dict(choice.get("effect_signature") or {}))
            if isinstance(choice.get("effect_signature"), Mapping)
            else {}
        )
        if _text(effect.get("kind")) != "verified_scene_state_transition":
            continue
        scene_path = _text(effect.get("scene_path"))
        operator = _text(effect.get("operator"))
        if not scene_path or not operator:
            continue

        applicability = (
            deepcopy(dict(choice.get("applicability") or {}))
            if isinstance(choice.get("applicability"), Mapping)
            else {}
        )
        intent_signature = (
            deepcopy(dict(choice.get("intent_signature") or {}))
            if isinstance(choice.get("intent_signature"), Mapping)
            else {}
        )

        goal_intents = [
            _text(item)
            for item in list(applicability.get("allowed_goal_intents", []) or [])
            if _text(item)
        ]
        if not goal_intents:
            goal_intents = [
                _text(item)
                for item in list(intent_signature.get("allowed_goal_intents", []) or [])
                if _text(item)
            ]
        if not goal_intents and _text(choice.get("intent_family")):
            goal_intents = [_text(choice.get("intent_family"))]

        composition_family = _text(applicability.get("composition_family"))
        if not composition_family:
            for constraint in list(choice.get("deferred_constraints", []) or []):
                if (
                    isinstance(constraint, Mapping)
                    and _text(constraint.get("key")) == "composition_family"
                    and _text(constraint.get("operator")) == "eq"
                ):
                    composition_family = _text(constraint.get("expected"))
                    if composition_family:
                        break

        if not goal_intents or not composition_family:
            continue

        for goal_intent in goal_intents:
            options.append(
                {
                    "capability_id": capability_id,
                    "display_name": _text(choice.get("display_name")) or capability_id,
                    "description": _text(choice.get("description")),
                    "scene_path": scene_path,
                    "operator": operator,
                    "expected": deepcopy(effect.get("expected")),
                    "goal_intent": goal_intent,
                    "composition_family": composition_family,
                    "side_effect_policy": _text(choice.get("side_effect_policy")),
                    "source": "installed_verified_capability_semantics",
                }
            )

    options.sort(
        key=lambda item: (
            _text(item.get("display_name")).casefold(),
            _text(item.get("goal_intent")).casefold(),
            _text(item.get("scene_path")),
        )
    )
    return {
        "schema": "gameplay_goal_options_v0_1",
        "options": options,
        "option_count": len(options),
        "read_only": True,
        "goal_mutation_authority": False,
        "planner_authority": False,
        "execution_authority": False,
        "semantic_truth_source": "learned_capability_registry",
    }


def build_gameplay_goal_spec(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Build one existing AP1 PracticeGoalSpec from a normal-user descriptor."""

    if not isinstance(raw, Mapping):
        raise GameplayTrialWorkbenchError("gameplay goal must be an object")
    data = dict(raw)
    operator = _text(data.get("operator")) or "eq"
    expected = deepcopy(data.get("expected"))
    if operator in {"truthy", "falsy"}:
        expected = None
    return build_practice_goal_spec(
        goal_spec_id=_text(data.get("goal_spec_id")),
        scene_path=_text(data.get("scene_path")),
        operator=operator,
        expected=expected,
        goal_intent=_text(data.get("goal_intent")),
        composition_family=_text(data.get("composition_family")),
        side_effect_policy=_text(data.get("side_effect_policy")),
        capability_ids=data.get("capability_ids", []),
        require_fresh=True,
        verification_policy=data.get("verification_policy"),
    )


def build_gameplay_session_request(
    profile: Mapping[str, Any],
    *,
    goals: Sequence[Mapping[str, Any]],
    requested_budget: Mapping[str, Any] | None = None,
    session_name: str = "Real Gameplay Trial",
    inter_goal_delay_ms: int = DEFAULT_TRIAL_PACING_MS,
    completion_policy: str = PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS,
) -> dict[str, Any]:
    """Assemble a real gameplay session using the existing AP1 request contract."""

    exact_goals = [
        build_gameplay_goal_spec(item)
        for item in goals
        if isinstance(item, Mapping)
    ]
    if not exact_goals:
        raise GameplayTrialWorkbenchError("at least one gameplay goal is required")
    ids = [_text(item.get("goal_spec_id")) for item in exact_goals]
    if len(ids) != len(set(ids)):
        raise GameplayTrialWorkbenchError("gameplay goal_spec_id values must be unique")
    return build_practice_session_request_from_profile(
        profile,
        goals=exact_goals,
        requested_budget=(
            deepcopy(dict(requested_budget))
            if requested_budget is not None
            else deepcopy(DEFAULT_TRIAL_BUDGET)
        ),
        session_name=_text(session_name) or "Real Gameplay Trial",
        inter_goal_delay_ms=int(inter_goal_delay_ms),
        completion_policy=_text(completion_policy)
        or PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS,
    )


def project_pp1_skill_pool(profile: Mapping[str, Any] | None) -> dict[str, Any]:
    """Project the selected PP1 allowlist as an unordered gameplay skill pool."""

    source = deepcopy(dict(profile or {}))
    capabilities = [
        _text(item)
        for item in list(source.get("capability_ids", []) or [])
        if _text(item)
    ]
    side_effects = [
        _text(item)
        for item in list(source.get("allowed_side_effect_policies", []) or [])
        if _text(item)
    ]
    budget = source.get("budget")
    budget = deepcopy(dict(budget)) if isinstance(budget, Mapping) else {}
    return {
        "schema": "real_gameplay_pp1_skill_pool_projection_v0_1",
        "profile_id": _text(source.get("profile_id")),
        "profile_revision": int(source.get("profile_revision", 0) or 0),
        "enabled": bool(source.get("enabled", False)),
        "capability_ids": capabilities,
        "allowed_side_effect_policies": side_effects,
        "budget": budget,
        "ordered_script": False,
        "selection_authority": False,
        "execution_authority": False,
    }


def project_gameplay_session_preflight(
    *,
    window_target: Mapping[str, Any] | None,
    environment: Mapping[str, Any] | None,
    profile: Mapping[str, Any] | None,
    request: Mapping[str, Any] | None,
    permission_admissions: Sequence[Mapping[str, Any]] = (),
    privilege_integrity: Mapping[str, Any] | None = None,
    expected_observation_source_blueprint_path: str = "",
    expected_observation_layer_stack: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Fail-closed assembly preflight over existing product-owned facts only."""

    target = deepcopy(dict(window_target or {}))
    env = deepcopy(dict(environment or {}))
    permission = deepcopy(dict(profile or {}))
    session = deepcopy(dict(request or {}))
    errors: list[dict[str, str]] = []

    def reject(code: str, detail: str) -> None:
        errors.append({"code": code, "detail": detail})

    if _text(target.get("status")) != "BOUND_RESOLVED":
        reject("WINDOW_TARGET_NOT_RESOLVED", _text(target.get("status")) or "missing")

    privilege = deepcopy(dict(privilege_integrity or {}))
    if _text(privilege.get("status")) == PARITY_TARGET_HIGHER:
        host = dict(privilege.get("host", {}) or {})
        target_integrity = dict(privilege.get("target", {}) or {})
        reject(
            "PRIVILEGE_LEVEL_MISMATCH",
            "Koyori="
            + (_text(host.get("integrity_name")) or "unknown")
            + " target="
            + (_text(target_integrity.get("integrity_name")) or "unknown")
            + "; start Koyori elevated or align process integrity levels",
        )

    target_profile_id = _text(target.get("active_profile_id"))
    if target_profile_id != _text(permission.get("target_profile_id")):
        reject("PP1_TARGET_PROFILE_MISMATCH", f"{target_profile_id!r}")

    active_profile = target.get("active_profile")
    active_profile = dict(active_profile) if isinstance(active_profile, Mapping) else {}
    target_revision = int(active_profile.get("profile_revision", 0) or 0)
    permission_target_revision = int(permission.get("target_profile_revision", 0) or 0)
    if target_revision < 1 or target_revision != permission_target_revision:
        reject(
            "PP1_TARGET_REVISION_MISMATCH",
            f"window={target_revision} permission={permission_target_revision}",
        )

    if not bool(permission.get("enabled", False)):
        reject("PP1_DISABLED", _text(permission.get("profile_id")))

    source_path = _text(env.get("source_blueprint_path"))
    configured_mode = _text(env.get("configured_mode"))
    if not source_path or configured_mode in {"", "DISABLED"}:
        reject("OBSERVATION_NOT_CONFIGURED", configured_mode or "missing")

    expected_source_path = _text(expected_observation_source_blueprint_path)
    if expected_source_path and _locator_key(source_path) != _locator_key(expected_source_path):
        reject(
            "OBSERVATION_SOURCE_MISMATCH",
            f"runtime={source_path!r} project={expected_source_path!r}",
        )

    expected_layer_stack = (
        deepcopy(dict(expected_observation_layer_stack))
        if isinstance(expected_observation_layer_stack, Mapping)
        else {}
    )
    runtime_layer_paths = [
        _text(item)
        for item in list(env.get("observation_layer_paths", []) or [])
        if _text(item)
    ]
    if expected_layer_stack:
        expected_layer_paths = [
            _text(item)
            for item in list(expected_layer_stack.get("layer_paths", []) or [])
            if _text(item)
        ]
        if [_locator_key(item) for item in runtime_layer_paths] != [
            _locator_key(item) for item in expected_layer_paths
        ]:
            reject(
                "OBSERVATION_LAYER_STACK_MISMATCH",
                f"runtime={runtime_layer_paths!r} project={expected_layer_paths!r}",
            )
        expected_path_keys = {
            _locator_key(item) for item in expected_layer_paths
        }
        expected_fingerprints = {
            path: sha
            for path, sha in _layer_fingerprint_map(
                expected_layer_stack.get("layers", [])
            ).items()
            if path in expected_path_keys
        }
        configured_identity = (
            deepcopy(dict(env.get("configured_source_identity") or {}))
            if isinstance(env.get("configured_source_identity"), Mapping)
            else {}
        )
        runtime_fingerprints = _layer_fingerprint_map(
            configured_identity.get("observation_layers", [])
        )
        if expected_fingerprints != runtime_fingerprints:
            reject(
                "OBSERVATION_LAYER_REVISION_MISMATCH",
                "configured Resident layer fingerprints do not match current Project layer revisions",
            )

    if _text(session.get("permission_profile_id")) != _text(permission.get("profile_id")):
        reject("SESSION_PERMISSION_PROFILE_MISMATCH", _text(session.get("permission_profile_id")))

    goals_raw = session.get("goals")
    goals = [dict(item) for item in list(goals_raw or []) if isinstance(item, Mapping)]
    if not goals:
        reject("GAMEPLAY_GOALS_REQUIRED", "no goals")
    ids = [_text(item.get("goal_spec_id")) for item in goals]
    if len(ids) != len(set(ids)):
        reject("GAMEPLAY_GOAL_IDS_NOT_UNIQUE", ",".join(ids))

    allowed_capabilities = {
        _text(item)
        for item in list(permission.get("capability_ids", []) or [])
        if _text(item)
    }
    allowed_side_effects = {
        _text(item)
        for item in list(permission.get("allowed_side_effect_policies", []) or [])
        if _text(item)
    }
    required_pairs: set[tuple[str, str]] = set()
    for goal in goals:
        goal_id = _text(goal.get("goal_spec_id"))
        side_effect = _text(goal.get("side_effect_policy"))
        capability_ids = {
            _text(item)
            for item in list(goal.get("capability_ids", []) or [])
            if _text(item)
        }
        if not capability_ids:
            reject("GOAL_CAPABILITY_POOL_EMPTY", goal_id)
        outside = sorted(capability_ids - allowed_capabilities)
        if outside:
            reject("GOAL_CAPABILITY_OUTSIDE_PP1", f"{goal_id}:{','.join(outside)}")
        if side_effect not in allowed_side_effects:
            reject("GOAL_SIDE_EFFECT_OUTSIDE_PP1", f"{goal_id}:{side_effect}")
        required_pairs.update((capability_id, side_effect) for capability_id in capability_ids)

    requested_budget = session.get("requested_budget")
    requested_budget = (
        dict(requested_budget)
        if isinstance(requested_budget, Mapping)
        else {}
    )
    allowed_budget = permission.get("budget")
    allowed_budget = dict(allowed_budget) if isinstance(allowed_budget, Mapping) else {}
    for key in ("max_session_duration_ms", "max_actions", "max_failures"):
        requested_value = int(requested_budget.get(key, 0) or 0)
        allowed_value = int(allowed_budget.get(key, 0) or 0)
        if requested_value < 0 or allowed_value < requested_value:
            reject("SESSION_BUDGET_OUTSIDE_PP1", f"{key}:{requested_value}>{allowed_value}")

    admission_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in permission_admissions:
        if not isinstance(raw, Mapping):
            continue
        item = dict(raw)
        key = (_text(item.get("capability_id")), _text(item.get("side_effect_policy")))
        if all(key):
            admission_by_pair[key] = item
    for pair in sorted(required_pairs):
        result = admission_by_pair.get(pair)
        if result is None:
            reject("PP1_ADMISSION_RESULT_MISSING", f"{pair[0]}:{pair[1]}")
            continue
        if not bool(result.get("admitted", False)):
            reject(
                "PP1_ADMISSION_REJECTED",
                f"{pair[0]}:{pair[1]}:{_text(result.get('reason'))}",
            )

    return {
        "schema": GAMEPLAY_SESSION_ASSEMBLY_SCHEMA,
        "contract": GAMEPLAY_SESSION_ASSEMBLY_CONTRACT,
        "ready": not errors,
        "errors": errors,
        "privilege_integrity": privilege,
        "goal_count": len(goals),
        "goal_spec_ids": ids,
        "required_permission_pairs": [
            {"capability_id": capability_id, "side_effect_policy": side_effect}
            for capability_id, side_effect in sorted(required_pairs)
        ],
        "window_target_status": _text(target.get("status")),
        "window_target_profile_id": target_profile_id,
        "observation_mode": configured_mode,
        "observation_source_blueprint_path": source_path,
        "observation_layer_paths": runtime_layer_paths,
        "observation_layer_fingerprints": [
            {"path": path, "sha256": sha}
            for path, sha in sorted(
                _layer_fingerprint_map(
                    (
                        dict(env.get("configured_source_identity") or {})
                        if isinstance(env.get("configured_source_identity"), Mapping)
                        else {}
                    ).get("observation_layers", [])
                ).items()
            )
        ],
        "observation_layer_stack_sha256": _text(
            (
                dict(env.get("configured_source_identity") or {})
                if isinstance(env.get("configured_source_identity"), Mapping)
                else {}
            ).get("observation_layer_stack_sha256")
        ),
        "permission_profile_id": _text(permission.get("profile_id")),
        "permission_revision": int(permission.get("profile_revision", 0) or 0),
        "permission_content_hash": _text(permission.get("content_hash")),
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "semantic_planner_authority": False,
        "retry_authority": False,
    }


def build_rg0_gameplay_trial_request(
    profile: Mapping[str, Any],
    *,
    goal_spec_id: str,
    scene_path: str,
    operator: str,
    expected: Any,
    goal_intent: str,
    composition_family: str,
    side_effect_policy: str,
    capability_ids: str | Sequence[str],
    requested_budget: Mapping[str, Any] | None = None,
    session_name: str = "Real Gameplay Trial",
) -> dict[str, Any]:
    """Build one RG0 trial by delegating to the existing PP1/AP1 builders.

    The Workbench does not define a second goal/session protocol.  It merely
    supplies human-entered fields to the already-sealed Practice Control Center
    helpers, preserving exact committed PP1 revision/hash and capability scope.
    """

    return build_gameplay_session_request(
        profile,
        goals=[
            {
                "goal_spec_id": goal_spec_id,
                "scene_path": scene_path,
                "operator": operator,
                "expected": deepcopy(expected),
                "goal_intent": goal_intent,
                "composition_family": composition_family,
                "side_effect_policy": side_effect_policy,
                "capability_ids": capability_ids,
            }
        ],
        requested_budget=requested_budget,
        session_name=session_name,
        inter_goal_delay_ms=0,
    )


def project_real_game_vertical_slice_evidence(
    *,
    session: Mapping[str, Any] | None,
    episodes: Sequence[Mapping[str, Any]] = (),
    minimum_goals: int = VERTICAL_SLICE_MIN_GOALS,
    minimum_successful_actions: int = VERTICAL_SLICE_MIN_SUCCESSFUL_CANONICAL_ACTIONS,
    minimum_distinct_capabilities: int = VERTICAL_SLICE_MIN_DISTINCT_CAPABILITIES,
) -> dict[str, Any]:
    """Evaluate whether existing AP1/AP2 evidence proves one real-game slice.

    This is a read-only evidence projection.  It does not decide what action to
    take, does not execute, and does not grant graduation to the underlying
    capabilities.  A passing result means only that one bounded gameplay session
    produced enough canonical, target-stable, multi-goal evidence to count as the
    first Player-1 vertical slice.
    """

    practice = deepcopy(dict(session or {}))
    session_id = _text(practice.get("session_id"))
    records = [
        deepcopy(dict(item))
        for item in episodes
        if isinstance(item, Mapping)
    ]
    scoped_records = [
        item
        for item in records
        if _text(item.get("session_id")) == session_id
    ] if session_id else []

    goal_ids = [
        _text(item)
        for item in list(practice.get("goal_spec_ids", []) or [])
        if _text(item)
    ]
    successful: list[dict[str, Any]] = []
    final_no_action_goals: set[str] = set()
    distinct_capabilities: set[str] = set()
    action_goal_ids: set[str] = set()
    canonical_evidence_incomplete: list[str] = []
    target_lineage_mismatches: list[str] = []
    intervention_outcomes: list[str] = []

    pinned_target_profile_id = _text(practice.get("pinned_target_profile_id"))
    pinned_binding_generation = int(practice.get("pinned_binding_generation", 0) or 0)
    pinned_window_generation = int(practice.get("pinned_window_generation", 0) or 0)

    for item in scoped_records:
        goal_id = _text(item.get("goal_spec_id"))
        outcome_raw = item.get("outcome")
        outcome = dict(outcome_raw) if isinstance(outcome_raw, Mapping) else {}
        outcome_class = _text(outcome.get("class"))
        if outcome_class == "no_action" and goal_id:
            final_no_action_goals.add(goal_id)
        if outcome_class in {"cancelled", "human_takeover", "emergency_stopped"}:
            intervention_outcomes.append(outcome_class)

        environment_raw = item.get("environment")
        environment = dict(environment_raw) if isinstance(environment_raw, Mapping) else {}
        lineage_ok = bool(
            _text(environment.get("target_profile_id")) == pinned_target_profile_id
            and int(environment.get("binding_generation", 0) or 0) == pinned_binding_generation
            and int(environment.get("window_generation", 0) or 0) == pinned_window_generation
        )
        if not lineage_ok:
            target_lineage_mismatches.append(_text(item.get("episode_id")) or goal_id)

        if outcome_class != "success":
            continue
        canonical_raw = item.get("canonical_run")
        canonical = dict(canonical_raw) if isinstance(canonical_raw, Mapping) else {}
        blueprint_raw = item.get("blueprint")
        blueprint = dict(blueprint_raw) if isinstance(blueprint_raw, Mapping) else {}
        proposal_raw = item.get("proposal")
        proposal = dict(proposal_raw) if isinstance(proposal_raw, Mapping) else {}
        before_ref = _text(environment.get("before_scene_ref"))
        before_hash = _text(environment.get("before_scene_hash"))
        decision_ref = _text(environment.get("decision_scene_ref"))
        decision_hash = _text(environment.get("decision_scene_hash"))
        evidence_complete = bool(
            _text(blueprint.get("blueprint_ref"))
            and _text(blueprint.get("blueprint_hash"))
            and _text(canonical.get("run_id"))
            and _text(canonical.get("lifecycle_state")) == "SUCCEEDED"
            and _text(canonical.get("result_ref"))
            and _text(canonical.get("result_hash"))
            and _text(canonical.get("receipt_ref"))
            and _text(canonical.get("receipt_hash"))
            and before_ref
            and before_hash
            and decision_ref
            and decision_hash
        )
        if not evidence_complete:
            canonical_evidence_incomplete.append(
                _text(item.get("episode_id")) or goal_id or "<unknown>"
            )
        successful.append(item)
        if goal_id:
            action_goal_ids.add(goal_id)
        for capability_id in list(proposal.get("capability_ids", []) or []):
            exact = _text(capability_id)
            if exact:
                distinct_capabilities.add(exact)

    expected_episode_sequence = int(practice.get("practice_episode_sequence", 0) or 0)
    projection_error = _text(practice.get("last_practice_episode_projection_error"))

    checks = {
        "session_identity_present": bool(session_id),
        "session_terminal_completed": bool(
            practice.get("terminal", False)
            and _text(practice.get("state")) == "COMPLETED"
        ),
        "all_goals_satisfied_terminal": _text(practice.get("reason"))
        == "PRACTICE_SESSION_ALL_GOALS_SATISFIED",
        "minimum_goal_set": len(goal_ids) >= max(1, int(minimum_goals)),
        "all_declared_goals_confirmed_satisfied": bool(goal_ids)
        and set(goal_ids).issubset(final_no_action_goals),
        "minimum_successful_canonical_actions": len(successful)
        >= max(1, int(minimum_successful_actions)),
        "minimum_distinct_capabilities": len(distinct_capabilities)
        >= max(1, int(minimum_distinct_capabilities)),
        "canonical_evidence_complete": bool(successful)
        and not canonical_evidence_incomplete,
        "target_lineage_stable": bool(scoped_records)
        and not target_lineage_mismatches
        and bool(pinned_target_profile_id)
        and pinned_binding_generation > 0
        and pinned_window_generation > 0,
        "ap2_projection_complete": not projection_error
        and expected_episode_sequence > 0
        and len(scoped_records) == expected_episode_sequence,
        "no_human_or_emergency_intervention": not intervention_outcomes,
    }
    graduated = all(checks.values())

    return {
        "schema": REAL_GAME_VERTICAL_SLICE_EVIDENCE_SCHEMA,
        "contract": REAL_GAME_VERTICAL_SLICE_EVIDENCE_CONTRACT,
        "graduated": graduated,
        "checks": checks,
        "session_id": session_id,
        "session_state": _text(practice.get("state")),
        "session_reason": _text(practice.get("reason")),
        "goal_spec_ids": goal_ids,
        "episode_count": len(scoped_records),
        "successful_canonical_action_count": len(successful),
        "successful_action_goal_spec_ids": sorted(action_goal_ids),
        "distinct_capability_ids": sorted(distinct_capabilities),
        "final_satisfied_goal_spec_ids": sorted(final_no_action_goals),
        "canonical_evidence_incomplete_episode_ids": canonical_evidence_incomplete,
        "target_lineage_mismatch_episode_ids": target_lineage_mismatches,
        "intervention_outcomes": intervention_outcomes,
        "minimums": {
            "goals": max(1, int(minimum_goals)),
            "successful_canonical_actions": max(1, int(minimum_successful_actions)),
            "distinct_capabilities": max(1, int(minimum_distinct_capabilities)),
        },
        "evidence_only": True,
        "capability_promotion_authority": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "semantic_planner_authority": False,
        "retry_authority": False,
    }


def project_player1_terminal_human_summary(
    facts: Mapping[str, Any] | None,
    *,
    technical: bool = True,
) -> str:
    """Render one source-blind terminal Player-1 result from existing AP1/AP2 facts.

    This is presentation-only.  In particular, a successful latest episode is
    not allowed to masquerade as a successful overall Player-1 session.
    """

    payload = deepcopy(dict(facts or {}))
    session_raw = payload.get("session")
    session = deepcopy(dict(session_raw)) if isinstance(session_raw, Mapping) else {}
    session_id = _text(session.get("session_id"))
    session_state = _text(session.get("state")) or "IDLE"
    terminal = bool(session.get("terminal", False))
    if not session_id or not terminal:
        return ""

    latest_raw = payload.get("last_episode")
    latest = deepcopy(dict(latest_raw)) if isinstance(latest_raw, Mapping) else {}
    session_reason = _text(session.get("reason")) or "未提供"
    outcome_class = _text(latest.get("outcome_class")) or "无"
    outcome_reason = _text(latest.get("outcome_reason")) or "未提供"
    canonical_state = _text(latest.get("canonical_lifecycle_state")) or "无"

    goal_satisfied = session_reason in {
        PRACTICE_SESSION_ALL_GOALS_SATISFIED,
        PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS,
    }
    if goal_satisfied:
        conclusion = "结论：本轮 Player-1 已证明 Goal 达成。"
    elif session_state == "FAILED":
        conclusion = "结论：本轮 Player-1 失败；没有证明 Goal 达成。"
    elif session_state == "OBSERVATION_UNCERTAIN":
        conclusion = (
            "结论：动作边界检查未通过，本次输入已阻断；"
            if "PRACTICE_SESSION_CAUSAL_BASELINE_INPUT_REJECTED" in outcome_reason else
            "结论：动作已执行并完成，但观察证据不足，效果尚未证实；"
            if canonical_state == "SUCCEEDED" else
            "结论：观察证据不足，尚不能确认效果；"
        ) + "不会自动重复动作，也未消耗技能失败预算。"
    else:
        conclusion = "结论：本轮会话已结束，但没有证明 Goal 达成。"

    lines = [
        conclusion,
        f"Player-1 会话已结束：{session_state}",
        f"会话原因：{session_reason}",
        f"最近 episode 结果：{outcome_class}",
        f"最近 episode 原因：{outcome_reason}",
        f"最近 canonical run：{canonical_state}",
    ]

    verification_raw = session.get("last_postcondition_verification")
    verification = (
        deepcopy(dict(verification_raw))
        if isinstance(verification_raw, Mapping)
        else {}
    )
    if not technical:
        if goal_satisfied:
            summary = "试跑结束，已验证目标达成。"
        elif session_state == "FAILED":
            summary = "试跑失败，未能证实目标达成。"
        elif session_state == "OBSERVATION_UNCERTAIN":
            summary = conclusion
        else:
            summary = "试跑已停止，未能证实目标达成。"
        result = [summary]
        if session_reason == "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED":
            result.append("已达到允许的失败次数。")
        if verification:
            verified = verification.get("observed") is True
            result.append("最后一次效果检查：" + ("已证实" if verified else "未证实"))
            for key, label in (("before_actual", "操作前"), ("after_actual", "操作后"), ("transition_delta", "变化量")):
                if verification.get(key) is not None:
                    result.append(f"{label}：{verification[key]}")
        if not goal_satisfied:
            result.append("展开「高级 · 工程工具」查看终止原因和逐次验证记录。")
        return "\n".join(result)
    if verification:
        observed = verification.get("observed") is True
        scene_path = _text(verification.get("scene_path"))
        operator = _text(verification.get("operator"))
        reason = _text(verification.get("reason"))
        lines.append(
            "后验验证："
            + ("PASS" if observed else ("UNCERTAIN" if verification.get("outcome") == "OBSERVATION_UNCERTAIN" else "FAIL"))
            + (f" · {reason}" if reason else "")
        )
        if scene_path:
            lines.append(
                "测量："
                + scene_path
                + (f" · operator={operator}" if operator else "")
            )
        if "usable_sample_count" in verification:
            lines.append(f"效果判定：{verification.get('outcome')} · 有效样本 {verification.get('usable_sample_count')}/{verification.get('sample_count')} · 连续确认 {verification.get('confirmation_count')}")
            lines.append(f"观察窗口 {verification.get('verification_window_ms')} ms · deadband={verification.get('numeric_deadband')} · 确认分支={verification.get('confirmed_branch')}")
            for sample in verification.get("samples", [])[-4:]:
                lines.append(f"Frame {sample.get('frame_id')} · usable={sample.get('usable')} · after={sample.get('after')} · delta={sample.get('delta')} · noise={sample.get('noise_only')} · target={sample.get('target_presence')} · availability={sample.get('availability')}")
        has_before = "before_actual" in verification and verification.get("before_actual") is not None
        has_after = "after_actual" in verification and verification.get("after_actual") is not None
        if has_before or has_after:
            before_text = json.dumps(
                verification.get("before_actual"),
                ensure_ascii=False,
                sort_keys=True,
            )
            after_text = json.dumps(
                verification.get("after_actual"),
                ensure_ascii=False,
                sort_keys=True,
            )
            value_line = f"before={before_text} → after={after_text}"
            if verification.get("transition_delta") is not None:
                value_line += " · Δ=" + json.dumps(
                    verification.get("transition_delta"),
                    ensure_ascii=False,
                    sort_keys=True,
                )
            lines.append(value_line)
    if session_reason == "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED" and outcome_class == "failure":
        lines.append(
            "失败预算耗尽只是会话终止原因；真正触发这次失败的直接原因就是上面的“最近 episode 原因”。"
        )
    if outcome_reason == "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS":
        lines.append(
            "这表示当前 Goal 无法由现有已安装 capability 的语义效果在有界规划内组成。"
            "它不是 Runner / 输入失败；不要原样重试，先回到 Goal/技能准备。"
        )
    if "CAUSAL_BASELINE_NOT_CURRENT_AT_ACTION" in outcome_reason:
        lines.append(
            "原因：动作开始时，动作前观察已不满足当前有效性要求。"
            "前后数值有变化也不能证明本次动作产生了效果；需要重新观察并重新准入，系统不会自动重试。"
        )
    if "PRACTICE_SESSION_BASELINE_NOT_CURRENT_AT_ADMISSION" in outcome_reason:
        lines.append(
            "原因：执行准入时无法确认动作前观察仍有效，本次准入被拒绝。"
            "没有据此继续执行或消耗技能失败预算；请重新观察并重新准入。"
        )
    if "PRACTICE_SESSION_CAUSAL_BASELINE_INPUT_REJECTED" in outcome_reason:
        lines.append(
            "原因：即将发送输入时，绑定本次 Run 的动作前证据未通过校验。"
            "该次及后续输入被拒绝；如果此前已有输入，其执行和释放情况以正式回执为准。"
            "系统不会自动重试，也不会用新帧替换动作前证据。"
        )
    if (
        "SCENE_POSTCONDITION_TRANSITION_BASELINE_PATH_REQUIRED" in outcome_reason
        or "PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_PATH_REQUIRED" in outcome_reason
        or "PRACTICE_SESSION_GOAL_TRANSITION_BASELINE_NUMERIC_REQUIRED" in outcome_reason
    ):
        lines.append(
            "这次问题不是“按键没执行”：transition Goal 需要比较动作前后的数值，"
            "但动作前 SceneState 没有可用基准。先把游戏切到该效果可测量的场景，"
            "重新观察后再开始 Player-1；新版会在真实输入前 fail closed。"
        )
    if session_state != "COMPLETED" and outcome_class == "success":
        lines.append(
            "注意：最近一次 episode / canonical 动作成功，不等于整个 Player-1 会话成功；"
            "请以会话终态与会话原因为准。"
        )
    return "\n".join(lines)


def project_rg0_gameplay_trial_facts(
    *,
    window_target: Mapping[str, Any] | None,
    observation: Mapping[str, Any] | None,
    session: Mapping[str, Any] | None,
    environment: Mapping[str, Any] | None = None,
    recent_episodes: Sequence[Mapping[str, Any]] = (),
    now_ms: int | None = None,
    privilege_integrity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project only already-existing product facts for the RG0 UI.

    No PLAN/ADMIT/ACT state is guessed here.  The familiar gameplay timeline is
    presented as a static explanation of the canonical cycle, while the current
    UI state comes only from WindowTarget, Resident observation, AP1 and AP2.
    """

    target = deepcopy(dict(window_target or {}))
    observed = deepcopy(dict(observation or {}))
    practice = deepcopy(dict(session or {}))
    environment_map = deepcopy(dict(environment or {}))
    episodes = [deepcopy(dict(item)) for item in recent_episodes if isinstance(item, Mapping)]
    current_session_id = _text(practice.get("session_id"))
    current_session_episodes = [
        item
        for item in episodes
        if current_session_id
        and _text(item.get("session_id")) == current_session_id
    ]
    # AutonomousPracticeEpisodeProjectionService.recent() preserves durable
    # append order (oldest -> newest) for the bounded tail.  The normal C-end
    # surface must therefore take the last record for the *current* AP1
    # session, never records[0] and never an episode from a previous session.
    latest_episode = current_session_episodes[-1] if current_session_episodes else {}

    started_at_ms = int(practice.get("started_at_ms", 0) or 0)
    terminal_at_ms = int(practice.get("terminal_at_ms", 0) or 0)
    clock_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    effective_end = terminal_at_ms if terminal_at_ms > 0 else clock_ms
    elapsed_ms = max(0, effective_end - started_at_ms) if started_at_ms > 0 else 0

    budget = practice.get("requested_budget")
    budget = deepcopy(dict(budget)) if isinstance(budget, Mapping) else {}
    outcome = latest_episode.get("outcome")
    outcome = deepcopy(dict(outcome)) if isinstance(outcome, Mapping) else {}
    proposal = latest_episode.get("proposal")
    proposal = deepcopy(dict(proposal)) if isinstance(proposal, Mapping) else {}
    canonical = latest_episode.get("canonical_run")
    canonical = deepcopy(dict(canonical)) if isinstance(canonical, Mapping) else {}

    scene_state = observed.get("scene_state")
    scene_state = deepcopy(dict(scene_state)) if isinstance(scene_state, Mapping) else {}

    return {
        "schema": GAMEPLAY_TRIAL_WORKBENCH_SCHEMA,
        "contract": GAMEPLAY_TRIAL_WORKBENCH_CONTRACT,
        "target": {
            "status": _text(target.get("status")),
            "profile_id": _text(target.get("active_profile_id")),
            "binding_generation": int(target.get("binding_generation", 0) or 0),
            "window_generation": int(target.get("window_generation", 0) or 0),
            "privilege_integrity": deepcopy(dict(privilege_integrity or {})),
        },
        "observation": {
            "ok": bool(observed.get("ok", False)),
            "reason": _text(observed.get("reason")),
            "scene_state": scene_state,
        },
        "environment": {
            "last_observation": deepcopy(dict(environment_map.get("last_observation") or {}))
            if isinstance(environment_map.get("last_observation"), Mapping) else {},
            "configured_mode": _text(environment_map.get("configured_mode")),
            "effective_mode": _text(environment_map.get("effective_mode")),
            "source_blueprint_path": _text(environment_map.get("source_blueprint_path")),
            "active_task": bool(environment_map.get("active_task", False)),
            "observation_thread_alive": bool(
                environment_map.get("observation_thread_alive", False)
            ),
            "active_observation_session_id": _text(
                environment_map.get("active_observation_session_id")
            ),
            "observation_generation": int(
                environment_map.get("observation_generation", 0) or 0
            ),
            "observation_count": int(
                environment_map.get("observation_count", 0) or 0
            ),
            "observation_layer_paths": [
                _text(item)
                for item in list(environment_map.get("observation_layer_paths", []) or [])
                if _text(item)
            ],
            "configured_source_identity": deepcopy(
                dict(environment_map.get("configured_source_identity") or {})
            ) if isinstance(environment_map.get("configured_source_identity"), Mapping) else {},
            "last_observation_source_identity": deepcopy(
                dict(environment_map.get("last_observation_source_identity") or {})
            ) if isinstance(environment_map.get("last_observation_source_identity"), Mapping) else {},
            "last_invalidation_reason": _text(
                environment_map.get("last_invalidation_reason")
            ),
            "last_error": _text(environment_map.get("last_error")),
        },
        "session": {
            "session_id": _text(practice.get("session_id")),
            "state": _text(practice.get("state")) or "IDLE",
            "reason": _text(practice.get("reason")),
            "terminal": bool(practice.get("terminal", False)),
            "current_goal_spec_id": _text(practice.get("current_goal_spec_id")),
            "current_run_id": _text(practice.get("current_run_id")),
            "action_count": int(practice.get("action_count", 0) or 0),
            "failure_count": int(practice.get("failure_count", 0) or 0),
            "no_op_count": int(practice.get("no_op_count", 0) or 0),
            "elapsed_ms": elapsed_ms,
            "budget": budget,
            "completion_policy": _text(practice.get("completion_policy"))
            or PRACTICE_COMPLETION_BUDGET_BOUND,
            "inter_goal_delay_ms": int(
                practice.get("inter_goal_delay_ms", 0) or 0
            ),
            "last_postcondition_verification": deepcopy(
                dict(practice.get("last_postcondition_verification") or {})
            )
            if isinstance(
                practice.get("last_postcondition_verification"),
                Mapping,
            )
            else {},
        },
        "last_episode": {
            "episode_id": _text(latest_episode.get("episode_id")),
            "session_id": _text(latest_episode.get("session_id")),
            "attempt_sequence": int(latest_episode.get("attempt_sequence", 0) or 0),
            "capability_ids": [
                _text(item)
                for item in list(proposal.get("capability_ids", []) or [])
                if _text(item)
            ],
            "outcome_class": _text(outcome.get("class")),
            "outcome_reason": _text(outcome.get("reason")),
            "canonical_run_id": _text(canonical.get("run_id")),
            "canonical_lifecycle_state": _text(canonical.get("lifecycle_state")),
        },
        "timeline": [
            "OBSERVE",
            "PLAN",
            "ADMIT",
            "ACT",
            "VERIFY",
            "REOBSERVE",
        ],
        "timeline_is_explanatory_only": True,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "semantic_planner_authority": False,
        "retry_authority": False,
    }



def project_rg1_live_evidence(
    *,
    visual: Mapping[str, Any] | None,
    observation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project Resident-owned gameplay visual evidence without creating capture.

    H06 accepts both the historical CONTROL_VISUAL_CURRENT descriptor and the
    canonical CONTROL_OBSERVE_ONCE_WITH_VISUAL response. New Gameplay consumers
    use the latter: SceneState, detached frame and PNG artifact must prove one
    Resident observation-session identity and one exact frame lineage. Qt owns
    no CaptureService, LiveCaptureLabelSession, FrameLease, provider or producer.
    """

    visual_map = deepcopy(dict(visual or {}))
    nested_visual_raw = visual_map.get("visual")
    nested_visual = (
        deepcopy(dict(nested_visual_raw))
        if isinstance(nested_visual_raw, Mapping)
        else {}
    )
    observed = deepcopy(dict(observation or {}))
    if not observed:
        paired_observation_raw = visual_map.get("observation")
        if isinstance(paired_observation_raw, Mapping):
            observed = deepcopy(dict(paired_observation_raw))

    artifact_raw = visual_map.get("artifact")
    if not isinstance(artifact_raw, Mapping):
        artifact_raw = nested_visual.get("artifact")
    artifact = deepcopy(dict(artifact_raw)) if isinstance(artifact_raw, Mapping) else {}

    source_raw = nested_visual.get("source") if nested_visual else visual_map.get("source")
    source = deepcopy(dict(source_raw)) if isinstance(source_raw, Mapping) else {}
    manifest_raw = source.get("frame_manifest")
    manifest = deepcopy(dict(manifest_raw)) if isinstance(manifest_raw, Mapping) else {}

    scene_raw = observed.get("scene_state")
    if not isinstance(scene_raw, Mapping):
        scene_raw = visual_map.get("scene_state")
    scene = deepcopy(dict(scene_raw)) if isinstance(scene_raw, Mapping) else {}
    perception = scene.get("perception")
    perception = deepcopy(dict(perception)) if isinstance(perception, Mapping) else {}
    scene_manifest_raw = perception.get("frame_manifest")
    scene_manifest = (
        deepcopy(dict(scene_manifest_raw))
        if isinstance(scene_manifest_raw, Mapping)
        else {}
    )

    visual_frame_id = _text(manifest.get("frame_id"))
    scene_frame_id = _text(scene.get("frame_id") or scene_manifest.get("frame_id"))
    identity_fields = (
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
    )
    identity_checks = {
        "frame_id": bool(
            visual_frame_id
            and scene_frame_id
            and visual_frame_id == scene_frame_id
        )
    }
    for key in identity_fields:
        if key not in manifest:
            continue
        identity_checks[key] = bool(
            key in scene_manifest
            and str(scene_manifest.get(key)) == str(manifest.get(key))
        )
    paired = bool(identity_checks) and all(identity_checks.values())

    observation_session_id = _text(observed.get("observation_session_id"))
    detached_session_id = _text(source.get("observation_session_id"))
    artifact_session_id = _text(artifact.get("source_observation_session_id"))
    session_ids = [
        item
        for item in (
            observation_session_id,
            detached_session_id,
            artifact_session_id,
        )
        if item
    ]
    session_identity_count = len(set(session_ids))
    same_observation_session = bool(
        len(session_ids) == 3 and session_identity_count == 1
    )
    single_detached_source_frame = bool(
        visual_map.get("single_detached_source_frame", False)
        or nested_visual.get("single_detached_source_frame", False)
    )
    session_summary_raw = observed.get("session_summary")
    session_summary = (
        deepcopy(dict(session_summary_raw))
        if isinstance(session_summary_raw, Mapping)
        else {}
    )
    capture_activity_raw = session_summary.get("capture_activity")
    capture_activity = (
        deepcopy(dict(capture_activity_raw))
        if isinstance(capture_activity_raw, Mapping)
        else {}
    )
    authoritative_required = bool(visual_map.get("observation_evidence", False))
    producer_accounting_proven = bool(
        same_observation_session
        and single_detached_source_frame
        and paired
        and capture_activity
    )

    safety_flags = {
        "second_capture_producer": bool(
            visual_map.get("second_capture_producer", False)
            or nested_visual.get("second_capture_producer", False)
            or artifact.get("second_capture_producer", False)
        ),
        "framelease_escaped": bool(
            visual_map.get("framelease_escaped", False)
            or nested_visual.get("framelease_escaped", False)
            or artifact.get("framelease_persisted", False)
        ),
        "live_capture_state_persisted": bool(
            artifact.get("live_capture_state_persisted", False)
        ),
        "raw_pixel_payload_in_control_response": bool(
            visual_map.get("raw_pixel_payload_in_control_response", False)
            or nested_visual.get("raw_pixel_payload_in_control_response", False)
            or artifact.get("raw_pixel_payload_in_control_response", False)
            or source.get("payload_exposed_in_mapping", False)
        ),
        "model_invoked": bool(
            visual_map.get("model_invoked", False)
            or nested_visual.get("model_invoked", False)
            or artifact.get("model_invoked", False)
        ),
        "execution_authority": bool(
            visual_map.get("execution_authority", False)
            or nested_visual.get("execution_authority", False)
            or artifact.get("execution_authority", False)
        ),
        "input_authority": bool(
            visual_map.get("input_authority", False)
            or nested_visual.get("input_authority", False)
            or artifact.get("input_authority", False)
        ),
        "shell_authority": bool(artifact.get("shell_authority", False)),
        "durable_memory": artifact.get("durable_memory") is not False,
        "artifact_not_ephemeral": artifact.get("ephemeral") is not True,
        "source_direct_input_authority": source.get("direct_input_authority") is not False,
        "source_runner_authority": source.get("runner_authority") is not False,
        "source_boundary_incomplete": not (
            source.get("payload_exposed_in_mapping") is False
            and source.get("second_capture_producer") is False
            and source.get("framelease_escaped") is False
        ),
        "artifact_boundary_incomplete": not (
            artifact.get("raw_pixel_payload_in_control_response") is False
            and artifact.get("framelease_persisted") is False
            and artifact.get("live_capture_state_persisted") is False
            and artifact.get("second_capture_producer") is False
            and artifact.get("model_invoked") is False
            and artifact.get("execution_authority") is False
            and artifact.get("input_authority") is False
            and artifact.get("shell_authority") is False
        ),
    }
    boundary_clean = not any(safety_flags.values())
    artifact_ready = bool(
        _text(artifact.get("artifact_id"))
        and _text(artifact.get("path"))
        and _text(artifact.get("mime_type")) == "image/png"
        and int(artifact.get("width", 0) or 0) > 0
        and int(artifact.get("height", 0) or 0) > 0
        and int(artifact.get("byte_size", 0) or 0) > 0
        and _text(artifact.get("sha256"))
    )
    visual_ok = bool(visual_map.get("ok", False))
    evidence_ok = bool(
        visual_ok
        and boundary_clean
        and artifact_ready
        and (producer_accounting_proven if authoritative_required else True)
    )
    overlay_admitted = bool(
        evidence_ok
        and paired
        and bool(scene.get("fresh", False))
    )
    reason = _text(visual_map.get("reason"))
    if visual_ok and not artifact_ready:
        reason = "RG1_VISUAL_ARTIFACT_INVALID"
    elif (
        visual_ok
        and artifact_ready
        and boundary_clean
        and authoritative_required
        and not producer_accounting_proven
    ):
        reason = "GAMEPLAY_AUTHORITATIVE_VISUAL_ACCOUNTING_UNPROVEN"

    return {
        "schema": GAMEPLAY_TRIAL_LIVE_EVIDENCE_SCHEMA,
        "contract": GAMEPLAY_TRIAL_LIVE_EVIDENCE_CONTRACT,
        "visual_subscription_contract": GAMEPLAY_AUTHORITATIVE_VISUAL_SUBSCRIPTION_CONTRACT,
        "ok": evidence_ok,
        "reason": reason,
        "artifact": {
            "artifact_id": _text(artifact.get("artifact_id")),
            "path": _text(artifact.get("path")),
            "mime_type": _text(artifact.get("mime_type")),
            "width": int(artifact.get("width", 0) or 0),
            "height": int(artifact.get("height", 0) or 0),
            "byte_size": int(artifact.get("byte_size", 0) or 0),
            "sha256": _text(artifact.get("sha256")),
            "created_at_ms": int(artifact.get("created_at_ms", 0) or 0),
            "expires_at_ms": int(artifact.get("expires_at_ms", 0) or 0),
            "role": _text(artifact.get("role")),
            "ephemeral": bool(artifact.get("ephemeral", True)),
            "durable_memory": bool(artifact.get("durable_memory", False)),
        },
        "frame": {
            key: deepcopy(manifest.get(key))
            for key in (
                "frame_id",
                "backend_id",
                "backend_generation",
                "source_generation",
                "device_generation",
                "window_generation",
                "materialization_id",
                "coordinate_space",
                "capture_region",
                "content_size",
                "pixel_format",
                "byte_size",
                "frame_age_ms",
            )
            if key in manifest
        },
        "scene": {
            "available": bool(scene),
            "fresh": bool(scene.get("fresh", False)),
            "frame_id": scene_frame_id,
            "observed_at_ms": int(scene.get("observed_at_ms", 0) or 0),
            "expires_at_ms": int(scene.get("expires_at_ms", 0) or 0),
        },
        "producer_accounting": {
            "observation_session_id": observation_session_id,
            "detached_observation_session_id": detached_session_id,
            "artifact_source_observation_session_id": artifact_session_id,
            "session_identity_count": session_identity_count,
            "same_observation_session": same_observation_session,
            "single_detached_source_frame": single_detached_source_frame,
            "capture_activity": capture_activity,
            "materialization_id": _text(manifest.get("materialization_id")),
            "frame_id": visual_frame_id,
        },
        "authoritative_visual_subscription_required": authoritative_required,
        "authoritative_visual_subscription_proven": producer_accounting_proven,
        "scene_visual_frame_identity_match": paired,
        "frame_identity_checks": identity_checks,
        "overlay_admitted": overlay_admitted,
        "boundary_clean": boundary_clean,
        "artifact_ready": artifact_ready,
        **safety_flags,
        "capture_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "semantic_planner_authority": False,
        "retry_authority": False,
    }

def open_gameplay_trial_workbench(parent: Any, controller: Any) -> Any:  # pragma: no cover - Windows Qt
    """Open the detachable V4.490 Real Gameplay Trial assembly Workbench."""

    try:
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtWidgets import (
            QAbstractItemView,
            QCheckBox,
            QComboBox,
            QDialog,
            QDialogButtonBox,
            QDoubleSpinBox,
            QFileDialog,
            QFormLayout,
            QGridLayout,
            QGroupBox,
            QHeaderView,
            QHBoxLayout,
            QInputDialog,
            QLabel,
            QLineEdit,
            QListWidget,
            QListWidgetItem,
            QMessageBox,
            QPlainTextEdit,
            QPushButton,
            QScrollArea,
        QSizePolicy,
        QSplitter,
            QSpinBox,
            QStackedWidget,
            QTabWidget,
            QTableWidget,
            QTableWidgetItem,
            QVBoxLayout,
            QWidget,
        )
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"PySide6 is required for Real Gameplay Trial Workbench: {exc}") from exc

    from automation_studio.authoritative_visual_live_client import (
        AuthoritativeVisualLiveClient,
    )
    from automation_studio.ui_qt.authoritative_live_canvas import (
        INTERACTION_ACCEPTED_DETECTION,
        INTERACTION_INSPECT,
        INTERACTION_NONE,
        INTERACTION_REGION,
        AuthoritativeLiveCanvasWidget,
    )
    from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
    from automation_studio.authoritative_visual_live_client import window_target_visual_identity
    from automation_studio.authoritative_visual_recording import (
        AuthoritativeVisualRecording, inspect_recording_location, recording_subdirectory,
    )
    from automation_studio.authoritative_video_recording import AuthoritativeVideoRecording, VideoRecordingOptions

    from automation_studio.ui_qt.workbench_windows import existing_workbench, show_workbench
    existing = existing_workbench(parent, "gameplay_trial")
    if existing is not None:
        return existing

    dialog = QDialog(parent)
    dialog.setWindowTitle("コヨリ · 实机试跑与动作教学工作台")
    dialog.resize(1540, 940)
    root = QVBoxLayout(dialog)

    header = QHBoxLayout()
    title = QLabel("实机试跑", dialog)
    title.setStyleSheet("font-size: 18pt; font-weight: 700;")
    status_badge = QLabel("任务：未运行", dialog)
    status_badge.setObjectName("gameplayTaskStatus")
    status_badge.setToolTip("这里只显示任务进度。窗口、画面和识别状态见左侧向导。")
    status_badge.setStyleSheet(
        "font-weight: 700; padding: 6px 10px; border-radius: 9px; background: #202a36;"
    )
    budget_label = QLabel("0 秒 · 动作 0 · 失败 0", dialog)
    advanced_toggle = QPushButton("高级 · 工程工具", dialog)
    advanced_toggle.setObjectName("gameplayAdvancedTools")
    advanced_toggle.setCheckable(True)
    advanced_toggle.setChecked(False)
    advanced_toggle.setToolTip(
        "展开左侧「高级」可管理练习许可、目标、预算和输入诊断；右侧「状态」可查看取证与感知控制。"
    )
    header.addWidget(title)
    header.addStretch(1)
    header.addWidget(status_badge)
    header.addWidget(budget_label)
    header.addWidget(advanced_toggle)
    root.addLayout(header)

    note = QLabel(
        "快速采集只提供画面。要识别目标，请使用带观察器的蓝图。"
        "输入方式需手动选择，预检与运行结果可在下方分别查看。",
        dialog,
    )
    note.setWordWrap(True)
    note.setStyleSheet("color: #8f9cad;")

    koyori_project_manifest_path = getattr(
        controller, "koyori_project_manifest_path", None
    )
    project_context_defaults: dict[str, Any] = {}
    if koyori_project_manifest_path is not None:
        project_context_defaults = project_gameplay_workbench_defaults(
            koyori_project_manifest_path
        )
    context_observation_blueprint_path = str(
        project_context_defaults.get("observation_blueprint_path", "") or ""
    )
    context_gameplay_blueprint_path = str(
        project_context_defaults.get("gameplay_blueprint_path", "") or ""
    )
    context_training_dataset_path = str(
        project_context_defaults.get("training_dataset_path", "") or ""
    )

    project_context_label = QLabel(dialog)
    project_context_label.setWordWrap(True)
    project_context_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    project_context_label.setStyleSheet("color: #8a9aa8;")
    if project_context_defaults:
        observation_label = (
            Path(context_observation_blueprint_path).name
            if context_observation_blueprint_path
            else (
                str(project_context_defaults.get("observation_blueprint_status", "UNSET"))
                if project_context_defaults.get("observation_blueprint_configured", False)
                else "未设置"
            )
        )
        gameplay_label = (
            Path(context_gameplay_blueprint_path).name
            if context_gameplay_blueprint_path
            else (
                str(project_context_defaults.get("gameplay_blueprint_status", "UNSET"))
                if project_context_defaults.get("gameplay_blueprint_configured", False)
                else "未设置"
            )
        )
        dataset_label = (
            Path(context_training_dataset_path).name
            if context_training_dataset_path
            else (
                str(project_context_defaults.get("training_dataset_status", "UNSET"))
                if project_context_defaults.get("training_dataset_configured", False)
                else "未设置"
            )
        )
        project_context_label.setText(
            "Project Context · "
            f"project={project_context_defaults.get('project_id', '')} · "
            f"Observation={observation_label} · "
            f"Gameplay={gameplay_label} · "
            f"Dataset={dataset_label} · "
            f"WindowTarget={project_context_defaults.get('window_target_profile_id', '') or '未设置'}"
        )
    else:
        project_context_label.setText(
            "未加载 Koyori Project Context；保留现有手动 Workbench 路径。"
        )

    guide_group = QGroupBox(dialog)
    guide_layout = QVBoxLayout(guide_group)
    guide_summary = QLabel(
        "读取项目和窗口状态后显示下一步。",
        guide_group,
    )
    guide_summary.setWordWrap(True)
    guide_summary.setObjectName("gameplayGuideNextStep")
    guide_summary.setMaximumHeight(110)
    guide_summary.setStyleSheet(
        "color: #d9e7dd; background: #162019; border: 1px solid #334b39; "
        "border-radius: 8px; padding: 8px;"
    )
    guide_stages = QPlainTextEdit(guide_group)
    guide_stages.setObjectName("gameplayGuideStatus")
    guide_stages.setReadOnly(True)
    guide_stages.setMinimumHeight(84)
    guide_stages.setMaximumHeight(16777215)
    guide_stages.setPlaceholderText(
        "等待读取窗口和观察状态。"
    )
    guide_button_row = QHBoxLayout()
    guide_refresh_button = QPushButton("刷新指南", guide_group)
    guide_next_button = QPushButton("下一步", guide_group)
    guide_next_button.setMinimumHeight(38)
    guide_next_button.setEnabled(False)
    guide_button_row.addWidget(guide_refresh_button)
    guide_button_row.addStretch(1)
    guide_button_row.addWidget(guide_next_button)
    guide_layout.addWidget(guide_summary)
    guide_layout.addLayout(guide_button_row)
    guide_layout.addWidget(guide_stages, 1)
    verified_skill_review_button = QPushButton("审核已验证技能…", guide_group)
    verified_skill_review_button.setObjectName("verifiedSkillReview")
    installed_skill_selection_button = QPushButton("选择已安装技能 / 设置权限…", guide_group)
    installed_skill_selection_button.setObjectName("selectInstalledSkills")
    guide_layout.addWidget(installed_skill_selection_button)

    outcome_group = QGroupBox("结果 / 验证", dialog)
    outcome_layout = QVBoxLayout(outcome_group)
    outcome_summary_output = QPlainTextEdit(outcome_group)
    outcome_summary_output.setReadOnly(True)

    outcome_summary_output.setPlaceholderText(
        "先检查是否可以开始。测试结束后，这里会分别显示执行结果、效果验证和数值变化。"
    )
    outcome_layout.addWidget(outcome_summary_output)

    input_method_group = QGroupBox("③ 选输入与受控试跑", dialog)
    input_method_layout = QVBoxLayout(input_method_group)
    input_method_layout.setContentsMargins(8, 6, 8, 6)
    input_method_layout.setSpacing(4)
    input_method_note = QLabel(
        "请亲自选定输入方式。不会自动切换，预检不发送按键。",
        input_method_group,
    )
    input_method_note.setWordWrap(True)
    input_method_note.setStyleSheet("color: #c7d3dd;")
    input_method_layout.addWidget(input_method_note)

    # -------------------------------------------------------------- setup
    setup_group = QGroupBox("高级 · 练习许可、目标与预算", dialog)
    setup = QFormLayout(setup_group)
    setup.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
    setup.setHorizontalSpacing(6)
    setup.setVerticalSpacing(6)

    target_summary = QPlainTextEdit(setup_group)
    target_summary.setReadOnly(True)
    target_summary.setMaximumHeight(120)
    setup.addRow("绑定目标窗口", target_summary)

    observation_provider_select = QComboBox(setup_group)
    observation_apply_button = QPushButton("绑定全局窗口…", dialog)
    observation_apply_button.setToolTip("查看全局生效的窗口与画面来源。绑定后还需单独登记到项目。")
    observation_meter_button = QPushButton("制作数值条观察器…", setup_group)
    observation_meter_button.setToolTip("通过 RGB 覆盖率快速制作血条/能量条等标量观察器。")
    observation_use_saved_button = QPushButton("选用独立观察蓝图…", setup_group)
    observation_use_saved_button.setToolTip("直接选用蓝图工作台已装配好的正式观察蓝图。")
    setup.addRow("画面采集方式", observation_provider_select)

    observation_path = QLineEdit(setup_group)
    observation_path.setPlaceholderText(
        "快速采集方案，或蓝图工作台已装配的正式观察蓝图"
    )
    observation_path.setReadOnly(True)
    if context_observation_blueprint_path:
        observation_path.setText(context_observation_blueprint_path)
    configure_observation_button = QPushButton("应用按需观察配置", setup_group)
    configure_observation_button.setToolTip("将上方观察蓝图以 ON_DEMAND 模式挂载到 Resident（仅观察，不执行输入）。")
    observation_row = QHBoxLayout()
    observation_row.addWidget(observation_path, 1)
    observation_row.addWidget(configure_observation_button)
    setup.addRow("观察蓝图", observation_row)

    observation_graph_status = QLabel("未选择观察蓝图", setup_group)
    observation_graph_status.setWordWrap(True)
    observation_graph_status.setStyleSheet("color: #8f9cad;")
    setup.addRow("观察图状态", observation_graph_status)

    output_backend_advanced_hint = QLabel(
        "显式选择输入方式后，这里会显示对应输出通道（OutputTransport）的技术诊断。",
        setup_group,
    )
    output_backend_advanced_hint.setWordWrap(True)
    output_backend_advanced_hint.setStyleSheet("color: #8f9cad;")
    setup.addRow("输出通道诊断", output_backend_advanced_hint)

    output_backend_select = QComboBox(input_method_group)
    output_backend_select.setMinimumWidth(0)
    output_backend_select.setObjectName("gameplayInputMethod")
    output_backend_select.setPlaceholderText("请选择输入方式")
    output_backend_select.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    output_backend_status = QLabel("尚未显式选择输入方式", input_method_group)
    output_backend_status.setWordWrap(True)
    refresh_io_button = QPushButton("刷新输入方式", input_method_group)
    refresh_io_button.setToolTip("重新读取当前主机可用的桌面输入后端与驱动状态。")
    input_method_choice_row = QHBoxLayout()
    input_method_choice_row.addWidget(output_backend_select, 1)
    input_method_choice_row.addWidget(refresh_io_button)
    input_method_layout.addLayout(input_method_choice_row)
    input_method_layout.addWidget(output_backend_status)
    input_method_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    profile_select = QComboBox(setup_group)
    create_pp1_button = QPushButton("按当前窗口新建练习许可", setup_group)
    create_pp1_button.setToolTip("基于当前已绑定目标窗口新建一条练习许可配置（PP1）。")
    refresh_profiles_button = QPushButton("刷新许可列表", setup_group)
    refresh_profiles_button.setObjectName("gameplayRefreshPermissions")
    refresh_profiles_button.setToolTip("重新读取已保存的练习许可配置。")
    profile_box = QVBoxLayout()
    profile_box.setSpacing(4)
    profile_box.addWidget(profile_select)
    profile_buttons_row = QHBoxLayout()
    profile_buttons_row.addWidget(create_pp1_button, 1)
    profile_buttons_row.addWidget(refresh_profiles_button)
    profile_box.addLayout(profile_buttons_row)
    setup.addRow("练习许可配置", profile_box)

    body_action_button = QPushButton("制作基础按键动作…", setup_group)
    body_action_button.setToolTip("新建一条确定性基础按键动作蓝图（仅定义怎么按，经验证与审核后才进入能力库）。")
    body_vocabulary_button = QPushButton("管理基础动作与蓝图…", setup_group)
    body_vocabulary_button.setToolTip("查看、导入、实测验证并管理当前项目的身体基础动作。")
    body_action_hint = QLabel(
        "基础动作只定义按键方式。通过实跑验证效果并经人工审核后，才可加入能力库用于练习。",
        setup_group,
    )
    body_action_hint.setWordWrap(True)
    body_action_hint.setStyleSheet("color: #8f9cad;")
    body_action_box = QVBoxLayout()
    body_action_box.setSpacing(4)
    body_action_row = QHBoxLayout()
    body_action_row.addWidget(body_action_button, 1)
    body_action_row.addWidget(body_vocabulary_button, 1)
    body_action_box.addLayout(body_action_row)
    body_action_box.addWidget(body_action_hint)
    setup.addRow("基础动作", body_action_box)

    session_name = QLineEdit("实机试跑会话", setup_group)
    setup.addRow("会话名称", session_name)

    skill_pool_output = QPlainTextEdit(setup_group)
    skill_pool_output.setReadOnly(True)
    skill_pool_output.setMaximumHeight(110)
    skill_pool_output.setPlaceholderText(
        "先选择练习许可，查看允许使用的技能。此处顺序不决定执行顺序。"
    )
    setup.addRow("获准使用的技能", skill_pool_output)

    goal_table = QTableWidget(0, 4, setup_group)
    goal_table.setHorizontalHeaderLabels(["目标 ID", "判定条件", "意图", "技能数"])
    goal_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    goal_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    goal_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    goal_table.verticalHeader().setVisible(False)
    goal_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    goal_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    goal_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    goal_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
    goal_table.setMinimumHeight(190)
    setup.addRow("目标集合", goal_table)

    goal_buttons = QHBoxLayout()
    add_goal_button = QPushButton("+ 添加目标", setup_group)
    add_goal_button.setToolTip("新增一条可验证的场景目标。")
    edit_goal_button = QPushButton("编辑目标", setup_group)
    edit_goal_button.setToolTip("修改当前选中的场景目标。")
    remove_goal_button = QPushButton("删除目标", setup_group)
    remove_goal_button.setToolTip("从当前试跑配置中移除所选目标。")
    goal_buttons.addWidget(add_goal_button)
    goal_buttons.addWidget(edit_goal_button)
    goal_buttons.addWidget(remove_goal_button)
    setup.addRow("", goal_buttons)

    run_mode_select = QComboBox(setup_group)
    run_mode_select.addItem(
        "单轮验收 · 首次观察到目标达成即停",
        PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS,
    )
    run_mode_select.addItem(
        "连续练习 · 按预算上限运行",
        PRACTICE_COMPLETION_BUDGET_BOUND,
    )
    setup.addRow("运行模式", run_mode_select)

    pacing_ms = QSpinBox(setup_group)
    pacing_ms.setRange(0, 15_000)
    pacing_ms.setValue(DEFAULT_TRIAL_PACING_MS)
    pacing_ms.setSuffix(" ms")
    setup.addRow("动作 / 重试间隔", pacing_ms)

    duration_s = QSpinBox(setup_group)
    duration_s.setRange(1, 8 * 60 * 60)
    duration_s.setValue(DEFAULT_TRIAL_BUDGET["max_session_duration_ms"] // 1000)
    duration_s.setSuffix(" 秒")
    max_actions = QSpinBox(setup_group)
    max_actions.setRange(1, 100_000)
    max_actions.setValue(DEFAULT_TRIAL_BUDGET["max_actions"])
    max_actions.setSuffix(" 次")
    max_failures = QSpinBox(setup_group)
    max_failures.setRange(0, 10_000)
    max_failures.setValue(DEFAULT_TRIAL_BUDGET["max_failures"])
    max_failures.setSuffix(" 次")
    budget_row = QGridLayout()
    budget_row.setHorizontalSpacing(6)
    budget_row.setVerticalSpacing(4)
    for row, (name, editor) in enumerate((("时长上限", duration_s), ("动作上限", max_actions), ("可恢复失败", max_failures))):
        budget_row.addWidget(QLabel(name, setup_group), row, 0)
        budget_row.addWidget(editor, row, 1)
    setup.addRow("安全预算", budget_row)

    preflight_button = QPushButton("检查是否可以开始", input_method_group)
    preflight_button.setToolTip(
        "Advanced: Gameplay Assembly Preflight。只读取现有 WindowTarget / Observation / PP1 / Goal / admission 事实。"
    )
    diagnostics_tabs = QTabWidget(setup_group)

    human_summary_output = QPlainTextEdit(diagnostics_tabs)
    human_summary_output.setReadOnly(True)
    human_summary_output.setPlaceholderText(
        "这里会先用人类语言说明：发生了什么、是否成功、接下来做什么。"
    )
    technical_details_output = QPlainTextEdit(diagnostics_tabs)
    technical_details_output.setReadOnly(True)
    technical_details_output.setPlaceholderText(
        "结构化技术详情：保留 lifecycle / reason code / profile / SceneState 等 canonical 字段。"
    )
    preflight_output = QPlainTextEdit(diagnostics_tabs)
    preflight_output.setReadOnly(True)
    preflight_output.setPlaceholderText(
        "Advanced：原始 Gameplay Assembly Preflight 投影。"
    )
    io_diagnostics_output = QPlainTextEdit(diagnostics_tabs)
    io_diagnostics_output.setReadOnly(True)
    io_diagnostics_output.setPlaceholderText(
        "Advanced：CaptureProvider / OutputTransport / target / dispatch / terminal run 诊断；"
        "Game Effect 单独标记为 UNKNOWN，直到有后验验证证据。"
    )
    raw_run_output = QPlainTextEdit(diagnostics_tabs)
    raw_run_output.setReadOnly(True)
    raw_run_output.setPlaceholderText(
        "完整 canonical submission / terminal snapshot / raw transport evidence。"
    )
    diagnostics_tabs.addTab(human_summary_output, "结果")
    diagnostics_tabs.addTab(technical_details_output, "详情")
    diagnostics_tabs.addTab(preflight_output, "预检")
    diagnostics_tabs.addTab(io_diagnostics_output, "I/O")
    diagnostics_tabs.addTab(raw_run_output, "JSON")
    diagnostics_tabs.setMaximumHeight(300)
    start_button = QPushButton("开始一次测试", input_method_group)
    start_button.setToolTip(
        "Advanced: START PLAYER-1 · Multi-Goal AP1。仍走现有 PP1/AP1 → canonical Runner 路径。"
    )
    start_button.setMinimumHeight(44)
    preflight_button.setObjectName("gameplayPreflight")
    start_button.setObjectName("gameplayStartTrial")
    input_method_layout.addWidget(preflight_button)
    input_method_layout.addWidget(start_button)
    setup.addRow("结果与证据", diagnostics_tabs)

    # -------------------------------------------------------------- game view
    game_group = QGroupBox(
        "② 录制素材或冻结标定",
        dialog,
    )
    game_layout = QVBoxLayout(game_group)

    view_mode_row = QHBoxLayout()
    view_mode_row.addWidget(QLabel("画面来源", game_group))
    view_mode_select = QComboBox(game_group)
    view_mode_select.setObjectName("gameplayViewMode")
    view_mode_select.addItem("实时画面", "LIVE")
    view_mode_select.addItem("录像回放（只读）", "REPLAY")
    view_mode_row.addWidget(view_mode_select, 1)
    game_layout.addLayout(view_mode_row)

    recording_row = QHBoxLayout()
    recording_mode = QComboBox(game_group)
    recording_mode.setObjectName("gameplayRecordingMode")
    recording_mode.addItem("逐帧录制", "frames")
    recording_mode.addItem("连续录像（H.264）", "video")
    recording_mode.setToolTip("逐帧录制便于回看和标注；连续录像按真实时间保存视频。")
    recording_row.addWidget(recording_mode)
    recording_location_button = QPushButton("保存位置…", game_group)
    recording_location_button.setObjectName("gameplayRecordingLocation")
    recording_location_button.setToolTip("仅设置后续录像的保存位置。回放已保存录像请切到「录像回放」→ 打开已有录像…。")
    recording_start_button = QPushButton("开始录制", game_group)
    recording_start_button.setObjectName("gameplayRecordingStart")
    recording_stop_button = QPushButton("停止并保存", game_group)
    recording_stop_button.setObjectName("gameplayRecordingSave")
    recording_stop_button.setEnabled(False)
    video_start_button = QPushButton("开始录制", game_group)
    video_start_button.setObjectName("gameplayVideoRecordingStart")
    video_duration = QComboBox(game_group)
    video_duration.setObjectName("gameplayVideoDuration")
    for minutes in (10, 30, 60): video_duration.addItem(f"最长 {minutes} 分钟", minutes * 60)
    video_duration.setCurrentIndex(1)
    video_quality = QComboBox(game_group)
    video_quality.setObjectName("gameplayVideoQuality")
    for label, rate in (("标准 · 8 Mbps", 8), ("清晰 · 16 Mbps", 16), ("高细节 · 24 Mbps", 24)):
        video_quality.addItem(label, rate)
    video_quality.setCurrentIndex(1)
    video_budget = QSpinBox(game_group)
    video_budget.setObjectName("gameplayVideoDiskBudget")
    video_budget.setRange(1, 64); video_budget.setValue(16); video_budget.setSuffix(" GiB 总预算")
    video_budget.setToolTip("包括临时压缩片段、MP4 封装和正式保存的副本空间；不会耗尽保留空间。")
    video_free = QSpinBox(game_group)
    video_free.setObjectName("gameplayVideoFreeSpace")
    video_free.setRange(1, 64); video_free.setValue(1); video_free.setSuffix(" GiB 保留空间")
    recording_cancel_button = QPushButton("取消录制", game_group)
    recording_cancel_button.hide()
    recording_cancel_button.setObjectName("gameplayRecordingCancel")
    for button in (recording_location_button, recording_start_button, video_start_button,
                   recording_stop_button, recording_cancel_button):
        recording_row.addWidget(button)
    game_layout.addLayout(recording_row)
    video_options = QWidget(game_group)
    video_row = QHBoxLayout(video_options)
    video_row.setContentsMargins(0, 0, 0, 0)
    for widget in (video_duration, video_quality, video_budget, video_free):
        video_row.addWidget(widget)
    game_layout.addWidget(video_options)

    def show_recording_mode() -> None:
        video = recording_mode.currentData() == "video"
        recording_start_button.setVisible(not video)
        video_start_button.setVisible(video)
        video_options.setVisible(video)

    recording_mode.currentIndexChanged.connect(show_recording_mode)
    show_recording_mode()
    video_recovery_button = QPushButton("手动保存已确认的视频片段到回放", game_group)
    video_recovery_button.setObjectName("gameplayVideoRecoverySave")
    video_recovery_button.setVisible(False)
    game_layout.addWidget(video_recovery_button)
    recording_start_button.setToolTip("逐帧保存画面。需要连续视频时，请先切换录制模式。")
    recording_status = QLabel("先选保存位置，再开始录制。冻结或停止画面会中止未保存的录制。", game_group)
    recording_status.setObjectName("gameplayRecordingStatus")
    recording_status.setWordWrap(True)
    game_layout.addWidget(recording_status)

    live_canvas = AuthoritativeLiveCanvasWidget(game_group)
    live_canvas.setStyleSheet(
        "border: 1px solid #2c3645; border-radius: 8px; background: #11161d;"
    )
    live_canvas_status = QLabel(
        "等待连接当前窗口画面。",
        game_group,
    )
    live_canvas_status.setWordWrap(True)
    live_canvas_status.setStyleSheet("color: #8f9cad;")

    current_window_label = QLabel("当前窗口：等待读取", game_group)
    current_window_label.setObjectName("gameplayCurrentWindow")
    current_window_label.setWordWrap(True)
    observation_error_label = QLabel(game_group)
    observation_error_label.setObjectName("gameplayObservationError")
    observation_error_label.setWordWrap(True)
    observation_error_label.setVisible(False)
    current_window_diagnostics = QPlainTextEdit(game_group)
    current_window_diagnostics.setObjectName("gameplayWindowTargetDiagnostics")
    current_window_diagnostics.setReadOnly(True)
    current_window_diagnostics.setMaximumHeight(140)

    live_control_strip = QWidget(game_group)
    live_buttons = QVBoxLayout(live_control_strip)
    live_buttons.setContentsMargins(0, 0, 0, 0)
    live_buttons.setSpacing(6)
    live_buttons_primary = QHBoxLayout()
    live_buttons_secondary = QHBoxLayout()
    live_start_button = QPushButton("恢复实时画面", game_group)
    live_start_button.setToolTip("订阅并持续显示当前绑定窗口的实时共享画面。")
    bound_window_preview_button = QPushButton("快速采集画面…", game_group)
    bound_window_preview_button.setObjectName("gameplayBoundWindowPreview")
    bound_window_preview_button.setToolTip("显式选择 CaptureProvider，复用标准 capture-only Blueprint 与 Resident 观察；不更改 Project 关联，不发送输入。")
    window_reresolve_button = QPushButton("重新解析当前窗口", game_group)
    window_reresolve_button.setObjectName("gameplayWindowTargetReresolve")
    window_reresolve_button.setToolTip("由同一 Resident 重新解析已绑定 Profile；失败不会选择其他窗口或恢复旧租约。")
    window_reresolve_button.setEnabled(False)
    live_model_admission_button = QPushButton("确认模型用于当前观察", game_group)
    live_freeze_button = QPushButton("冻结画面", game_group)
    live_freeze_button.setToolTip("定格当前画面以便框选区域或制作模板（不会暂停 Resident 后台感知）。")
    live_stop_button = QPushButton("停止画布", game_group)
    live_stop_button.setToolTip("停止当前实时预览画布的帧订阅。")
    live_model_admission_button.setVisible(False)
    live_model_admission_button.setEnabled(False)
    live_freeze_button.setEnabled(False)
    live_stop_button.setEnabled(False)
    live_buttons_primary.addWidget(live_start_button)
    live_buttons_primary.addWidget(live_freeze_button)
    live_buttons_primary.addWidget(live_stop_button)
    live_buttons_primary.addStretch(1)
    canvas_fit_button = QPushButton("自适应", game_group)
    canvas_fit_button.setToolTip("缩放画面以完整适应画布视口。")
    canvas_one_to_one_button = QPushButton("100%", game_group)
    canvas_one_to_one_button.setToolTip("按 1:1 原始像素比例显示画面。")
    canvas_zoom_out_button = QPushButton("−", game_group)
    canvas_zoom_in_button = QPushButton("+", game_group)
    canvas_zoom_label = QLabel("自适应", game_group)
    canvas_zoom_label.setMinimumWidth(48)
    canvas_zoom_out_button.setFixedWidth(34)
    canvas_zoom_in_button.setFixedWidth(34)
    live_buttons_primary.addWidget(canvas_fit_button)
    live_buttons_primary.addWidget(canvas_one_to_one_button)
    live_buttons_primary.addWidget(canvas_zoom_out_button)
    live_buttons_primary.addWidget(canvas_zoom_in_button)
    live_buttons_primary.addWidget(canvas_zoom_label)
    live_buttons_secondary.addWidget(live_model_admission_button)
    live_buttons_secondary.addStretch(1)
    live_buttons.addLayout(live_buttons_primary)
    live_buttons.addLayout(live_buttons_secondary)

    advanced_live_group = QGroupBox(
        "高级 · 画面取证与场景状态",
        game_group,
    )
    advanced_live_layout = QVBoxLayout(advanced_live_group)
    advanced_evidence_buttons = QHBoxLayout()
    visual_button = QPushButton("精确取证快照", advanced_live_group)
    visual_button.setToolTip("采集并核对同帧画面与 SceneState 身份的精确只读快照。")
    observe_button = QPushButton("观察一次场景", advanced_live_group)
    observe_button.setToolTip("通过 Resident 正式观察链读取一次最新的 SceneState。")
    advanced_evidence_buttons.addWidget(visual_button, 1)
    advanced_evidence_buttons.addWidget(observe_button, 1)

    demand_row = QVBoxLayout()
    demand_row.setSpacing(6)
    demand_mode_row = QHBoxLayout()
    demand_mode_row.addWidget(QLabel("叠加层模式", advanced_live_group))
    overlay_demand_select = QComboBox(advanced_live_group)
    overlay_demand_select.addItem("叠加层实时刷新 (Live)", "LIVE")
    overlay_demand_select.addItem("叠加层保持当前 (Hold)", "HOLD")
    overlay_demand_select.addItem("隐藏叠加层 (Hide)", "HIDE")
    demand_mode_row.addWidget(overlay_demand_select, 1)
    demand_button_row = QHBoxLayout()
    perception_pause_button = QPushButton("暂停后台感知", advanced_live_group)
    perception_pause_button.setToolTip("显式暂停空闲态的 Resident 持续感知（切回按需模式）。")
    perception_resume_button = QPushButton("恢复后台感知", advanced_live_group)
    perception_resume_button.setToolTip("恢复 Resident 的持续观察刷新。")
    demand_button_row.addWidget(perception_pause_button, 1)
    demand_button_row.addWidget(perception_resume_button, 1)
    demand_status = QLabel(
        "后台感知状态由观察服务提供。",
        advanced_live_group,
    )
    demand_status.setWordWrap(True)
    demand_status.setStyleSheet("color: #8f9cad;")
    demand_row.addLayout(demand_mode_row)
    demand_row.addLayout(demand_button_row)
    demand_row.addWidget(demand_status)

    interaction_row = QHBoxLayout()
    canvas_tool_label = QLabel("画布工具", game_group)
    interaction_row.addWidget(canvas_tool_label)
    canvas_tool_select = QComboBox(game_group)
    canvas_tool_select.addItem("查看点位坐标", INTERACTION_INSPECT)
    canvas_tool_select.addItem("框选区域", INTERACTION_REGION)
    canvas_tool_select.addItem("点选已识别目标", INTERACTION_ACCEPTED_DETECTION)
    canvas_tool_select.addItem("仅浏览画面", INTERACTION_NONE)
    canvas_clear_button = QPushButton("清除选区", game_group)
    canvas_clear_button.setToolTip("清除当前在画布上框选的区域或选中的检测框。")
    interaction_note = QLabel(
        "点选或框选本身只记录像素与标准坐标，不会改动文件；"
        "先点击「冻结画面」，再点下方按钮才会进入正式制作流程。",
        game_group,
    )
    interaction_note.setWordWrap(True)
    interaction_note.setStyleSheet("color: #8f9cad;")
    interaction_row.addWidget(canvas_tool_select, 1)
    interaction_row.addWidget(canvas_clear_button)

    authoring_row = QVBoxLayout()
    canvas_meter_button = QPushButton("制作数值条测量…", game_group)
    canvas_meter_button.setToolTip("从当前冻结区域制作数值条观察器（Author Meter from Frozen Region）")
    canvas_template_button = QPushButton("制作图像模板…", game_group)
    canvas_template_button.setToolTip("从当前冻结区域制作图像模板（Author Template from Frozen Region）")
    canvas_target_button = QPushButton(
        "制作动态目标…",
        game_group,
    )
    canvas_target_button.setToolTip(
        "从当前冻结检测框制作动态场景目标（Author Dynamic Target from Frozen Detection）"
    )
    canvas_hard_sample_button = QPushButton(
        "误识别 → 加入困难样本…",
        game_group,
    )
    canvas_hard_sample_button.setToolTip(
        "将当前误检帧送入训练数据集作为困难样本复查（Wrong Detection → Add Hard Sample）"
    )
    canvas_meter_button.setEnabled(False)
    canvas_template_button.setEnabled(False)
    canvas_target_button.setEnabled(False)
    canvas_hard_sample_button.setEnabled(False)
    canvas_authoring_note = QLabel(
        "手动冻结后可框选数值条或图像模板，点选识别框可标目标或记录误识别。",
        game_group,
    )
    canvas_authoring_note.setWordWrap(True)
    canvas_authoring_note.setStyleSheet("color: #8f9cad;")
    authoring_row.addWidget(canvas_meter_button)
    authoring_row.addWidget(canvas_template_button)
    authoring_row.addWidget(canvas_target_button)
    authoring_row.addWidget(canvas_hard_sample_button)

    canvas_interaction_output = QPlainTextEdit(advanced_live_group)
    canvas_interaction_output.setReadOnly(True)
    canvas_interaction_output.setMaximumHeight(110)
    canvas_interaction_output.setPlaceholderText(
        "点击画面检查精确坐标，或切换「框选区域」在画面上拖框。"
        "拖框或点选检测框都不会自动写入文件，需先冻结画面再确认制作。"
    )

    visual_meta = QPlainTextEdit(advanced_live_group)
    visual_meta.setReadOnly(True)
    visual_meta.setMaximumHeight(120)
    visual_meta.setPlaceholderText(
        "实时画布元数据、租约代数与帧编号会显示在这里（像素通过有界共享内存传输，这里仅显示元数据）。"
    )

    scene_output = QPlainTextEdit(advanced_live_group)
    scene_output.setReadOnly(True)
    scene_output.setMinimumHeight(110)
    scene_output.setPlaceholderText(
        "这里显示 Resident 正式观察链输出的原始 SceneState 事实。"
    )

    advanced_live_layout.addLayout(advanced_evidence_buttons)
    advanced_live_layout.addLayout(demand_row)
    advanced_live_layout.addWidget(canvas_interaction_output)
    advanced_live_layout.addWidget(current_window_diagnostics)
    advanced_live_layout.addWidget(visual_meta)
    advanced_live_layout.addWidget(scene_output, 1)

    live_scroll = QScrollArea(game_group)
    live_scroll.setWidgetResizable(False)
    live_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
    live_scroll.setWidget(live_canvas)
    live_canvas.setMinimumSize(320, 180)

    view_stack = QStackedWidget(game_group)
    view_stack.setObjectName("gameplayViewStack")
    view_stack.addWidget(live_scroll)
    replay_view = ProjectReplayReviewWidget(
        lambda: getattr(controller, "koyori_project_manifest_path", None), game_group,
        open_blueprint=getattr(controller, "launch_blueprint_studio", None),
        practice_controller=controller,
    )
    view_stack.addWidget(replay_view)
    game_layout.addWidget(view_stack, 1)
    advanced_live_layout.insertWidget(0, current_window_label)
    game_layout.addWidget(observation_error_label)
    game_layout.addWidget(live_canvas_status)
    game_layout.addWidget(live_control_strip)
    recognition_row = QHBoxLayout()
    recognition_source_button = QPushButton("登记到项目…", game_group)
    recognition_source_button.setObjectName("gameplayRecognitionSource")
    recognition_source_button.setToolTip("打开当前项目的窗口和识别资源登记页。登记与应用画面来源分别确认。")
    temporal_profile_button = QPushButton("启用时间跟踪…", game_group)
    target_skill_button = QPushButton("目标技能…", game_group)
    target_skill_button.setObjectName("gameplayTargetSkill")
    temporal_profile_button.setObjectName("gameplayTemporalProfile")
    temporal_profile_button.setToolTip("从项目识别来源生成独立的 Temporal Profile 版本；预览确认后采用，不改写原 Blueprint。")
    recognition_interval = QSpinBox(game_group)
    recognition_interval.setObjectName("gameplayRecognitionInterval")
    recognition_interval.setRange(250, 10000)
    recognition_interval.setSingleStep(250)
    recognition_interval.setValue(1000)
    recognition_interval.setSuffix(" ms")
    recognition_interval.setToolTip("复用 Resident 观察间隔；停止后点击 Resume Live 生效，不为每帧调用聊天模型。")
    recognition_evidence_button = QPushButton("查看识别结果", game_group)
    recognition_evidence_button.setObjectName("gameplayRecognitionEvidence")
    advanced_live_layout.addWidget(temporal_profile_button)
    recognition_row.addWidget(QLabel("观察间隔", advanced_live_group))
    recognition_row.addWidget(recognition_interval)
    recognition_row.addWidget(recognition_evidence_button)
    advanced_live_layout.addLayout(recognition_row)
    recognition_status = QLabel(game_group)
    recognition_status.setObjectName("gameplayRecognitionStatus")
    recognition_status.setWordWrap(True)
    advanced_live_layout.addWidget(recognition_status)

    # -------------------------------------------------------------- decision
    decision_group = QGroupBox("高级 · コヨリ 决策与运行事实", dialog)
    decision_layout = QVBoxLayout(decision_group)
    decision_output = QPlainTextEdit(decision_group)
    decision_output.setReadOnly(True)
    decision_output.setPlaceholderText(
        "只显示 AP1 当前 goal/run 与 AP2 最近已发生的 capability/outcome；"
        "不猜测尚未公开的内部状态。"
    )
    refresh_button = QPushButton("刷新产品运行事实", decision_group)
    refresh_button.setToolTip("从 Resident 读取最新会话状态与已发生动作回执。")
    vertical_slice_button = QPushButton("评估实机垂直闭环证据", decision_group)
    vertical_slice_button.setToolTip("读取本次实机试跑的 AP2 证据，核验多目标与释键完整性。")
    vertical_slice_output = QPlainTextEdit(decision_group)
    vertical_slice_output.setReadOnly(True)
    vertical_slice_output.setMaximumHeight(240)
    vertical_slice_output.setPlaceholderText(
        "实机 AP1 会话结束后读取该会话的 AP2 证据。"
        "通过要求多目标最终满足、多个成功正式动作、多个不同能力、"
        "完整来源血统、稳定窗口身份，且未发生人工接管或急停。"
    )
    decision_layout.addWidget(decision_output, 2)
    decision_layout.addWidget(refresh_button)
    decision_layout.addWidget(vertical_slice_button)
    decision_layout.addWidget(vertical_slice_output, 1)

    # -------------------------------------------------------------- canonical cycle + controls
    timeline = QLabel(
        "观察 → 规划 → 准入 → 执行 → 验证 → 再观察",
        dialog,
    )
    timeline.setWordWrap(True)
    timeline.setStyleSheet(
        "padding: 10px; border: 1px solid #2c3645; border-radius: 10px; font-weight: 600;"
    )
    pause_button = QPushButton("暂停", dialog)
    resume_button = QPushButton("继续", dialog)
    takeover_button = QPushButton("人工接管", dialog)
    stop_button = QPushButton("停止", dialog)
    emergency_button = QPushButton("紧急停止", dialog)
    emergency_button.setStyleSheet("font-weight: 700;")
    for button in (
        pause_button,
        resume_button,
        takeover_button,
        stop_button,
        emergency_button,
    ):
        button.setMinimumHeight(38)
        button.setEnabled(False)
        button.setToolTip("当前没有可控制的实机试跑会话。")
    workspace_splitter = QSplitter(Qt.Orientation.Horizontal, dialog)
    workspace_splitter.setChildrenCollapsible(False)

    left_shell = QWidget(workspace_splitter)
    left_shell.setMinimumWidth(275)
    left_shell_layout = QVBoxLayout(left_shell)
    left_shell_layout.setContentsMargins(0, 0, 0, 0)
    project_identity_summary = QLabel(left_shell)
    project_identity_summary.setObjectName("gameplayProjectIdentity")
    project_identity_summary.setWordWrap(True)
    project_identity_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    window_group = QGroupBox("① 窗口与画面", left_shell)
    for step in (window_group, game_group, input_method_group):
        step.setStyleSheet("QGroupBox { font-weight: 600; color: #bddafa; }")
    window_layout = QVBoxLayout(window_group)
    window_layout.addWidget(project_identity_summary)
    window_actions = QHBoxLayout()
    window_actions.addWidget(observation_apply_button)
    window_actions.addWidget(recognition_source_button)
    window_layout.addLayout(window_actions)
    capture_actions = QHBoxLayout()
    capture_actions.addWidget(bound_window_preview_button)
    capture_actions.addWidget(window_reresolve_button)
    window_layout.addLayout(capture_actions)
    capture_note = QLabel(
        "快速采集保存在应用目录 generated_blueprints/，登记到项目后仍是外部引用。",
        window_group,
    )
    capture_note.setWordWrap(True)
    capture_note.setStyleSheet("color: #a9b8ca;")
    window_layout.addWidget(capture_note)
    left_shell_layout.addWidget(window_group)
    left_tabs = QTabWidget(left_shell)
    left_tabs.addTab(guide_group, "向导")

    left_tools_container = QWidget(left_tabs)
    left_tools_layout = QVBoxLayout(left_tools_container)
    left_tools_layout.setContentsMargins(8, 8, 8, 8)
    left_tools_layout.addLayout(interaction_row)
    left_tools_layout.addWidget(interaction_note)
    canvas_authoring_title = QLabel("冻结标定", left_tools_container)
    canvas_authoring_title.setStyleSheet("font-weight: 700; margin-top: 8px;")
    left_tools_layout.addWidget(canvas_authoring_title)
    left_tools_layout.addLayout(authoring_row)
    left_tools_layout.addWidget(canvas_authoring_note)
    select_region_button = QPushButton("框选区域", left_tools_container)
    select_detection_button = QPushButton("点选识别框", left_tools_container)
    selection_actions = QHBoxLayout()
    selection_actions.addWidget(select_region_button)
    selection_actions.addWidget(select_detection_button)
    left_tools_layout.insertLayout(3, selection_actions)
    left_tools_layout.addWidget(target_skill_button)
    left_tools_layout.addStretch(1)

    observation_preparation = QWidget(guide_group)
    observation_preparation.setObjectName("gameplayObservationPreparation")
    observation_preparation_layout = QVBoxLayout(observation_preparation)
    observation_preparation_layout.setContentsMargins(0, 0, 0, 0)
    observation_source_note = QLabel("仅采集画面不能叠加识别层。请选择带识别观察器的蓝图，或制作数值条观察器。", observation_preparation)
    observation_source_note.setObjectName("gameplayObservationSourceNote")
    observation_source_note.setWordWrap(True)
    observation_preparation_layout.addWidget(observation_source_note)
    observation_actions = QHBoxLayout()
    observation_actions.addWidget(observation_use_saved_button)
    observation_actions.addWidget(observation_meter_button)
    observation_meter_button.setToolTip("根据颜色覆盖率制作数值条观察器，无需训练模型。")
    observation_preparation_layout.addLayout(observation_actions)
    guide_layout.insertWidget(0, observation_preparation)
    left_tools_scroll = QScrollArea(left_tabs)
    left_tools_scroll.setWidgetResizable(True)
    left_tools_scroll.setHorizontalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    left_tools_scroll.setWidget(left_tools_container)
    left_tools_tab_index = left_tabs.addTab(left_tools_scroll, "画布工具")

    left_layers_scroll = QScrollArea(left_tabs)
    left_layers_scroll.setWidgetResizable(True)
    left_layers_container = QWidget(left_layers_scroll)
    left_layers_scroll.setWidget(left_layers_container)
    left_layers_layout = QVBoxLayout(left_layers_container)
    left_layers_layout.setContentsMargins(8, 8, 8, 8)
    layer_base_label = QLabel("尚未加载项目观察配置", left_layers_container)
    layer_base_label.setWordWrap(True)
    layer_base_label.setStyleSheet(
        "color: #d9e7dd; background: #162019; border: 1px solid #334b39; "
        "border-radius: 7px; padding: 7px;"
    )
    layer_stack_summary = QLabel(
        "等待读取项目图层。",
        left_layers_container,
    )
    layer_stack_summary.setWordWrap(True)
    layer_stack_summary.setStyleSheet("color: #8f9cad;")

    layer_table = QTableWidget(0, 4, left_layers_container)
    layer_table.setHorizontalHeaderLabels(["启用", "类型", "图层", "版本"])
    layer_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    layer_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    layer_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    layer_table.verticalHeader().setVisible(False)
    layer_table.horizontalHeader().setSectionResizeMode(
        0, QHeaderView.ResizeMode.ResizeToContents
    )
    layer_table.horizontalHeader().setSectionResizeMode(
        1, QHeaderView.ResizeMode.ResizeToContents
    )
    layer_table.horizontalHeader().setSectionResizeMode(
        2, QHeaderView.ResizeMode.Stretch
    )
    layer_table.horizontalHeader().setSectionResizeMode(
        3, QHeaderView.ResizeMode.ResizeToContents
    )
    layer_table.setMinimumHeight(180)

    layer_details = QPlainTextEdit(left_layers_container)
    layer_details.setReadOnly(True)
    layer_details.setMaximumHeight(155)
    layer_details.setPlaceholderText(
        "选择图层可查看类型、版本、识别方式和区域。"
    )

    layer_button_row = QGridLayout()
    layer_refresh_button = QPushButton("刷新", left_layers_container)
    layer_toggle_button = QPushButton("启用 / 禁用", left_layers_container)
    layer_reauthor_button = QPushButton("在画布更新", left_layers_container)
    layer_delete_button = QPushButton("删除…", left_layers_container)
    layer_toggle_button.setEnabled(False)
    layer_reauthor_button.setEnabled(False)
    layer_delete_button.setEnabled(False)
    layer_button_row.addWidget(layer_refresh_button, 0, 0)
    layer_button_row.addWidget(layer_toggle_button, 0, 1)
    layer_button_row.addWidget(layer_reauthor_button, 1, 0)
    layer_button_row.addWidget(layer_delete_button, 1, 1)

    layer_order_note = QLabel(
        "图层按标识自动排序，不能手动调整。启用、停用或删除会更新当前项目。",
        left_layers_container,
    )
    layer_order_note.setWordWrap(True)
    layer_order_note.setStyleSheet("color: #8f9cad;")

    left_layers_layout.addWidget(layer_base_label)
    left_layers_layout.addWidget(layer_stack_summary)
    left_layers_layout.addWidget(layer_table, 1)
    left_layers_layout.addWidget(layer_details)
    left_layers_layout.addLayout(layer_button_row)
    left_layers_layout.addWidget(layer_order_note)
    left_layers_tab_index = left_tabs.addTab(left_layers_scroll, "图层")

    semantic_facts_surface = QWidget(left_tabs)
    semantic_facts_layout = QVBoxLayout(semantic_facts_surface)
    semantic_facts_status = QLabel("尚未检查", semantic_facts_surface)
    semantic_facts_status.setObjectName("semanticFactsStatus")
    semantic_facts_status.setWordWrap(True)
    semantic_facts_refresh = QPushButton("检查观察事实", semantic_facts_surface)
    semantic_facts_refresh.setObjectName("semanticFactsRefresh")
    semantic_facts_refresh.setToolTip("读取保存配置与已发布记录，不触发新的观察或输入")
    semantic_facts_fresh_preview = QPushButton("获取一次新观察", semantic_facts_surface)
    semantic_facts_fresh_preview.setObjectName("semanticFactsFreshPreview")
    semantic_facts_fresh_preview.setToolTip(
        "只读取一次新画面，不会发送输入或判定操作成功。"
    )
    semantic_authoring_hint = QLabel(
        "先检查已配置的数值条和模板。需要当前值时点击「获取一次新观察」。验证技能时可选择动作前后的条件。",
        semantic_facts_surface,
    )
    semantic_authoring_hint.setWordWrap(True)
    semantic_authoring_hint.setStyleSheet("color: #8f9cad;")
    semantic_facts_table = QTableWidget(0, 4, semantic_facts_surface)
    semantic_facts_table.setObjectName("semanticFactsTable")
    semantic_facts_table.setHorizontalHeaderLabels(["事实", "配置", "最近值", "记录状态"])
    semantic_facts_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    semantic_facts_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    semantic_facts_table.verticalHeader().setVisible(False)
    semantic_facts_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    semantic_facts_table.horizontalHeader().setMinimumSectionSize(40)
    semantic_facts_layout.addWidget(semantic_facts_status)
    semantic_fact_button_row = QHBoxLayout()
    semantic_fact_button_row.addWidget(semantic_facts_refresh)
    semantic_fact_button_row.addWidget(semantic_facts_fresh_preview)
    semantic_facts_layout.addLayout(semantic_fact_button_row)
    semantic_facts_layout.addWidget(semantic_authoring_hint)
    semantic_facts_layout.addWidget(semantic_facts_table, 1)
    left_tabs.addTab(semantic_facts_surface, "观察事实")

    left_advanced_container = QWidget(left_tabs)
    left_advanced_layout = QVBoxLayout(left_advanced_container)
    left_advanced_layout.setContentsMargins(4, 6, 4, 6)
    left_advanced_layout.addWidget(project_context_label)
    left_advanced_layout.addWidget(note)
    left_advanced_layout.addWidget(setup_group, 1)
    left_advanced_layout.addWidget(timeline)
    left_advanced_scroll = QScrollArea(left_tabs)
    left_advanced_scroll.setWidgetResizable(True)
    left_advanced_scroll.setWidget(left_advanced_container)
    left_advanced_tab_index = left_tabs.addTab(left_advanced_scroll, "高级")
    left_shell_layout.addWidget(left_tabs, 1)

    center_shell = QWidget(workspace_splitter)
    center_shell.setMinimumWidth(620)
    center_shell_layout = QVBoxLayout(center_shell)
    center_shell_layout.setContentsMargins(0, 0, 0, 0)
    center_shell_layout.addWidget(game_group, 1)

    right_shell = QWidget(workspace_splitter)
    right_shell.setMinimumWidth(290)
    right_shell_layout = QVBoxLayout(right_shell)
    right_shell_layout.setContentsMargins(0, 0, 0, 0)
    right_tabs = QTabWidget(right_shell)

    right_result_tab_index = right_tabs.addTab(outcome_group, "结果")
    right_replay_tab_index = right_tabs.addTab(replay_view.evidence_widget, "回放证据")
    right_tabs.setTabVisible(right_replay_tab_index, False)
    right_teaching_tab_index = replay_view.dock_teaching_editor(right_tabs)

    right_status_container = QWidget(right_tabs)
    right_status_layout = QVBoxLayout(right_status_container)
    right_status_layout.setContentsMargins(6, 6, 6, 6)
    right_status_layout.setSpacing(8)
    right_status_layout.addWidget(decision_group)
    right_status_layout.addWidget(advanced_live_group)
    right_status_layout.addStretch(1)
    right_status_scroll = QScrollArea(right_tabs)
    right_status_scroll.setWidgetResizable(True)
    right_status_scroll.setWidget(right_status_container)
    right_status_tab_index = right_tabs.addTab(right_status_scroll, "状态")

    right_shell_layout.addWidget(input_method_group)
    right_shell_layout.addWidget(right_tabs, 1)
    right_shell_layout.addWidget(verified_skill_review_button)

    controls_widget = QWidget(right_shell)
    controls_workspace_layout = QGridLayout(controls_widget)
    controls_workspace_layout.setContentsMargins(0, 0, 0, 0)
    controls_workspace_layout.setHorizontalSpacing(6)
    controls_workspace_layout.setVerticalSpacing(6)
    controls_workspace_layout.addWidget(pause_button, 0, 0)
    controls_workspace_layout.addWidget(resume_button, 0, 1)
    controls_workspace_layout.addWidget(takeover_button, 1, 0)
    controls_workspace_layout.addWidget(stop_button, 1, 1)
    controls_workspace_layout.addWidget(emergency_button, 2, 0, 1, 2)
    right_shell_layout.addWidget(controls_widget)

    workspace_splitter.addWidget(left_shell)
    workspace_splitter.addWidget(center_shell)
    workspace_splitter.addWidget(right_shell)
    workspace_splitter.setStretchFactor(0, 0)
    workspace_splitter.setStretchFactor(1, 1)
    workspace_splitter.setStretchFactor(2, 0)
    workspace_splitter.setSizes([320, 980, 340])
    root.addWidget(workspace_splitter, 1)

    state: dict[str, Any] = {
        "gameplay_view_mode": "LIVE",
        "profiles": [],
        "session_id": "",
        "observation": {},
        "visual": {},
        "live_evidence": {},
        "facts": {},
        "goal_drafts": [],
        "last_preflight": {},
        "last_terminal_result_session_id": "",
        "vertical_slice_evidence": {},
        "installed_capability_choices": {},
        "body_vocabulary": {},
        "verified_gameplay_skill_status": {},
        "guided_progression": {},
        "last_authored_body_action": {},
        "gameplay_io_catalog": {},
        "selected_capture_provider": "",
        "selected_output_backend": "",
        "observation_blueprint_inspection": {},
        "last_io_diagnostics": {},
        "verified_gameplay_skill_candidates": {},
        "last_verified_gameplay_skill": {},
        "verified_gameplay_form_memory": {},
        "semantic_fact_projection": {},
        "semantic_fresh_preview": {},
        "project_context_defaults": dict(project_context_defaults),
        "live_canvas_last_frame": {},
        "live_canvas_last_error": "",
        "live_canvas_base_status": "",
        "live_canvas_interaction": {},
        "live_canvas_overlay": {},
        "live_canvas_overlay_revision": 0,
        "live_canvas_layer_overlays": {},
        "live_canvas_view_state": "STOPPED",
        "live_canvas_overlay_demand": "LIVE",
        "live_canvas_auto_frozen": False,
        "live_canvas_hidden_ticks": 0,
        "visual_demand": {},
        "last_canvas_authoring": {},
        "last_canvas_target_intent": {},
        "guided_required_measurement_key": "",
        "guided_required_template_key": "",
        "selected_observation_layer_key": "",
        "observation_layer_stack": {},
        "canvas_zoom_mode": "FIT",
        "canvas_zoom_factor": 1.0,
        "live_preview_interval_ms": 1000,
        "live_preview_cadence_owned": False,
        "live_preview_restore": {},
        "context_target_state": "UNKNOWN",
        "context_target_expected_profile_id": "",
        "context_target_active_profile_id": "",
        "visual_context_key": None,
        "project_resource_admitted": False,
        "project_execution_admitted": False,
        "execution_context_retired": False,
    }

    recording_state: dict[str, Any] = {"job": None, "dataset": None, "location": None,
        "handled": False, "closed": False, "project_key": ""}

    def abort_recording(reason: str) -> None:
        job = recording_state["job"]
        if job is not None:
            job.abort(reason)

    def choose_recording_location() -> None:
        job = recording_state["job"]
        if job is not None and not job.snapshot()["done"]:
            return
        manifest = getattr(controller, "koyori_project_manifest_path", None)
        # Browse relative to the currently selected portable Project, never a
        # cached previous Project or a machine-specific drive. No implicit save.
        browse_root = str(Path(manifest).resolve().parent / "Assets" / "Datasets") if manifest else ""
        if recording_state["dataset"] is not None:
            browse_root = str(recording_state["dataset"])
        selected = QFileDialog.getExistingDirectory(dialog, "选择录像保存位置", browse_root)
        if selected:
            recording_state["dataset"] = recording_state["location"] = None
            poll_recording_status()
            try:
                location = inspect_recording_location(selected)
                if location.kind == "EXISTING":
                    accepted = QMessageBox.question(dialog, "追加新录制段",
                        f"已找到录像资源：{location.display_name}\n{location.root}\n"
                        "是否在此追加新的录制段？原有帧不会覆盖。",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                    if accepted != QMessageBox.Yes:
                        recording_status.setText("已取消追加；请明确选择保存位置。")
                        return
                elif location.kind == "NONEMPTY":
                    child = recording_subdirectory(location.root)
                    accepted = QMessageBox.question(dialog, "使用独立录制子目录",
                        f"这个文件夹包含普通文件，不能直接用作录像资源。\n"
                        f"是否使用下面的独立子目录？\n{child}\n"
                        "原有文件不会覆盖或混入录像；仅在停止并保存时创建录像资源。",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                    if accepted != QMessageBox.Yes:
                        recording_status.setText("已取消创建录制子目录；原有文件保持原样。")
                        return
                    location = inspect_recording_location(child)
                    if location.kind != "NEW":
                        raise GameplayTrialWorkbenchError("录制子目录已被占用；请重新选择保存位置。")
                recording_state["dataset"], recording_state["location"] = location.root, location
                recording_state["handled"] = True  # a prior finished job must not replace this selection
                mode_label = "追加新录制段" if location.kind == "EXISTING" else "停止并保存时创建新录像资源"
                recording_status.setText(f"录像保存位置：{location.root}\n{mode_label}；这里只设置保存目的地，不切换回放来源。"
                    "\n回放已保存录像：画面来源切到「录像回放」→ 打开已有录像…。")
                for button in (recording_start_button, video_start_button):
                    button.setText("开始录制（追加）" if location.kind == "EXISTING" else "开始录制")
                poll_recording_status()
            except Exception as exc:
                recording_status.setText("保存位置不可用；请重新选择，不会覆盖原有文件。\n" + str(exc))

    def start_recording(*_args, video: bool = False) -> None:
        if state["gameplay_view_mode"] != "LIVE":
            return
        job = recording_state["job"]
        if job is not None and not job.snapshot()["done"]:
            return
        if recording_state["dataset"] is None:
            choose_recording_location()
            # Confirmation shows the concrete location before a separate Start
            # action; selecting a folder itself never starts recording.
            return
        try:
            if state["live_canvas_view_state"] != "LIVE" or not live_client.started:
                raise GameplayTrialWorkbenchError("请先启动已授权窗口的实时画面，再开始录制。")
            poll_live_canvas()
            target = _read_live_window_target("gameplay.recording.start", always=True)
            anchor = live_frame_refs.get("latest")
            if anchor is None:
                raise GameplayTrialWorkbenchError("当前窗口尚无有效新鲜画面；请等待实时画面更新后再录制。")
            if video:
                recording_state["job"] = AuthoritativeVideoRecording(recording_state["dataset"], controller=controller,
                    target=target, anchor=anchor, location=recording_state["location"],
                    options=VideoRecordingOptions(duration_s=video_duration.currentData(), bitrate_mbps=video_quality.currentData(),
                        max_bytes=video_budget.value() * 1024**3, min_free_bytes=video_free.value() * 1024**3))
            else:
                recording_state["job"] = AuthoritativeVisualRecording(recording_state["dataset"], target=target,
                    anchor=anchor, location=recording_state["location"])
            manifest = getattr(controller, "koyori_project_manifest_path", None)
            recording_state["project_key"] = str(Path(manifest).resolve()) if manifest else ""
            recording_state["handled"] = False
            recording_status.setToolTip("")
            poll_recording_status()
        except Exception as exc:
            recording_status.setText("录制未启动：" + str(exc))

    def save_recording() -> None:
        job = recording_state["job"]
        if job is None:
            return
        try:
            poll_live_canvas()
            job.stop_and_save(target=_read_live_window_target("gameplay.recording.save", always=True))
        except Exception as exc:
            job.abort(str(exc))
        poll_recording_status()

    def poll_recording_status() -> None:
        if recording_state["closed"]:
            return
        job = recording_state["job"]
        live = state["gameplay_view_mode"] == "LIVE"
        snapshot = job.snapshot() if job is not None else None
        busy = bool(snapshot and not snapshot["done"])
        video_recovery_button.setVisible(bool(snapshot and snapshot["done"]
            and isinstance(job, AuthoritativeVideoRecording) and snapshot["state"] in {"FAILED", "ABORTED"}
            and (Path(snapshot["recovery_directory"]) / "recovery.json").is_file()))
        recording_mode.setEnabled(live and not busy)
        recording_location_button.setEnabled(live and not busy)
        can_start = live and not busy and recording_state["location"] is not None and state["live_canvas_view_state"] == "LIVE"
        recording_start_button.setEnabled(can_start)
        video_start_button.setEnabled(can_start)
        recording_stop_button.setEnabled(bool(snapshot and snapshot["state"] in {"RECORDING", "LIMIT_REACHED"}))
        recording_cancel_button.setVisible(busy)
        recording_cancel_button.setEnabled(busy and snapshot["state"] != "COMMITTING")
        for widget in (video_duration, video_quality, video_budget, video_free): widget.setEnabled(live and not busy)
        if snapshot is None or recording_state["handled"]:
            return
        label = {"RECORDING": "录制中", "LIMIT_REACHED": "已达录制预算", "SAVING": "正在保存",
            "COMMITTING": "正在保存", "ABORTING": "正在清理", "ABORTED": "已中止",
            "FAILED": "保存失败", "SAVED": "已保存"}.get(snapshot["state"], snapshot["state"])
        recording_status.setText(
            f"{label} · 已写 {snapshot['written_frames']} / 接收 {snapshot['accepted_frames']} 帧"
            f" · 跳过 {snapshot['dropped_frames']} 帧 · {snapshot['elapsed_s']:.1f} 秒"
            " · 逐帧录制，帧率可变\n" + (snapshot["reason"] or str(job.store.root)))
        is_video = isinstance(job, AuthoritativeVideoRecording)
        video_summary = ""
        if is_video:
            fps = snapshot["actual_fps"]
            fps_text = f"实际每秒 {fps:.2f} 帧" if fps is not None else "等待连续画面"
            producer = snapshot.get("capture_owner_counters", {}).get("unique_frames")
            video_summary = (f"H.264 · {snapshot['elapsed_s']:.1f} 秒 · {snapshot['written_frames']} 帧 · {fps_text}"
                f" · {snapshot['bytes'] / 1024**2:.1f} MiB · 编码丢帧 {snapshot['queue_dropped_frames']}")
            video_details = (f"{snapshot['codec'] or '编码器检查中'} · PTS FPS {fps}"
                f"\n成功读取 {snapshot['successful_reads']} · 共享槽竞争 {snapshot['shared_slot_contentions']} 次"
                f" · 引用覆盖 {snapshot['shared_slot_overwrites']} 次 · 发布跳号 {snapshot['publication_gaps']}"
                f" · 续期 {snapshot['renewals']} 次"
                f" · 本次采集累计 {producer if producer is not None else '未提供'} 帧")
            terminal = snapshot.get("capture_owner_first_terminal", {})
            if terminal:
                video_details += (f"\n采集首次终止 · {terminal.get('reason')}"
                    f" · {terminal.get('owner')}/{terminal.get('operation')}")
            if snapshot["reason"]:
                video_details += "\n原始终止原因 · " + snapshot["reason"]
            recording_status.setText(label + " · " + video_summary + "\n" + str(job.store.root)
                + "\n" + snapshot["fallback_reason"] + "\n" + snapshot["reason_message"])
            recording_status.setToolTip(video_details + "\n" + _pretty({key: snapshot.get(key) for key in (
                "copy_total_ms", "copy_bytes", "queue_depth", "max_queue_bytes", "process_cpu_s", "cpu_scope",
                "capture_owner_counters", "capture_owner_counter_scope", "scene_state_observation_count",
                "device_health_facts", "poll_reasons", "shared_read_contention_counts", "no_progress_s",
                "discarded_on_abort_frames", "reason", "capture_owner_first_terminal", "capture_owner_snapshot",
                "capture_terminal_read_error", "segment_timings", "recovery_diagnostics_write_error",
                "recorder_first_terminal")}))
        if snapshot["done"]:
            recording_state["handled"] = True
            if snapshot["state"] == "SAVED":
                saved = snapshot["saved"]
                count = saved["frame_count"] if is_video else saved.frame_count
                sequence_id = saved["sequence_id"] if is_video else saved.sequence_id
                recording_status.setText(f"已保存 {count} 帧 → {job.store.root} · " +
                    ("H.264 视频 · 采集时间见回放" if is_video else "图像序列 · 采集时间见回放"))
                if is_video:
                    recording_status.setText(recording_status.text() + "\n" + video_summary)
                if is_video and snapshot["completion"] == "recovered_partial":
                    recording_status.setText("已显式保存恢复片段（非完整录像） · " + recording_status.text())
                manifest = getattr(controller, "koyori_project_manifest_path", None)
                project_key = str(Path(manifest).resolve()) if manifest else ""
                if project_key != recording_state["project_key"]:
                    # Do not resurrect a prior Project's save destination when
                    # an already-entered atomic Save finishes after a switch.
                    return
                recording_state["location"] = snapshot["location"]
                for button in (recording_start_button, video_start_button):
                    button.setText("开始录制（追加）")
                view_mode_select.setCurrentIndex(1)
                # Retain the exact explicit selection even if unsubscribe fails;
                # its existing fence still blocks Replay until release succeeds.
                replay_view.open_saved_sequence(job.store.root, sequence_id)
            else:
                recording_status.setText((("未提交成功录像；已关闭的视频片段保留供恢复：\n" + snapshot["recovery_directory"]
                    if snapshot.get("recoverable_segments", 0) else "录像未保存；没有已确认的可恢复片段。")
                    if is_video else "未保存录制段；临时帧已清理。") + "\n" +
                    (snapshot["reason_message"] + "\n" + video_summary if is_video else snapshot["reason"]))

    recording_location_button.clicked.connect(choose_recording_location)
    recording_start_button.clicked.connect(start_recording)
    video_start_button.clicked.connect(lambda: start_recording(video=True))
    recording_cancel_button.clicked.connect(lambda: abort_recording("用户取消录制"))
    def save_recovery():
        job = recording_state["job"]
        if not isinstance(job, AuthoritativeVideoRecording): return
        if QMessageBox.question(dialog, "保存中断前的片段？",
                "仅保存已关闭且可验证的视频片段；原中断原因会保留，不会宣称完整录像。\n" + str(job.store.root),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
        try:
            job.recover_confirmed_segments()
            recording_state["handled"] = False
        except Exception as exc: recording_status.setText("恢复片段未保存：" + str(exc))
    video_recovery_button.clicked.connect(save_recovery)
    recording_stop_button.clicked.connect(save_recording)
    dialog._gtw12_recording_state = recording_state
    poll_recording_status()

    def _live_target_ready(target: Mapping[str, Any]) -> bool:
        lease = target.get("runtime_lease")
        return bool(target.get("status") == "BOUND_RESOLVED"
            and target.get("active_profile_id") and isinstance(lease, Mapping)
            and lease.get("lease_id") and int(lease.get("runtime_hwnd", 0) or 0) > 0)

    def _current_target_description(target: Mapping[str, Any]) -> str:
        # All fields come from this response, including the failure reason/PID.
        lease = target.get("runtime_lease")
        lease = lease if isinstance(lease, Mapping) else {}
        return (
            f"status={target.get('status') or 'UNKNOWN'} · reason={target.get('reason') or '-'}"
            f" · active={target.get('active_profile_id') or '-'}"
            f" · binding={target.get('binding_generation')} · window={target.get('window_generation')}"
            f" · lease={lease.get('lease_id') or '-'} · HWND={lease.get('runtime_hwnd') or '-'}"
            f" · Resident PID={target.get('resident_pid') or '-'}"
            + (" · 租约不可用" if not lease.get("lease_id") else "")
        )

    def _read_live_window_target(stage: str, *, always: bool = False) -> dict[str, Any]:
        try:
            target = dict(controller.window_target_status() or {})
        except Exception as exc:
            abort_recording(f"当前 Resident 控制读取失败：{exc}")
            current_window_label.setText(f"当前窗口读取失败：{type(exc).__name__}: {exc}")
            _set_plain_text_preserving_view(
                current_window_diagnostics,
                _pretty({"stage": stage, "current_snapshot": None, "control_error": f"{type(exc).__name__}: {exc}"}),
            )
            bound_window_preview_button.setEnabled(False)
            window_reresolve_button.setEnabled(False)
            live_frame_refs["latest"] = live_frame_refs["frozen"] = None
            live_canvas.clear_frame("当前 Resident 控制读取失败；等待重新确认来源。")
            live_freeze_button.setEnabled(False)
            observation_error_label.setVisible(False)
            state["execution_context_retired"] = True
            raise
        _display_live_window_target(stage, target, always=always)
        return target

    def _display_live_window_target(stage: str, target: Mapping[str, Any], *, always: bool = False) -> None:
        record = getattr(controller, "record_window_target_diagnostic", None)
        if callable(record):
            record(stage, target, always=always)
        history = getattr(controller, "window_target_diagnostics", None)
        lease = target.get("runtime_lease")
        lease = lease if isinstance(lease, Mapping) else {}
        current_window_label.setText(
            f"当前窗口：{lease.get('current_title') or target.get('active_profile_id') or '未绑定'}"
            f" · {target.get('status') or 'UNKNOWN'} · {target.get('reason') or '-'}"
            f" · Resident PID={target.get('resident_pid') or '-'}")
        current_window_label.setToolTip(_current_target_description(target))
        diagnostic = {"stage": stage, "current_snapshot": dict(target),
            "read_only_trace": history() if callable(history) else [],
            "snapshot_is_resolution_state_not_capture_health_proof": True}
        if state.get("window_target_diagnostic_display") != diagnostic:
            _set_plain_text_preserving_view(current_window_diagnostics, _pretty(diagnostic))
            state["window_target_diagnostic_display"] = diagnostic
        window_reresolve_button.setEnabled(bool(target.get("active_profile_id")
            and state["gameplay_view_mode"] == "LIVE"))

    def _display_observation_error(environment: Mapping[str, Any]) -> None:
        # Capture/worker availability is distinct from profile/lease resolution.
        # Consume this actual observation response; never label it UNBOUND.
        error = _text(environment.get("last_error"))
        observation_error_label.setText("画面采集或识别异常：" + error if error else "")
        observation_error_label.setVisible(bool(error))

    def _target_recovery_message(target: Mapping[str, Any]) -> str:
        if not target.get("active_profile_id"):
            return "请先在左侧点击「绑定全局窗口…」。"
        return "窗口配置仍已绑定；请恢复目标窗口后点击「重新解析当前窗口」。匹配不唯一时不会自动选择窗口。"

    def reresolve_current_window() -> None:
        if state["gameplay_view_mode"] != "LIVE":
            return
        try:
            _read_live_window_target("gameplay.reresolve.before", always=True)
            state["live_canvas_last_error"] = ""
            stop_live_canvas()
            if state["live_canvas_last_error"]:
                raise GameplayTrialWorkbenchError(state["live_canvas_last_error"])
            resolved = dict(controller.reresolve_window_target() or {})
            _display_live_window_target("gameplay.reresolve.result", resolved, always=True)
            target = _read_live_window_target("gameplay.reresolve.after", always=True)
            _sync_visual_context(target)
            live_start_button.setEnabled(_live_target_ready(target))
            live_canvas.clear_frame("重新解析后等待本次目标的新鲜采集帧。")
            live_canvas_status.setText(
                ("当前窗口已重新解析；点击「只读观察当前窗口…」或 Resume Live。"
                    if _live_target_ready(target) else "重新解析未恢复可用租约：" + _target_recovery_message(target))
                + " " + _current_target_description(target))
        except Exception as exc:
            live_canvas_status.setText(f"重新解析失败：{type(exc).__name__}: {exc}")

    def _require_project_authoring_owner() -> None:
        current = getattr(controller, "koyori_project_manifest_path", None)
        expected_path = (
            Path(koyori_project_manifest_path).expanduser().resolve()
            if koyori_project_manifest_path is not None else None
        )
        current_path = Path(current).expanduser().resolve() if current is not None else None
        if current_path != expected_path:
            raise GameplayTrialWorkbenchError(
                "GAMEPLAY_PROJECT_CONTEXT_CHANGED: 当前 Shell 项目与此窗口所属项目不同；"
                "请在 Home 重新激活原项目，或打开当前项目的 Gameplay 窗口。未提交此草稿。"
            )
        if expected_path is None:
            raise GameplayTrialWorkbenchError("GAMEPLAY_SAVE_LOCATION_REQUIRED: 请先明确选择 Project 作为资源保存位置；快速体验不会写入上一个项目。")

    def _require_project_execution_target() -> None:
        current = getattr(controller, "koyori_project_manifest_path", None)
        expected = Path(koyori_project_manifest_path).resolve() if koyori_project_manifest_path else None
        actual = Path(current).resolve() if current else None
        if actual != expected:
            raise GameplayTrialWorkbenchError("GAMEPLAY_PROJECT_CONTEXT_CHANGED")
        target = dict(controller.window_target_status() or {})
        if _text(target.get("status")) != "BOUND_RESOLVED":
            raise GameplayTrialWorkbenchError("WINDOW_TARGET_NOT_RESOLVED")
        if expected is not None:
            latest = project_gameplay_workbench_defaults(expected)
            if (latest.get("window_target_status") != "RESOLVED"
                    or not latest.get("window_target_profile_id")
                    or latest["window_target_profile_id"] != target.get("active_profile_id")):
                raise GameplayTrialWorkbenchError("GAMEPLAY_PROJECT_WINDOW_TARGET_MISMATCH: 项目资源不能用于当前窗口；只读 Live 不受此限制。")
        key = state.get("visual_context_key")
        if key is not None and key[1] != window_target_visual_identity(target):
            _sync_visual_context(target)
            raise GameplayTrialWorkbenchError("GAMEPLAY_WINDOW_TARGET_CHANGED: 目标已变化，请重新选择权限并复验。")

    def _require_declared_project_target() -> None:
        """Target-scoped resource preparation must not adopt a foreign window.

        An unconfigured Project can still prepare static resources. Actual
        execution and frame-derived authoring require a resolved target.
        """
        if koyori_project_manifest_path is not None:
            latest = project_gameplay_workbench_defaults(koyori_project_manifest_path)
            if latest.get("window_target_configured"):
                _require_project_execution_target()

    def _sync_visual_context(target: Mapping[str, Any]) -> None:
        current = getattr(controller, "koyori_project_manifest_path", None)
        project_key = str(Path(current).resolve()) if current else ""
        expected_key = str(Path(koyori_project_manifest_path).resolve()) if koyori_project_manifest_path else ""
        key = (project_key, window_target_visual_identity(target))
        previous = state["visual_context_key"]
        if previous is not None and previous != key:
            abort_recording("Project / 当前窗口已变化；未保存片段已中止")
            if previous[0] != project_key:
                recording_state["dataset"] = recording_state["location"] = None
            live_frame_refs["latest"] = live_frame_refs["frozen"] = None
            live_canvas.clear_frame("Project / 当前窗口已变化；等待重新验证来源的新帧。")
            live_freeze_button.setEnabled(False)
            live_canvas.clear_authoring_layer_overlays()
            state["live_canvas_interaction"] = {}
            state["live_canvas_overlay"] = {}
            state["last_preflight"] = {}
            state["goal_drafts"] = []
            state["last_canvas_target_intent"] = {}
            state["semantic_fact_projection"] = {}
            state["semantic_fresh_preview"] = {}
            state["execution_context_retired"] = True
            profile_select.setCurrentIndex(-1)
            canvas_interaction_output.clear()
            refresh_goal_table()
            if state["live_canvas_view_state"] == "FROZEN":
                state["live_canvas_view_state"] = "STOPPED"
                live_start_button.setEnabled(True)
            # A superseded window/source must never be restored by a stale UI
            # cadence lease on close or on switching to Replay.
            state["live_preview_cadence_owned"] = False
            state["live_preview_restore"] = {}
        state["visual_context_key"] = key
        compatible = bool(project_key == expected_key and (
            not expected_key or (project_context_defaults.get("window_target_status") == "RESOLVED"
                and project_context_defaults.get("window_target_profile_id") == target.get("active_profile_id"))))
        bound = _text(target.get("status")) == "BOUND_RESOLVED"
        state["project_execution_admitted"] = bool(bound and compatible)
        # Static resource editing/review owns a Project, not a physical window.
        # Frame-derived authoring and execution require both owners below.
        state["project_resource_admitted"] = bool(project_key == expected_key and expected_key)
        observation_preparation.setEnabled(bool(state["project_resource_admitted"] and state["gameplay_view_mode"] == "LIVE"))
        if not expected_key:
            registered = "未选择项目"
        elif not project_context_defaults.get("window_target_configured"):
            registered = "未登记，请点击「登记到项目」"
        elif project_context_defaults.get("window_target_status") != "RESOLVED":
            registered = "已登记，窗口配置不可用"
        elif not bound:
            registered = "已登记，等待全局窗口绑定"
        else:
            registered = "已登记，与全局窗口一致" if compatible else "已登记，与全局窗口不匹配"
        target_hint = ("全局窗口：已绑定" if bound else "全局窗口：未就绪") + f"\n本项目窗口：{registered}"
        state["project_target_hint"] = target_hint
        owned = project_context_defaults.get("observation_blueprint_ownership", "")
        location_hint = {"internal": "项目内部资产", "external": "外部引用，请保留原文件"}.get(owned, "尚未登记")
        identity_text = (
            f"{project_context_defaults.get('project_name', '未选择项目')} · "
            f"{project_context_defaults.get('project_id', '').removeprefix('kproj_')[:8]}\n"
            f"{target_hint}\n观察配置：{location_hint}"
        )
        if project_key != expected_key:
            identity_text += "\n主页已切换项目，请从当前项目重新打开试跑工作台。"
        project_identity_summary.setText(identity_text)
        project_identity_summary.setToolTip(
            f"完整 Project ID：{project_context_defaults.get('project_id', '')}\n"
            f"项目目录：{project_context_defaults.get('project_root', '')}\n"
            f"Observation Asset：{project_context_defaults.get('observation_blueprint_asset_id', '')}\n"
            f"文件实际位置：{context_observation_blueprint_path}\n"
            "外部引用需要原文件保持可用；迁移请使用已有项目恢复/显式 Relink 或打包入口。"
        )
        setup_group.setEnabled(bool(state["project_resource_admitted"] and state["gameplay_view_mode"] == "LIVE"))
        body_action_button.setEnabled(bool(state["project_execution_admitted"] and state["gameplay_view_mode"] == "LIVE"))
        input_method_group.setEnabled(bool(state["project_resource_admitted"] and state["project_execution_admitted"] and state["gameplay_view_mode"] == "LIVE"))
        observation_apply_button.setEnabled(state["gameplay_view_mode"] == "LIVE")
        bound_window_preview_button.setEnabled(_live_target_ready(target) and state["gameplay_view_mode"] == "LIVE")
        recognition_source_button.setEnabled(bool(state["project_resource_admitted"] and _live_target_ready(target) and state["gameplay_view_mode"] == "LIVE"))
        temporal_profile_button.setEnabled(recognition_source_button.isEnabled())
        target_skill_button.setEnabled(bool(state["project_execution_admitted"] and state["gameplay_view_mode"] == "LIVE"))
        window_reresolve_button.setVisible(bool(target.get("active_profile_id")))
        window_reresolve_button.setEnabled(bool(target.get("active_profile_id") and state["gameplay_view_mode"] == "LIVE"))
        if not state["project_execution_admitted"]:
            live_canvas.clear_authoring_layer_overlays()
        start_button.setEnabled(bool(state["project_execution_admitted"] and _text(profile_select.currentData()) and state["gameplay_view_mode"] == "LIVE"))
        _refresh_canvas_authoring_controls()

    def _reload_project_context_defaults_from_disk() -> dict[str, Any]:
        nonlocal context_observation_blueprint_path
        nonlocal context_gameplay_blueprint_path
        nonlocal context_training_dataset_path

        if koyori_project_manifest_path is None:
            return {}
        latest = project_gameplay_workbench_defaults(
            koyori_project_manifest_path
        )
        project_context_defaults.clear()
        project_context_defaults.update(latest)
        context_observation_blueprint_path = _text(
            latest.get("observation_blueprint_path")
        )
        context_gameplay_blueprint_path = _text(
            latest.get("gameplay_blueprint_path")
        )
        context_training_dataset_path = _text(
            latest.get("training_dataset_path")
        )
        observation_label = (
            Path(context_observation_blueprint_path).name
            if context_observation_blueprint_path
            else _text(latest.get("observation_blueprint_status")) or "未设置"
        )
        project_context_label.setText(
            "Project Context · "
            f"project={_text(latest.get('project_id'))} · "
            f"Observation={observation_label} · "
            f"WindowTarget={_text(latest.get('window_target_profile_id')) or '未设置'}"
        )
        return latest

    def _render_semantic_fact_projection(
        projection: Mapping[str, Any],
        *,
        passive: bool = False,
    ) -> None:
        labels = {
            "MATCHED_SNAPSHOT": "来源匹配",
            "LAST_OBSERVED": "最近观测",
            "MISSING": "未产出",
            "STALE": "旧记录",
            "FRESHNESS_UNKNOWN": "时效未知",
            "NO_OBSERVATION": "尚无记录",
            "UNCONFIGURED": "未应用配置",
            "CONFIGURATION_MISMATCH": "配置不一致",
            "OBSERVATION_SOURCE_MISMATCH": "旧来源",
            "OBSERVATION_IDENTITY_UNKNOWN": "来源未知",
        }
        rows = list(projection.get("rows", []) or [])
        semantic_facts_table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            configuration = "已声明" if row.get("declared") else "未声明"
            if row.get("required_by_goal"):
                configuration += " · Goal"
            value = (
                json.dumps(row.get("value"), ensure_ascii=False, default=str)
                if row.get("value_available")
                else "—"
            )
            status = labels.get(_text(row.get("status")), _text(row.get("status")))
            values = (
                _text(row.get("scene_path")),
                configuration,
                value[:320],
                status,
            )
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                semantic_facts_table.setItem(index, column, item)
        semantic_facts_table.resizeRowsToContents()
        contract = dict(projection.get("source_contract") or {})
        prefix = "自动跟随已发布记录" if passive else "已检查保存配置与发布记录"
        age_ms = float(projection.get("scene_age_ms", 0.0) or 0.0)
        freshness_limit = int(projection.get("freshness_max_age_ms", 0) or 0)
        freshness_state = _text(projection.get("freshness_state"))
        semantic_facts_status.setText(
            f"{prefix} · {labels.get(_text(projection.get('source_status')), _text(projection.get('source_status')))}\n"
            f"观察器 {len(contract.get('observer_ids', []) or [])} · "
            f"模型 {len(contract.get('model_resource_ids', []) or [])} · "
            f"画面 {_text(projection.get('frame_id')) or '-'} · "
            f"最近记录时间 {projection.get('observed_at_ms') or '-'}"
            + (
                f" · age={int(age_ms)}ms/{freshness_limit}ms · {freshness_state}"
                if freshness_limit > 0 and freshness_state
                else ""
            )
            + ("\n只读取 Resident 已发布 SceneState；不触发新观察、不发送输入。" if passive else "")
        )

    def inspect_observation_facts() -> None:
        semantic_facts_table.setRowCount(0)
        try:
            _require_project_authoring_owner()
            before = None
            if koyori_project_manifest_path is not None:
                before = load_koyori_project_workbench_context(koyori_project_manifest_path)
                role = before.role(ROLE_OBSERVATION_BLUEPRINT)
                if role is None or role.status != "RESOLVED":
                    raise GameplayTrialWorkbenchError("PROJECT_OBSERVATION_UNAVAILABLE")
                source_path = role.resolved_path
                stack = inspect_project_observation_layer_stack(
                    koyori_project_manifest_path, base_observation_path=source_path,
                )
                layer_paths = tuple(stack.get("layer_paths", ()) or ())
            else:
                source_path = observation_path.text().strip()
                stack = {}
                layer_paths = ()
            if not source_path:
                raise GameplayTrialWorkbenchError("OBSERVATION_BLUEPRINT_REQUIRED")
            environment = controller.environment_snapshot()
            projection = inspect_semantic_observation_facts(
                source_path, observation_layer_paths=layer_paths, environment=environment,
                required_scene_paths=tuple(_text(goal.get("scene_path")) for goal in state.get("goal_drafts", ())),
                now_ms=int(time.monotonic() * 1000),
            )
            _require_project_authoring_owner()
            if before is not None and (
                load_koyori_project_workbench_context(koyori_project_manifest_path) != before
                or inspect_project_observation_layer_stack(
                    koyori_project_manifest_path, base_observation_path=source_path,
                ) != stack
            ):
                raise GameplayTrialWorkbenchError("PROJECT_OBSERVATION_CHANGED_DURING_INSPECTION")
            state["semantic_fact_projection"] = deepcopy(projection)
            _render_semantic_fact_projection(projection)
        except Exception as exc:
            state["semantic_fact_projection"] = {}
            state["semantic_fresh_preview"] = {}
            semantic_facts_table.setRowCount(0)
            semantic_facts_status.setText(f"无法检查：{type(exc).__name__}: {exc}")

    def fresh_preview_observation_facts() -> None:
        """Acquire one fresh Resident-owned observation for authoring feedback only."""

        semantic_facts_table.setRowCount(0)
        state["semantic_fresh_preview"] = {}
        try:
            _require_project_authoring_owner()
            before_context = None
            if koyori_project_manifest_path is not None:
                before_context = load_koyori_project_workbench_context(
                    koyori_project_manifest_path
                )
                role = before_context.role(ROLE_OBSERVATION_BLUEPRINT)
                if role is None or role.status != "RESOLVED":
                    raise GameplayTrialWorkbenchError("PROJECT_OBSERVATION_UNAVAILABLE")
                source_path = role.resolved_path
                stack = inspect_project_observation_layer_stack(
                    koyori_project_manifest_path,
                    base_observation_path=source_path,
                )
                layer_paths = tuple(stack.get("layer_paths", ()) or ())
            else:
                source_path = observation_path.text().strip()
                stack = {}
                layer_paths = ()
            if not source_path:
                raise GameplayTrialWorkbenchError("OBSERVATION_BLUEPRINT_REQUIRED")

            before_environment = dict(controller.environment_snapshot() or {})
            before_count = int(before_environment.get("observation_count", 0) or 0)
            # Fresh Preview must request a real new Resident-owned provider cycle.
            # The ordinary observe_once() intentionally remains suitable for callers
            # that may accept the latest LOW_FREQUENCY publication; using it here
            # can return cached truth and then fail the publication-count invariant.
            observed = dict(controller.observe_fresh_once() or {})
            if observed.get("ok") is not True:
                failed_environment = dict(controller.environment_snapshot() or {})
                failed_source = _text(failed_environment.get("source_blueprint_path"))
                detail = ""
                if failed_source and (
                    Path(failed_source).expanduser().resolve(strict=False)
                    == Path(source_path).expanduser().resolve(strict=False)
                ):
                    detail = _text(failed_environment.get("last_error"))
                reason = _text(observed.get("reason")) or "FRESH_OBSERVATION_FAILED"
                raise GameplayTrialWorkbenchError(
                    f"{reason}: {detail}" if detail else reason
                )
            observed_source = _text(observed.get("source_blueprint_path"))
            if not observed_source or (
                Path(observed_source).expanduser().resolve(strict=False)
                != Path(source_path).expanduser().resolve(strict=False)
            ):
                raise GameplayTrialWorkbenchError("FRESH_OBSERVATION_SOURCE_MISMATCH")
            scene = observed.get("scene_state")
            if not isinstance(scene, Mapping) or scene.get("fresh") is not True:
                raise GameplayTrialWorkbenchError("FRESH_SCENE_STATE_REQUIRED")

            environment = dict(controller.environment_snapshot() or {})
            if int(environment.get("observation_count", 0) or 0) <= before_count:
                raise GameplayTrialWorkbenchError("FRESH_OBSERVATION_NOT_PUBLISHED")
            projection = inspect_semantic_observation_facts(
                source_path,
                observation_layer_paths=layer_paths,
                environment=environment,
                required_scene_paths=tuple(
                    _text(goal.get("scene_path"))
                    for goal in state.get("goal_drafts", ())
                ),
                now_ms=int(time.monotonic() * 1000),
            )
            if (
                projection.get("source_status") != "MATCHED_SNAPSHOT"
                or projection.get("fresh_at_publication") is not True
            ):
                raise GameplayTrialWorkbenchError(
                    "FRESH_OBSERVATION_PUBLICATION_IDENTITY_MISMATCH"
                )

            _require_project_authoring_owner()
            if before_context is not None and (
                load_koyori_project_workbench_context(
                    koyori_project_manifest_path
                ) != before_context
                or inspect_project_observation_layer_stack(
                    koyori_project_manifest_path,
                    base_observation_path=source_path,
                ) != stack
            ):
                raise GameplayTrialWorkbenchError(
                    "PROJECT_OBSERVATION_CHANGED_DURING_FRESH_PREVIEW"
                )

            state["semantic_fact_projection"] = deepcopy(projection)
            state["semantic_fresh_preview"] = deepcopy(observed)
            labels = {
                "LAST_OBSERVED": "Fresh",
                "MISSING": "未产出",
                "STALE": "旧记录",
                "FRESHNESS_UNKNOWN": "时效未知",
            }
            rows = list(projection.get("rows", []) or [])
            semantic_facts_table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                configuration = "已声明" if row.get("declared") else "未声明"
                if row.get("required_by_goal"):
                    configuration += " · Goal"
                value = (
                    json.dumps(row.get("value"), ensure_ascii=False, default=str)
                    if row.get("value_available")
                    else "—"
                )
                values = (
                    _text(row.get("scene_path")),
                    configuration,
                    value[:320],
                    labels.get(_text(row.get("status")), _text(row.get("status"))),
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    semantic_facts_table.setItem(index, column, item)
            semantic_facts_table.resizeRowsToContents()
            semantic_facts_status.setText(
                "已获取新观察 · "
                f"画面 {_text(projection.get('frame_id')) or '-'} · "
                f"观测时间 {projection.get('observed_at_ms') or '-'}\n"
                "这只是动作前新观察，不会发送输入，也不代表任何动作效果已经成功。"
            )
        except Exception as exc:
            state["semantic_fact_projection"] = {}
            state["semantic_fresh_preview"] = {}
            semantic_facts_table.setRowCount(0)
            semantic_facts_status.setText(
                f"读取新画面失败：{type(exc).__name__}: {exc}"
            )

    def _project_observation_layer_stack_for(
        base_observation_path: str,
    ) -> dict[str, Any]:
        path_text = _text(base_observation_path)
        if koyori_project_manifest_path is None or not path_text:
            return {
                "layer_count": 0,
                "layer_paths": [],
            }
        selected = _text(context_observation_blueprint_path)
        if selected and not (
            Path(selected).expanduser().resolve(strict=False)
            == Path(path_text).expanduser().resolve(strict=False)
        ):
            return {
                "layer_count": 0,
                "layer_paths": [],
            }
        return dict(
            inspect_project_observation_layer_stack(
                koyori_project_manifest_path,
                base_observation_path=path_text,
            )
            or {}
        )

    def _refresh_project_layer_overlays(
        base_observation_path: str | None = None,
    ) -> dict[str, Any]:
        if not state["project_execution_admitted"]:
            live_canvas.clear_authoring_layer_overlays()
            return {}
        path = _text(base_observation_path) or _text(observation_path.text())
        if not path:
            live_canvas.clear_authoring_layer_overlays()
            state["live_canvas_layer_overlays"] = {}
            return {"layer_count": 0, "authoring_overlays": []}
        stack = _project_observation_layer_stack_for(path)
        overlays = [
            dict(item)
            for item in list(stack.get("authoring_overlays", []) or [])
            if isinstance(item, Mapping)
        ]
        live_canvas.set_authoring_layer_overlays(overlays)
        state["live_canvas_layer_overlays"] = {
            "base_observation_path": path,
            "overlay_count": len(overlays),
            "overlays": overlays,
        }
        return stack

    def _selected_observation_layer() -> dict[str, Any]:
        row = layer_table.currentRow()
        if row < 0:
            return {}
        item = layer_table.item(row, 2) or layer_table.item(row, 0)
        if item is None:
            return {}
        payload = item.data(Qt.ItemDataRole.UserRole)
        return dict(payload) if isinstance(payload, Mapping) else {}

    def _render_selected_layer_details(layer: Mapping[str, Any]) -> None:
        item = dict(layer or {})
        if not item:
            layer_details.clear()
            layer_toggle_button.setEnabled(False)
            layer_reauthor_button.setEnabled(False)
            layer_delete_button.setEnabled(False)
            live_canvas.set_authoring_layer_focus("")
            state["selected_observation_layer_key"] = ""
            return
        key = _text(item.get("layer_key"))
        kind = _text(item.get("layer_kind")) or "mixed"
        enabled = bool(item.get("enabled", False))
        revision = int(item.get("layer_revision", 0) or 0)
        overlays = [
            dict(row)
            for row in list(item.get("authoring_overlays", []) or [])
            if isinstance(row, Mapping)
        ]
        observer_types = [
            _text(value)
            for value in list(item.get("observer_types", []) or [])
            if _text(value)
        ]
        state["selected_observation_layer_key"] = key
        live_canvas.set_authoring_layer_focus(key if enabled else "")
        layer_toggle_button.setEnabled(True)
        layer_toggle_button.setText("禁用" if enabled else "启用")
        layer_reauthor_button.setEnabled(kind in {"meter", "template"})
        layer_delete_button.setEnabled(True)

        lines = [
            f"{_text(item.get('display_name')) or key}",
            f"所属项目：{project_context_defaults.get('project_id', '')}",
            f"图层编号：{_text(item.get('layer_asset_id'))}",
            f"类型：{kind} · 第 {revision} 版 · {'已启用' if enabled else '已停用'}",
            f"观察器：{', '.join(observer_types) or '-'}",
            f"坐标系：{_text(item.get('coordinate_space')) or '-'}",
        ]
        if overlays:
            for overlay in overlays:
                rect = list(overlay.get("coordinate_rect", []) or [])
                if len(rect) == 4:
                    lines.append(
                        "区域："
                        + " × ".join(str(value) for value in rect)
                        + f" · {_text(overlay.get('overlay_kind'))}"
                    )
        else:
            lines.append("此图层没有可显示的矩形区域。")
        layer_details.setPlainText("\n".join(lines))

    def _on_layer_selection_changed() -> None:
        _render_selected_layer_details(_selected_observation_layer())

    def _refresh_layer_stack_ui(
        base_observation_path: str | None = None,
        *,
        preserve_selection: bool = True,
    ) -> dict[str, Any]:
        path = _text(base_observation_path) or _text(observation_path.text())
        previous_key = (
            _text(state.get("selected_observation_layer_key"))
            if preserve_selection
            else ""
        )
        layer_table.setRowCount(0)
        if koyori_project_manifest_path is None or not path:
            state["observation_layer_stack"] = {}
            layer_base_label.setText(
                "请先为项目选择观察配置。"
            )
            layer_stack_summary.setText(
                "当前没有可管理的图层。"
            )
            _render_selected_layer_details({})
            return {}

        try:
            stack = _project_observation_layer_stack_for(path)
        except Exception as exc:
            state["observation_layer_stack"] = {}
            layer_base_label.setText(
                "读取项目图层失败。"
            )
            layer_stack_summary.setText(
                f"{type(exc).__name__}: {exc}"
            )
            _render_selected_layer_details({})
            return {}

        state["observation_layer_stack"] = dict(stack)
        base_sha = _text(stack.get("base_observation_sha256"))
        base_name = Path(path).name
        layer_base_label.setText(
            "基础观察配置\n"
            + base_name
            + (f"\n{base_sha[:24]}…" if base_sha else "")
        )
        rows = [
            dict(item)
            for item in list(stack.get("layers", []) or [])
            if isinstance(item, Mapping)
        ]
        enabled_count = int(stack.get("enabled_layer_count", 0) or 0)
        disabled_count = int(stack.get("disabled_layer_count", 0) or 0)
        layer_stack_summary.setText(
            f"{len(rows)} 个图层 · 启用 {enabled_count} · 停用 {disabled_count}"
        )

        selected_row = -1
        for row_index, layer in enumerate(rows):
            layer_table.insertRow(row_index)
            enabled = bool(layer.get("enabled", False))
            kind = _text(layer.get("layer_kind")) or "mixed"
            key = _text(layer.get("layer_key"))
            revision = int(layer.get("layer_revision", 0) or 0)
            display_kind = {
                "meter": "数值条",
                "template": "图像模板",
                "mixed": "混合",
            }.get(kind, kind)
            values = [
                "✓" if enabled else "否",
                display_kind,
                key,
                f"r{revision}",
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setData(Qt.ItemDataRole.UserRole, dict(layer))
                layer_table.setItem(row_index, column, cell)
            if key == previous_key:
                selected_row = row_index

        if selected_row >= 0:
            layer_table.selectRow(selected_row)
        elif rows:
            layer_table.selectRow(0)
        else:
            _render_selected_layer_details({})
        return stack

    def _require_layer_stack_idle() -> dict[str, Any]:
        _require_project_authoring_owner()
        environment = dict(controller.environment_snapshot() or {})
        if bool(environment.get("active_task", False)):
            raise GameplayTrialWorkbenchError(
                "试跑正在使用观察配置，请在本次运行结束后再管理图层。"
            )
        return environment

    def _apply_layer_stack_runtime(
        *,
        base_observation_path: str,
        stack: Mapping[str, Any],
    ) -> dict[str, Any]:
        _require_declared_project_target()
        environment = _require_layer_stack_idle()
        configured_mode = _text(environment.get("configured_mode")).upper()
        if configured_mode not in {"ON_DEMAND", "LOW_FREQUENCY"}:
            configured_mode = "ON_DEMAND"
        kwargs: dict[str, Any] = {
            "source_blueprint_path": base_observation_path,
            "mode": configured_mode,
            "observation_layer_paths": list(
                stack.get("layer_paths", []) or []
            ),
        }
        if configured_mode == "LOW_FREQUENCY":
            interval = int(environment.get("low_frequency_interval_ms", 0) or 0)
            if interval > 0:
                kwargs["low_frequency_interval_ms"] = interval
        configured = controller.configure_observation(**kwargs)
        state["observation"] = {}
        state["last_preflight"] = {}
        _refresh_project_layer_overlays(base_observation_path)
        _refresh_layer_stack_ui(base_observation_path)
        refresh_product_facts()
        return dict(configured or {})

    def _toggle_selected_layer() -> None:
        layer = _selected_observation_layer()
        if not layer:
            return
        path = _text(observation_path.text())
        if not path:
            QMessageBox.warning(
                dialog,
                "观察图层",
                "当前项目未配置基础观察蓝图。",
            )
            return
        try:
            _require_layer_stack_idle()
            result = controller.set_gameplay_observation_layer_enabled(
                source_blueprint_path=path,
                layer_key=_text(layer.get("layer_key")),
                expected_layer_revision=int(layer.get("layer_revision", 0) or 0),
                enabled=not bool(layer.get("enabled", False)),
            )
            stack = (
                dict(result.get("stack") or {})
                if isinstance(result.get("stack"), Mapping)
                else _project_observation_layer_stack_for(path)
            )
            _apply_layer_stack_runtime(
                base_observation_path=path,
                stack=stack,
            )
            layer_stack_summary.setText(
                (
                    "图层已启用，当前观察配置已更新。"
                    if bool(result.get("enabled", False))
                    else "图层已停用，本次观察不再使用它。"
                )
                + " Base / Model / Admission 保持不变。"
            )
        except Exception as exc:
            QMessageBox.warning(
                dialog,
                "观察图层",
                f"{type(exc).__name__}: {exc}",
            )
            _refresh_layer_stack_ui(path)

    def _delete_selected_layer() -> None:
        layer = _selected_observation_layer()
        if not layer:
            return
        path = _text(observation_path.text())
        key = _text(layer.get("layer_key"))
        revision = int(layer.get("layer_revision", 0) or 0)
        answer = QMessageBox.question(
            dialog,
            "删除观察图层",
            f"删除 {key} · r{revision}？\n\n"
            f"所属项目：{project_context_defaults.get('project_id', '')}\n"
            f"图层编号：{_text(layer.get('layer_asset_id'))}\n\n"
            "只删除这个项目图层，基础观察配置、模型和加载权限保持不变。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        durable_deleted = False
        try:
            _require_layer_stack_idle()
            result = controller.delete_gameplay_observation_layer(
                source_blueprint_path=path,
                layer_key=key,
                expected_layer_revision=revision,
            )
            durable_deleted = True
            stack = (
                dict(result.get("stack") or {})
                if isinstance(result.get("stack"), Mapping)
                else _project_observation_layer_stack_for(path)
            )
            state["selected_observation_layer_key"] = ""
            live_canvas.set_authoring_layer_focus("")
            _apply_layer_stack_runtime(
                base_observation_path=path,
                stack=stack,
            )
            cleanup_error = _text(result.get("payload_cleanup_error"))
            layer_stack_summary.setText(
                f"已从项目中删除图层 {key}。"
                + (
                    f" Tombstone cleanup warning: {cleanup_error}"
                    if cleanup_error
                    else ""
                )
            )
        except Exception as exc:
            # Project CAS has already committed when runtime reconfiguration
            # fails. Never imply rollback, retry deletion, or restore another
            # Owner's configuration. Retire this UI's cached evidence only.
            if durable_deleted:
                state["observation"] = {}
                state["last_preflight"] = {}
                state["semantic_fresh_preview"] = {}
                state["semantic_fact_projection"] = {}
                live_frame_refs["frozen"] = None
                live_canvas.clear_interaction()
                live_canvas.clear_authoring_layer_overlays()
                state["live_canvas_interaction"] = {}
                _refresh_canvas_authoring_controls()
            message = (
                f"图层 {key} 已从项目持久化删除，不会自动回滚。\n"
                "运行态观察更新未确认，旧画面不能作为更新后的观察证据。\n"
                "请核对图层与当前观察来源，再通过指南启用本项目观察。\n\n"
                if durable_deleted else "删除未确认完成；请刷新图层列表核对。\n\n"
            ) + f"{type(exc).__name__}: {exc}"
            QMessageBox.warning(
                dialog,
                "删除观察图层",
                message,
            )
            _refresh_layer_stack_ui(path)
            if durable_deleted:
                layer_stack_summary.setText(message)

    def _reauthor_selected_layer_on_canvas() -> None:
        layer = _selected_observation_layer()
        if not layer:
            return
        kind = _text(layer.get("layer_kind"))
        key = _text(layer.get("layer_key"))
        revision = int(layer.get("layer_revision", 0) or 0)
        if kind == "meter" and key.startswith("meter."):
            state["guided_required_measurement_key"] = key.removeprefix("meter.")
            state["guided_required_template_key"] = ""
        elif kind == "template" and key.startswith("template."):
            state["guided_required_template_key"] = key.removeprefix("template.")
            state["guided_required_measurement_key"] = ""
        else:
            QMessageBox.information(
                dialog,
                "观察图层",
                "此类型的图层不支持冻结后在画布更新。",
            )
            return

        left_tabs.setCurrentIndex(left_tools_tab_index)
        for index in range(canvas_tool_select.count()):
            if _text(canvas_tool_select.itemData(index)) == INTERACTION_REGION:
                canvas_tool_select.setCurrentIndex(index)
                break
        set_canvas_tool()
        canvas_authoring_note.setText(
            f"更新图层 {key} · 第 {revision} 版，请先冻结画面再框选区域。"
            "提交会沿用当前图层标识并更新版本，不会重复建层。"
        )

    def _set_advanced_surface_visible(visible: bool) -> None:
        shown = bool(visible)
        if not shown and left_tabs.currentIndex() == left_advanced_tab_index:
            left_tabs.setCurrentWidget(guide_group)
        left_tabs.setTabVisible(left_tools_tab_index, True)
        left_tabs.setTabVisible(left_advanced_tab_index, shown)
        right_tabs.setTabVisible(right_status_tab_index, shown)
        note.setVisible(shown)
        project_context_label.setVisible(shown)
        setup_group.setVisible(shown)
        decision_group.setVisible(shown)
        advanced_live_group.setVisible(shown)
        timeline.setVisible(shown)
        budget_label.setVisible(shown)
        if shown:
            left_tabs.setCurrentIndex(left_advanced_tab_index)
            right_tabs.setCurrentIndex(right_status_tab_index)
        right_tabs.tabBar().setVisible(shown or state["gameplay_view_mode"] == "REPLAY")
        advanced_toggle.setText("收起工程工具" if shown else "高级 · 工程工具")

    live_client = AuthoritativeVisualLiveClient(controller)
    live_timer = QTimer(dialog)
    live_timer.setInterval(66)  # metadata poll only; never drives capture/inference
    visibility_timer = QTimer(dialog)
    visibility_timer.setInterval(500)  # local QWidget visibility demand only
    # A manually frozen frame keeps one reference to the already-owned reusable
    # consumer bytearray after the A0.3 subscription is removed.  It is not a
    # second capture or frame queue and is retired after Resume/Stop/authoring.
    live_frame_refs: dict[str, Any] = {"latest": None, "frozen": None}

    @observe_background_work("gameplay.canvas_layout")
    def _apply_canvas_zoom() -> None:
        meta = (
            dict(state.get("live_canvas_last_frame") or {})
            if isinstance(state.get("live_canvas_last_frame"), Mapping)
            else {}
        )
        try:
            source_width = int(meta.get("width", 0) or 0)
            source_height = int(meta.get("height", 0) or 0)
        except (TypeError, ValueError):
            source_width = 0
            source_height = 0
        if source_width <= 0 or source_height <= 0:
            source_width, source_height = 1600, 900

        mode = _text(state.get("canvas_zoom_mode")) or "FIT"
        if mode == "FIT":
            viewport = live_scroll.viewport().size()
            available_width = max(320, int(viewport.width()) - 8)
            available_height = max(180, int(viewport.height()) - 8)
            factor = min(
                available_width / max(1, source_width),
                available_height / max(1, source_height),
            )
            target_width = max(320, int(round(source_width * factor)))
            target_height = max(180, int(round(source_height * factor)))
            canvas_zoom_label.setText("自适应")
        else:
            factor = max(0.25, min(3.0, float(state.get("canvas_zoom_factor", 1.0) or 1.0)))
            target_width = max(320, int(round(source_width * factor)))
            target_height = max(180, int(round(source_height * factor)))
            canvas_zoom_label.setText(f"{int(round(factor * 100))}%")
        if live_canvas.width() != target_width or live_canvas.height() != target_height:
            live_canvas.setFixedSize(target_width, target_height)

    def set_canvas_fit() -> None:
        state["canvas_zoom_mode"] = "FIT"
        _apply_canvas_zoom()

    def set_canvas_one_to_one() -> None:
        state["canvas_zoom_mode"] = "FIXED"
        state["canvas_zoom_factor"] = 1.0
        _apply_canvas_zoom()

    def adjust_canvas_zoom(delta: float) -> None:
        state["canvas_zoom_mode"] = "FIXED"
        current = float(state.get("canvas_zoom_factor", 1.0) or 1.0)
        state["canvas_zoom_factor"] = max(0.25, min(3.0, current + float(delta)))
        _apply_canvas_zoom()

    def _manual_frozen_authoring_frame_ready() -> bool:
        return bool(
            state.get("gameplay_view_mode") == "LIVE"
            and state["project_resource_admitted"]
            and state["project_execution_admitted"]
            and _text(state.get("live_canvas_view_state")) == "FROZEN"
            and not bool(state.get("live_canvas_auto_frozen", False))
            and live_frame_refs.get("frozen") is not None
        )

    def _canvas_authoring_block_reason() -> str:
        if not state["project_resource_admitted"]:
            return "请从主页的当前项目重新打开实机试跑，才能制作项目素材。"
        if not state["project_execution_admitted"]:
            return _text(state.get("project_target_hint")) or "本项目窗口尚未就绪；请回主界面核对窗口登记。"
        if state.get("gameplay_view_mode") != "LIVE":
            return "当前在回放。请切回实时画面，再手动冻结新画面。"
        if bool(state.get("live_canvas_auto_frozen", False)):
            return "窗口隐藏时自动冻结的画面仅供查看。请恢复实时画面，再手动冻结、重新选择。"
        if _text(state.get("live_canvas_view_state")) != "FROZEN":
            return "先点击「冻结画面」，再框选区域或点选识别框。"
        if live_frame_refs.get("frozen") is None:
            return "缺少可用的冻结帧。请恢复实时画面，等待新画面后手动冻结并重新选择。"
        return ""

    def _refresh_canvas_authoring_controls() -> None:
        interaction = (
            dict(state.get("live_canvas_interaction") or {})
            if isinstance(state.get("live_canvas_interaction"), Mapping)
            else {}
        )
        frozen_frame = live_frame_refs.get("frozen")
        manual_frozen_region = bool(
            _manual_frozen_authoring_frame_ready()
            and frozen_frame is not None
            and interaction.get("kind") == "region"
            and interaction.get("ok") is True
        )
        canvas_meter_button.setEnabled(manual_frozen_region)
        template_ready = False
        if manual_frozen_region:
            rect = list(interaction.get("frame_local_rect", []) or [])
            if len(rect) == 4:
                try:
                    template_ready = 0 < int(rect[2]) <= 64 and 0 < int(rect[3]) <= 64
                except (TypeError, ValueError):
                    template_ready = False
        canvas_template_button.setEnabled(bool(manual_frozen_region and template_ready))

        manual_frozen_detection = bool(
            _manual_frozen_authoring_frame_ready()
            and frozen_frame is not None
            and interaction.get("kind") == INTERACTION_ACCEPTED_DETECTION
            and interaction.get("ok") is True
            and bool(_text(interaction.get("evidence_id")))
        )
        canvas_target_button.setEnabled(manual_frozen_detection)
        hard_sample_ready = bool(
            manual_frozen_detection
            and context_training_dataset_path
            and project_context_defaults.get("training_dataset_status") == "RESOLVED"
        )
        canvas_hard_sample_button.setEnabled(hard_sample_ready)
        blocked_reason = _canvas_authoring_block_reason()
        for button in (canvas_meter_button, canvas_template_button, canvas_target_button, canvas_hard_sample_button):
            button.setToolTip(blocked_reason or "先选择冻结画面中的区域或有效识别框，提交时还须明确确认。")
        if manual_frozen_region and not template_ready:
            canvas_template_button.setToolTip("请重新框选不超过 64 × 64 像素的区域。")
        if manual_frozen_detection and not hard_sample_ready:
            canvas_hard_sample_button.setToolTip("先在「训练与模型」选择本项目数据集。")

        if blocked_reason:
            canvas_authoring_note.setText(blocked_reason)
        elif manual_frozen_detection:
            canvas_authoring_note.setText(
                "已选中有效识别框，可以标为动态目标。"
                + (
                    "若识别错误，可加入困难样本供回放复查。"
                    if hard_sample_ready
                    else "加入困难样本前，先在「训练与模型」选择本项目数据集。"
                )
            )
        elif not manual_frozen_region:
            canvas_authoring_note.setText(
                "已手动冻结。请框选区域标定数值条或图像模板，也可点选识别框标目标或记录误识别。"
            )
        elif template_ready:
            canvas_authoring_note.setText(
                "已框选有效区域。选择数值条或图像模板后，还需确认保存。"
            )
        else:
            canvas_authoring_note.setText(
                "当前区域可标数值条。制作图像模板请将选区缩小到 64 × 64 像素以内。"
            )

    def fail(title_text: str, exc: Exception) -> None:
        failure_text = (
            "操作没有完成\n\n"
            + "尚未得到可确认的结果，请展开工程工具查看错误详情。"
        )
        human_summary_output.setPlainText(failure_text)
        outcome_summary_output.setPlainText(failure_text)
        technical_details_output.setPlainText(
            _pretty(
                {
                    "operation": title_text,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "canonical_success_assumed": False,
                    "game_effect_success_assumed": False,
                }
            )
        )
        diagnostics_tabs.setCurrentWidget(human_summary_output)
        QMessageBox.critical(dialog, title_text, f"{type(exc).__name__}: {exc}")

    def show_human_evidence(
        projection: Any,
        *,
        technical_context: Mapping[str, Any] | None = None,
        raw_payload: Mapping[str, Any] | None = None,
    ) -> None:
        human_text = render_human_summary_text(projection)
        human_summary_output.setPlainText(human_text)
        outcome_summary_output.setPlainText(human_text)
        technical_payload = {
            "human_projection": projection.to_dict(include_raw=False),
            **(dict(technical_context or {})),
        }
        technical_details_output.setPlainText(_pretty(technical_payload))
        if raw_payload is not None:
            raw_run_output.setPlainText(_pretty(dict(raw_payload)))
        diagnostics_tabs.setCurrentWidget(human_summary_output)

    def refresh_profiles() -> list[dict[str, Any]]:
        profiles = controller.practice_permission_profiles()
        state["profiles"] = [dict(item) for item in profiles if isinstance(item, Mapping)]
        current = _text(profile_select.currentData())
        profile_select.clear()
        for item in state["profiles"]:
            pid = _text(item.get("profile_id"))
            revision = int(item.get("profile_revision", 0) or 0)
            profile_select.addItem(f"{pid} @ r{revision}", pid)
        if current:
            for index in range(profile_select.count()):
                if _text(profile_select.itemData(index)) == current:
                    profile_select.setCurrentIndex(index)
                    break
        return state["profiles"]

    def selected_profile() -> dict[str, Any]:
        return _profile_by_id(state.get("profiles", []), _text(profile_select.currentData()))

    def _render_guided_progression() -> dict[str, Any]:
        guide_project_context = dict(project_context_defaults)
        project_base_path = _text(context_observation_blueprint_path)
        if koyori_project_manifest_path is not None and project_base_path:
            layer_stack = _project_observation_layer_stack_for(project_base_path)
            guide_project_context["observation_layer_paths"] = list(
                layer_stack.get("layer_paths", []) or []
            )
            guide_project_context["observation_layers"] = [
                dict(item)
                for item in list(layer_stack.get("layers", []) or [])
                if isinstance(item, Mapping)
            ]
        projection = build_gameplay_guided_progression(
            project_context=guide_project_context,
            runtime_facts=state.get("facts", {}),
            body_vocabulary=state.get("body_vocabulary", {}),
            installed_capabilities=state.get("installed_capability_choices", {}),
            verified_skill_status=state.get("verified_gameplay_skill_status", {}),
            selected_pp1=selected_profile() if _text(profile_select.currentData()) else {},
            goal_drafts=state.get("goal_drafts", []),
            last_preflight=state.get("last_preflight", {}),
            visual_view={
                "view_mode": "REPLAY" if state["gameplay_view_mode"] != "LIVE" else state["live_canvas_view_state"],
                "frame_present": bool(live_canvas.frame_token()),
                "read_rejected": bool(state.get("live_canvas_last_error")),
                "overlay": live_canvas.scene_overlay_snapshot(),
            },
        )
        state["guided_progression"] = projection
        badges = {
            "COMPLETE": "✓",
            "NEEDS_HUMAN": "→",
            "READY": "●",
            "BLOCKED": "!",
            "ACTIVE": "▶",
        }
        observation_status = dict(projection.get("observation_status") or {})
        rows = [f"{row['label']}：{row['text']}" for row in observation_status.get("rows", [])]
        rows.append("\n试跑准备")
        status_names = {
            "COMPLETE": "已就绪", "NEEDS_HUMAN": "待你处理", "READY": "可继续检查",
            "BLOCKED": "暂不可继续", "ACTIVE": "正在进行",
        }
        for item in list(projection.get("stages", []) or []):
            if not isinstance(item, Mapping):
                continue
            status = _text(item.get("status"))
            rows.append(f"{badges.get(status, '·')} {_text(item.get('title'))} · {status_names.get(status, '状态待确认')}")
            if advanced_toggle.isChecked():
                rows.append("   " + _text(item.get("summary")))
        _set_plain_text_preserving_view(guide_stages, "\n".join(rows))
        next_action = (
            dict(projection.get("next_action") or {})
            if isinstance(projection.get("next_action"), Mapping)
            else {}
        )
        next_label = _text(next_action.get("label")) or "当前没有可自动导航的下一步"
        next_summary = _text(next_action.get("summary"))
        blocking_reason = _text(observation_status.get("primary_reason"))
        guide_summary.setText((f"{blocking_reason}\n" if blocking_reason else "")
                              + f"下一步：{next_label}")
        guide_summary.setToolTip(next_summary)
        guide_next_button.setText(next_label)
        guide_next_button.setEnabled(bool(next_action.get("enabled", False)) and state["gameplay_view_mode"] == "LIVE")
        guide_next_button.setToolTip(
            "跳转到相应准备操作，审核与真实输入仍需你确认。"
        )
        return projection

    def _refresh_guided_progression_sources() -> dict[str, Any]:
        facts = dict(state.get("facts", {}) or {})
        target = (
            dict(facts.get("target") or {})
            if isinstance(facts.get("target"), Mapping)
            else {}
        )
        current_target_profile_id = (
            _text(target.get("profile_id"))
            if _text(target.get("status")) == "BOUND_RESOLVED"
            else ""
        )
        state["body_vocabulary"] = dict(
            controller.body_vocabulary_catalog(
                current_target_profile_id=current_target_profile_id
            )
            or {}
        )
        capability_catalog = controller.learned_capability_catalog(
            side_effect_policy="SEND_INPUT",
            max_results=512,
        )
        state["installed_capability_choices"] = project_installed_capability_choices(
            capability_catalog
        )
        state["verified_gameplay_skill_status"] = dict(
            controller.verified_gameplay_skill_binding_status() or {}
        )
        return _render_guided_progression()

    def _refresh_guided_progression_safe() -> None:
        try:
            refresh_product_facts()
            _refresh_guided_progression_sources()
        except Exception as exc:
            _show_guide_read_failure(exc)

    def _show_guide_read_failure(exc: Exception) -> None:
        status_badge.setText("任务：状态待确认")
        guide_summary.setText("当前状态读取失败；不能确认画面、观察或行动是否就绪。请点击“刷新指南”重读。")
        _set_plain_text_preserving_view(guide_stages,
            "状态暂未确认，不沿用旧状态，也不把读取失败解释成没有技能或没有目标。")
        guide_next_button.setText("等待重新读取状态")
        guide_next_button.setEnabled(False)
        _set_plain_text_preserving_view(decision_output, f"{type(exc).__name__}: {exc}")

    def _return_to_project_guide() -> None:
        callback = getattr(parent, "open_task_guide_dialog", None)
        dialog.close()
        if callable(callback):
            QTimer.singleShot(0, callback)

    def _prepare_goal_measurement_from_guide() -> None:
        projection = dict(state.get("guided_progression", {}) or {})
        action = (
            dict(projection.get("next_action") or {})
            if isinstance(projection.get("next_action"), Mapping)
            else {}
        )
        measurement_key = _text(action.get("measurement_key"))
        state["guided_required_measurement_key"] = measurement_key
        left_tabs.setCurrentIndex(left_tools_tab_index)

        # Reuse the existing A0.10 freeze-first authoring surface.  This helper
        # owns no capture/input/authoring authority; it only prepares the UI.
        for index in range(canvas_tool_select.count()):
            if _text(canvas_tool_select.itemData(index)) == INTERACTION_REGION:
                canvas_tool_select.setCurrentIndex(index)
                break
        # A previous failed/manual Freeze is not a valid starting point for a
        # new guided measurement.  Always return the visual consumer to LIVE so
        # this explicit guide step can acquire one current authoring-capable
        # frame rather than leaving the user trapped on a retained image.
        view_state = _text(state.get("live_canvas_view_state"))
        if view_state == "LIVE" and live_frame_refs.get("latest") is None:
            # A previous automatic Live lease can be alive yet still have no
            # first frame.  The explicit human Prepare action may restart that
            # lease, restore its original ON_DEMAND configuration, and prime
            # exactly one existing Resident observation before LOW_FREQUENCY.
            stop_live_canvas()
            start_live_canvas(prime_once=True)
        elif view_state != "LIVE":
            start_live_canvas(prime_once=True)
        else:
            poll_live_canvas()

        frame_ready = (
            live_frame_refs.get("latest") is not None
            and getattr(live_frame_refs.get("latest"), "buffer", None) is not None
        )
        live_freeze_button.setEnabled(bool(frame_ready))
        live_canvas_status.setText(
            "画面已到，请点击「冻结画面」，框选区域后制作数值条测量。"
            if frame_ready else "收到新画面后，「冻结画面」才会可用。"
        )
        if not frame_ready:
            QTimer.singleShot(
                1500,
                lambda key=measurement_key: _guided_live_wait_diagnostic(key),
            )

    def _route_guided_next_action() -> None:
        if state["gameplay_view_mode"] != "LIVE":
            return
        projection = dict(state.get("guided_progression", {}) or {})
        action = (
            dict(projection.get("next_action") or {})
            if isinstance(projection.get("next_action"), Mapping)
            else {}
        )
        action_id = _text(action.get("action_id")) or ACTION_NONE
        routes = {
            ACTION_RETURN_PROJECT_GUIDE: _return_to_project_guide,
            ACTION_CONFIGURE_OBSERVATION: configure_observation,
            ACTION_OBSERVE_SCENE: observe_once,
            ACTION_PREPARE_GOAL_MEASUREMENT: _prepare_goal_measurement_from_guide,
            ACTION_AUTHOR_BODY_ACTION: author_body_action,
            ACTION_OPEN_BODY_VOCABULARY: open_body_vocabulary,
            ACTION_CREATE_PP1: create_pp1_from_bound_target,
            ACTION_ADD_GOAL: add_goal,
            ACTION_RUN_PREFLIGHT: preflight_safe,
            ACTION_START_PLAYER1: start_trial,
        }
        callback = routes.get(action_id)
        if callback is None:
            return
        callback()

    def selected_capture_provider_id() -> str:
        return _text(observation_provider_select.currentData())

    def selected_output_backend_id() -> str:
        return _text(output_backend_select.currentData())

    def refresh_output_backend_status() -> None:
        backend_id = selected_output_backend_id()
        catalog = dict(state.get("gameplay_io_catalog", {}) or {})
        rows = [
            dict(item)
            for item in list(catalog.get("output_backends", []) or [])
            if isinstance(item, Mapping)
        ]
        selected = next(
            (item for item in rows if _text(item.get("backend_id")) == backend_id),
            {},
        )
        if not selected:
            state["selected_output_backend"] = ""
            output_backend_status.setText("尚未显式选择输入方式")
            output_backend_advanced_hint.setText(
                "未选择 OutputTransport；Advanced 不会替普通界面创建隐藏默认值。"
            )
            return
        mode = (
            "前台输入"
            if bool(selected.get("requires_foreground", False))
            else "后台输入"
            if bool(selected.get("background", False))
            else "直接输入"
        )
        readiness_raw = selected.get("readiness", {})
        readiness = (
            dict(readiness_raw)
            if isinstance(readiness_raw, Mapping)
            else {}
        )
        diagnostics = [
            dict(item)
            for item in list(readiness.get("diagnostics", []) or [])
            if isinstance(item, Mapping)
        ]
        readiness_status = _text(readiness.get("status")) or "UNKNOWN"
        display = _text(selected.get("label")) or "已选择输入方式"
        dependency_missing = any(
            _text(item.get("code")) == "PYNPUT_DEPENDENCY_MISSING"
            for item in diagnostics
        )
        if dependency_missing:
            human_readiness = "缺少依赖，请展开工程工具查看详情"
        elif readiness_status in {"READY", "AVAILABLE", "OK"}:
            human_readiness = "已准备"
        else:
            human_readiness = f"当前状态：{readiness_status}"
        output_backend_status.setText(
            f"{display} · {mode} · {human_readiness}"
        )
        install_hint = (
            " · install=scripts/install_input_compat_pynput_keep_open.bat"
            if dependency_missing
            else ""
        )
        output_backend_advanced_hint.setText(
            f"{backend_id} · readiness={readiness_status} · "
            f"authority={_text(selected.get('actuation_authority_class')) or '-'} · "
            f"ownership={_text(selected.get('actuation_ownership_domain')) or '-'}"
            f"{install_hint}"
        )
        state["selected_output_backend"] = backend_id

    def refresh_gameplay_io_catalog() -> dict[str, Any]:
        payload = controller.gameplay_io_catalog()
        state["gameplay_io_catalog"] = dict(payload)

        current_capture = selected_capture_provider_id()
        observation_provider_select.clear()
        capture_rows = [
            dict(item)
            for item in list(payload.get("capture_providers", []) or [])
            if isinstance(item, Mapping)
        ]
        for item in capture_rows:
            provider_id = _text(item.get("provider_id"))
            if not provider_id or not bool(item.get("bound_window_compatible", False)):
                continue
            observation_provider_select.addItem(
                _text(item.get("display_label")) or provider_id,
                provider_id,
            )
        preferred_capture = current_capture or "wgc_window"
        for index in range(observation_provider_select.count()):
            if _text(observation_provider_select.itemData(index)) == preferred_capture:
                observation_provider_select.setCurrentIndex(index)
                break

        current_output = selected_output_backend_id()
        output_backend_select.clear()
        output_rows = [
            dict(item)
            for item in list(payload.get("output_backends", []) or [])
            if isinstance(item, Mapping)
            and bool(item.get("body_key_test_compatible", False))
        ]
        for item in output_rows:
            backend_id = _text(item.get("backend_id"))
            if not backend_id:
                continue
            output_backend_select.addItem(
                _text(item.get("label")) or backend_id,
                backend_id,
            )
        preferred_output = current_output
        if preferred_output:
            for index in range(output_backend_select.count()):
                if _text(output_backend_select.itemData(index)) == preferred_output:
                    output_backend_select.setCurrentIndex(index)
                    break
        else:
            # C-end / architecture rule: real input transport must be an explicit
            # human choice. QComboBox would otherwise silently select row 0.
            output_backend_select.setCurrentIndex(-1)

        state["selected_capture_provider"] = selected_capture_provider_id()
        refresh_output_backend_status()
        return dict(payload)

    def _inspect_observation_with_resident_reentry(
        path: str,
    ) -> dict[str, Any]:
        """Inspect via Resident; recover explicitly from a stale pre-update process."""

        try:
            return controller.inspect_gameplay_observation_blueprint(
                source_blueprint_path=path,
            )
        except RuntimeError as exc:
            text = str(exc)
            stale_marker = (
                "KOYORI_RESIDENT_CONTROL_REJECTED:"
                "gameplay_io_inspect_observation:CONTROL_UNKNOWN_OPERATION"
            )
            if stale_marker not in text:
                raise
            answer = QMessageBox.question(
                dialog,
                "Resident 需要重启以加载新控制契约",
                (
                    "当前 Resident 进程是在这次源码更新之前启动的，"
                    "所以还不知道 gameplay_io_inspect_observation。\n\n"
                    "这也是为什么你选了 WGC，但 Live Evidence 仍然显示旧的 "
                    "virtual_desktop Observation：新的 Observation 尚未成功应用。\n\n"
                    "是否现在安全重启 Resident，并继续刚才的 Observation 操作？"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                raise GameplayTrialWorkbenchError(
                    "Resident 仍是旧进程；请重启 Resident 后再应用 Observation Blueprint"
                ) from exc
            controller.restart_resident()
            refreshed_target = controller.window_target_status()
            _set_plain_text_preserving_view(target_summary, _pretty(refreshed_target))
            return controller.inspect_gameplay_observation_blueprint(
                source_blueprint_path=path,
            )

    def show_project_observation_source() -> None:
        from automation_studio.observation_layer_composition import inspect_observation_layer_base

        path = context_observation_blueprint_path
        if not path:
            observation_source_note.setText("仅采集画面不能叠加识别层。请选用带观察器的蓝图，或制作数值条观察器。")
            observation_source_note.setToolTip("")
            return
        try:
            inspect_observation_layer_base(path)
        except (ValueError, OSError) as exc:
            if str(exc) == "OBSERVATION_LAYER_BASE_OBSERVER_PROFILE_REQUIRED":
                observation_source_note.setText("项目仅采集画面，不能叠加识别层。请选用带观察器的蓝图，或制作数值条观察器。")
            else:
                observation_source_note.setText("未能核验项目观察器，请检查观察蓝图。")
            observation_source_note.setToolTip(f"{path}\n{exc}")
        else:
            observation_source_note.setText("项目已挂识别观察器，可叠加识别层。实际运行情况见下方观察状态。")
            observation_source_note.setToolTip(path)

    def _set_observation_graph_status(inspection: Mapping[str, Any] | None) -> None:
        data = dict(inspection or {})
        if not data:
            observation_graph_status.setText("未选择观察蓝图")
            observation_source_note.setText("未核验识别配置。仅采集画面不能叠加识别层，请先准备带观察器的蓝图。")
            return
        provider_id = _text(data.get("provider_id")) or "-"
        source_id = _text(data.get("capture_source_resource_id")) or "-"
        transport_id = _text(data.get("capture_transport_resource_id")) or "-"
        observer_id = _text(data.get("observer_profile_resource_id"))
        observer_text = observer_id if observer_id else "未挂接（capture-only）"
        observation_graph_status.setText(
            f"provider={provider_id} · CaptureSource={source_id} · "
            f"CaptureTransport={transport_id} · ObserverProfile={observer_text}"
        )
        capability = (
            "已挂识别观察器，可以叠加识别层。运行情况见下方观察状态。"
            if data.get("observer_attached") is True else
            "仅采集画面，不能叠加识别层。请选择带观察器的蓝图，或制作数值条观察器。"
        )
        path = _text(observation_path.text())
        selected = bool(path and context_observation_blueprint_path and Path(path).resolve() == Path(context_observation_blueprint_path).resolve())
        observation_source_note.setText(("本项目配置：" if selected else "待选配置：") + capability)
        observation_source_note.setToolTip(f"文件位置：{path}\n{observation_graph_status.text()}")

    def apply_observation_profile() -> None:
        try:
            _require_project_authoring_owner()
            _require_declared_project_target()
            target = controller.window_target_status()
            if _text(target.get("status")) != "BOUND_RESOLVED":
                raise GameplayTrialWorkbenchError(
                    "ProductWindowTarget must be BOUND_RESOLVED before observation profile authoring"
                )
            provider_id = selected_capture_provider_id()
            if not provider_id:
                raise GameplayTrialWorkbenchError("Select one CaptureProvider")
            result = controller.author_gameplay_observation_profile(
                provider_id=provider_id,
            )
            path = _text(result.get("blueprint_path"))
            if not path:
                raise GameplayTrialWorkbenchError(
                    "Gameplay observation profile authoring returned no blueprint_path"
                )
            inspection = _inspect_observation_with_resident_reentry(path)
            observation_path.setText(path)
            state["selected_capture_provider"] = provider_id
            state["observation_blueprint_inspection"] = dict(inspection)
            _set_observation_graph_status(inspection)
            configured = controller.configure_observation(
                source_blueprint_path=path,
                mode="ON_DEMAND",
            )
            scene_output.setPlainText(
                _pretty(
                    {
                        "selected_capture_provider": provider_id,
                        "authored_observation_profile": result,
                        "observation_graph": inspection,
                        "configured_observation": configured,
                    }
                )
            )
            io_diagnostics_output.setPlainText(
                _pretty(
                    {
                        "schema": "gameplay_io_runtime_diagnostics_v0_2",
                        "observation_input": {
                            "mode": "quick_capture_profile",
                            "selected_provider": provider_id,
                            "blueprint_path": path,
                            "observer_attached": bool(inspection.get("observer_attached", False)),
                            "resource_graph_capture_parity": bool(
                                inspection.get("resource_graph_capture_parity", False)
                            ),
                            "configure_status": configured,
                        },
                        "output": {
                            "selected_backend": selected_output_backend_id(),
                        },
                        "game_effect": {"status": "NOT_APPLICABLE"},
                    }
                )
            )
            diagnostics_tabs.setCurrentWidget(io_diagnostics_output)
            QTimer.singleShot(100, refresh_safe)
        except Exception as exc:
            fail("Apply Gameplay Observation Profile", exc)

    def choose_project_recognition_source() -> None:
        """Adopt the existing exact project graph; capture still needs Resume Live."""
        if state["gameplay_view_mode"] != "LIVE":
            return
        try:
            _require_project_authoring_owner()
            _require_declared_project_target()
            before = _read_live_window_target("gameplay.recognition.before", always=True)
            if not _live_target_ready(before):
                raise GameplayTrialWorkbenchError(_target_recovery_message(before))
            plan = inspect_project_recognition_source(koyori_project_manifest_path)
            path = plan["source_blueprint_path"]
            inspection = _inspect_observation_with_resident_reentry(path)
            if (not inspection.get("observer_attached")
                    or inspection.get("source_kind") != "window_client"
                    or inspection.get("target_role") != "primary"):
                raise GameplayTrialWorkbenchError("GAMEPLAY_RECOGNITION_BOUND_WINDOW_GRAPH_REQUIRED")
            label = (", ".join(plan["class_names"]) or plan["model_resource_id"]) + " · " + plan["resource_revision"]
            _choice, selected = QInputDialog.getItem(
                dialog, "选择项目识别资源", "项目已批准、已绑定的模型（更换模型请使用训练与模型的视觉部署）：",
                [label], 0, False,
            )
            if not selected:
                return
            slots = "\n".join(f"{r['observer_profile_id']} / {r['observer_id']} · {r['admission_state']}"
                for r in plan["bindings"])
            answer = QMessageBox.question(
                dialog, "应用只读识别来源",
                f"所属项目：{project_context_defaults['project_name']} "
                f"（{project_context_defaults['project_id'].removeprefix('kproj_')[:8]}）\n"
                f"{label}\nBackend: {inspection.get('provider_id')}\n{slots}\n\n"
                "将切换 Resident 共享观察来源，影响 Conversation 和 Live Canvas。"
                "保留项目既有 Observation Layers。这里只配置，不启动捕获或推理；"
                "之后点击 Resume Live 才开始只读观察。未准入模型仍需单独确认。"
                "不会发送输入、运行技能或写入 C2 会话。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            _require_project_authoring_owner()
            _require_declared_project_target()
            if inspect_project_recognition_source(koyori_project_manifest_path) != plan:
                raise GameplayTrialWorkbenchError("GAMEPLAY_RECOGNITION_SOURCE_CHANGED")
            if window_target_visual_identity(controller.window_target_status()) != window_target_visual_identity(before):
                raise GameplayTrialWorkbenchError("GAMEPLAY_RECOGNITION_WINDOW_CHANGED")
            state["live_canvas_last_error"] = ""
            stop_live_canvas()
            if state["live_canvas_last_error"]:
                raise GameplayTrialWorkbenchError(state["live_canvas_last_error"])
            layers = _project_observation_layer_stack_for(path)
            controller.configure_observation(source_blueprint_path=path, mode="ON_DEMAND",
                observation_layer_paths=list(layers.get("layer_paths", []) or []))
            readback = dict(controller.environment_snapshot() or {})
            if (_locator_key(readback.get("source_blueprint_path")) != _locator_key(path)
                    or readback.get("configured_mode") != "ON_DEMAND"
                    or inspect_project_recognition_source(koyori_project_manifest_path) != plan):
                raise GameplayTrialWorkbenchError("GAMEPLAY_RECOGNITION_CONFIG_READBACK_MISMATCH")
            observation_path.setText(path)
            state["observation_blueprint_inspection"] = inspection
            _set_observation_graph_status(inspection)
            _refresh_runtime_model_admission_controls(readback)
            recognition_status.setText(f"已配置 {label} · {inspection.get('provider_id')} · 尚未推理；点击 Resume Live。")
        except Exception as exc:
            recognition_status.setText(f"识别来源未确认生效：{type(exc).__name__}: {exc}")

    def configure_temporal_recognition() -> None:
        if state["gameplay_view_mode"] != "LIVE":
            return
        receipt = {"phase": "PREPARING", "resident_attempted": False,
            "project_committed": False}
        state["temporal_configuration_receipt"] = receipt
        try:
            from automation_studio.temporal_scene_state import TemporalSceneStateProfile
            _require_project_authoring_owner()
            _require_declared_project_target()
            before = _read_live_window_target("gameplay.temporal.before", always=True)
            if not _live_target_ready(before):
                raise GameplayTrialWorkbenchError(_target_recovery_message(before))
            plan = inspect_project_recognition_source(koyori_project_manifest_path)
            path = plan["source_blueprint_path"]
            inspection = _inspect_observation_with_resident_reentry(path)
            layers = _project_observation_layer_stack_for(path)
            defaults = TemporalSceneStateProfile(enabled=True, max_retained_age_ms=3000).to_dict()
            defaults.update(inspection.get("temporal_scene_profile") or {})
            editor = QDialog(dialog)
            editor.setObjectName("gameplayTemporalProfileEditor")
            editor.setWindowTitle("确认项目时间跟踪配置")
            form = QFormLayout(editor)
            description = QLabel(
                "将生成并采用独立的 Observation Blueprint，保留原文件及模型绑定。\n"
                f"模型：{', '.join(plan['class_names'])} · {plan['resource_revision']}\n"
                f"现有 {layers.get('layer_count', 0)} 个 Layer 将由正式 Layer Owner 保存等价副本；原文件与关系保留。\n"
                "影响共享 Resident 观察来源；这里只配置，不启动捕获、推理或输入。\n"
                "新版本的模型运行准入需要单独确认。漏检和跟踪失效均不证明目标消失。", editor)
            description.setWordWrap(True)
            form.addRow(description)
            fields = {}
            for key, label, lo, hi in (
                ("association_distance_px", "重关联距离（像素）", 0, 4096),
                ("replacement_distance_px", "稳定来源身份替换距离（像素）", 0, 8192),
                ("loss_tolerance_frames", "允许缺少证据的轮数", 0, 10),
                ("max_retained_age_ms", "最近有效身份保留时间（毫秒）", 0, 30000),
            ):
                field = QSpinBox(editor)
                field.setObjectName("temporal_" + key)
                field.setRange(lo, hi)
                field.setValue(int(defaults[key]))
                fields[key] = field
                form.addRow(label, field)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, editor)
            buttons.accepted.connect(editor.accept)
            buttons.rejected.connect(editor.reject)
            form.addRow(buttons)
            if editor.exec() != QDialog.DialogCode.Accepted:
                return
            profile = {**defaults, **{k: f.value() for k, f in fields.items()}, "enabled": True}
            _require_project_authoring_owner()
            _require_declared_project_target()
            if (inspect_project_recognition_source(koyori_project_manifest_path) != plan
                    or _project_observation_layer_stack_for(path) != layers):
                raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_SOURCE_CHANGED")
            if window_target_visual_identity(controller.window_target_status()) != window_target_visual_identity(before):
                raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_WINDOW_CHANGED")
            state["live_canvas_last_error"] = ""
            stop_live_canvas()
            if state["live_canvas_last_error"]:
                raise GameplayTrialWorkbenchError(state["live_canvas_last_error"])
            resident_before = dict(controller.environment_snapshot() or {})
            revision = resident_before.get("configuration_revision")
            if type(revision) is not int:
                raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_RESIDENT_REVISION_UNAVAILABLE")
            result = controller.author_gameplay_temporal_observation_profile(
                source_blueprint_path=path, expected_source_blueprint_sha256=plan["source_blueprint_sha256"],
                temporal_scene_profile=profile)
            new_path = _text(result.get("blueprint_path"))
            compiled = _inspect_observation_with_resident_reentry(new_path)
            expected_profile = TemporalSceneStateProfile.from_dict(profile).to_dict()
            if compiled.get("temporal_scene_profile") != expected_profile:
                raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_COMPILED_PROFILE_MISMATCH")
            _require_project_authoring_owner()
            _require_declared_project_target()
            if (inspect_project_recognition_source(koyori_project_manifest_path) != plan
                    or _project_observation_layer_stack_for(path) != layers
                    or window_target_visual_identity(controller.window_target_status()) != window_target_visual_identity(before)):
                raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_CONTEXT_CHANGED")
            register_observation_blueprint(koyori_project_manifest_path, new_path)
            copied_layers = copy_project_observation_layers_to_base(koyori_project_manifest_path,
                source_base_path=path, target_base_path=new_path,
                expected_source_stack=layers, human_confirmed=True)
            if (inspect_project_recognition_source(koyori_project_manifest_path) != plan
                    or window_target_visual_identity(controller.window_target_status()) != window_target_visual_identity(before)):
                raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_CONTEXT_CHANGED")
            adoption_preview = preview_project_blueprint_authoring(koyori_project_manifest_path,
                ROLE_OBSERVATION_BLUEPRINT, new_path)
            if adoption_preview.context_revision != plan["context_revision"]:
                raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_CONTEXT_CHANGED")
            # These are independent Owners, not one database transaction. Keep
            # Project selection unchanged until Resident has applied AND read
            # back the requested configuration. Never roll back a newer Owner.
            receipt.update(phase="RESIDENT_CONFIGURATION", resident_attempted=True,
                requested_source=new_path, expected_resident_revision=revision,
                expected_project_revision=adoption_preview.context_revision)
            applied = dict(controller.configure_observation(source_blueprint_path=new_path, mode="ON_DEMAND",
                observation_layer_paths=list(copied_layers["layer_paths"]),
                expected_configuration_revision=revision, require_idle=True,
                expected_window_lease=dict(before.get("runtime_lease", {}) or {})) or {})
            applied_revision = applied.get("configuration_revision")
            expected_layer_hashes = { _locator_key(row["path"]): str(row["sha256"]).removeprefix("sha256:")
                for row in copied_layers["layers"] if row["enabled"] }
            from hashlib import sha256
            expected_sha = sha256(Path(new_path).read_bytes()).hexdigest()

            def verified_readback():
                current = dict(controller.environment_snapshot() or {})
                identity = dict(current.get("configured_source_identity", {}) or {})
                hashes = {_locator_key(row["path"]): str(row["sha256"]).removeprefix("sha256:")
                    for row in identity.get("observation_layers", [])}
                if (type(applied_revision) is not int
                        or current.get("configuration_revision") != applied_revision
                        or _locator_key(current.get("source_blueprint_path")) != _locator_key(new_path)
                        or current.get("configured_mode") != "ON_DEMAND"
                        or str(identity.get("sha256", "")).removeprefix("sha256:") != expected_sha
                        or hashes != expected_layer_hashes
                        or [_locator_key(p) for p in current.get("observation_layer_paths", [])] != [_locator_key(p) for p in copied_layers["layer_paths"]]
                        or sha256(Path(new_path).read_bytes()).hexdigest() != expected_sha
                        or window_target_visual_identity(controller.window_target_status()) != window_target_visual_identity(before)
                        or _inspect_observation_with_resident_reentry(new_path).get("temporal_scene_profile") != expected_profile):
                    raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_CONFIG_READBACK_MISMATCH")
                return current

            readback = verified_readback()
            receipt.update(phase="PROJECT_SELECTION", applied_resident_revision=applied_revision)
            commit_project_blueprint_authoring(koyori_project_manifest_path, ROLE_OBSERVATION_BLUEPRINT,
                confirmed_preview=adoption_preview)
            receipt["project_committed"] = True
            _reload_project_context_defaults_from_disk()
            readback = verified_readback()
            selected = inspect_project_recognition_source(koyori_project_manifest_path)
            if (_locator_key(selected["source_blueprint_path"]) != _locator_key(new_path)
                    or selected["source_blueprint_sha256"].removeprefix("sha256:") != expected_sha):
                raise GameplayTrialWorkbenchError("GAMEPLAY_TEMPORAL_PROJECT_READBACK_MISMATCH")
            receipt["phase"] = "APPLIED"
            observation_path.setText(new_path)
            state["observation_blueprint_inspection"] = compiled
            _set_observation_graph_status(compiled)
            _refresh_runtime_model_admission_controls(readback)
            recognition_status.setText("时间跟踪来源已配置并回读；尚未推理。请确认本版本模型运行准入，再 Resume Live（默认 1000 ms）。")
        except Exception as exc:
            receipt.update(error=f"{type(exc).__name__}: {exc}",
                phase="PARTIAL_OR_UNKNOWN" if receipt["resident_attempted"] else "REJECTED")
            recovery = ("；可能部分完成，不回滚其他配置。请点“查看识别 SceneState”核对 Project / Resident，重新预览确认后恢复。"
                if receipt["resident_attempted"] else "")
            recognition_status.setText(f"时间跟踪未确认生效：{receipt['error']}{recovery}")

    def show_recognition_scene_state() -> None:
        try:
            environment = dict(controller.environment_snapshot() or {})
            try:
                project_source = inspect_project_recognition_source(koyori_project_manifest_path)
            except Exception as exc:
                project_source = {"status": "UNAVAILABLE", "error": f"{type(exc).__name__}: {exc}"}
            # Display the Owner's actual publication, never a locally constructed
            # SceneState or a binding/readiness result presented as inference.
            scene_output.setPlainText(_pretty({
                "project_source": project_source,
                "configuration_attempt": state.get("temporal_configuration_receipt", {}),
                "resident_configuration_revision": environment.get("configuration_revision"),
                "configured_source": environment.get("source_blueprint_path"),
                "observation_thread_alive": environment.get("observation_thread_alive"),
                "last_error": environment.get("last_error"),
                "last_observation": environment.get("last_observation", {}),
                "note": "历史发布仅供检查；当前框以 Canvas 的 CURRENT 同帧证据为准。",
            }))
            advanced_toggle.setChecked(True)
            right_tabs.setCurrentIndex(right_status_tab_index)
            scene_output.setFocus()
        except Exception as exc:
            recognition_status.setText(f"读取识别证据失败：{type(exc).__name__}: {exc}")

    def preview_current_bound_window() -> None:
        """Explicit capture-only configuration through the existing product port.

        Its generated application resource is not adopted into a Koyori Project.
        No PP1/Goal, input, layer overlay, skill or promotion is involved.
        """
        if state["gameplay_view_mode"] != "LIVE":
            return
        try:
            before = _read_live_window_target("gameplay.readonly.before", always=True)
            if not _live_target_ready(before):
                raise GameplayTrialWorkbenchError(_current_target_description(before) + " " + _target_recovery_message(before))
            providers = [dict(p) for p in controller.gameplay_io_catalog().get("capture_providers", [])
                if p.get("bound_window_compatible")]
            if not providers:
                raise GameplayTrialWorkbenchError("没有可用于当前窗口的 CaptureProvider；不会自动回退。")
            labels = [str(p.get("display_label") or p["provider_id"]) for p in providers]
            application_root = getattr(controller, "project_root", None)
            save_location = (str(Path(application_root).resolve() / "generated_blueprints/gameplay_io/observation")
                if application_root else "应用的 generated_blueprints/gameplay_io/observation 目录")
            choice, confirmed = QInputDialog.getItem(dialog, "只读观察当前窗口",
                f"快速采集保存位置：{save_location}\n只采集画面，不发送输入。后续登记到项目时为外部引用。请选择采集方式。",
                labels, 0, False)
            if not confirmed:
                return
            selected = providers[labels.index(choice)]
            if window_target_visual_identity(controller.window_target_status()) != window_target_visual_identity(before):
                raise GameplayTrialWorkbenchError("当前窗口已变化，请重新确认。")
            result = dict(controller.author_gameplay_observation_profile(provider_id=selected["provider_id"]) or {})
            path = _text(result.get("blueprint_path"))
            if not path:
                raise GameplayTrialWorkbenchError("CAPTURE_ONLY_BLUEPRINT_MISSING")
            if window_target_visual_identity(controller.window_target_status()) != window_target_visual_identity(before):
                raise GameplayTrialWorkbenchError("当前窗口已变化；未配置生成的观察资源。")
            state["live_canvas_last_error"] = ""
            stop_live_canvas()
            if state["live_canvas_last_error"]:
                raise GameplayTrialWorkbenchError(state["live_canvas_last_error"])
            _read_live_window_target("gameplay.observation.configure.before", always=True)
            controller.configure_observation(source_blueprint_path=path, mode="ON_DEMAND")
            _read_live_window_target("gameplay.observation.configure.after", always=True)
            observation_source_note.setText("当前仅采集画面，没有识别观察器。要叠加识别层，请选用观察蓝图或制作数值条观察器。")
            observation_source_note.setToolTip("快速采集文件：" + path)
            start_live_canvas(prime_once=True)
        except Exception as exc:
            try:
                _read_live_window_target("gameplay.readonly.failed", always=True)
            except Exception:
                pass
            live_canvas_status.setText(f"当前窗口只读观察未启动：{type(exc).__name__}: {exc}")

    def author_meter_observation_profile() -> None:
        try:
            _require_project_authoring_owner()
            target = controller.window_target_status()
            if _text(target.get("status")) != "BOUND_RESOLVED":
                raise GameplayTrialWorkbenchError(
                    "ProductWindowTarget must be BOUND_RESOLVED before meter authoring"
                )
            current_source_path = observation_path.text().strip()
            current_inspection = (
                dict(state.get("observation_blueprint_inspection") or {})
                if isinstance(state.get("observation_blueprint_inspection"), Mapping)
                else {}
            )
            provider_id = (
                _text(current_inspection.get("provider_id"))
                if current_source_path
                else ""
            ) or selected_capture_provider_id()
            if not provider_id:
                raise GameplayTrialWorkbenchError("请为绑定窗口选择画面采集方式。")

            editor = QDialog(dialog)
            editor.setWindowTitle("制作数值条观察器 · 颜色覆盖率")
            editor.resize(620, 520)
            form = QFormLayout(editor)

            measurement_key_edit = QLineEdit("target_meter_empty_coverage", editor)
            r_edit = QSpinBox(editor)
            g_edit = QSpinBox(editor)
            b_edit = QSpinBox(editor)
            for channel in (r_edit, g_edit, b_edit):
                channel.setRange(0, 255)
                channel.setValue(32)
            tolerance_edit = QSpinBox(editor)
            tolerance_edit.setRange(0, 255)
            tolerance_edit.setValue(12)

            rgb_row = QHBoxLayout()
            rgb_row.addWidget(QLabel("R", editor))
            rgb_row.addWidget(r_edit)
            rgb_row.addWidget(QLabel("G", editor))
            rgb_row.addWidget(g_edit)
            rgb_row.addWidget(QLabel("B", editor))
            rgb_row.addWidget(b_edit)
            rgb_row.addWidget(QLabel("±", editor))
            rgb_row.addWidget(tolerance_edit)

            x_edit = QSpinBox(editor)
            y_edit = QSpinBox(editor)
            width_edit = QSpinBox(editor)
            height_edit = QSpinBox(editor)
            for field in (x_edit, y_edit):
                field.setRange(0, 32768)
                field.setValue(0)
            for field in (width_edit, height_edit):
                field.setRange(1, 32768)
                field.setValue(64)

            roi_row = QHBoxLayout()
            for label_text, field in (
                ("X", x_edit),
                ("Y", y_edit),
                ("W", width_edit),
                ("H", height_edit),
            ):
                roi_row.addWidget(QLabel(label_text, editor))
                roi_row.addWidget(field)

            hint = QLabel(
                "选择要统计的填充色或空白色。采样区域用窗口内像素坐标，只框内部，避开文字和边框。"
                "保存时会保留当前蓝图中的已有观察器。\n"
                "覆盖率只是所选颜色占比。请用多个已知状态校准方向和噪声，数值为零也不能断定目标已消失。",
                editor,
            )
            hint.setWordWrap(True)

            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok
                | QDialogButtonBox.StandardButton.Cancel,
                editor,
            )
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
                "创建并应用到按需观察"
            )
            buttons.accepted.connect(editor.accept)
            buttons.rejected.connect(editor.reject)

            measurement_key_edit.setToolTip("测量结果字段：measurements.<测量名称>.value")
            form.addRow("测量名称", measurement_key_edit)
            form.addRow("目标颜色与容差", rgb_row)
            form.addRow("采样区域（窗口内像素）", roi_row)
            form.addRow(hint)
            form.addRow(buttons)

            if editor.exec() != QDialog.DialogCode.Accepted:
                return

            request = {
                "provider_id": provider_id,
                "measurement_key": measurement_key_edit.text().strip(),
                "target_rgb": [r_edit.value(), g_edit.value(), b_edit.value()],
                "tolerance": tolerance_edit.value(),
                "sample_region": {
                    "x": x_edit.value(),
                    "y": y_edit.value(),
                    "width": width_edit.value(),
                    "height": height_edit.value(),
                },
                "source_blueprint_path": (
                    current_source_path if current_source_path else None
                ),
            }

            _require_project_authoring_owner()
            try:
                result = controller.author_gameplay_meter_observation_profile(**request)
            except RuntimeError as exc:
                stale_marker = (
                    "KOYORI_RESIDENT_CONTROL_REJECTED:"
                    "gameplay_io_author_meter_observation:CONTROL_UNKNOWN_OPERATION"
                )
                if stale_marker not in str(exc):
                    raise
                answer = QMessageBox.question(
                    dialog,
                    "重启后台服务以配置数值条识别",
                    (
                        "当前后台服务版本过旧，无法配置数值条识别。\n\n"
                        "是否现在安全重启后台服务，并继续刚才的配置？"
                    ),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                _require_project_authoring_owner()
                controller.restart_resident()
                _set_plain_text_preserving_view(target_summary, _pretty(controller.window_target_status()))
                result = controller.author_gameplay_meter_observation_profile(**request)

            path = _text(result.get("blueprint_path"))
            if not path:
                raise GameplayTrialWorkbenchError(
                    "Meter observation authoring returned no blueprint_path"
                )
            inspection = _inspect_observation_with_resident_reentry(path)
            if inspection.get("observer_attached") is not True:
                raise GameplayTrialWorkbenchError(
                    "Authored meter Observation did not retain ObserverProfile resource parity"
                )
            configured = controller.configure_observation(
                source_blueprint_path=path,
                mode="ON_DEMAND",
            )

            observation_path.setText(path)
            state["selected_capture_provider"] = provider_id
            state["observation_blueprint_inspection"] = dict(inspection)
            state["meter_observation"] = dict(result)
            _set_observation_graph_status(inspection)
            scene_output.setPlainText(
                _pretty(
                    {
                        "meter_observation_profile": result,
                        "observation_graph": inspection,
                        "configured_observation": configured,
                        "next": (
                            "Refresh Live Evidence / Observe SceneState Once and inspect "
                            + _text(result.get("scene_path"))
                            + ".value"
                        ),
                    }
                )
            )
            io_diagnostics_output.setPlainText(
                _pretty(
                    {
                        "schema": "gameplay_io_runtime_diagnostics_v0_3",
                        "observation_input": {
                            "mode": "generic_rgb_coverage_meter",
                            "selected_provider": provider_id,
                            "blueprint_path": path,
                            "observer_attached": True,
                            "observer_type": _text(result.get("observer_type")),
                            "augmented_existing_observer_profile": bool(
                                result.get("augmented_existing_observer_profile", False)
                            ),
                            "preserved_observer_count": int(
                                result.get("preserved_observer_count", 0) or 0
                            ),
                            "scene_path": _text(result.get("scene_path")),
                            "target_rgb": result.get("target_rgb"),
                            "tolerance": result.get("tolerance"),
                            "sample_region": result.get("sample_region"),
                            "configure_status": configured,
                        },
                        "authority": {
                            "capture": False,
                            "runner": False,
                            "input": False,
                            "automatic_backend_selection": False,
                        },
                    }
                )
            )
            diagnostics_tabs.setCurrentWidget(io_diagnostics_output)
            QTimer.singleShot(150, refresh_live_evidence)
        except Exception as exc:
            fail("Build Gameplay Meter Observer", exc)

    def use_saved_observation_blueprint() -> None:
        try:
            _require_project_authoring_owner()
            start_dir = str(
                Path(getattr(controller, "project_root", Path.cwd()))
                .expanduser()
                .resolve(strict=False)
            )
            selected_path, _filter = QFileDialog.getOpenFileName(
                dialog,
                "选择 Blueprint Workbench Observation Blueprint",
                start_dir,
                "Blueprint v2 (*.blueprint_v2.json *.json);;All Files (*)",
            )
            if not selected_path:
                return
            _require_project_authoring_owner()
            inspection = _inspect_observation_with_resident_reentry(selected_path)
            provider_id = _text(inspection.get("provider_id"))
            if provider_id:
                for index in range(observation_provider_select.count()):
                    if _text(observation_provider_select.itemData(index)) == provider_id:
                        observation_provider_select.setCurrentIndex(index)
                        break
                state["selected_capture_provider"] = provider_id
            path = _text(inspection.get("blueprint_path")) or selected_path
            observation_path.setText(path)
            state["observation_blueprint_inspection"] = dict(inspection)
            _set_observation_graph_status(inspection)

            configured = controller.configure_observation(
                source_blueprint_path=path,
                mode="ON_DEMAND",
            )
            scene_output.setPlainText(
                _pretty(
                    {
                        "adopted_workbench_observation_blueprint": inspection,
                        "configured_observation": configured,
                    }
                )
            )
            io_diagnostics_output.setPlainText(
                _pretty(
                    {
                        "schema": "gameplay_io_runtime_diagnostics_v0_2",
                        "observation_input": {
                            "mode": "saved_blueprint_parity",
                            "selected_provider": provider_id,
                            "blueprint_path": path,
                            "capture_source_resource_id": inspection.get(
                                "capture_source_resource_id"
                            ),
                            "capture_transport_resource_id": inspection.get(
                                "capture_transport_resource_id"
                            ),
                            "observer_profile_resource_id": inspection.get(
                                "observer_profile_resource_id"
                            ),
                            "observer_attached": bool(
                                inspection.get("observer_attached", False)
                            ),
                            "resource_graph_capture_parity": bool(
                                inspection.get("resource_graph_capture_parity", False)
                            ),
                            "resource_graph_observer_parity": bool(
                                inspection.get("resource_graph_observer_parity", False)
                            ),
                            "configure_status": configured,
                        },
                        "output": {
                            "selected_backend": selected_output_backend_id(),
                        },
                        "game_effect": {"status": "NOT_APPLICABLE"},
                    }
                )
            )
            diagnostics_tabs.setCurrentWidget(io_diagnostics_output)
            QTimer.singleShot(100, refresh_safe)
        except Exception as exc:
            fail("Use Saved Observation Blueprint", exc)

    def await_canonical_terminal(
        submission: Mapping[str, Any],
        *,
        timeout_s: float = 3.0,
    ) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
        run_id = _text(submission.get("run_id"))
        if not run_id:
            host_submission = submission.get("host_submission", {})
            if isinstance(host_submission, Mapping):
                run_id = _text(host_submission.get("run_id"))
        terminal_snapshot: dict[str, Any] = {}
        poll_history: list[dict[str, Any]] = []
        if run_id:
            deadline = time.monotonic() + max(0.1, float(timeout_s))
            while time.monotonic() < deadline:
                snapshot_payload = controller.run_snapshot(run_id=run_id)
                run_projection = snapshot_payload.get("run", {})
                projected = (
                    dict(run_projection)
                    if isinstance(run_projection, Mapping)
                    else {}
                )
                lifecycle_state = _text(projected.get("lifecycle_state"))
                poll_history.append(
                    {
                        "found": bool(snapshot_payload.get("found", False)),
                        "lifecycle_state": lifecycle_state,
                        "terminal_reason": _text(projected.get("terminal_reason")),
                    }
                )
                if lifecycle_state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                    terminal_snapshot = dict(snapshot_payload)
                    break
                time.sleep(0.05)
        return run_id, terminal_snapshot, poll_history[-12:]

    def show_io_run_diagnostics(
        *,
        submission: Mapping[str, Any],
        terminal_snapshot: Mapping[str, Any] | None,
        extra_raw: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        projection = project_gameplay_io_diagnostics(
            terminal_snapshot,
            selected_capture_provider=_text(state.get("selected_capture_provider"))
            or selected_capture_provider_id(),
            selected_output_backend=selected_output_backend_id(),
        )
        state["last_io_diagnostics"] = dict(projection)
        io_diagnostics_output.setPlainText(_pretty(projection))
        raw_payload = {
            "canonical_submission": dict(submission),
            "terminal_snapshot": dict(terminal_snapshot or {}),
            **(dict(extra_raw or {})),
        }
        human_projection = project_canonical_run_human_evidence(
            terminal_snapshot or {}
        )
        show_human_evidence(
            human_projection,
            technical_context={"io_diagnostics": projection},
            raw_payload=raw_payload,
        )
        return projection

    def author_body_action() -> None:
        try:
            _require_project_authoring_owner()
            _require_project_execution_target()
            editor = QDialog(dialog)
            editor.setWindowTitle("制作基础按键动作")
            editor.resize(560, 300)
            form = QFormLayout(editor)

            display_name_edit = QLineEdit("Body action", editor)
            key_edit = QLineEdit("a", editor)
            hold_ms_edit = QSpinBox(editor)
            hold_ms_edit.setRange(0, 10_000)
            hold_ms_edit.setValue(30)
            hold_ms_edit.setToolTip(
                "Gameplay 输入兼容 A/B 默认 30ms。PyAutoGUI 与 pynput 请保持相同按键、相同 hold。"
            )
            note_edit = QLineEdit("", editor)
            note_edit.setPlaceholderText("可选：例如 技能栏 A / jump / open inventory")

            hint = QLabel(
                "这里保存按键和按住时间，供以后教学引用。保存蓝图不会生成示教记录或证明动作有效。",
                editor,
            )
            hint.setWordWrap(True)
            add_to_vocabulary = QCheckBox("同时加入基础动作列表（推荐）", editor)
            add_to_vocabulary.setChecked(True)
            scope_to_target = QCheckBox("仅在当前绑定的窗口使用此动作", editor)
            scope_to_target.setChecked(True)
            test_once = QCheckBox(
                "保存后真实试跑一次（切到目标窗口，等待前台稳定后发送按键）",
                editor,
            )
            test_once.setChecked(False)
            test_once.setToolTip(
                "默认关闭。勾选后仍走 Saved Blueprint → canonical application service → "
                "RuntimePlan → unique Runner；本功能不拥有第二执行路径。"
            )
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Save
                | QDialogButtonBox.StandardButton.Cancel,
                editor,
            )
            buttons.accepted.connect(editor.accept)
            buttons.rejected.connect(editor.reject)

            form.addRow("动作名称", display_name_edit)
            form.addRow("按键", key_edit)
            form.addRow("按住时长（毫秒）", hold_ms_edit)
            form.addRow("备注", note_edit)
            form.addRow(hint)
            form.addRow(add_to_vocabulary)
            form.addRow(scope_to_target)
            form.addRow(test_once)
            form.addRow(buttons)

            if editor.exec() != QDialog.DialogCode.Accepted:
                return

            _require_project_authoring_owner()
            _require_project_execution_target()
            result = controller.author_deterministic_body_action(
                display_name=display_name_edit.text(),
                key=key_edit.text(),
                duration_s=hold_ms_edit.value() / 1000.0,
                note=note_edit.text(),
            )
            state["last_authored_body_action"] = dict(result)
            product_result: dict[str, Any] = {"authoring": dict(result)}
            target = controller.window_target_status()
            target_profile_id = (
                _text(target.get("active_profile_id"))
                if _text(target.get("status")) == "BOUND_RESOLVED"
                else ""
            )
            if add_to_vocabulary.isChecked():
                if scope_to_target.isChecked() and not target_profile_id:
                    raise GameplayTrialWorkbenchError(
                        "请先绑定并核对目标窗口，再导入仅适用于该窗口的动作。"
                    )
                product_result["body_vocabulary_import"] = controller.import_body_vocabulary_blueprint(
                    blueprint_path=_text(result.get("blueprint_path")),
                    target_profile_id=target_profile_id if scope_to_target.isChecked() else "",
                )
            if test_once.isChecked():
                _require_project_execution_target()
                if _text(target.get("status")) != "BOUND_RESOLVED":
                    raise GameplayTrialWorkbenchError(
                        "Body Action one-shot test requires ProductWindowTarget BOUND_RESOLVED"
                    )
                backend_id = selected_output_backend_id()
                if not backend_id:
                    raise GameplayTrialWorkbenchError(
                        "请先为实跑测试选择输入方式。"
                    )
                variant = controller.author_gameplay_output_test_variant(
                    body_blueprint_path=_text(result.get("blueprint_path")),
                    backend_id=backend_id,
                )
                _require_project_execution_target()
                submission = controller.submit_saved_blueprint(
                    project_path=_text(variant.get("blueprint_path")),
                    approved_real_input=True,
                )
                run_id, terminal_snapshot, poll_history = await_canonical_terminal(submission)
                product_result["output_test_variant"] = variant
                product_result["canonical_submission"] = submission
                product_result["canonical_run_id"] = run_id
                product_result["terminal_observed"] = bool(terminal_snapshot)
                show_io_run_diagnostics(
                    submission=submission,
                    terminal_snapshot=terminal_snapshot,
                    extra_raw={
                        "authoring": dict(result),
                        "body_vocabulary_import": product_result.get(
                            "body_vocabulary_import", {}
                        ),
                        "output_test_variant": variant,
                        "canonical_run_id": run_id,
                        "poll_history": poll_history,
                    },
                )
            else:
                preflight_output.setPlainText(_pretty(product_result))
            if not test_once.isChecked():
                QMessageBox.information(
                    dialog,
                    "已生成动作蓝图",
                    "已保存为标准蓝图。\n\n"
                    f"{_text(result.get('blueprint_path'))}\n\n"
                    + (
                        "已加入动作列表。\n\n"
                        if add_to_vocabulary.isChecked()
                        else ""
                    )
                    + "要在练习中使用这个动作，还需验证效果、人工审核并设置练习许可。",
                )
            # When a real canonical test was requested, deliberately do not open
            # a Koyori modal after the run. The bound target should remain
            # foreground so repeated gameplay actions do not bounce
            # Koyori -> target -> Koyori between every physical input.
            _refresh_guided_progression_safe()
        except Exception as exc:
            fail("制作基础动作", exc)

    def review_verified_gameplay_skills(review_parent: Any = None) -> None:
        _require_project_authoring_owner()
        review_dialog = QDialog(dialog if review_parent is None else review_parent)
        review_dialog.setWindowTitle("审核已验证的试跑技能")
        review_dialog.resize(980, 560)
        review_layout = QVBoxLayout(review_dialog)
        review_note = QLabel(
            "仅列出动作执行成功且已由新画面验证效果的候选。批准后按当前蓝图版本入库，仍需单独设置练习许可。",
            review_dialog,
        )
        review_note.setWordWrap(True)
        candidate_table = QTableWidget(0, 7, review_dialog)
        candidate_table.setObjectName("verifiedSkillCandidates")
        candidate_table.setHorizontalHeaderLabels(
            ["审核记录", "技能", "基础动作", "操作", "效果", "输入方式", "目标窗口"]
        )
        candidate_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        candidate_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        candidate_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        candidate_table.verticalHeader().setVisible(False)
        candidate_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        candidate_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        candidate_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        candidate_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        candidate_table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.Stretch
        )
        candidate_table.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.Stretch
        )
        candidate_table.horizontalHeader().setSectionResizeMode(
            6, QHeaderView.ResizeMode.Stretch
        )

        details = QPlainTextEdit(review_dialog)
        details.setReadOnly(True)
        details.setMaximumHeight(170)
        review_buttons = QHBoxLayout()
        refresh_candidates = QPushButton("刷新", review_dialog)
        refresh_candidates.setObjectName("refreshVerifiedSkills")
        approve_candidate = QPushButton("批准所选技能入库", review_dialog)
        approve_candidate.setObjectName("approveVerifiedSkill")
        approve_candidate.setEnabled(False)
        close_review = QPushButton("关闭", review_dialog)
        installed_skills = QPushButton("已安装技能 / 撤销…", review_dialog)
        installed_skills.setObjectName("manageInstalledSkills")
        review_buttons.addWidget(refresh_candidates)
        review_buttons.addWidget(approve_candidate)
        review_buttons.addWidget(installed_skills)
        review_buttons.addStretch(1)
        review_buttons.addWidget(close_review)

        def manage_installed_skills() -> None:
            _require_project_authoring_owner()
            manager = QDialog(review_dialog)
            manager.setWindowTitle("已安装技能")
            manager.resize(880, 480)
            layout = QVBoxLayout(manager)
            table = QTableWidget(0, 4, manager)
            table.setObjectName("installedSkills")
            table.setHorizontalHeaderLabels(["状态", "技能", "版本", "完整性"])
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.verticalHeader().setVisible(False)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            detail = QPlainTextEdit(manager)
            detail.setReadOnly(True)
            detail.setMaximumHeight(120)
            detail.setObjectName("installedSkillDetails")
            advanced = QCheckBox("高级 / 原始数据", manager)
            advanced.setObjectName("installedSkillAdvanced")
            refresh = QPushButton("刷新", manager)
            refresh.setObjectName("refreshInstalledSkills")
            revoke = QPushButton("撤销所选版本", manager)
            revoke.setObjectName("revokeInstalledSkill")
            revoke.setEnabled(False)
            close = QPushButton("关闭", manager)
            buttons = QHBoxLayout()
            for button in (refresh, revoke, close):
                buttons.addWidget(button)
            layout.addWidget(table)
            layout.addWidget(advanced)
            layout.addWidget(detail)
            layout.addLayout(buttons)
            library_state: dict[str, Any] = {}

            def refresh_library() -> None:
                library_state.clear()
                table.setRowCount(0)
                revoke.setEnabled(False)
                detail.clear()
                _require_project_authoring_owner()
                payload = controller.learned_skill_library_snapshot(limit=256)
                _require_project_authoring_owner()
                if payload.get("ok") is not True:
                    raise GameplayTrialWorkbenchError(_text(payload.get("error_code")) or "SKILL_LIBRARY_UNAVAILABLE")
                library_state.update(payload)
                entries = list(payload.get("entries", []) or [])
                table.setRowCount(len(entries))
                labels = {"AVAILABLE": "可用", "UNAVAILABLE": "失效", "REVOKED": "已撤销"}
                for row, entry in enumerate(entries):
                    identity = {key: entry.get(key) for key in (
                        "capability_id", "learned_capability_revision", "learned_capability_content_hash",
                    )}
                    identity["expected_library_revision"] = payload.get("library_revision")
                    values = (
                        labels.get(entry.get("availability"), "未检查"),
                        _text(entry.get("display_name")) or _text(entry.get("capability_id")),
                        _text(entry.get("learned_capability_revision"))[-12:],
                        "通过" if entry.get("integrity_ok") is True else _text(entry.get("integrity_reason")),
                    )
                    for column, value in enumerate(values):
                        cell = QTableWidgetItem(value)
                        cell.setToolTip(_pretty(entry))
                        table.setItem(row, column, cell)
                    table.item(row, 1).setData(Qt.ItemDataRole.UserRole, identity)
                if not entries:
                    detail.setPlainText("尚未安装技能。")

            def selected_identity() -> dict[str, Any]:
                cell = table.item(table.currentRow(), 1)
                value = cell.data(Qt.ItemDataRole.UserRole) if cell is not None else None
                if not isinstance(value, Mapping):
                    raise GameplayTrialWorkbenchError("SKILL_LIBRARY_SELECTION_REQUIRED")
                return dict(value)

            def show_selection() -> None:
                revoke.setEnabled(False)
                entries = library_state.get("entries", [])
                row = table.currentRow()
                if 0 <= row < len(entries):
                    entry = entries[row]
                    identity = selected_identity()
                    revoke.setEnabled(
                        bool(entry.get("enabled", True))
                        and all(identity.get(key) for key in (
                            "capability_id", "learned_capability_revision", "learned_capability_content_hash",
                        ))
                        and isinstance(identity.get("expected_library_revision"), int)
                    )
                    if advanced.isChecked():
                        detail.setPlainText(_pretty(entry))
                    else:
                        integrity = "通过" if entry.get("integrity_ok") is True else _text(entry.get("integrity_reason"))
                        detail.setPlainText(
                            f"技能：{table.item(row, 1).text()}\n"
                            f"描述：{_text(entry.get('description')) or '未提供'}\n"
                            f"状态：{table.item(row, 0).text()}\n"
                            f"完整性：{integrity}"
                        )

            def revoke_selected() -> None:
                _require_project_authoring_owner()
                identity = selected_identity()
                context = (
                    load_koyori_project_workbench_context(koyori_project_manifest_path, roles=())
                    if koyori_project_manifest_path is not None else None
                )
                answer = QMessageBox.question(
                    manager, "撤销技能版本",
                    f"撤销 {table.item(table.currentRow(), 1).text()} 的所选版本？\n"
                    "这是共享技能库中的版本；其他项目后续发现与解析也将拒绝它。\n"
                    "保留文件与验证证据；不会取消已派发动作。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                _require_project_authoring_owner()
                if context is not None:
                    current = load_koyori_project_workbench_context(koyori_project_manifest_path, roles=())
                    if (current.project_id, current.context_revision) != (context.project_id, context.context_revision):
                        raise GameplayTrialWorkbenchError("SKILL_LIBRARY_REVOKE_CONTEXT_CHANGED")
                if selected_identity() != identity:
                    raise GameplayTrialWorkbenchError("SKILL_LIBRARY_REVOKE_SELECTION_CHANGED")
                result = controller.revoke_learned_skill(
                    capability_id=identity["capability_id"],
                    learned_capability_revision=identity["learned_capability_revision"],
                    expected_content_hash=identity["learned_capability_content_hash"],
                    expected_library_revision=identity["expected_library_revision"],
                    human_confirmed=True, reason="Explicit human revocation from Gameplay skill library.",
                )
                if result.get("ok") is not True:
                    raise GameplayTrialWorkbenchError(_text(result.get("reason")) or "SKILL_LIBRARY_REVOKE_FAILED")
                refresh_library()

            refresh.clicked.connect(lambda: guarded(refresh_library, "Skill Library"))
            revoke.clicked.connect(lambda: guarded(revoke_selected, "Revoke Skill"))
            close.clicked.connect(manager.reject)
            table.itemSelectionChanged.connect(show_selection)
            advanced.toggled.connect(lambda _checked: show_selection())
            refresh_library()
            manager.exec()

        installed_skills.clicked.connect(lambda: guarded(manage_installed_skills, "Skill Library"))

        def refresh_candidates_table() -> None:
            candidate_table.setRowCount(0)
            approve_candidate.setEnabled(False)
            state["verified_gameplay_skill_candidates"] = {}
            details.clear()
            _require_project_authoring_owner()
            payload = controller.verified_gameplay_skill_candidates(limit=256)
            _require_project_authoring_owner()
            candidates = [
                dict(item)
                for item in list(payload.get("candidates", []) or [])
                if isinstance(item, Mapping)
            ]
            state["verified_gameplay_skill_candidates"] = {**payload, "candidates": candidates}
            candidate_table.setRowCount(len(candidates))
            for row, item in enumerate(candidates):
                semantic = dict(item.get("semantic_contract", {}) or {})
                effect = dict(semantic.get("effect_signature", {}) or {})
                status_item = QTableWidgetItem(_text(item.get("status")))
                capability_item = QTableWidgetItem(
                    _text(item.get("display_name"))
                    or _text(item.get("capability_id"))
                )
                capability_item.setData(
                    Qt.ItemDataRole.UserRole,
                    {
                        "candidate_id": _text(item.get("candidate_id")),
                        "candidate_hash": _text(item.get("candidate_hash")),
                    },
                )
                body_item = QTableWidgetItem(_text(item.get("body_action_ref")))
                control_item = QTableWidgetItem(_text(item.get("physical_control")))
                effect_item = QTableWidgetItem(
                    f"{_text(effect.get('scene_path'))} "
                    f"{_text(effect.get('operator'))} "
                    f"{json.dumps(effect.get('expected'), ensure_ascii=False)}"
                )
                backend_item = QTableWidgetItem(_text(item.get("output_backend_id")))
                target_item = QTableWidgetItem(_text(item.get("target_profile_id")))
                for cell in (
                    status_item,
                    capability_item,
                    body_item,
                    control_item,
                    effect_item,
                    backend_item,
                    target_item,
                ):
                    cell.setToolTip(_pretty(item))
                candidate_table.setItem(row, 0, status_item)
                candidate_table.setItem(row, 1, capability_item)
                candidate_table.setItem(row, 2, body_item)
                candidate_table.setItem(row, 3, control_item)
                candidate_table.setItem(row, 4, effect_item)
                candidate_table.setItem(row, 5, backend_item)
                candidate_table.setItem(row, 6, target_item)
            details.setPlainText(_pretty(payload))

        def selected_candidate_identity() -> dict[str, str]:
            row = candidate_table.currentRow()
            if row < 0:
                raise GameplayTrialWorkbenchError(
                    "请选择一个已验证的候选技能。"
                )
            item = candidate_table.item(row, 1)
            value = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            if not isinstance(value, Mapping):
                raise GameplayTrialWorkbenchError(
                    "所选候选技能缺少有效编号。"
                )
            return {
                "candidate_id": _text(value.get("candidate_id")),
                "candidate_hash": _text(value.get("candidate_hash")),
            }

        def show_selected_candidate() -> None:
            approve_candidate.setEnabled(False)
            row = candidate_table.currentRow()
            candidates = list(
                dict(state.get("verified_gameplay_skill_candidates", {}) or {}).get(
                    "candidates", []
                )
                or []
            )
            if 0 <= row < len(candidates):
                selected = dict(candidates[row])
                approve_candidate.setEnabled(
                    selected.get("status") == "VERIFIED_PENDING_REVIEW"
                    and bool(selected.get("candidate_id") and selected.get("candidate_hash"))
                )
                from automation_studio.verified_gameplay_skill_binding import describe_verified_gameplay_effect
                details.setPlainText(describe_verified_gameplay_effect(selected) + "\n\n" + _pretty(candidates[row]))

        def approve_selected_candidate() -> None:
            _require_project_authoring_owner()
            review_context = (
                load_koyori_project_workbench_context(koyori_project_manifest_path, roles=())
                if koyori_project_manifest_path is not None else None
            )
            identity = selected_candidate_identity()
            row = candidate_table.currentRow()
            status = _text(candidate_table.item(row, 0).text())
            if status != "VERIFIED_PENDING_REVIEW":
                raise GameplayTrialWorkbenchError(
                    "所选技能当前未处于待审核状态。"
                )
            from automation_studio.verified_gameplay_skill_binding import describe_verified_gameplay_effect
            candidates = state.get("verified_gameplay_skill_candidates", {}).get("candidates", [])
            scope_text = describe_verified_gameplay_effect(candidates[row])
            answer = QMessageBox.question(
                review_dialog,
                "批准已验证技能",
                "确认将下列已验证技能加入能力库吗？\n\n"
                f"{candidate_table.item(row, 1).text()}\n"
                f"目标窗口：{candidate_table.item(row, 6).text()}\n\n"
                f"{scope_text}\n\n"
                "批准后将登记此版本。不会自动加入练习许可，也不会发送输入。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            _require_project_authoring_owner()
            if review_context is not None:
                current_context = load_koyori_project_workbench_context(
                    koyori_project_manifest_path, roles=()
                )
                if (
                    current_context.project_id != review_context.project_id
                    or current_context.context_revision != review_context.context_revision
                ):
                    raise GameplayTrialWorkbenchError("VERIFIED_GAMEPLAY_SKILL_REVIEW_CONTEXT_CHANGED")
            if selected_candidate_identity() != identity:
                raise GameplayTrialWorkbenchError("VERIFIED_GAMEPLAY_SKILL_REVIEW_SELECTION_CHANGED")
            result = controller.approve_verified_gameplay_skill(
                candidate_id=identity["candidate_id"],
                expected_candidate_hash=identity["candidate_hash"],
                human_notes="Explicit approval from Real Gameplay Trial Workbench.",
            )
            if result.get("ok") is not True:
                raise GameplayTrialWorkbenchError(
                    _text(result.get("reason")) or "VERIFIED_GAMEPLAY_SKILL_APPROVAL_FAILED"
                )
            human_projection = project_verified_gameplay_skill_human_evidence(
                result
            )
            show_human_evidence(
                human_projection,
                technical_context={
                    "verified_gameplay_skill_admission": result.get(
                        "admission", {}
                    )
                },
                raw_payload={
                    "verified_gameplay_skill_admission": result
                },
            )
            refresh_candidates_table()
            details.setPlainText(
                render_human_summary_text(human_projection)
                + "\n\n技术详情\n"
                + _pretty(human_projection.to_dict(include_raw=False))
            )
            review_note.setText(
                "技能已经通过人工审核并保存。"
                "刷新或重新创建本次测试权限后，就可以在 Player-1 中选择它。"
            )

        def guarded(callback: Any, title_text: str) -> None:
            try:
                callback()
            except Exception as exc:
                QMessageBox.warning(review_dialog, title_text, f"{type(exc).__name__}: {exc}")

        refresh_candidates.clicked.connect(
            lambda: guarded(refresh_candidates_table, "Refresh Verified Gameplay Skills")
        )
        approve_candidate.clicked.connect(
            lambda: guarded(approve_selected_candidate, "Approve Verified Gameplay Skill")
        )
        candidate_table.itemSelectionChanged.connect(show_selected_candidate)
        close_review.clicked.connect(review_dialog.accept)

        review_layout.addWidget(review_note)
        review_layout.addWidget(candidate_table, 1)
        review_layout.addWidget(details)
        review_layout.addLayout(review_buttons)
        try:
            refresh_candidates_table()
            review_dialog.exec()
        finally:
            review_dialog.deleteLater()

    def review_verified_gameplay_skills_safe() -> None:
        try:
            review_verified_gameplay_skills()
        except Exception as exc:
            fail("审核已验证技能", exc)

    def open_body_vocabulary() -> None:
        try:
            editor = QDialog(dialog)
            editor.setWindowTitle("基础动作与蓝图")
            editor.resize(900, 560)
            layout = QVBoxLayout(editor)

            note = QLabel(
                "这里登记基础动作及其蓝图。移除动作会保留蓝图。要加入能力库，还需实测效果并人工审核。",
                editor,
            )
            note.setWordWrap(True)

            table = QTableWidget(0, 5, editor)
            table.setHorizontalHeaderLabels(["基础动作", "按键", "按住时长（毫秒）", "适用范围", "状态"])
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.verticalHeader().setVisible(False)
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)

            button_row = QHBoxLayout()
            import_button = QPushButton("导入动作蓝图…", editor)
            import_project_button = QPushButton(
                "导入项目试跑蓝图", editor
            )
            import_project_button.setEnabled(bool(context_gameplay_blueprint_path))
            if context_gameplay_blueprint_path:
                import_project_button.setToolTip(context_gameplay_blueprint_path)
            else:
                import_project_button.setToolTip(
                    "Koyori Project Context 未设置 gameplay_blueprint"
                )
            refresh_button = QPushButton("刷新", editor)
            remove_button = QPushButton("移除所选动作", editor)
            test_button = QPushButton("测试所选动作", editor)
            verify_skill_button = QPushButton("验证动作效果…", editor)
            review_skill_button = QPushButton("审核已验证技能…", editor)
            close_button = QPushButton("关闭", editor)
            button_row.addWidget(import_button)
            button_row.addWidget(import_project_button)
            button_row.addWidget(refresh_button)
            button_row.addWidget(remove_button)
            button_row.addWidget(test_button)
            button_row.addWidget(verify_skill_button)
            button_row.addWidget(review_skill_button)
            button_row.addStretch(1)
            button_row.addWidget(close_button)

            def current_target_profile_id() -> str:
                target = controller.window_target_status()
                if _text(target.get("status")) != "BOUND_RESOLVED":
                    return ""
                return _text(target.get("active_profile_id"))

            def refresh_vocab() -> None:
                payload = controller.body_vocabulary_catalog(
                    current_target_profile_id=current_target_profile_id()
                )
                state["body_vocabulary"] = dict(payload)
                entries = [
                    dict(item)
                    for item in list(payload.get("entries", []) or [])
                    if isinstance(item, Mapping)
                ]
                table.setRowCount(len(entries))
                for row, item in enumerate(entries):
                    ref = _text(item.get("body_action_ref"))
                    name_item = QTableWidgetItem(_text(item.get("display_name")) or ref)
                    name_item.setData(Qt.ItemDataRole.UserRole, ref)
                    control_item = QTableWidgetItem(_text(item.get("physical_control")))
                    hold_ms = max(0.0, float(item.get("duration_s", 0.0) or 0.0) * 1000.0)
                    hold_item = QTableWidgetItem(f"{hold_ms:.0f}")
                    scope_item = QTableWidgetItem(_text(item.get("target_profile_id")) or "Global")
                    status_item = QTableWidgetItem(
                        "Usable"
                        if bool(item.get("usable_in_current_target", False))
                        else _text(item.get("scope_status")) or "Unavailable"
                    )
                    tooltip = (
                        f"body_action_ref: {ref}\n"
                        f"Hold: {hold_ms:.0f} ms\n"
                        f"Blueprint: {_text(item.get('blueprint_relative_path'))}\n"
                        f"SHA-256: {_text(item.get('blueprint_sha256'))}\n"
                        "LearnedCapability: false"
                    )
                    for cell in (name_item, control_item, hold_item, scope_item, status_item):
                        cell.setToolTip(tooltip)
                    table.setItem(row, 0, name_item)
                    table.setItem(row, 1, control_item)
                    table.setItem(row, 2, hold_item)
                    table.setItem(row, 3, scope_item)
                    table.setItem(row, 4, status_item)

            def selected_ref() -> str:
                row = table.currentRow()
                if row < 0:
                    raise GameplayTrialWorkbenchError("请先选择一条基础动作。")
                item = table.item(row, 0)
                ref = _text(item.data(Qt.ItemDataRole.UserRole) if item is not None else "")
                if not ref:
                    raise GameplayTrialWorkbenchError("选中的基础动作已不可用。")
                return ref

            def remove_selected() -> None:
                ref = selected_ref()
                row = table.currentRow()
                name_item = table.item(row, 0)
                display_name = _text(name_item.text() if name_item is not None else ref)
                choice = QMessageBox.question(
                    editor,
                    "移除基础动作",
                    "确定从基础动作列表移除这一条吗？\n\n"
                    f"{display_name}\n"
                    f"{ref}\n\n"
                    "仅移除列表中的记录，原蓝图文件会保留。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if choice != QMessageBox.StandardButton.Yes:
                    return
                removal = controller.remove_body_vocabulary_entry(
                    body_action_ref=ref,
                )
                preflight_output.setPlainText(
                    _pretty({"body_vocabulary_remove": removal})
                )
                refresh_vocab()
                note.setText(
                    "已移除动作，原蓝图文件已保留。"
                )

            def import_existing() -> None:
                start_dir = (
                    Path(getattr(controller, "project_root", Path.cwd()))
                    / "generated_blueprints"
                    / "body_actions"
                )
                selected, _ = QFileDialog.getOpenFileName(
                    editor,
                    "导入基础动作蓝图",
                    str(start_dir),
                    "Blueprint v2 (*.blueprint_v2.json);;JSON (*.json);;All files (*)",
                )
                if not selected:
                    return
                controller.import_body_vocabulary_blueprint(
                    blueprint_path=selected,
                    target_profile_id=current_target_profile_id(),
                )
                refresh_vocab()

            def import_project_gameplay_blueprint() -> None:
                if not context_gameplay_blueprint_path:
                    raise GameplayTrialWorkbenchError(
                        "当前项目尚未配置试跑蓝图。"
                    )
                controller.import_body_vocabulary_blueprint(
                    blueprint_path=context_gameplay_blueprint_path,
                    target_profile_id=current_target_profile_id(),
                )
                refresh_vocab()
                note.setText(
                    "已从当前项目导入动作蓝图。"
                )

            def test_selected() -> None:
                target_profile_id = current_target_profile_id()
                if not target_profile_id:
                    raise GameplayTrialWorkbenchError(
                        "请先绑定并核对目标窗口，再测试基础动作。"
                    )
                backend_id = selected_output_backend_id()
                if not backend_id:
                    raise GameplayTrialWorkbenchError(
                        "请先在实机试跑中选择输入方式。"
                    )
                binding = controller.resolve_body_action_ref(
                    body_action_ref=body_action_ref,
                    current_target_profile_id=target_profile_id,
                )
                variant = controller.author_gameplay_output_test_variant(
                    body_blueprint_path=_text(binding.get("blueprint_path")),
                    backend_id=backend_id,
                )
                submission = controller.submit_saved_blueprint(
                    project_path=_text(variant.get("blueprint_path")),
                    approved_real_input=True,
                )
                run_id, terminal_snapshot, poll_history = await_canonical_terminal(submission)
                show_io_run_diagnostics(
                    submission=submission,
                    terminal_snapshot=terminal_snapshot,
                    extra_raw={
                        "body_action_binding": binding,
                        "output_test_variant": variant,
                        "canonical_run_id": run_id,
                        "terminal_observed": bool(terminal_snapshot),
                        "poll_history": poll_history,
                    },
                )

                if terminal_snapshot:
                    run_projection = terminal_snapshot.get("run", {})
                    projected = (
                        dict(run_projection)
                        if isinstance(run_projection, Mapping)
                        else {}
                    )
                    lifecycle_state = _text(projected.get("lifecycle_state")) or "UNKNOWN"
                    terminal_reason = _text(projected.get("terminal_reason")) or "-"
                    note.setText(
                        "本次试跑已结束 · "
                        f"{lifecycle_state} · {terminal_reason}。"
                        "可在「高级 · 工程工具」查看输入输出详情和原始运行记录。"
                    )
                else:
                    note.setText(
                        "已提交试跑，3 秒内还未收到最终结果，暂时无法确认是否已发送输入。"
                        "可在高级工具中查看运行编号和查询记录。"
                    )

            def verify_selected_gameplay_skill() -> None:
                target_profile_id = current_target_profile_id()
                if not target_profile_id:
                    raise GameplayTrialWorkbenchError(
                        "请先绑定并核对目标窗口，再验证动作效果。"
                    )
                backend_id = selected_output_backend_id()
                if not backend_id:
                    raise GameplayTrialWorkbenchError(
                        "请先在实机试跑中明确选择输入方式。"
                    )
                binding = controller.resolve_body_action_ref(
                    body_action_ref=selected_ref(),
                    current_target_profile_id=target_profile_id,
                )
                if binding.get("ok") is not True:
                    raise GameplayTrialWorkbenchError(
                        "当前窗口不能使用选中的基础动作。"
                    )

                body_action_ref = selected_ref()
                memory_store = state.setdefault("verified_gameplay_form_memory", {})
                remembered = (
                    dict(memory_store.get(body_action_ref) or {})
                    if isinstance(memory_store, Mapping)
                    else {}
                )
                # Normal authoring should discover the current formal facts for the
                # user.  This is read-only inspection; it does not trigger a new
                # observation or input.  Fresh Preview remains an explicit action.
                if not isinstance(state.get("semantic_fact_projection"), Mapping) or not state.get("semantic_fact_projection"):
                    inspect_observation_facts()

                semantics = QDialog(editor)
                semantics.setWindowTitle("验证动作效果 · 动作前条件与预期变化")
                semantics.resize(780, 760)
                form = QFormLayout(semantics)
                target_role_choice = QComboBox(semantics)
                target_role_choice.addItem("不声明目标适用性", "")
                temporal = live_canvas.scene_overlay_snapshot().get("temporal_scene", {})
                for role in sorted({e.get("role", "") for e in temporal.get("current_entities", []) if e.get("role")}):
                    target_role_choice.addItem("当前正式目标角色：" + role, role)
                form.addRow("可选：目标技能适用性（仍需验证与人工审核）", target_role_choice)

                display_name_edit = QLineEdit(
                    _text(remembered.get("display_name"))
                    or _text(binding.get("display_name"))
                    or f"Gameplay {_text(binding.get('physical_control')).upper()}",
                    semantics,
                )
                capability_id_edit = QLineEdit(
                    _text(remembered.get("capability_id"))
                    or "capability.gameplay.training.attack_a",
                    semantics,
                )
                goal_intent_edit = QLineEdit(
                    _text(remembered.get("goal_intent")) or "attack_enemy",
                    semantics,
                )
                description_edit = QLineEdit(
                    _text(remembered.get("description"))
                    or "Verified gameplay action bound to an existing body primitive.",
                    semantics,
                )

                semantic_projection = (
                    dict(state.get("semantic_fact_projection") or {})
                    if isinstance(state.get("semantic_fact_projection"), Mapping)
                    else {}
                )
                semantic_rows = [
                    dict(row)
                    for row in list(semantic_projection.get("rows", []) or [])
                    if isinstance(row, Mapping)
                    and bool(row.get("declared", False))
                    and _text(
                        row.get("authoring_scene_path")
                        or semantic_authoring_scene_path(row.get("scene_path"))
                    )
                ]

                def semantic_fact_label(row: Mapping[str, Any]) -> str:
                    path = _text(
                        row.get("authoring_scene_path")
                        or semantic_authoring_scene_path(row.get("scene_path"))
                    )
                    human = semantic_fact_human_label(path) or path
                    status = _text(row.get("status"))
                    value_available = bool(
                        row.get("authoring_value_available", row.get("value_available"))
                    )
                    if value_available:
                        value = json.dumps(
                            row.get("authoring_value", row.get("value")),
                            ensure_ascii=False,
                            default=str,
                        )
                        return f"{human} · {status or '已声明'} · 当前 {value[:80]}"
                    return f"{human} · {status or '已声明'}"

                effect_fact_choice = QComboBox(semantics)
                pre_fact_choice = QComboBox(semantics)
                for row in semantic_rows:
                    label = semantic_fact_label(row)
                    path_value = _text(
                        row.get("authoring_scene_path")
                        or semantic_authoring_scene_path(row.get("scene_path"))
                    )
                    effect_fact_choice.addItem(label, path_value)
                    pre_fact_choice.addItem(label, path_value)
                if not semantic_rows:
                    placeholder = "请先在「观察事实」页检查配置或获取一次新观察"
                    effect_fact_choice.addItem(placeholder, "")
                    pre_fact_choice.addItem(placeholder, "")
                    effect_fact_choice.setEnabled(False)
                    pre_fact_choice.setEnabled(False)

                remembered_effect_path = _text(remembered.get("scene_path"))
                remembered_pre_path = _text(remembered.get("pre_scene_path"))

                scene_path_edit = QLineEdit(
                    remembered_effect_path or (
                        _text(effect_fact_choice.currentData()) if semantic_rows else "enemy.present"
                    ),
                    semantics,
                )
                scene_path_edit.setReadOnly(bool(semantic_rows))
                operator_edit = QComboBox(semantics)
                operator_edit.addItems(
                    [
                        "eq", "ne", "gt", "gte", "lt", "lte",
                        "delta_gt", "delta_gte", "delta_lt", "delta_lte",
                        "truthy", "falsy",
                    ]
                )
                operator_edit.setCurrentText(
                    _text(remembered.get("operator")) or "eq"
                )
                expected_edit = QLineEdit(
                    _text(remembered.get("expected_text")) or "false",
                    semantics,
                )
                settle_ms_edit = QSpinBox(semantics)
                settle_ms_edit.setRange(0, 10_000)
                settle_ms_edit.setValue(
                    int(remembered.get("settle_ms", 0) or 0)
                )

                precondition_enabled = QCheckBox(
                    "动作前必须满足所选条件，否则不发送真实输入",
                    semantics,
                )
                precondition_enabled.setChecked(
                    bool(remembered.get("precondition_enabled", True))
                )
                pre_scene_path_edit = QLineEdit(
                    remembered_pre_path or (
                        _text(pre_fact_choice.currentData()) if semantic_rows else "navigation.target_id"
                    ),
                    semantics,
                )
                pre_scene_path_edit.setReadOnly(bool(semantic_rows))
                pre_operator_edit = QComboBox(semantics)
                pre_operator_edit.addItems(
                    ["eq", "ne", "gt", "gte", "lt", "lte", "truthy", "falsy"]
                )
                pre_operator_edit.setCurrentText(
                    _text(remembered.get("pre_operator")) or "truthy"
                )
                pre_expected_edit = QLineEdit(
                    _text(remembered.get("pre_expected_text")) or "null",
                    semantics,
                )

                def select_fact(combo: Any, path_value: str) -> None:
                    if not path_value:
                        return
                    for index in range(combo.count()):
                        if _text(combo.itemData(index)) == path_value:
                            combo.setCurrentIndex(index)
                            return

                if semantic_rows:
                    select_fact(effect_fact_choice, remembered_effect_path)
                    select_fact(pre_fact_choice, remembered_pre_path)
                    scene_path_edit.setText(_text(effect_fact_choice.currentData()))
                    pre_scene_path_edit.setText(_text(pre_fact_choice.currentData()))
                    effect_fact_choice.currentIndexChanged.connect(
                        lambda _index: scene_path_edit.setText(
                            _text(effect_fact_choice.currentData())
                        )
                    )
                    pre_fact_choice.currentIndexChanged.connect(
                        lambda _index: pre_scene_path_edit.setText(
                            _text(pre_fact_choice.currentData())
                        )
                    )

                fresh_preview_button = QPushButton(
                    "预览一次当前状态", semantics
                )
                fresh_preview_status = QLabel(
                    "尚未预览。预览不会发送输入，也不会用动作前的画面判定动作成功。",
                    semantics,
                )
                fresh_preview_status.setWordWrap(True)
                fresh_preview_status.setStyleSheet("color: #8f9cad;")

                def preview_selected_semantics() -> None:
                    # The combo labels are a projection of the last inspected
                    # snapshot.  Refreshing/fresh-observing must update those
                    # human labels too, otherwise the modal can keep showing an
                    # old false/true value even though canonical SceneState has
                    # already changed.  Preserve the selected semantic paths;
                    # only the visible value/status projection is refreshed.
                    selected_effect_path = scene_path_edit.text().strip()
                    selected_pre_path = pre_scene_path_edit.text().strip()
                    fresh_preview_observation_facts()
                    refreshed_projection = (
                        dict(state.get("semantic_fact_projection") or {})
                        if isinstance(state.get("semantic_fact_projection"), Mapping)
                        else {}
                    )
                    refreshed_rows = [
                        dict(row)
                        for row in list(refreshed_projection.get("rows", []) or [])
                        if isinstance(row, Mapping)
                        and bool(row.get("declared", False))
                        and _text(
                            row.get("authoring_scene_path")
                            or semantic_authoring_scene_path(row.get("scene_path"))
                        )
                    ]
                    if refreshed_rows:
                        effect_fact_choice.clear()
                        pre_fact_choice.clear()
                        for row in refreshed_rows:
                            label = semantic_fact_label(row)
                            path_value = _text(
                                row.get("authoring_scene_path")
                                or semantic_authoring_scene_path(row.get("scene_path"))
                            )
                            effect_fact_choice.addItem(label, path_value)
                            pre_fact_choice.addItem(label, path_value)
                        effect_fact_choice.setEnabled(True)
                        pre_fact_choice.setEnabled(True)
                        select_fact(effect_fact_choice, selected_effect_path)
                        select_fact(pre_fact_choice, selected_pre_path)
                        scene_path_edit.setText(selected_effect_path)
                        pre_scene_path_edit.setText(selected_pre_path)
                    observed = state.get("semantic_fresh_preview")
                    if not isinstance(observed, Mapping) or not observed:
                        fresh_preview_status.setText(
                            "新观察失败，请查看左侧「观察事实」。未发送输入。"
                        )
                        return
                    scene = observed.get("scene_state")
                    if not isinstance(scene, Mapping):
                        fresh_preview_status.setText(
                            "未读到新的场景状态。未发送输入。"
                        )
                        return
                    declared_paths = {
                        _text(
                            row.get("authoring_scene_path")
                            or semantic_authoring_scene_path(row.get("scene_path"))
                        )
                        for row in list(
                            dict(state.get("semantic_fact_projection") or {}).get(
                                "rows", []
                            )
                            or []
                        )
                        if isinstance(row, Mapping) and row.get("declared")
                    }
                    effect_path = scene_path_edit.text().strip()
                    if effect_path not in declared_paths:
                        fresh_preview_status.setText(
                            "所选效果事实不在本次 fresh 配置声明中；请重新打开验证窗口。未发送输入。"
                        )
                        return
                    try:
                        effect_preview = project_semantic_predicate_preview(
                            scene,
                            {
                                "scene_path": effect_path,
                                "operator": operator_edit.currentText(),
                                "expected": parse_json_value(
                                    expected_edit.text(),
                                    field_name="effect expected",
                                ),
                            },
                            role="effect",
                            now_ms=int(time.monotonic() * 1000),
                        )
                        lines = [
                            "已读取动作前的场景状态。",
                            "效果事实："
                            + effect_path
                            + " · 当前值="
                            + json.dumps(
                                effect_preview.get("actual"),
                                ensure_ascii=False,
                                default=str,
                            ),
                        ]
                        if effect_preview.get("transition"):
                            lines.append(
                                "这是变化量效果；当前值只作为 baseline，必须在 canonical 动作后由正式 verifier 比较前后值。"
                            )
                        else:
                            lines.append(
                                "当前是否已满足该效果条件："
                                + (
                                    "是"
                                    if effect_preview.get("satisfied") is True
                                    else "否"
                                    if effect_preview.get("satisfied") is False
                                    else "未知"
                                )
                                + "。即使现在已满足，也不能证明动作造成了效果。"
                            )
                        if precondition_enabled.isChecked():
                            pre_path = pre_scene_path_edit.text().strip()
                            if pre_path not in declared_paths:
                                raise GameplayTrialWorkbenchError(
                                    "PRECONDITION_FACT_NOT_DECLARED_IN_FRESH_PREVIEW"
                                )
                            pre_preview = project_semantic_predicate_preview(
                                scene,
                                {
                                    "scene_path": pre_path,
                                    "operator": pre_operator_edit.currentText(),
                                    "expected": parse_json_value(
                                        pre_expected_edit.text(),
                                        field_name="precondition expected",
                                    ),
                                },
                                role="precondition",
                                now_ms=int(time.monotonic() * 1000),
                            )
                            lines.append(
                                "动作前条件："
                                + pre_path
                                + " · 当前值="
                                + json.dumps(
                                    pre_preview.get("actual"),
                                    ensure_ascii=False,
                                    default=str,
                                )
                                + " · "
                                + (
                                    "已满足"
                                    if pre_preview.get("satisfied") is True
                                    else "未满足"
                                )
                            )
                        lines.append("本次只读取了画面，没有启动试跑或发送真实输入。")
                        fresh_preview_status.setText("\n".join(lines))
                    except Exception as exc:
                        fresh_preview_status.setText(
                            f"无法根据新画面判断：{type(exc).__name__}: {exc}。未发送输入。"
                        )

                fresh_preview_button.clicked.connect(preview_selected_semantics)

                modal_semantic_state: dict[str, Any] = {"fingerprint": None}

                def refresh_modal_semantic_labels_from_published() -> None:
                    projection = state.get("semantic_fact_projection")
                    if not isinstance(projection, Mapping) or not projection:
                        return
                    if _text(projection.get("source_status")) != "MATCHED_SNAPSHOT":
                        return
                    rows = [
                        dict(row)
                        for row in list(projection.get("rows", []) or [])
                        if isinstance(row, Mapping)
                        and bool(row.get("declared", False))
                        and _text(
                            row.get("authoring_scene_path")
                            or semantic_authoring_scene_path(row.get("scene_path"))
                        )
                    ]
                    fingerprint = (
                        _text(projection.get("frame_id")),
                        projection.get("observed_at_ms"),
                        tuple(
                            (
                                _text(
                                    row.get("authoring_scene_path")
                                    or semantic_authoring_scene_path(row.get("scene_path"))
                                ),
                                _text(row.get("status")),
                                json.dumps(
                                    row.get("authoring_value", row.get("value")),
                                    ensure_ascii=False,
                                    default=str,
                                    sort_keys=True,
                                ),
                            )
                            for row in rows
                        ),
                    )
                    if fingerprint == modal_semantic_state.get("fingerprint"):
                        return
                    modal_semantic_state["fingerprint"] = fingerprint
                    selected_effect_path = scene_path_edit.text().strip()
                    selected_pre_path = pre_scene_path_edit.text().strip()
                    effect_fact_choice.blockSignals(True)
                    pre_fact_choice.blockSignals(True)
                    try:
                        effect_fact_choice.clear()
                        pre_fact_choice.clear()
                        for row in rows:
                            label = semantic_fact_label(row)
                            path_value = _text(
                                row.get("authoring_scene_path")
                                or semantic_authoring_scene_path(row.get("scene_path"))
                            )
                            effect_fact_choice.addItem(label, path_value)
                            pre_fact_choice.addItem(label, path_value)
                        effect_fact_choice.setEnabled(bool(rows))
                        pre_fact_choice.setEnabled(bool(rows))
                        select_fact(effect_fact_choice, selected_effect_path)
                        select_fact(pre_fact_choice, selected_pre_path)
                    finally:
                        effect_fact_choice.blockSignals(False)
                        pre_fact_choice.blockSignals(False)
                    if selected_effect_path:
                        scene_path_edit.setText(selected_effect_path)
                    if selected_pre_path:
                        pre_scene_path_edit.setText(selected_pre_path)
                    fresh_preview_status.setText(
                        "自动显示后台已发布的场景状态 · "
                        f"画面 {_text(projection.get('frame_id')) or '-'}。"
                        "这里只刷新显示，不会采集或发送输入。验证时会重新读取动作前状态。"
                    )

                modal_semantic_timer = QTimer(semantics)
                modal_semantic_timer.setInterval(500)
                modal_semantic_timer.timeout.connect(
                    refresh_modal_semantic_labels_from_published
                )
                modal_semantic_timer.start()
                refresh_modal_semantic_labels_from_published()

                real_input_confirm = QCheckBox(
                    "我确认：正式验证会向当前精确绑定的游戏目标发送一次真实输入",
                    semantics,
                )
                target_prepare_confirm = QCheckBox(
                    "当所选 OutputTransport 需要时，允许 canonical 产品链准备 / 激活精确绑定目标",
                    semantics,
                )
                target_prepare_confirm.setChecked(
                    bool(
                        remembered.get(
                            "target_prepare_confirmed",
                            backend_id.startswith("bound_foreground_"),
                        )
                    )
                )
                semantics_hint = QLabel(
                    "先从当前观察配置中选择要验证的条件。预览只读取一次画面，不会执行动作。"
                    "正式验证会重新检查动作前的条件，满足后才会执行，并用新的画面核对动作后的变化。"
                    "只有验证成功才会进入待审列表。",
                    semantics,
                )
                semantics_hint.setWordWrap(True)

                buttons = QDialogButtonBox(
                    QDialogButtonBox.StandardButton.Ok
                    | QDialogButtonBox.StandardButton.Cancel,
                    semantics,
                )
                buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
                    "执行正式验证（会发送真实输入）"
                )
                buttons.accepted.connect(semantics.accept)
                buttons.rejected.connect(semantics.reject)

                form.addRow("动作引用", QLabel(selected_ref(), semantics))
                form.addRow("物理控制", QLabel(_text(binding.get("physical_control")), semantics))
                form.addRow("OutputTransport", QLabel(backend_id, semantics))
                form.addRow("Capability ID", capability_id_edit)
                form.addRow("显示名称", display_name_edit)
                form.addRow("目标意图", goal_intent_edit)
                form.addRow("说明", description_edit)
                form.addRow("动作后要验证的事实", effect_fact_choice)
                form.addRow("Advanced · Effect SceneState path", scene_path_edit)
                form.addRow("效果判断方式", operator_edit)
                form.addRow("效果目标值 (JSON)", expected_edit)
                form.addRow("动作后等待 (ms)", settle_ms_edit)
                form.addRow(precondition_enabled)
                form.addRow("动作前条件事实", pre_fact_choice)
                form.addRow("Advanced · Precondition SceneState path", pre_scene_path_edit)
                form.addRow("动作前判断方式", pre_operator_edit)
                form.addRow("动作前目标值 (JSON)", pre_expected_edit)
                form.addRow("只观察当前状态", fresh_preview_button)
                form.addRow("", fresh_preview_status)
                form.addRow(real_input_confirm)
                form.addRow(target_prepare_confirm)
                form.addRow("", semantics_hint)
                form.addRow(buttons)

                if semantics.exec() != QDialog.DialogCode.Accepted:
                    return
                if not real_input_confirm.isChecked():
                    raise GameplayTrialWorkbenchError(
                        "正式验证需要明确确认真实输入；本次未发送输入。"
                    )

                # Re-read declarations after the modal authoring window closes.
                # A stale combo from an older Observation/Layer stack must never
                # silently become a new semantic contract.
                inspect_observation_facts()
                current_projection = (
                    dict(state.get("semantic_fact_projection") or {})
                    if isinstance(state.get("semantic_fact_projection"), Mapping)
                    else {}
                )
                current_declared_paths = {
                    _text(
                        row.get("authoring_scene_path")
                        or semantic_authoring_scene_path(row.get("scene_path"))
                    )
                    for row in list(current_projection.get("rows", []) or [])
                    if isinstance(row, Mapping) and row.get("declared")
                }
                if scene_path_edit.text().strip() not in current_declared_paths:
                    raise GameplayTrialWorkbenchError(
                        "EFFECT_FACT_NOT_DECLARED_IN_CURRENT_OBSERVATION"
                    )
                if (
                    precondition_enabled.isChecked()
                    and pre_scene_path_edit.text().strip() not in current_declared_paths
                ):
                    raise GameplayTrialWorkbenchError(
                        "PRECONDITION_FACT_NOT_DECLARED_IN_CURRENT_OBSERVATION"
                    )

                state["verified_gameplay_form_memory"][body_action_ref] = {
                    "capability_id": capability_id_edit.text().strip(),
                    "display_name": display_name_edit.text().strip(),
                    "goal_intent": goal_intent_edit.text().strip(),
                    "description": description_edit.text().strip(),
                    "scene_path": scene_path_edit.text().strip(),
                    "operator": operator_edit.currentText(),
                    "expected_text": expected_edit.text().strip(),
                    "settle_ms": settle_ms_edit.value(),
                    "precondition_enabled": precondition_enabled.isChecked(),
                    "pre_scene_path": pre_scene_path_edit.text().strip(),
                    "pre_operator": pre_operator_edit.currentText(),
                    "pre_expected_text": pre_expected_edit.text().strip(),
                    "target_prepare_confirmed": target_prepare_confirm.isChecked(),
                }

                expected = parse_json_value(
                    expected_edit.text(),
                    field_name="effect expected",
                )
                expected_postcondition = {
                    "scene_path": scene_path_edit.text().strip(),
                    "operator": operator_edit.currentText(),
                    "expected": expected,
                    "require_fresh": True,
                    "settle_seconds": settle_ms_edit.value() / 1000.0,
                }
                required_preconditions: list[dict[str, Any]] = []
                if precondition_enabled.isChecked():
                    required_preconditions.append(
                        {
                            "scene_path": pre_scene_path_edit.text().strip(),
                            "operator": pre_operator_edit.currentText(),
                            "expected": parse_json_value(
                                pre_expected_edit.text(),
                                field_name="precondition expected",
                            ),
                            "require_fresh": True,
                        }
                    )

                result = controller.verify_gameplay_skill(
                    body_action_ref=selected_ref(),
                    backend_id=backend_id,
                    capability_id=capability_id_edit.text().strip(),
                    display_name=display_name_edit.text().strip(),
                    description=description_edit.text().strip(),
                    goal_intent=goal_intent_edit.text().strip(),
                    expected_postcondition=expected_postcondition,
                    required_scene_preconditions=required_preconditions,
                    operator_confirmed_real_input=True,
                    operator_confirmed_target_preparation=target_prepare_confirm.isChecked(),
                    run_wait_timeout_ms=60_000,
                    target_role=str(target_role_choice.currentData() or ""),
                )
                state["last_verified_gameplay_skill"] = dict(result)
                human_projection = project_verified_gameplay_skill_human_evidence(
                    result
                )
                show_human_evidence(
                    human_projection,
                    technical_context={
                        "verified_gameplay_skill_stage": _text(
                            result.get("stage")
                        )
                    },
                    raw_payload={"verified_gameplay_skill": result},
                )
                if result.get("ok") is True:
                    candidate = dict(result.get("candidate", {}) or {})
                    note.setText(
                        "新画面已验证动作效果，生成待审候选 · "
                        + _text(candidate.get("candidate_id"))
                        + "。请点击「审核已验证技能…」决定是否入库。"
                    )
                else:
                    note.setText(
                        "未生成待审候选。"
                        + (_text(result.get("reason")) or _text(result.get("stage")) or "原因未知")
                        + "。还需确认动作是否产生预期效果。"
                    )


            def guarded(callback: Any, title_text: str) -> None:
                try:
                    callback()
                except Exception as exc:
                    QMessageBox.warning(editor, title_text, f"{type(exc).__name__}: {exc}")

            import_button.clicked.connect(lambda: guarded(import_existing, "导入基础动作"))
            import_project_button.clicked.connect(
                lambda: guarded(
                    import_project_gameplay_blueprint,
                    "导入项目试跑蓝图",
                )
            )
            refresh_button.clicked.connect(lambda: guarded(refresh_vocab, "刷新基础动作"))
            remove_button.clicked.connect(lambda: guarded(remove_selected, "移除基础动作"))
            test_button.clicked.connect(lambda: guarded(test_selected, "测试基础动作"))
            verify_skill_button.clicked.connect(
                lambda: guarded(verify_selected_gameplay_skill, "Verify Gameplay Skill")
            )
            review_skill_button.clicked.connect(
                lambda: guarded(
                    lambda: review_verified_gameplay_skills(editor),
                    "审核已验证技能",
                )
            )
            close_button.clicked.connect(editor.accept)

            layout.addWidget(note)
            layout.addWidget(table, 1)
            layout.addLayout(button_row)
            refresh_vocab()
            editor.exec()
            _refresh_guided_progression_safe()
        except Exception as exc:
            fail("基础动作", exc)

    def create_pp1_from_bound_target() -> None:
        editor = None
        try:
            _require_project_authoring_owner()
            _require_declared_project_target()
            context = (
                load_koyori_project_workbench_context(koyori_project_manifest_path, roles=())
                if koyori_project_manifest_path is not None else None
            )
            target = controller.window_target_status()
            if _text(target.get("status")) != "BOUND_RESOLVED":
                raise GameplayTrialWorkbenchError(
                    "请先绑定并核对目标窗口，再设置练习许可。"
                )

            def target_identity(snapshot: Mapping[str, Any]) -> tuple[Any, ...]:
                profile = dict(snapshot.get("active_profile") or {})
                lease = dict(snapshot.get("runtime_lease") or {})
                return (
                    snapshot.get("status"), snapshot.get("active_profile_id"),
                    profile.get("profile_revision"), profile.get("content_hash"),
                    snapshot.get("binding_generation"), snapshot.get("window_generation"),
                    lease.get("lease_id"), lease.get("runtime_hwnd"), lease.get("runtime_pid"),
                )

            def require_current_owner_and_target() -> None:
                _require_project_authoring_owner()
                _require_declared_project_target()
                if context is not None:
                    current = load_koyori_project_workbench_context(koyori_project_manifest_path, roles=())
                    if (current.project_id, current.context_revision) != (context.project_id, context.context_revision):
                        raise GameplayTrialWorkbenchError("SKILL_PERMISSION_CONTEXT_CHANGED")
                if target_identity(controller.window_target_status()) != target_identity(target):
                    raise GameplayTrialWorkbenchError("SKILL_PERMISSION_TARGET_CHANGED")

            editor = QDialog(dialog)
            editor.setWindowTitle("练习许可配置 · 选择已安装技能")
            editor.resize(820, 680)
            form = QFormLayout(editor)

            target_profile_id = _text(target.get("active_profile_id"))
            existing_ids = {_text(item.get("profile_id")) for item in controller.practice_permission_profiles()}
            profile_id = "practice.gameplay.bounded"
            suffix = 2
            while profile_id in existing_ids:
                profile_id = f"practice.gameplay.bounded.{suffix}"
                suffix += 1
            profile_id_edit = QLineEdit(profile_id, editor)
            profile_id_edit.setReadOnly(True)
            display_name_edit = QLineEdit("实机试跑", editor)
            side_effect_edit = QComboBox(editor)
            side_effect_edit.addItem("允许操作键鼠", "SEND_INPUT")
            side_effect_edit.addItem("仅观察", "OBSERVE")
            duration_edit = QSpinBox(editor)
            duration_edit.setRange(1, 8 * 60 * 60)
            duration_edit.setValue(duration_s.value())
            actions_edit = QSpinBox(editor)
            actions_edit.setRange(1, 100_000)
            actions_edit.setValue(max_actions.value())
            failures_edit = QSpinBox(editor)
            failures_edit.setRange(0, 10_000)
            failures_edit.setValue(max_failures.value())
            target_label = QLabel(target_profile_id, editor)
            target_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

            capability_table = QTableWidget(0, 6, editor)
            capability_table.setObjectName("permissionInstalledSkills")
            capability_table.setHorizontalHeaderLabels(
                ["选择", "技能", "说明", "用途", "可用状态", "原因"]
            )
            capability_table.setSelectionBehavior(
                QAbstractItemView.SelectionBehavior.SelectRows
            )
            capability_table.setEditTriggers(
                QAbstractItemView.EditTrigger.NoEditTriggers
            )
            capability_table.verticalHeader().setVisible(False)
            capability_table.horizontalHeader().setSectionResizeMode(
                0, QHeaderView.ResizeMode.ResizeToContents
            )
            capability_table.horizontalHeader().setSectionResizeMode(
                1, QHeaderView.ResizeMode.ResizeToContents
            )
            capability_table.horizontalHeader().setSectionResizeMode(
                2, QHeaderView.ResizeMode.Stretch
            )
            capability_table.horizontalHeader().setSectionResizeMode(
                3, QHeaderView.ResizeMode.ResizeToContents
            )
            capability_table.horizontalHeader().setSectionResizeMode(
                4, QHeaderView.ResizeMode.ResizeToContents
            )
            capability_table.horizontalHeader().setSectionResizeMode(
                5, QHeaderView.ResizeMode.Stretch
            )
            capability_table.setMinimumHeight(320)

            capability_status = QLabel(editor)
            capability_status.setWordWrap(True)
            refresh_capabilities_button = QPushButton(
                "刷新已安装技能", editor
            )
            refresh_capabilities_button.setObjectName("refreshPermissionSkills")
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, editor,
            )
            buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
            reviewed_choices: dict[str, Any] = {}

            def read_current_choices() -> dict[str, Any]:
                require_current_owner_and_target()
                result = controller.learned_capability_catalog(
                    side_effect_policy=side_effect_edit.currentData(), max_results=512,
                )
                require_current_owner_and_target()
                if result.get("available") is not True:
                    raise GameplayTrialWorkbenchError(_text(result.get("reason")) or "SKILL_CATALOG_UNAVAILABLE")
                return project_installed_capability_choices(result)

            def refresh_installed_capabilities() -> None:
                reviewed_choices.clear()
                state["installed_capability_choices"] = {}
                capability_table.setRowCount(0)
                buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
                capability_status.setText("正在读取技能库…")
                projected = read_current_choices()
                reviewed_choices.update(projected)
                state["installed_capability_choices"] = projected
                choices = list(projected.get("choices", []) or [])
                capability_table.setRowCount(len(choices))

                status_labels = {
                    ELIGIBILITY_AVAILABLE: "可用",
                    ELIGIBILITY_NEEDS_GOAL_CONTEXT: "需指定目标",
                    ELIGIBILITY_CONTEXT_UNAVAILABLE: "缺少环境信息",
                    ELIGIBILITY_INCOMPATIBLE: "不适用当前窗口",
                }

                for row, choice in enumerate(choices):
                    selectable = bool(choice.get("selectable_for_pp1", False))
                    use_item = QTableWidgetItem()
                    use_flags = Qt.ItemFlag.ItemIsSelectable
                    if selectable:
                        use_flags |= (
                            Qt.ItemFlag.ItemIsEnabled
                            | Qt.ItemFlag.ItemIsUserCheckable
                        )
                        use_item.setCheckState(Qt.CheckState.Unchecked)
                    else:
                        use_item.setCheckState(Qt.CheckState.Unchecked)
                    use_item.setFlags(use_flags)
                    use_item.setData(
                        Qt.ItemDataRole.UserRole,
                        _text(choice.get("capability_id")),
                    )
                    use_item.setData(Qt.ItemDataRole.UserRole + 1, {
                        key: choice.get(key) for key in ("entry_key", "revision", "content_hash", "side_effect_policy")
                    })
                    name_item = QTableWidgetItem(
                        _text(choice.get("display_name"))
                        or _text(choice.get("capability_id"))
                    )
                    description_item = QTableWidgetItem(
                        _text(choice.get("description")) or "No description"
                    )
                    intent_item = QTableWidgetItem(
                        _text(choice.get("intent_family")) or "—"
                    )
                    status = _text(choice.get("eligibility_status"))
                    eligibility_item = QTableWidgetItem(
                        status_labels.get(status, status or "Unknown")
                    )

                    reasons = [
                        _text(item)
                        for item in list(choice.get("eligibility_reasons", []) or [])
                        if _text(item)
                    ]
                    deferred = [
                        dict(item)
                        for item in list(choice.get("deferred_constraints", []) or [])
                        if isinstance(item, Mapping)
                    ]
                    if reasons:
                        why = "; ".join(reasons)
                    elif deferred:
                        keys = [
                            _text(item.get("key"))
                            for item in deferred
                            if _text(item.get("key"))
                        ]
                        why = (
                            "设置目标后重新检查"
                            + (": " + ", ".join(keys) if keys else "")
                        )
                    else:
                        why = "Current target/context matches"
                    why_item = QTableWidgetItem(why)

                    exact_id = _text(choice.get("capability_id"))
                    revision = _text(choice.get("revision"))
                    tooltip = (
                        f"Exact ID: {exact_id}\nRevision: {revision}\n"
                        f"Side effect: {_text(choice.get('side_effect_policy'))}\n"
                        f"Admission: {_text(choice.get('admission_state'))}\n"
                        f"Eligibility: {status}\nReason: {why}"
                    )
                    for item in (
                        use_item,
                        name_item,
                        description_item,
                        intent_item,
                        eligibility_item,
                        why_item,
                    ):
                        item.setToolTip(tooltip)
                        if not selectable:
                            item.setFlags(
                                item.flags() & ~Qt.ItemFlag.ItemIsEnabled
                            )

                    capability_table.setItem(row, 0, use_item)
                    capability_table.setItem(row, 1, name_item)
                    capability_table.setItem(row, 2, description_item)
                    capability_table.setItem(row, 3, intent_item)
                    capability_table.setItem(row, 4, eligibility_item)
                    capability_table.setItem(row, 5, why_item)

                selectable_count = int(projected.get("selectable_count", 0) or 0)
                context = dict(
                    projected.get("current_applicability_context", {}) or {}
                )
                environment_id = _text(context.get("environment_contract_id"))
                if choices and selectable_count:
                    capability_status.setText(
                        f"已安装 {len(choices)} 项，当前可选 {selectable_count} 项。需要目标的技能将在选定目标后重新校验，不兼容项不可选。"
                    )
                elif choices:
                    capability_status.setText(
                        f"已安装 {len(choices)} 项，都不适用于当前窗口或环境。请先核对绑定或示教新技能。"
                    )
                else:
                    capability_status.setText(
                        "没有符合这类许可的技能，请先通过人工示教验证并批准技能。"
                    )
                if not environment_id:
                    capability_status.setText(
                        capability_status.text()
                        + " 当前环境无法确认，需要匹配环境的技能不可用。"
                    )

            refresh_capabilities_button.clicked.connect(
                lambda: _guarded_capability_refresh(refresh_installed_capabilities)
            )
            side_effect_edit.currentTextChanged.connect(
                lambda _value: _guarded_capability_refresh(
                    refresh_installed_capabilities
                )
            )

            hint = QLabel(
                "只允许选择已安装技能。将鼠标悬停在技能上可查看标识和版本。保存练习许可不会启动试跑。",
                editor,
            )
            hint.setWordWrap(True)
            buttons.accepted.connect(editor.accept)
            buttons.rejected.connect(editor.reject)

            form.addRow("绑定窗口", target_label)
            form.addRow("许可编号", profile_id_edit)
            form.addRow("许可名称", display_name_edit)
            form.addRow("操作范围", side_effect_edit)
            form.addRow(refresh_capabilities_button)
            form.addRow("已安装技能", capability_table)
            form.addRow("", capability_status)
            form.addRow("最长时长（秒）", duration_edit)
            form.addRow("最多动作次数", actions_edit)
            form.addRow("最多失败次数", failures_edit)
            form.addRow(hint)
            form.addRow(buttons)

            def collect_selected_capability_ids() -> list[str]:
                selected: list[str] = []
                for row in range(capability_table.rowCount()):
                    item = capability_table.item(row, 0)
                    if item is None or item.checkState() != Qt.CheckState.Checked:
                        continue
                    if not item.flags() & Qt.ItemFlag.ItemIsEnabled:
                        raise GameplayTrialWorkbenchError("SKILL_PERMISSION_SELECTION_UNAVAILABLE")
                    capability_id = _text(item.data(Qt.ItemDataRole.UserRole))
                    if capability_id:
                        if capability_id in selected:
                            raise GameplayTrialWorkbenchError("SKILL_PERMISSION_DUPLICATE_CAPABILITY_VERSION")
                        selected.append(capability_id)
                return selected

            def update_save_enabled(_item: Any) -> None:
                checked = [capability_table.item(row, 0) for row in range(capability_table.rowCount())
                           if capability_table.item(row, 0) is not None
                           and capability_table.item(row, 0).checkState() == Qt.CheckState.Checked]
                ids = {_text(item.data(Qt.ItemDataRole.UserRole)) for item in checked}
                buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(
                    bool(checked) and len(ids) == len(checked)
                    and all(item.flags() & Qt.ItemFlag.ItemIsEnabled for item in checked)
                )

            capability_table.itemChanged.connect(update_save_enabled)
            refresh_installed_capabilities()
            if editor.exec() != QDialog.DialogCode.Accepted:
                return

            selected_capability_ids = collect_selected_capability_ids()
            if not selected_capability_ids:
                raise GameplayTrialWorkbenchError(
                    "Select at least one installed Learned Capability; "
                    "do not enter opaque capability ids manually"
                )

            selected_versions = {
                _text(capability_table.item(row, 0).data(Qt.ItemDataRole.UserRole)):
                dict(capability_table.item(row, 0).data(Qt.ItemDataRole.UserRole + 1) or {})
                for row in range(capability_table.rowCount())
                if capability_table.item(row, 0).checkState() == Qt.CheckState.Checked
            }
            fresh_choices = read_current_choices()
            if fresh_choices["source_library_revision"] != reviewed_choices.get("source_library_revision"):
                raise GameplayTrialWorkbenchError("SKILL_PERMISSION_LIBRARY_CHANGED")
            for capability_id, reviewed in selected_versions.items():
                if not any(
                    choice.get("capability_id") == capability_id
                    and choice.get("selectable_for_pp1") is True
                    and all(choice.get(key) == value for key, value in reviewed.items())
                    for choice in fresh_choices.get("choices", [])
                ):
                    raise GameplayTrialWorkbenchError("SKILL_PERMISSION_SELECTION_CHANGED")
            require_current_owner_and_target()
            candidate = prefill_practice_permission_from_window_target(
                target,
                profile_id=profile_id_edit.text(),
                display_name=display_name_edit.text(),
                capability_ids=selected_capability_ids,
                allowed_side_effect_policies=[side_effect_edit.currentData()],
                budget={
                    "max_session_duration_ms": duration_edit.value() * 1000,
                    "max_actions": actions_edit.value(),
                    "max_failures": failures_edit.value(),
                },
                profile_revision=1,
            )
            result = controller.upsert_practice_permission(
                profile=candidate,
                expected_profile_revision=0,
            )
            committed = (
                dict(result.get("profile"))
                if isinstance(result, Mapping)
                and isinstance(result.get("profile"), Mapping)
                else dict(result or {})
            )
            refresh_profiles()
            committed_id = _text(committed.get("profile_id")) or _text(
                candidate.get("profile_id")
            )
            for index in range(profile_select.count()):
                if _text(profile_select.itemData(index)) == committed_id:
                    profile_select.setCurrentIndex(index)
                    break
            refresh_skill_pool_safe()
            preflight_output.setPlainText(_pretty(result))
            state["last_preflight"] = {}
            _render_guided_progression()
        except Exception as exc:
            fail("新建练习许可", exc)
        finally:
            if editor is not None:
                editor.deleteLater()

    def _guarded_capability_refresh(callback: Any) -> None:
        try:
            callback()
        except Exception as exc:
            state["installed_capability_choices"] = {}
            QMessageBox.warning(
                dialog,
                "已安装技能",
                f"{type(exc).__name__}: {exc}",
            )


    def refresh_skill_pool() -> dict[str, Any]:
        pool = project_pp1_skill_pool(selected_profile())
        skill_pool_output.setPlainText(_pretty(pool))
        return pool

    def refresh_skill_pool_safe() -> None:
        try:
            refresh_skill_pool()
        except Exception as exc:
            skill_pool_output.setPlainText(f"{type(exc).__name__}: {exc}")

    def refresh_goal_table() -> None:
        drafts = [
            dict(item)
            for item in state.get("goal_drafts", [])
            if isinstance(item, Mapping)
        ]
        goal_table.setRowCount(len(drafts))
        for row, draft in enumerate(drafts):
            expected_value = draft.get("expected")
            expected_text = json.dumps(expected_value, ensure_ascii=False, sort_keys=True)
            predicate = (
                f"{_text(draft.get('scene_path'))} "
                f"{_text(draft.get('operator')) or 'eq'} {expected_text}"
            )
            caps = [
                _text(item)
                for item in list(draft.get("capability_ids", []) or [])
                if _text(item)
            ]
            values = (
                _text(draft.get("goal_spec_id")),
                predicate,
                _text(draft.get("goal_intent")),
                str(len(caps)),
            )
            for column, value in enumerate(values):
                goal_table.setItem(row, column, QTableWidgetItem(value))

    def _refresh_goal_capability_choices() -> dict[str, Any]:
        """Refresh the read-only capability projection at the human Goal boundary.

        Gameplay opens before the Resident/application context has necessarily
        finished its first live/observation handoff.  The initial guide cache may
        therefore contain CONTEXT_UNAVAILABLE choices even though the exact
        WindowTarget + Observation context becomes available moments later.
        Goal authoring must not reuse that stale open-time cache; re-query the
        existing derived registry/eligibility projection immediately before
        presenting verified semantic Goal options.
        """

        catalog = controller.learned_capability_catalog(
            side_effect_policy="SEND_INPUT",
            max_results=512,
        )
        projected = project_installed_capability_choices(catalog)
        state["installed_capability_choices"] = projected
        return projected

    def _goal_draft_from_option(option: Mapping[str, Any]) -> dict[str, Any]:
        pool = project_pp1_skill_pool(selected_profile())
        return {
            "goal_spec_id": f"real.gameplay.goal.{len(state.get('goal_drafts', [])) + 1}",
            "scene_path": _text(option.get("scene_path")),
            "operator": _text(option.get("operator")),
            "expected": deepcopy(option.get("expected")),
            "goal_intent": _text(option.get("goal_intent")),
            "composition_family": _text(option.get("composition_family")),
            "side_effect_policy": _text(option.get("side_effect_policy")),
            "capability_ids": list(pool.get("capability_ids", []) or []),
        }

    def edit_goal_dialog(existing: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
        pool = project_pp1_skill_pool(selected_profile())
        allowed_capabilities = list(pool.get("capability_ids", []) or [])
        if not allowed_capabilities:
            raise GameplayTrialWorkbenchError("请先在练习许可中选择技能。")

        fresh_choices = _refresh_goal_capability_choices()
        projected = project_gameplay_goal_options(
            fresh_choices,
            selected_profile(),
        )
        options = [
            dict(item)
            for item in list(projected.get("options", []) or [])
            if isinstance(item, Mapping)
        ]
        if not options:
            current_context = (
                dict(fresh_choices.get("current_applicability_context") or {})
                if isinstance(
                    fresh_choices.get("current_applicability_context"),
                    Mapping,
                )
                else {}
            )
            if not _text(current_context.get("environment_contract_id")):
                raise GameplayTrialWorkbenchError(
                    "当前窗口和观察来源尚未就绪，无法确认已获许可的技能可以达成什么目标。"
                    "请连通画面和识别后点击「刷新指南」再试。"
                )
            raise GameplayTrialWorkbenchError(
                "本次已重新读取技能库。当前许可内没有可用的已验证目标，请先验证并批准相应技能。"
            )

        seed_option = options[0]
        if existing is not None:
            current = dict(existing)
            for candidate in options:
                if (
                    _text(candidate.get("scene_path")) == _text(current.get("scene_path"))
                    and _text(candidate.get("operator")) == _text(current.get("operator"))
                    and candidate.get("expected") == current.get("expected")
                    and _text(candidate.get("goal_intent")) == _text(current.get("goal_intent"))
                    and _text(candidate.get("composition_family")) == _text(current.get("composition_family"))
                ):
                    seed_option = candidate
                    break

        editor = QDialog(dialog)
        editor.setWindowTitle("设置试跑目标")
        editor.resize(680, 560)
        editor_layout = QVBoxLayout(editor)
        scroll = QScrollArea(editor)
        scroll.setWidgetResizable(True)
        fields = QWidget(scroll)
        form = QFormLayout(fields)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        scroll.setWidget(fields)
        editor_layout.addWidget(scroll)

        goal_choice = QComboBox(editor)
        for option in options:
            label = _text(option.get("display_name")) or _text(option.get("capability_id"))
            intent = _text(option.get("goal_intent"))
            if intent and intent.casefold() not in label.casefold():
                label = f"{label} · {intent}"
            goal_choice.addItem(label, deepcopy(option))

        for idx in range(goal_choice.count()):
            raw = goal_choice.itemData(idx)
            if not isinstance(raw, Mapping):
                continue
            if (
                _text(raw.get("scene_path")) == _text(seed_option.get("scene_path"))
                and _text(raw.get("operator")) == _text(seed_option.get("operator"))
                and raw.get("expected") == seed_option.get("expected")
                and _text(raw.get("goal_intent")) == _text(seed_option.get("goal_intent"))
            ):
                goal_choice.setCurrentIndex(idx)
                break

        human_hint = QLabel(
            "选择已验证的效果。目标条件会从技能中自动带入。",
            editor,
        )
        human_hint.setWordWrap(True)

        goal_id_edit = QLineEdit(
            _text(dict(existing or {}).get("goal_spec_id"))
            or f"real.gameplay.goal.{len(state.get('goal_drafts', [])) + 1}",
            editor,
        )
        goal_id_edit.setReadOnly(True)
        scene_path_edit = QLineEdit(editor)
        scene_path_edit.setReadOnly(True)
        operator_edit = QLineEdit(editor)
        operator_edit.setReadOnly(True)
        expected_edit = QLineEdit(editor)
        expected_edit.setReadOnly(True)
        intent_edit = QLineEdit(editor)
        intent_edit.setReadOnly(True)
        family_edit = QLineEdit(editor)
        family_edit.setReadOnly(True)
        side_effect_edit = QLineEdit(editor)
        side_effect_edit.setReadOnly(True)
        skill_summary = QLabel(editor)
        skill_summary.setWordWrap(True)

        choice_by_id = {
            _text(item.get("capability_id")): dict(item)
            for item in list(
                state.get("installed_capability_choices", {}).get("choices", []) or []
            )
            if isinstance(item, Mapping) and _text(item.get("capability_id"))
        }

        def selected_option() -> dict[str, Any]:
            raw = goal_choice.currentData()
            return deepcopy(dict(raw)) if isinstance(raw, Mapping) else {}

        def apply_option(option: Mapping[str, Any]) -> None:
            scene_path_edit.setText(_text(option.get("scene_path")))
            operator_edit.setText(_text(option.get("operator")))
            expected_edit.setText(
                json.dumps(option.get("expected"), ensure_ascii=False, sort_keys=True)
            )
            intent_edit.setText(_text(option.get("goal_intent")))
            family_edit.setText(_text(option.get("composition_family")))
            side_effect_edit.setText(_text(option.get("side_effect_policy")))
            names = [
                _text(choice_by_id.get(capability_id, {}).get("display_name"))
                or capability_id
                for capability_id in allowed_capabilities
            ]
            skill_summary.setText(
                f"当前许可允许使用 {len(allowed_capabilities)} 个技能："
                + "、".join(names)
                + "。系统会按目标选用，列表顺序不决定执行顺序。"
            )

        goal_choice.currentIndexChanged.connect(
            lambda _index: apply_option(selected_option())
        )
        apply_option(selected_option())

        policy_seed = dict(dict(existing or {}).get("verification_policy") or {})
        robust_enabled = QCheckBox("有界多帧效果验证", editor)
        robust_enabled.setChecked(True)
        window_ms = QSpinBox(editor)
        window_ms.setRange(100, 30000)
        window_ms.setValue(int(policy_seed.get("verification_window_ms", 5000)))
        window_ms.setObjectName("effect_window_ms")
        interval_ms = QSpinBox(editor)
        interval_ms.setRange(20, 5000)
        interval_ms.setValue(int(policy_seed.get("sample_interval_ms", 300)))
        interval_ms.setObjectName("effect_interval_ms")
        usable_count = QSpinBox(editor)
        usable_count.setRange(2, 64)
        usable_count.setValue(int(policy_seed.get("min_usable_samples", 3)))
        usable_count.setObjectName("effect_min_usable")
        confirmations = QSpinBox(editor)
        confirmations.setRange(2, 64)
        confirmations.setValue(int(policy_seed.get("min_confirmations", 3)))
        confirmations.setObjectName("effect_min_confirmations")
        deadband = QDoubleSpinBox(editor)
        deadband.setDecimals(6)
        deadband.setRange(0, 1e12)
        deadband.setValue(float(policy_seed.get("numeric_deadband", 0)))
        deadband.setObjectName("effect_numeric_deadband")
        inspect_observation_facts()
        declared_rows = [r for r in state.get("semantic_fact_projection", {}).get("rows", []) if isinstance(r, Mapping) and r.get("declared")]
        target_fact = QComboBox(editor)
        meter_available = QComboBox(editor)
        target_fact.setObjectName("effect_target_presence")
        meter_available.setObjectName("effect_meter_availability")
        for combo in (target_fact, meter_available):
            combo.addItem("不声明", "")
            for row in declared_rows:
                if isinstance(row.get("authoring_value", row.get("value")), bool):
                    path = _text(row.get("authoring_scene_path") or semantic_authoring_scene_path(row.get("scene_path")))
                    combo.addItem(path, path)
        for combo, key in ((target_fact, "preconditions"), (meter_available, "availability")):
            remembered = policy_seed.get(key, [])
            if key == "availability":
                target_paths = {p["scene_path"] for p in policy_seed.get("preconditions", [])}
                remembered = [p for p in remembered if p["scene_path"] not in target_paths]
            if remembered:
                remembered_path = remembered[0]["scene_path"]
                if combo.findData(remembered_path) < 0:
                    combo.addItem(remembered_path + "（暂无可用观察，保留原声明）", remembered_path)
                combo.setCurrentIndex(combo.findData(remembered_path))
        disappearance = QCheckBox("显式允许目标持续消失作为成功终态", editor)
        disappearance.setObjectName("effect_allow_disappearance")
        disappearance.setChecked(bool(policy_seed.get("alternatives")))
        policy_controls = (window_ms, interval_ms, usable_count, confirmations, deadband,
                           target_fact, meter_available, disappearance)
        robust_enabled.toggled.connect(lambda enabled: [control.setEnabled(enabled) for control in policy_controls])

        advanced_hint = QLabel(
            "这里列出的条件来自技能，是否达成仍需通过新画面验证。",
            editor,
        )
        advanced_hint.setWordWrap(True)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            editor,
        )
        buttons.accepted.connect(editor.accept)
        buttons.rejected.connect(editor.reject)

        form.addRow("想让 Koyori 做到什么", goal_choice)
        form.addRow("", human_hint)
        form.addRow("可用技能", skill_summary)
        show_goal_details = QCheckBox("查看目标技术详情", editor)
        form.addRow(show_goal_details)
        details = QWidget(editor)
        detail_form = QFormLayout(details)
        detail_form.addRow("目标编号", goal_id_edit)
        detail_form.addRow("场景字段", scene_path_edit)
        detail_form.addRow("比较方式", operator_edit)
        detail_form.addRow("预期值", expected_edit)
        detail_form.addRow("目标意图", intent_edit)
        detail_form.addRow("组合类别", family_edit)
        detail_form.addRow("操作范围", side_effect_edit)
        detail_form.addRow(advanced_hint)
        form.addRow(details)
        details.hide()
        show_goal_details.toggled.connect(details.setVisible)
        form.addRow(robust_enabled)
        form.addRow("观察窗口 (ms)", window_ms)
        form.addRow("样本间隔 (ms)", interval_ms)
        form.addRow("最少有效样本", usable_count)
        form.addRow("连续确认次数", confirmations)
        form.addRow("最小有效变化", deadband)
        form.addRow("动作前目标存在", target_fact)
        form.addRow("数值条可用条件（可选）", meter_available)
        form.addRow(disappearance)
        editor_layout.addWidget(buttons)

        if editor.exec() != QDialog.DialogCode.Accepted:
            return None

        draft = _goal_draft_from_option(selected_option())
        draft["goal_spec_id"] = goal_id_edit.text()
        if robust_enabled.isChecked():
            def boolean_fact(path: str, expected: bool) -> dict[str, Any]:
                return {"scene_path": path, "operator": "eq", "expected": expected, "require_fresh": True}
            target_path = _text(target_fact.currentData())
            available_path = _text(meter_available.currentData())
            if disappearance.isChecked() and not target_path:
                raise GameplayTrialWorkbenchError("请先选择动作前目标存在事实，才能显式允许目标消失。")
            policy = {
                "verification_window_ms": window_ms.value(), "sample_interval_ms": interval_ms.value(),
                "min_usable_samples": usable_count.value(), "min_confirmations": confirmations.value(),
                "numeric_deadband": deadband.value(),
                "preconditions": [boolean_fact(target_path, True)] if target_path else [],
                "availability": [boolean_fact(path, True) for path in dict.fromkeys((target_path, available_path)) if path],
                "alternatives": [{**boolean_fact(target_path, False), "before_expected": True}] if disappearance.isChecked() else [],
            }
            normalized = normalize_scene_state_postcondition_contract({"scene_path": draft["scene_path"], "operator": draft["operator"], "expected": draft["expected"], "verification_policy": policy})
            draft["verification_policy"] = normalized["verification_policy"]
        build_gameplay_goal_spec(draft)
        return draft

    def add_goal() -> None:
        try:
            draft = edit_goal_dialog()
            if draft is None:
                return
            state["goal_drafts"].append(draft)
            refresh_goal_table()
            state["last_preflight"] = {}
            _render_guided_progression()
        except Exception as exc:
            fail("Add Gameplay Goal", exc)

    def edit_goal() -> None:
        try:
            row = goal_table.currentRow()
            if row < 0 or row >= len(state.get("goal_drafts", [])):
                raise GameplayTrialWorkbenchError("Select one Goal row first")
            draft = edit_goal_dialog(state["goal_drafts"][row])
            if draft is None:
                return
            state["goal_drafts"][row] = draft
            refresh_goal_table()
            state["last_preflight"] = {}
            _render_guided_progression()
        except Exception as exc:
            fail("Edit Gameplay Goal", exc)

    def remove_goal() -> None:
        try:
            row = goal_table.currentRow()
            if row < 0 or row >= len(state.get("goal_drafts", [])):
                raise GameplayTrialWorkbenchError("Select one Goal row first")
            state["goal_drafts"].pop(row)
            refresh_goal_table()
            state["last_preflight"] = {}
            _render_guided_progression()
        except Exception as exc:
            fail("Remove Gameplay Goal", exc)

    def requested_budget() -> dict[str, int]:
        return {
            "max_session_duration_ms": duration_s.value() * 1000,
            "max_actions": max_actions.value(),
            "max_failures": max_failures.value(),
        }

    def assembled_request() -> dict[str, Any]:
        return build_gameplay_session_request(
            selected_profile(),
            goals=state.get("goal_drafts", []),
            requested_budget=requested_budget(),
            session_name=session_name.text(),
            inter_goal_delay_ms=pacing_ms.value(),
            completion_policy=_text(run_mode_select.currentData())
            or PRACTICE_COMPLETION_FIRST_OBSERVED_SUCCESS,
        )

    def run_assembly_preflight() -> tuple[dict[str, Any], dict[str, Any]]:
        _require_project_execution_target()
        profile = selected_profile()
        request = assembled_request()
        target = controller.window_target_status()
        environment = controller.environment_snapshot()

        pairs = sorted(
            {
                (
                    _text(capability_id),
                    _text(goal.get("side_effect_policy")),
                )
                for goal in list(request.get("goals", []) or [])
                if isinstance(goal, Mapping)
                for capability_id in list(goal.get("capability_ids", []) or [])
                if _text(capability_id)
            }
        )
        admissions: list[dict[str, Any]] = []
        for capability_id, side_effect_policy in pairs:
            result = controller.evaluate_practice_permission(
                profile_id=_text(profile.get("profile_id")),
                expected_profile_revision=int(profile.get("profile_revision", 0) or 0),
                expected_profile_content_hash=_text(profile.get("content_hash")),
                capability_id=capability_id,
                side_effect_policy=side_effect_policy,
                requested_budget=request.get("requested_budget", {}),
            )
            item = dict(result)
            item.setdefault("capability_id", capability_id)
            item.setdefault("side_effect_policy", side_effect_policy)
            admissions.append(item)

        privilege_integrity = _window_target_integrity_parity(target)
        expected_source_path = (
            _text(context_observation_blueprint_path)
            if koyori_project_manifest_path is not None
            else ""
        )
        expected_layer_stack = (
            _project_observation_layer_stack_for(expected_source_path)
            if expected_source_path
            else {}
        )
        preflight = project_gameplay_session_preflight(
            window_target=target,
            environment=environment,
            profile=profile,
            request=request,
            permission_admissions=admissions,
            privilege_integrity=privilege_integrity,
            expected_observation_source_blueprint_path=expected_source_path,
            expected_observation_layer_stack=expected_layer_stack,
        )
        state["last_preflight"] = preflight
        preflight_output.setPlainText(_pretty(preflight))
        human_projection = project_gameplay_preflight_human_evidence(preflight)
        show_human_evidence(
            human_projection,
            technical_context={"advanced_preflight": preflight},
            raw_payload={"gameplay_preflight": preflight},
        )
        _render_guided_progression()
        return request, preflight

    def preflight_safe() -> None:
        try:
            run_assembly_preflight()
        except Exception as exc:
            preflight_output.setPlainText(f"{type(exc).__name__}: {exc}")

    def _refresh_session_control_states(
        session_fact: Mapping[str, Any] | None = None,
    ) -> None:
        session = (
            dict(session_fact)
            if isinstance(session_fact, Mapping)
            else {}
        )
        session_id = _text(session.get("session_id"))
        session_state = _text(session.get("state")) or "IDLE"
        terminal = bool(session.get("terminal", False))
        active = bool(
            session_id
            and not terminal
            and session_state in {"RUNNING", "PAUSED"}
        )
        running = bool(active and session_state == "RUNNING")
        paused = bool(active and session_state == "PAUSED")

        pause_button.setEnabled(running)
        resume_button.setEnabled(paused and state["gameplay_view_mode"] == "LIVE"
            and state["project_execution_admitted"] and not state["execution_context_retired"])
        takeover_button.setEnabled(active)
        stop_button.setEnabled(active)
        emergency_button.setEnabled(active)

        inactive_hint = "当前没有可控制的实机试跑会话。"
        pause_button.setToolTip(
            "暂停当前试跑，继续时会重新检查执行条件。"
            if running
            else inactive_hint
        )
        resume_button.setToolTip(
            "继续已暂停的试跑。"
            if paused
            else inactive_hint
        )
        for button, label in (
            (takeover_button, "Human Takeover"),
            (stop_button, "Stop"),
            (emergency_button, "Emergency Stop"),
        ):
            button.setToolTip(
                f"{label} 当前试跑。"
                if active
                else inactive_hint
            )

    def _runtime_model_admission_projection(
        source_blueprint_path: str,
    ) -> dict[str, Any]:
        path_text = _text(source_blueprint_path)
        if not path_text:
            return {}
        try:
            return dict(inspect_runtime_model_admission_context(path_text) or {})
        except Exception as exc:
            return {
                "error_type": type(exc).__name__,
                "error": str(exc),
            }

    def _refresh_runtime_model_admission_controls(
        environment: Mapping[str, Any],
    ) -> dict[str, Any]:
        source_path = _text(environment.get("source_blueprint_path"))
        context = _runtime_model_admission_projection(source_path)
        rows = [
            dict(item)
            for item in list(context.get("bindings", []) or [])
            if isinstance(item, Mapping)
        ]
        pending = [
            row
            for row in rows
            if _text(row.get("binding_status")).lower() == "ready"
            and _text(row.get("admission_state")) != ADMISSION_ADMITTED
        ]
        state["runtime_model_admission_context"] = context
        state["runtime_model_admission_pending"] = pending
        visible = bool(pending)
        live_model_admission_button.setVisible(visible)
        live_model_admission_button.setEnabled(visible)
        if visible:
            live_model_admission_button.setText(
                "确认模型用于当前观察"
                if len(pending) == 1
                else f"确认 {len(pending)} 个模型用于当前观察"
            )
        return context

    def admit_current_observation_models() -> None:
        environment = dict(controller.environment_snapshot() or {})
        source_path = _text(environment.get("source_blueprint_path"))
        if not source_path:
            QMessageBox.warning(
                dialog,
                "无法确认模型",
                "当前 Resident 没有已配置的 Observation Blueprint。",
            )
            return

        context = _runtime_model_admission_projection(source_path)
        if context.get("error"):
            QMessageBox.warning(
                dialog,
                "无法读取模型确认状态",
                f"{context.get('error_type')}: {context.get('error')}",
            )
            return

        pending = [
            dict(item)
            for item in list(context.get("bindings", []) or [])
            if isinstance(item, Mapping)
            and _text(item.get("binding_status")).lower() == "ready"
            and _text(item.get("admission_state")) != ADMISSION_ADMITTED
        ]
        if not pending:
            _refresh_runtime_model_admission_controls(environment)
            live_canvas_status.setText(
                "当前没有需要确认的已绑定模型。"
            )
            return

        lines = []
        for row in pending:
            lines.append(
                "• "
                + _text(row.get("model_resource_id"))
                + " / "
                + _text(row.get("resource_revision"))
                + " / "
                + _text(row.get("artifact_sha256"))[:12]
                + "…"
                + f"  当前状态={_text(row.get('admission_state')) or 'none'}"
            )
        answer = QMessageBox.question(
            dialog,
            "确认模型用于当前观察",
            (
                "当前观察蓝图版本已变更，原来的模型加载许可不能沿用。\n\n"
                "以下模型已批准，绑定和文件校验通过。请确认是否允许当前配置使用这些模型。\n\n"
                + "\n".join(lines)
                + "\n\n"
                "本次只保存加载许可。不会自动加载模型、识别、修改绑定或审批、采集画面、启动任务或发送输入。"
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            live_canvas_status.setText(
                "已取消确认。当前配置不会加载模型。"
            )
            return

        committed: list[dict[str, Any]] = []
        try:
            target_sha = _text(context.get("target_blueprint_sha256"))
            for row in pending:
                committed.append(
                    dict(
                        submit_runtime_model_admission(
                            source_path,
                            action="admit",
                            observer_profile_id=_text(row.get("observer_profile_id")),
                            observer_id=_text(row.get("observer_id")),
                            expected_target_blueprint_sha256=target_sha,
                            expected_model_resource_id=_text(row.get("model_resource_id")),
                            expected_resource_revision=_text(row.get("resource_revision")),
                            expected_artifact_sha256=_text(row.get("artifact_sha256")),
                            expected_admission_revision=int(
                                row.get("admission_revision", 0) or 0
                            ),
                            reason=(
                                "Gameplay C-end explicit human confirmation for "
                                "current derived Observation"
                            ),
                        )
                    )
                )
        except Exception as exc:
            live_canvas_status.setText(
                "模型确认失败："
                f"{type(exc).__name__}: {exc}"
            )
            technical_details_output.setPlainText(
                _pretty(
                    {
                        "operation": "runtime_model_admission",
                        "source_blueprint_path": source_path,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                        "committed_before_failure": committed,
                        "automatic_admission": False,
                    }
                )
            )
            return

        fresh_environment = dict(controller.environment_snapshot() or {})
        _refresh_runtime_model_admission_controls(fresh_environment)
        live_canvas_status.setText(
            f"已确认当前观察配置中的 {len(committed)} 个模型。"
            "点击「恢复实时画面」后再检查识别结果。"
        )
        technical_details_output.setPlainText(
            _pretty(
                {
                    "operation": "runtime_model_admission",
                    "source_blueprint_path": source_path,
                    "explicit_human_confirmation": True,
                    "automatic_admission": False,
                    "committed": committed,
                }
            )
        )

    @observe_background_work('gameplay_trial_workbench.open_gameplay_trial_workbench.refresh_product_facts', counter='')
    def refresh_product_facts() -> dict[str, Any]:
        target = _read_live_window_target("gameplay.refresh")
        _sync_visual_context(target)
        session = controller.practice_session_status()
        environment = controller.environment_snapshot()
        _display_observation_error(environment)
        current_semantic_projection = state.get("semantic_fact_projection")
        if isinstance(current_semantic_projection, Mapping) and current_semantic_projection:
            passive_projection = refresh_semantic_observation_projection(
                current_semantic_projection,
                environment,
                now_ms=int(time.monotonic() * 1000),
            )
            state["semantic_fact_projection"] = deepcopy(passive_projection)
            _render_semantic_fact_projection(passive_projection, passive=True)
        _refresh_runtime_model_admission_controls(environment)
        episodes = controller.practice_episode_recent(limit=20)
        state["session_id"] = _text(session.get("session_id")) or _text(state.get("session_id"))
        privilege_integrity = _window_target_integrity_parity(target)
        facts = project_rg0_gameplay_trial_facts(
            window_target=target,
            observation=state.get("observation", {}),
            session=session,
            environment=environment,
            recent_episodes=episodes,
            privilege_integrity=privilege_integrity,
        )
        state["facts"] = facts
        expected_profile_id = _text(
            project_context_defaults.get("window_target_profile_id")
        )
        active_profile_id = _text(target.get("active_profile_id"))
        if not expected_profile_id:
            context_target_state = "UNSET"
        elif _text(target.get("status")) != "BOUND_RESOLVED":
            context_target_state = "RUNTIME_UNBOUND"
        elif active_profile_id == expected_profile_id:
            context_target_state = "MATCH"
        else:
            context_target_state = "MISMATCH"

        state["context_target_state"] = context_target_state
        state["context_target_expected_profile_id"] = expected_profile_id
        state["context_target_active_profile_id"] = active_profile_id

        target_ready_for_canvas = _live_target_ready(target)
        if not target_ready_for_canvas:
            if _text(state.get("live_canvas_view_state")) in {"LIVE", "FROZEN"}:
                stop_live_canvas()
            live_start_button.setEnabled(False)
            live_canvas.clear_frame(_target_recovery_message(target))
            live_canvas_status.setText("窗口未就绪，请核对左侧窗口绑定。")
        elif _text(state.get("live_canvas_view_state")) == "STOPPED":
            live_start_button.setEnabled(True)

        live_view_state = _text(state.get("live_canvas_view_state"))
        environment_mode = _text(environment.get("configured_mode")).upper()
        environment_worker_alive = bool(
            environment.get("observation_thread_alive", False)
        )
        environment_active_task = bool(environment.get("active_task", False))
        live_worker_stalled = bool(
            target_ready_for_canvas
            and live_view_state == "LIVE"
            and environment_mode == "LOW_FREQUENCY"
            and not environment_worker_alive
            and not environment_active_task
        )
        state["live_canvas_producer_stalled"] = live_worker_stalled
        if live_worker_stalled:
            live_start_button.setEnabled(True)
            live_freeze_button.setEnabled(False)
            worker_error = _text(environment.get("last_error"))
            admission_pending = list(
                state.get("runtime_model_admission_pending", []) or []
            )
            live_canvas_status.setText(
                "画面更新已停止。"
                + (
                    f" 原因：{worker_error}。"
                    if worker_error
                    else ""
                )
                + (
                    " 当前观察配置需要重新确认模型加载许可。"
                    "请先点击「确认模型用于当前观察」，再点击「恢复实时画面」。"
                    if admission_pending
                    else (
                        " 保留画面和标记仅供参考。点击「恢复实时画面」重新连接。"
                    )
                )
            )
        elif (
            live_view_state == "LIVE"
            and environment_mode == "LOW_FREQUENCY"
            and environment_worker_alive
        ):
            state["live_canvas_producer_stalled"] = False
            live_start_button.setEnabled(False)

        _set_plain_text_preserving_view(
            target_summary,
            _pretty(
                {
                    "runtime": facts["target"],
                    "project_context": {
                        "expected_profile_id": expected_profile_id,
                        "match_state": context_target_state,
                        "asset_id": project_context_defaults.get(
                            "window_target_asset_id", ""
                        ),
                        "resolution_status": project_context_defaults.get(
                            "window_target_status", "UNSET"
                        ),
                        "auto_bind": False,
                    },
                }
            ),
        )
        source_path = _text(environment.get("source_blueprint_path"))
        project_observation_configured = bool(
            project_context_defaults.get(
                "observation_blueprint_configured", False
            )
        )
        if (
            source_path
            and not _text(observation_path.text())
            and not project_observation_configured
        ):
            observation_path.setText(source_path)
        if (
            source_path
            and not state.get("observation_blueprint_inspection")
            and not project_observation_configured
        ):
            configured_mode = _text(environment.get("configured_mode")) or "-"
            observation_graph_status.setText(
                "当前 Resident Observation："
                f"{Path(source_path).name} · mode={configured_mode}。"
                "更改采集方式后，请点击「快速采集画面…」或「选用独立观察蓝图…」应用。"
            )
        _set_plain_text_preserving_view(
            decision_output,
            _pretty(
                {
                    "session": facts["session"],
                    "environment": facts["environment"],
                    "last_episode": facts["last_episode"],
                    "timeline": facts["timeline"],
                    "timeline_is_explanatory_only": True,
                }
            ),
        )
        session_fact = facts["session"]
        session_state = _text(session_fact.get("state")) or "IDLE"
        task_names = {"IDLE": "未运行", "COMPLETED": "已完成", "RUNNING": "执行中",
                      "FAILED": "未完成", "CANCELLED": "已取消", "OBSERVATION_UNCERTAIN": "效果尚未确认"}
        status_badge.setText("任务：" + task_names.get(session_state, session_state))
        _refresh_session_control_states(session_fact)
        terminal_summary = project_player1_terminal_human_summary(facts)
        if terminal_summary:
            _set_plain_text_preserving_view(
                outcome_summary_output,
                project_player1_terminal_human_summary(facts, technical=False),
            )
            # Terminal Player-1 truth must not stay hidden behind Advanced/Status
            # or a stale preflight message. Mirror the same human conclusion into
            # the left "结果 / 下一步" surface and focus Result once per session.
            _set_plain_text_preserving_view(
                human_summary_output,
                terminal_summary,
            )
            terminal_session_id = _text(session_fact.get("session_id"))
            if (
                terminal_session_id
                and terminal_session_id
                != _text(state.get("last_terminal_result_session_id"))
            ):
                state["last_terminal_result_session_id"] = terminal_session_id
                right_tabs.setCurrentIndex(right_result_tab_index)
                diagnostics_tabs.setCurrentWidget(human_summary_output)
        budget = session_fact.get("budget") if isinstance(session_fact.get("budget"), Mapping) else {}
        budget_label.setText(
            f"{int(session_fact.get('elapsed_ms', 0) or 0) // 1000} 秒 · "
            f"动作 {int(session_fact.get('action_count', 0) or 0)}/"
            f"{int(budget.get('max_actions', 0) or 0)} · "
            f"失败 {int(session_fact.get('failure_count', 0) or 0)} · "
            f"容错 {int(budget.get('max_failures', 0) or 0)}"
        )
        _render_guided_progression()
        return facts

    def refresh_safe() -> None:
        try:
            refresh_product_facts()
        except Exception as exc:
            _show_guide_read_failure(exc)

    def observe_once() -> None:
        try:
            observed = controller.observe_once()
            state["observation"] = dict(observed)
            scene_output.setPlainText(_pretty(observed))
            refresh_product_facts()
        except Exception as exc:
            fail("Resident Observe Once", exc)

    def refresh_live_evidence() -> None:
        try:
            # H06: Gameplay visual consumers use the exact Resident-owned
            # SceneState + detached-frame seam. Qt does not recapture, start a
            # LiveCaptureLabelSession, or read a second CaptureService source.
            visual = controller.observe_once_with_visual()
            state["visual"] = dict(visual)

            paired_observation_raw = visual.get("observation")
            paired_observation = (
                dict(paired_observation_raw)
                if isinstance(paired_observation_raw, Mapping)
                else {
                    "ok": bool(visual.get("scene_state")),
                    "reason": _text(visual.get("reason")),
                    "scene_state": (
                        dict(visual.get("scene_state"))
                        if isinstance(visual.get("scene_state"), Mapping)
                        else {}
                    ),
                }
            )
            state["observation"] = paired_observation
            if paired_observation.get("scene_state"):
                scene_output.setPlainText(_pretty(paired_observation))

            evidence = project_rg1_live_evidence(
                visual=visual,
                observation=paired_observation,
            )
            state["live_evidence"] = evidence

            artifact = evidence.get("artifact")
            artifact = dict(artifact) if isinstance(artifact, Mapping) else {}
            # H06 exact PNG evidence remains available as a deliberate snapshot
            # proof, but A0.4 never feeds that file into the live viewport.
            # The canvas above is exclusively the bounded shared-memory subscriber.
            live_canvas_status.setText(
                "Exact Evidence Snapshot："
                + (
                    "same-frame proof captured; Live Canvas remains shared-memory only."
                    if evidence.get("ok")
                    else (_text(evidence.get("reason")) or "snapshot unavailable")
                )
            )

            _set_plain_text_preserving_view(
                visual_meta,
                _pretty(
                    {
                        "ok": evidence.get("ok"),
                        "reason": evidence.get("reason"),
                        "artifact": evidence.get("artifact"),
                        "frame": evidence.get("frame"),
                        "scene": evidence.get("scene"),
                        "scene_visual_frame_identity_match": evidence.get(
                            "scene_visual_frame_identity_match"
                        ),
                        "overlay_admitted": evidence.get("overlay_admitted"),
                        "boundary_clean": evidence.get("boundary_clean"),
                        "authoritative_visual_subscription_proven": evidence.get(
                            "authoritative_visual_subscription_proven"
                        ),
                        "producer_accounting": evidence.get("producer_accounting"),
                    }
                ),
            )
            refresh_product_facts()
        except Exception as exc:
            fail("Resident Live Evidence", exc)

    def set_canvas_tool() -> None:
        mode = _text(canvas_tool_select.currentData()) or INTERACTION_INSPECT
        freeze_first_tool = mode in {
            INTERACTION_REGION,
            INTERACTION_ACCEPTED_DETECTION,
        }
        if freeze_first_tool and not _manual_frozen_authoring_frame_ready():
            # Freeze-first authoring must bind geometry/semantic selection to one
            # exact retained authoritative frame.  Do not let a human draw a
            # visually convincing LIVE candidate that Freeze will immediately
            # clear and that cannot ever enable the explicit Author buttons.
            live_canvas.set_interaction_mode(INTERACTION_NONE)
            # Show the current prerequisite instead of an instruction that cannot yet be followed.
            reason = _canvas_authoring_block_reason()
            interaction_note.setText("工具已待命：" + reason)
            canvas_authoring_note.setText(reason)
            return

        live_canvas.set_interaction_mode(mode)
        if mode == INTERACTION_REGION:
            interaction_note.setText(
                "在冻结画面上拖出矩形，选择要测量或保存的区域。"
            )
        elif mode == INTERACTION_ACCEPTED_DETECTION:
            interaction_note.setText(
                "请点击当前画面上单个有效识别框。多个框重叠时，请换到不重叠的位置。"
            )
        elif mode == INTERACTION_INSPECT:
            interaction_note.setText(
                "点击画面可查看坐标。制作素材请先冻结，再选择下方工具。"
            )
        else:
            interaction_note.setText("仅浏览画面，已关闭点选和框选。")

    def clear_canvas_interaction() -> None:
        live_canvas.clear_interaction()
        state["live_canvas_interaction"] = {}
        canvas_interaction_output.clear()
        _refresh_canvas_authoring_controls()

    def on_canvas_interaction(payload: Mapping[str, Any]) -> None:
        item = dict(payload or {})
        state["live_canvas_interaction"] = item
        canvas_interaction_output.setPlainText(_pretty(item))
        kind = _text(item.get("kind"))
        if kind == "region" and bool(item.get("ok", False)):
            rect = list(item.get("coordinate_rect", []) or [])
            if _manual_frozen_authoring_frame_ready():
                live_canvas_status.setText(
                    f"已框选 {rect}。可制作数值条，选区不超过 64 × 64 像素时也可制作模板。"
                )
            else:
                live_canvas_status.setText(
                    "当前选区仅供预览，请手动冻结画面后重新拖框。"
                )
        elif kind == INTERACTION_ACCEPTED_DETECTION and bool(item.get("ok", False)):
            live_canvas_status.setText(
                f"已选中识别框：{_text(item.get('class_label')) or _text(item.get('entity_id'))}，尚未保存。"
            )
        elif kind == "inspect_point" and bool(item.get("ok", False)):
            point = list(item.get("coordinate_point", []) or [])
            live_canvas_status.setText(
                f"点位坐标 {point}，未发送输入。"
            )
        elif not bool(item.get("ok", True)):
            live_canvas_status.setText(
                "未选中有效目标：" + (_text(item.get("reason")) or "请重新选择")
            )
        _refresh_canvas_authoring_controls()

    def _canvas_authoring_context() -> tuple[str, str | None]:
        _require_project_authoring_owner()
        target = controller.window_target_status()
        if _text(target.get("status")) != "BOUND_RESOLVED":
            raise GameplayTrialWorkbenchError(
                "请先绑定并核对当前游戏窗口，再冻结画面标定。"
            )
        current_source_path = observation_path.text().strip()
        current_inspection = (
            dict(state.get("observation_blueprint_inspection") or {})
            if isinstance(state.get("observation_blueprint_inspection"), Mapping)
            else {}
        )
        provider_id = (
            _text(current_inspection.get("provider_id"))
            if current_source_path
            else ""
        ) or selected_capture_provider_id()
        if not provider_id:
            raise GameplayTrialWorkbenchError("请为绑定窗口选择画面采集方式。")
        return provider_id, current_source_path or None

    def _manual_frozen_frame_or_raise() -> Any:
        _require_project_authoring_owner()
        _require_project_execution_target()
        if _text(state.get("live_canvas_view_state")) != "FROZEN":
            raise GameplayTrialWorkbenchError(
                "请先手动冻结画面，再进行标定。"
            )
        if bool(state.get("live_canvas_auto_frozen", False)):
            raise GameplayTrialWorkbenchError(
                "隐藏或最小化窗口时自动冻结的画面只能查看。请恢复实时画面，再手动冻结。"
            )
        frozen_frame = live_frame_refs.get("frozen")
        if frozen_frame is None or frozen_frame.buffer is None:
            raise GameplayTrialWorkbenchError(
                "请重新手动冻结一张有效画面。"
            )
        return frozen_frame

    def _complete_canvas_observation_authoring(
        *,
        kind: str,
        action: Mapping[str, Any],
        provider_id: str,
    ) -> None:
        product_result_raw = action.get("product_result")
        product_result = (
            dict(product_result_raw)
            if isinstance(product_result_raw, Mapping)
            else {}
        )
        path = _text(product_result.get("blueprint_path"))
        if not path:
            raise GameplayTrialWorkbenchError(
                f"Canvas {kind} authoring returned no blueprint_path"
            )
        inspection = _inspect_observation_with_resident_reentry(path)
        if inspection.get("observer_attached") is not True:
            raise GameplayTrialWorkbenchError(
                f"Canvas {kind} authoring did not retain ObserverProfile resource parity"
            )
        configured = controller.configure_observation(
            source_blueprint_path=path,
            mode="ON_DEMAND",
        )
        observation_path.setText(path)
        state["selected_capture_provider"] = provider_id
        state["observation_blueprint_inspection"] = dict(inspection)
        state["last_canvas_authoring"] = dict(action)
        state["guided_required_measurement_key"] = ""

        project_adoption: dict[str, Any] = {}
        if koyori_project_manifest_path is not None:
            adoption = adopt_observation_blueprint(
                koyori_project_manifest_path,
                path,
                replace_selection=True,
            )
            project_adoption = adoption.to_dict()
            _reload_project_context_defaults_from_disk()

        _set_observation_graph_status(inspection)

        # Reconfiguring observation is a product identity boundary.  The old
        # frozen frame may remain visible for human context, but it is retired
        # from authoring admission immediately and must never be reused.
        live_frame_refs["frozen"] = None
        live_canvas.clear_interaction()
        state["live_canvas_interaction"] = {}
        canvas_interaction_output.clear()
        _refresh_canvas_authoring_controls()

        scene_output.setPlainText(
            _pretty(
                {
                    "canvas_authoring": dict(action),
                    "observation_graph": inspection,
                    "configured_observation": configured,
                    "project_observation_adoption": project_adoption,
                    "next": "Resume Live → manually Freeze a fresh frame before another Canvas authoring action.",
                }
            )
        )
        io_diagnostics_output.setPlainText(
            _pretty(
                {
                    "schema": "gameplay_canvas_authoring_ui_result_a09_v0_1",
                    "kind": kind,
                    "provider_id": provider_id,
                    "blueprint_path": path,
                    "observer_type": _text(product_result.get("observer_type")),
                    "explicit_human_commit": True,
                    "project_observation_adoption": project_adoption,
                    "frozen_selection_retired_after_commit": True,
                    "authority": {
                        "canvas_writer": False,
                        "capture": False,
                        "runner": False,
                        "runtime_plan": False,
                        "input": False,
                    },
                }
            )
        )
        diagnostics_tabs.setCurrentWidget(io_diagnostics_output)
        live_canvas_status.setText(
            ("已保存数值条测量蓝图。" if kind == "Meter" else "已保存图像模板蓝图。")
            + (
                "已设为当前项目的观察配置。"
                if project_adoption
                else ""
            )
            + "旧选区已清除。请恢复实时画面，再手动冻结。"
        )
        refresh_product_facts()

    def _complete_canvas_meter_layer_authoring(
        *,
        action: Mapping[str, Any],
        provider_id: str,
    ) -> None:
        product_result_raw = action.get("product_result")
        product_result = (
            dict(product_result_raw)
            if isinstance(product_result_raw, Mapping)
            else {}
        )
        base_path = _text(product_result.get("base_observation_path"))
        layer_paths = [
            _text(item)
            for item in list(product_result.get("observation_layer_paths", []) or [])
            if _text(item)
        ]
        if not base_path:
            raise GameplayTrialWorkbenchError(
                "Canvas Meter layer authoring returned no base_observation_path"
            )
        if not layer_paths:
            raise GameplayTrialWorkbenchError(
                "Canvas Meter layer authoring returned no observation_layer_paths"
            )

        # The Base Observation remains the exact Project/Model authority.
        inspection = _inspect_observation_with_resident_reentry(base_path)
        if inspection.get("observer_attached") is not True:
            raise GameplayTrialWorkbenchError(
                "Canvas Meter layer Base Observation has no ObserverProfile"
            )
        configured = controller.configure_observation(
            source_blueprint_path=base_path,
            mode="ON_DEMAND",
            observation_layer_paths=layer_paths,
        )
        observation_path.setText(base_path)
        state["selected_capture_provider"] = provider_id
        state["observation_blueprint_inspection"] = dict(inspection)
        state["meter_observation"] = dict(product_result)
        state["last_canvas_authoring"] = dict(action)
        state["guided_required_measurement_key"] = ""
        state["observation"] = {}
        state["last_preflight"] = {}
        _refresh_project_layer_overlays(base_path)
        _refresh_layer_stack_ui(base_path)
        _set_observation_graph_status(inspection)

        # Effective perception changed, but the Base Saved Blueprint identity did
        # not. Retire the old frozen selection exactly as for any authoring commit.
        live_frame_refs["frozen"] = None
        live_canvas.clear_interaction()
        state["live_canvas_interaction"] = {}
        canvas_interaction_output.clear()
        _refresh_canvas_authoring_controls()

        scene_output.setPlainText(
            _pretty(
                {
                    "canvas_authoring": dict(action),
                    "base_observation_graph": inspection,
                    "configured_observation": configured,
                    "project_observation_layer_stack": {
                        "layer_key": _text(product_result.get("layer_key")),
                        "layer_revision": int(
                            product_result.get("layer_revision", 0) or 0
                        ),
                        "layer_path": _text(product_result.get("layer_path")),
                        "layer_paths": layer_paths,
                    },
                    "base_observation_replaced": False,
                    "runtime_model_admission_mutated": False,
                    "next": (
                        "Resume Live → fresh SceneState should include "
                        + _text(product_result.get("scene_path"))
                        + ".value"
                    ),
                }
            )
        )
        io_diagnostics_output.setPlainText(
            _pretty(
                {
                    "schema": "gameplay_canvas_meter_layer_ui_result_ol2_v0_1",
                    "kind": "Meter Layer",
                    "provider_id": provider_id,
                    "base_observation_path": base_path,
                    "base_observation_sha256": _text(
                        product_result.get("base_observation_sha256")
                    ),
                    "layer_key": _text(product_result.get("layer_key")),
                    "layer_revision": int(
                        product_result.get("layer_revision", 0) or 0
                    ),
                    "layer_path": _text(product_result.get("layer_path")),
                    "observer_type": _text(product_result.get("observer_type")),
                    "scene_path": _text(product_result.get("scene_path")),
                    "explicit_human_commit": True,
                    "base_blueprint_mutated": False,
                    "base_observation_cloned": False,
                    "runtime_model_admission_mutated": False,
                    "frozen_selection_retired_after_commit": True,
                    "authority": {
                        "canvas_writer": False,
                        "capture": False,
                        "runner": False,
                        "runtime_plan": False,
                        "input": False,
                    },
                }
            )
        )
        diagnostics_tabs.setCurrentWidget(io_diagnostics_output)
        live_canvas_status.setText(
            "已保存数值条图层："
            f"{_text(product_result.get('layer_key'))} · "
            f"第 {int(product_result.get('layer_revision', 0) or 0)} 版。"
            "基础观察配置、模型和加载权限保持不变。"
            "旧选区已清除，请恢复实时画面。"
        )
        refresh_product_facts()

    def _complete_canvas_template_layer_authoring(
        *,
        action: Mapping[str, Any],
        provider_id: str,
    ) -> None:
        product_result_raw = action.get("product_result")
        product_result = (
            dict(product_result_raw)
            if isinstance(product_result_raw, Mapping)
            else {}
        )
        base_path = _text(product_result.get("base_observation_path"))
        layer_paths = [
            _text(item)
            for item in list(product_result.get("observation_layer_paths", []) or [])
            if _text(item)
        ]
        if not base_path:
            raise GameplayTrialWorkbenchError(
                "Canvas Template layer authoring returned no base_observation_path"
            )
        if not layer_paths:
            raise GameplayTrialWorkbenchError(
                "Canvas Template layer authoring returned no observation_layer_paths"
            )

        inspection = _inspect_observation_with_resident_reentry(base_path)
        if inspection.get("observer_attached") is not True:
            raise GameplayTrialWorkbenchError(
                "Canvas Template layer Base Observation has no ObserverProfile"
            )
        configured = controller.configure_observation(
            source_blueprint_path=base_path,
            mode="ON_DEMAND",
            observation_layer_paths=layer_paths,
        )
        observation_path.setText(base_path)
        state["selected_capture_provider"] = provider_id
        state["observation_blueprint_inspection"] = dict(inspection)
        state["last_canvas_authoring"] = dict(action)
        state["guided_required_template_key"] = ""
        state["observation"] = {}
        state["last_preflight"] = {}
        _refresh_project_layer_overlays(base_path)
        _refresh_layer_stack_ui(base_path)
        _set_observation_graph_status(inspection)

        live_frame_refs["frozen"] = None
        live_canvas.clear_interaction()
        state["live_canvas_interaction"] = {}
        canvas_interaction_output.clear()
        _refresh_canvas_authoring_controls()

        scene_output.setPlainText(
            _pretty(
                {
                    "canvas_authoring": dict(action),
                    "base_observation_graph": inspection,
                    "configured_observation": configured,
                    "project_observation_layer_stack": {
                        "layer_key": _text(product_result.get("layer_key")),
                        "layer_revision": int(
                            product_result.get("layer_revision", 0) or 0
                        ),
                        "layer_path": _text(product_result.get("layer_path")),
                        "layer_paths": layer_paths,
                    },
                    "base_observation_replaced": False,
                    "runtime_model_admission_mutated": False,
                    "next": (
                        "Resume Live → fresh SceneState entities may contain "
                        + _text(product_result.get("entity_id"))
                        + " from the Template layer."
                    ),
                }
            )
        )
        io_diagnostics_output.setPlainText(
            _pretty(
                {
                    "schema": "gameplay_canvas_template_layer_ui_result_ol3_v0_1",
                    "kind": "Template Layer",
                    "provider_id": provider_id,
                    "base_observation_path": base_path,
                    "base_observation_sha256": _text(
                        product_result.get("base_observation_sha256")
                    ),
                    "layer_key": _text(product_result.get("layer_key")),
                    "layer_revision": int(
                        product_result.get("layer_revision", 0) or 0
                    ),
                    "layer_path": _text(product_result.get("layer_path")),
                    "observer_type": _text(product_result.get("observer_type")),
                    "entity_role": _text(product_result.get("entity_role")),
                    "entity_id": _text(product_result.get("entity_id")),
                    "template_sha256": _text(product_result.get("template_sha256")),
                    "explicit_human_commit": True,
                    "base_blueprint_mutated": False,
                    "base_observation_cloned": False,
                    "runtime_model_admission_mutated": False,
                    "frozen_selection_retired_after_commit": True,
                    "authority": {
                        "canvas_writer": False,
                        "capture": False,
                        "runner": False,
                        "runtime_plan": False,
                        "input": False,
                    },
                }
            )
        )
        diagnostics_tabs.setCurrentWidget(io_diagnostics_output)
        live_canvas_status.setText(
            "已保存图像模板图层："
            f"{_text(product_result.get('layer_key'))} · "
            f"第 {int(product_result.get('layer_revision', 0) or 0)} 版。"
            "基础观察配置、模型和加载权限保持不变。"
            "旧选区已清除，请恢复实时画面。"
        )
        refresh_product_facts()

    def _report_canvas_authoring_error(label: str, exc: Exception) -> None:
        state["live_canvas_last_error"] = f"{type(exc).__name__}: {exc}"
        ingress_code = (
            exc.code
            if isinstance(exc, GameplayCanvasAuthoringIngressError)
            else ""
        )
        if "CONTROL_UNKNOWN_OPERATION" in str(exc):
            QMessageBox.warning(
                dialog,
                "需要重启后台服务",
                (
                    "当前后台服务尚不支持画面标定。\n\n"
                    "请重启后台服务，点击「恢复实时画面」，再手动冻结并重新选择区域。"
                    "旧选区不会自动重试。"
                ),
            )
        live_canvas_status.setText(
            f"画面标定未完成 · {exc}"
        )
        technical_details_output.setPlainText(
            _pretty(
                {
                    "operation": label,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "ingress_code": ingress_code,
                    "old_frozen_candidate_auto_retried": False,
                }
            )
        )

    def author_meter_from_frozen_region() -> None:
        try:
            _require_project_authoring_owner()
            frozen_frame = _manual_frozen_frame_or_raise()
            provider_id, current_source_path = _canvas_authoring_context()
            interaction = dict(state.get("live_canvas_interaction") or {})

            editor = QDialog(dialog)
            editor.setWindowTitle("标定数值条")
            editor.resize(560, 360)
            form = QFormLayout(editor)
            guided_measurement_key = _text(
                state.get("guided_required_measurement_key")
            )
            measurement_key_edit = QLineEdit(
                guided_measurement_key or "canvas_meter_coverage",
                editor,
            )
            measurement_key_edit.setReadOnly(bool(guided_measurement_key))
            r_edit = QSpinBox(editor)
            g_edit = QSpinBox(editor)
            b_edit = QSpinBox(editor)
            for channel in (r_edit, g_edit, b_edit):
                channel.setRange(0, 255)
                channel.setValue(32)
            tolerance_edit = QSpinBox(editor)
            tolerance_edit.setRange(0, 255)
            tolerance_edit.setValue(12)
            rgb_row = QHBoxLayout()
            for label_text, field in (
                ("R", r_edit),
                ("G", g_edit),
                ("B", b_edit),
                ("±", tolerance_edit),
            ):
                rgb_row.addWidget(QLabel(label_text, editor))
                rgb_row.addWidget(field)
            frozen_rect = QLabel(
                "冻结画面选区："
                + str(list(interaction.get("frame_local_rect", []) or [])),
                editor,
            )
            frozen_rect.setWordWrap(True)
            pixel_x = QSpinBox(editor)
            pixel_y = QSpinBox(editor)
            pixel_x.setRange(0, int(frozen_frame.width) - 1)
            pixel_y.setRange(0, int(frozen_frame.height) - 1)
            rect = list(interaction.get("frame_local_rect", []) or [])
            if len(rect) == 4:
                pixel_x.setValue(int(rect[0] + rect[2] / 2))
                pixel_y.setValue(int(rect[1] + rect[3] / 2))
            sample_color = QPushButton("读取冻结帧像素色", editor)
            def read_pixel_color() -> None:
                try:
                    rgb = frozen_meter_pixel_rgb(frozen_frame, pixel_x.value(), pixel_y.value())
                    for channel, value in zip((r_edit, g_edit, b_edit), rgb):
                        channel.setValue(value)
                except Exception as exc:
                    fail("读取冻结点颜色", exc)
            sample_color.clicked.connect(read_pixel_color)
            pixel_row = QHBoxLayout()
            pixel_row.addWidget(QLabel("X", editor))
            pixel_row.addWidget(pixel_x)
            pixel_row.addWidget(QLabel("Y", editor))
            pixel_row.addWidget(pixel_y)
            pixel_row.addWidget(sample_color)
            hint = QLabel(
                (
                    "测量名称已从当前目标带入。"
                    if guided_measurement_key
                    else ""
                )
                + "选区来自手动冻结的画面，保存时会重新核对来源和权限。"
                "只框选数值条内部，避开边框和文字。请核对填充色或空白色，并用不同状态校准方向。"
                "读数为零也可能是空槽，请单独选择判断数值条是否可见的条件。",
                editor,
            )
            hint.setWordWrap(True)
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok
                | QDialogButtonBox.StandardButton.Cancel,
                editor,
            )
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
                (
                    "保存数值条图层并应用"
                    if koyori_project_manifest_path is not None
                    else "创建并应用到按需观察"
                )
            )
            buttons.accepted.connect(editor.accept)
            buttons.rejected.connect(editor.reject)
            measurement_key_edit.setToolTip("测量结果字段：measurements.<测量名称>.value")
            form.addRow("测量名称", measurement_key_edit)
            form.addRow("目标颜色与容差", rgb_row)
            form.addRow(frozen_rect)
            form.addRow("冻结帧取色", pixel_row)
            form.addRow(hint)
            form.addRow(buttons)
            if editor.exec() != QDialog.DialogCode.Accepted:
                return

            _require_project_authoring_owner()
            meter_kwargs = {
                "view_state": _text(state.get("live_canvas_view_state")),
                "automatic_freeze": bool(state.get("live_canvas_auto_frozen", False)),
                "interaction": interaction,
                "frozen_visual_projection": dict(frozen_frame.projection or {}),
                "human_confirmed": True,
                "provider_id": provider_id,
                "measurement_key": measurement_key_edit.text().strip(),
                "target_rgb": [r_edit.value(), g_edit.value(), b_edit.value()],
                "tolerance": tolerance_edit.value(),
                "source_blueprint_path": current_source_path,
            }
            if koyori_project_manifest_path is not None:
                _require_layer_stack_idle()
                action = commit_frozen_region_meter_layer_authoring(
                    controller,
                    **meter_kwargs,
                )
                _complete_canvas_meter_layer_authoring(
                    action=action,
                    provider_id=provider_id,
                )
            else:
                action = commit_frozen_region_meter_authoring(
                    controller,
                    **meter_kwargs,
                )
                _complete_canvas_observation_authoring(
                    kind="Meter",
                    action=action,
                    provider_id=provider_id,
                )
        except Exception as exc:
            _report_canvas_authoring_error("Canvas Meter authoring", exc)

    def author_template_from_frozen_region() -> None:
        try:
            _require_project_authoring_owner()
            frozen_frame = _manual_frozen_frame_or_raise()
            provider_id, current_source_path = _canvas_authoring_context()
            interaction = dict(state.get("live_canvas_interaction") or {})

            editor = QDialog(dialog)
            editor.setWindowTitle("标定图像模板")
            editor.resize(560, 360)
            form = QFormLayout(editor)
            guided_template_key = _text(
                state.get("guided_required_template_key")
            )
            template_key_edit = QLineEdit(
                guided_template_key or "canvas_patch_template",
                editor,
            )
            template_key_edit.setReadOnly(bool(guided_template_key))
            similarity_edit = QSpinBox(editor)
            similarity_edit.setRange(50, 100)
            similarity_edit.setValue(98)
            similarity_edit.setSuffix("%")
            anchor_tolerance_edit = QSpinBox(editor)
            anchor_tolerance_edit.setRange(0, 255)
            anchor_tolerance_edit.setValue(24)
            frozen_rect = QLabel(
                "冻结画面选区："
                + str(list(interaction.get("frame_local_rect", []) or []))
                + " · 上限 64 × 64 像素",
                editor,
            )
            frozen_rect.setWordWrap(True)
            hint = QLabel(
                (
                    "模板名称已从当前图层带入，提交后会更新该图层版本。"
                    if guided_template_key
                    else ""
                )
                + "只使用当前冻结画面中的选区，不会重新截图。",
                editor,
            )
            hint.setWordWrap(True)
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok
                | QDialogButtonBox.StandardButton.Cancel,
                editor,
            )
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
                (
                    "保存模板图层并应用"
                    if koyori_project_manifest_path is not None
                    else "创建并应用到按需观察"
                )
            )
            buttons.accepted.connect(editor.accept)
            buttons.rejected.connect(editor.reject)
            form.addRow("模板名称", template_key_edit)
            form.addRow("最低相似度", similarity_edit)
            form.addRow("锚点容差", anchor_tolerance_edit)
            form.addRow(frozen_rect)
            form.addRow(hint)
            form.addRow(buttons)
            if editor.exec() != QDialog.DialogCode.Accepted:
                return

            _require_project_authoring_owner()
            template_kwargs = {
                "view_state": _text(state.get("live_canvas_view_state")),
                "automatic_freeze": bool(state.get("live_canvas_auto_frozen", False)),
                "interaction": interaction,
                "frozen_visual_projection": dict(frozen_frame.projection or {}),
                "frame_buffer": frozen_frame.buffer,
                "frame_width": int(frozen_frame.width),
                "frame_height": int(frozen_frame.height),
                "frame_stride": int(frozen_frame.stride),
                "pixel_format": str(frozen_frame.pixel_format),
                "human_confirmed": True,
                "provider_id": provider_id,
                "template_key": template_key_edit.text().strip(),
                "minimum_similarity": similarity_edit.value() / 100.0,
                "anchor_tolerance": anchor_tolerance_edit.value(),
                "source_blueprint_path": current_source_path,
            }
            if koyori_project_manifest_path is not None:
                _require_layer_stack_idle()
                action = commit_frozen_region_patch_template_layer_authoring(
                    controller,
                    **template_kwargs,
                )
                _complete_canvas_template_layer_authoring(
                    action=action,
                    provider_id=provider_id,
                )
            else:
                action = commit_frozen_region_patch_template_authoring(
                    controller,
                    **template_kwargs,
                )
                _complete_canvas_observation_authoring(
                    kind="Template",
                    action=action,
                    provider_id=provider_id,
                )
        except Exception as exc:
            _report_canvas_authoring_error("Canvas Template authoring", exc)

    def author_dynamic_target_from_frozen_detection() -> None:
        try:
            frozen_frame = _manual_frozen_frame_or_raise()
            interaction = dict(state.get("live_canvas_interaction") or {})
            if (
                interaction.get("kind") != INTERACTION_ACCEPTED_DETECTION
                or interaction.get("ok") is not True
            ):
                raise GameplayTrialWorkbenchError(
                    "请在手动冻结的画面上选择当前有效的识别框。"
                )
            evidence_id = _text(interaction.get("evidence_id"))
            if not evidence_id:
                raise GameplayTrialWorkbenchError(
                    "选中的识别框缺少证据编号。"
                )
            overlay_snapshot = (
                dict(state.get("live_canvas_overlay") or {})
                if isinstance(state.get("live_canvas_overlay"), Mapping)
                else {}
            )
            source_blueprint_path = observation_path.text().strip()
            if not source_blueprint_path:
                raise GameplayTrialWorkbenchError(
                    "请先选择或制作观察蓝图，再标定动态目标。"
                )

            label = (
                _text(interaction.get("class_label"))
                or _text(interaction.get("entity_id"))
                or evidence_id
            )
            answer = QMessageBox.question(
                dialog,
                "制作动态目标",
                (
                    f"将当前识别框中的「{label}」设为动态目标吗？\n\n"
                    "保存前将重新核对冻结画面和识别结果。蓝图只记录目标身份，"
                    "运行时会重新定位，不会沿用当前的框或坐标。"
                    "本次操作不添加输入动作，也不会点击目标。"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

            action = commit_frozen_detection_dynamic_target_authoring(
                controller,
                view_state=_text(state.get("live_canvas_view_state")),
                automatic_freeze=bool(state.get("live_canvas_auto_frozen", False)),
                evidence_id=evidence_id,
                overlay_snapshot=overlay_snapshot,
                frozen_visual_projection=dict(frozen_frame.projection or {}),
                human_confirmed=True,
                source_blueprint_path=source_blueprint_path,
            )
            state["last_canvas_target_intent"] = {
                "intent": dict(action.get("intent") or {}),
                "product_result": dict(action.get("product_result") or {}),
            }
            state["last_canvas_authoring"] = dict(action)

            live_frame_refs["frozen"] = None
            live_canvas.clear_interaction()
            state["live_canvas_interaction"] = {}
            canvas_interaction_output.clear()
            _refresh_canvas_authoring_controls()

            product_result = dict(action.get("product_result") or {})
            intent = dict(action.get("intent") or {})
            authored_path = _text(product_result.get("blueprint_path"))
            scene_output.setPlainText(
                _pretty(
                    {
                        "dynamic_action_target_intent": intent,
                        "dynamic_target_graph": product_result,
                        "selected_evidence_id": evidence_id,
                        "static_bbox_persisted": False,
                        "static_point_persisted": False,
                        "input_node_added": bool(product_result.get("input_node_added", False)),
                        "observation_layer_composition": dict(
                            product_result.get("observation_layer_composition") or {}
                        ),
                        "next": (
                            "The authored target graph resolves fresh SceneState.entities at runtime. "
                            "It may be wired into a later gameplay action without reusing this frozen bbox."
                        ),
                    }
                )
            )
            io_diagnostics_output.setPlainText(_pretty(action))
            diagnostics_tabs.setCurrentWidget(io_diagnostics_output)
            composed_layers = int(
                dict(product_result.get("observation_layer_composition") or {}).get(
                    "layer_count", 0
                )
                or 0
            )
            live_canvas_status.setText(
                "已生成动态目标蓝图"
                + (f"：{Path(authored_path).name}" if authored_path else "")
                + (
                    f"。已使用基础观察配置和 {composed_layers} 个项目图层。"
                    if composed_layers
                    else "。已使用当前观察蓝图。"
                )
                + "旧选区已清除，未保存当前框或点击坐标。"
            )
        except Exception as exc:
            _report_canvas_authoring_error("Canvas Dynamic Target authoring", exc)

    def add_wrong_detection_hard_sample() -> None:
        try:
            frozen_frame = _manual_frozen_frame_or_raise()
            interaction = dict(state.get("live_canvas_interaction") or {})
            if (
                interaction.get("kind") != INTERACTION_ACCEPTED_DETECTION
                or interaction.get("ok") is not True
            ):
                raise GameplayTrialWorkbenchError(
                    "请在手动冻结的画面上选择当前有效的识别框。"
                )
            if not context_training_dataset_path:
                raise GameplayTrialWorkbenchError(
                    "请先在「训练与模型」为当前项目选择训练数据集。"
                )
            evidence_id = _text(interaction.get("evidence_id"))
            if not evidence_id:
                raise GameplayTrialWorkbenchError(
                    "选中的识别框缺少证据编号。"
                )
            overlay_snapshot = (
                dict(state.get("live_canvas_overlay") or {})
                if isinstance(state.get("live_canvas_overlay"), Mapping)
                else {}
            )
            label = (
                _text(interaction.get("class_label"))
                or _text(interaction.get("entity_id"))
                or evidence_id
            )
            answer = QMessageBox.question(
                dialog,
                "加入困难样本",
                (
                    f"把「{label}」标为误识别，加入待复核的困难样本吗？\n\n"
                    "将把当前冻结画面复制到本项目的训练数据集，并增加一条待复核记录。"
                    "不会重新截图、另建数据集或将识别框当成正确标注。"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

            action = commit_frozen_detection_hard_sample_handoff(
                controller,
                view_state=_text(state.get("live_canvas_view_state")),
                automatic_freeze=bool(state.get("live_canvas_auto_frozen", False)),
                evidence_id=evidence_id,
                overlay_snapshot=overlay_snapshot,
                frozen_visual_projection=dict(frozen_frame.projection or {}),
                frame_buffer=frozen_frame.buffer,
                frame_width=int(frozen_frame.width),
                frame_height=int(frozen_frame.height),
                frame_stride=int(frozen_frame.stride),
                pixel_format=str(frozen_frame.pixel_format),
                human_confirmed=True,
                reason="wrong_detection",
            )
            state["last_canvas_authoring"] = dict(action)

            live_frame_refs["frozen"] = None
            live_canvas.clear_interaction()
            state["live_canvas_interaction"] = {}
            canvas_interaction_output.clear()
            _refresh_canvas_authoring_controls()

            product_result = dict(action.get("product_result") or {})
            scene_output.setPlainText(
                _pretty(
                    {
                        "hard_sample_handoff": product_result,
                        "selected_evidence_id": evidence_id,
                        "ground_truth_annotation_authored": False,
                        "next": (
                            "Open Replay Review for the same Project Training Dataset to correct/"
                            "confirm the frame, then retrain/review through the existing dataset pipeline."
                        ),
                    }
                )
            )
            io_diagnostics_output.setPlainText(_pretty(action))
            diagnostics_tabs.setCurrentWidget(io_diagnostics_output)
            live_canvas_status.setText(
                "已加入当前项目的困难样本。请到「训练与模型」打开回放复查工作台核对标注。"
            )
        except Exception as exc:
            _report_canvas_authoring_error("Canvas Hard Sample handoff", exc)

    @observe_background_work('gameplay_trial_workbench.open_gameplay_trial_workbench.poll_live_canvas', counter='')
    def poll_live_canvas() -> None:
        if state["gameplay_view_mode"] != "LIVE":
            return
        try:
            target = _read_live_window_target("gameplay.poll")
            _sync_visual_context(target)
            frame = live_client.poll_latest(window_target=target)
            after_target = _read_live_window_target("gameplay.poll")
            if window_target_visual_identity(after_target) != window_target_visual_identity(target):
                _sync_visual_context(after_target)
                return
            if not frame.updated and frame.reason != "LIVE_CANVAS_UNCHANGED":
                video_wait = (isinstance(recording_state["job"], AuthoritativeVideoRecording)
                    and (frame.transient_read or frame.reason == "LIVE_CANVAS_STALE_FRAME"))
                # Video's own consumer enforces exact lineage, Owner health and
                # the bounded no-progress deadline. A UI read race is not an
                # independent terminal decision. Still revoke visual references.
                if not video_wait: abort_recording(frame.reason)
                live_frame_refs["latest"] = live_frame_refs["frozen"] = None
                live_canvas.clear_frame("当前窗口画面尚不可用；请按左侧指南处理。旧画面不会复用。")
                live_freeze_button.setEnabled(False)
                state["live_canvas_interaction"] = {}
                _refresh_canvas_authoring_controls()
                state["live_canvas_last_error"] = frame.reason
                observation_status = state.get("guided_progression", {}).get("observation_status", {})
                blocking_reason = _text(observation_status.get("primary_reason")) if isinstance(observation_status, Mapping) else ""
                live_canvas_status.setText("实时画面：等待下一次新鲜画面；连续录像保持有界检查。"
                    if video_wait else "实时画面暂不可用。" + (blocking_reason or "请查看左侧当前观察说明。"))
                live_canvas_status.setToolTip(frame.reason)
                _set_plain_text_preserving_view(
                    visual_meta,
                    _pretty({"live_canvas": frame.metadata(), "client": live_client.snapshot()}),
                )
                return
            if frame.updated:
                if live_canvas.set_live_frame(frame):
                    if recording_state["job"] is not None:
                        recording_state["job"].offer(frame, target=after_target)
                    live_frame_refs["latest"] = frame
                    state["live_canvas_last_frame"] = frame.metadata()
                    state["live_canvas_last_error"] = ""
                    _apply_canvas_zoom()
                    if _text(state.get("live_canvas_view_state")) == "LIVE":
                        live_freeze_button.setEnabled(True)
                    base_status = f"实时画面 · {frame.width} × {frame.height} · 冻结后可标定区域和目标"
                    state["live_canvas_base_status"] = base_status
                    live_canvas_status.setText(base_status)
                    _set_plain_text_preserving_view(
                        visual_meta,
                        _pretty(
                            {
                                "live_canvas": frame.metadata(),
                                "projection": dict(frame.projection or {}),
                                "client": live_client.snapshot(),
                                "raw_pixels_in_json": False,
                                "image_file_transport": False,
                            }
                        ),
                    )
            elif frame.reason not in {
                "LIVE_CANVAS_UNCHANGED",
                "LIVE_CANVAS_NO_PROJECTION",
                "LIVE_CANVAS_NO_PIXEL_REF",
            }:
                state["live_canvas_last_error"] = frame.reason
                live_canvas_status.setText(
                    "画面暂不可用：" + str(frame.reason)
                )

            # SceneState may commit after the capture frame was already
            # published, so overlay metadata is normally polled independently.
            # HOLD/HIDE deliberately stop that metadata work; neither mode asks
            # perception to run or changes Koyori's canonical observation cadence.
            overlay_demand = _text(state.get("live_canvas_overlay_demand")) or "LIVE"
            if overlay_demand == "LIVE" and state["project_execution_admitted"]:
                overlay_snapshot = dict(
                    controller.authoritative_visual_overlay_snapshot() or {}
                )
                state["live_canvas_overlay"] = overlay_snapshot
                state["live_canvas_overlay_revision"] = int(
                    overlay_snapshot.get("scene_state_revision", 0) or 0
                )
                live_canvas.set_scene_overlay_snapshot(overlay_snapshot)
                overlay_raw = overlay_snapshot.get("overlay")
                overlay = (
                    dict(overlay_raw)
                    if isinstance(overlay_raw, Mapping)
                    else {}
                )
                overlay_count = int(overlay.get("overlay_count", 0) or 0)
                overlay_state = _text(overlay.get("state"))
                base_status = _text(state.get("live_canvas_base_status"))
                if bool(state.get("live_canvas_producer_stalled", False)):
                    # refresh_product_facts owns the stalled explanation. Do not
                    # overwrite it with an ordinary same-lineage STALE overlay
                    # label while the producer is known dead.
                    pass
                elif overlay_count > 0:
                    stale_note = " · 识别结果已过期" if overlay_state == "STALE" else ""
                    live_canvas_status.setText(
                        (base_status or "实时画面") + f" · {overlay_count} 个标记{stale_note}"
                    )
                elif base_status:
                    live_canvas_status.setText(base_status)
                temporal_text = live_canvas.temporal_summary_text()
                if temporal_text and not state.get("live_canvas_producer_stalled"):
                    live_canvas_status.setText(live_canvas_status.text() + "\n" + temporal_text)
            elif overlay_demand == "HIDE" or not state["project_execution_admitted"]:
                live_canvas.clear_scene_overlays()
                state["live_canvas_overlay"] = {}
                state["live_canvas_overlay_revision"] = 0
        except Exception as exc:
            abort_recording(f"Live 来源读取失败：{exc}")
            state["live_canvas_last_error"] = f"{type(exc).__name__}: {exc}"
            live_frame_refs["latest"] = live_frame_refs["frozen"] = None
            live_canvas.clear_frame("Live 来源读取失败，已撤销旧视觉引用。")
            live_freeze_button.setEnabled(False)
            state["live_canvas_interaction"] = {}
            _refresh_canvas_authoring_controls()
            live_timer.stop()
            live_start_button.setEnabled(True)
            live_stop_button.setEnabled(False)
            marker = "authoritative_visual_"
            if "CONTROL_UNKNOWN_OPERATION" in str(exc) and marker in str(exc):
                live_canvas_status.setText(
                    "后台服务版本过旧，请重启后台服务后点击「恢复实时画面」。"
                )
            else:
                live_canvas_status.setText(
                    f"读取画面失败：{type(exc).__name__}: {exc}"
                )

    def _same_observation_source(left: str, right: str) -> bool:
        if not _text(left) or not _text(right):
            return False
        try:
            return (
                Path(left).expanduser().resolve(strict=False)
                == Path(right).expanduser().resolve(strict=False)
            )
        except Exception:
            return _text(left) == _text(right)

    def _ensure_live_preview_cadence() -> dict[str, Any]:
        """Temporarily reuse the existing Resident LOW_FREQUENCY worker.

        The Canvas remains only a subscriber.  Qt owns no capture/inference timer
        and never creates a second producer.  If the human explicitly paused
        Resident perception through the product demand control, Live Preview
        respects that pause instead of silently resuming it.
        """

        snapshot = dict(controller.environment_snapshot() or {})
        demand = dict(controller.authoritative_visual_demand_snapshot() or {})
        state["visual_demand"] = demand
        if bool(demand.get("perception_pause_active", False)):
            return snapshot
        if bool(snapshot.get("active_task", False)):
            return snapshot

        source = _text(snapshot.get("source_blueprint_path"))
        if not source:
            return snapshot

        configured = _text(snapshot.get("configured_mode")).upper()
        interval = int(snapshot.get("low_frequency_interval_ms", 0) or 0)
        worker_alive = bool(snapshot.get("observation_thread_alive", False))
        desired_interval = int(state.get("live_preview_interval_ms", 1000) or 1000)
        needs_worker_rearm = bool(
            configured == "LOW_FREQUENCY" and not worker_alive
        )
        if (
            configured != "LOW_FREQUENCY"
            or interval != desired_interval
            or needs_worker_rearm
        ):
            if not bool(state.get("live_preview_cadence_owned", False)):
                state["live_preview_restore"] = {
                    "configured_mode": configured or "ON_DEMAND",
                    "source_blueprint_path": source,
                    "low_frequency_interval_ms": interval,
                }
            snapshot = dict(
                controller.configure_observation(
                    source_blueprint_path=source,
                    mode="LOW_FREQUENCY",
                    low_frequency_interval_ms=desired_interval,
                )
                or {}
            )
            state["live_preview_cadence_owned"] = True
        return snapshot

    def _restore_live_preview_cadence_if_owned() -> dict[str, Any]:
        """Restore only the temporary Resident cadence leased by this workbench."""

        if not bool(state.get("live_preview_cadence_owned", False)):
            return {}
        restore = (
            dict(state.get("live_preview_restore") or {})
            if isinstance(state.get("live_preview_restore"), Mapping)
            else {}
        )
        state["live_preview_cadence_owned"] = False
        state["live_preview_restore"] = {}
        source = _text(restore.get("source_blueprint_path"))
        mode = _text(restore.get("configured_mode")).upper() or "ON_DEMAND"
        interval = int(restore.get("low_frequency_interval_ms", 0) or 0)
        if not source:
            return {}
        current = dict(controller.environment_snapshot() or {})
        if not _same_observation_source(source, _text(current.get("source_blueprint_path"))):
            return {}
        kwargs: dict[str, Any] = {
            "source_blueprint_path": source,
            "mode": mode,
        }
        if interval > 0:
            kwargs["low_frequency_interval_ms"] = interval
        try:
            return dict(controller.configure_observation(**kwargs) or {})
        except Exception as exc:
            state["live_canvas_last_error"] = (
                f"preview_restore:{type(exc).__name__}: {exc}"
            )
            return {}

    def _guided_live_wait_diagnostic(measurement_key: str = "") -> None:
        """Explain a live-preview startup stall without driving capture itself."""

        if (
            _text(state.get("live_canvas_view_state")) != "LIVE"
            or live_frame_refs.get("latest") is not None
        ):
            return
        try:
            environment = dict(controller.environment_snapshot() or {})
            visual = dict(controller.authoritative_visual_snapshot() or {})
            demand = dict(controller.authoritative_visual_demand_snapshot() or {})
            data_plane = (
                dict(visual.get("data_plane") or {})
                if isinstance(visual.get("data_plane"), Mapping)
                else {}
            )
            last_result = (
                dict(visual.get("last_result") or {})
                if isinstance(visual.get("last_result"), Mapping)
                else {}
            )
            mode = _text(environment.get("configured_mode")).upper() or "-"
            effective = _text(environment.get("effective_mode")).upper() or "-"
            worker_alive = bool(environment.get("observation_thread_alive", False))
            count = int(environment.get("observation_count", 0) or 0)
            count_start = int(
                state.get("live_canvas_observation_count_at_start", count) or 0
            )
            count_delta = max(0, count - count_start)
            error = _text(environment.get("last_error"))

            subscribers = int(data_plane.get("subscriber_count", 0) or 0)
            publish_count = int(data_plane.get("publish_count", 0) or 0)
            rejected_count = int(data_plane.get("rejected_count", 0) or 0)
            plane_sequence = int(
                data_plane.get("publication_sequence", 0) or 0
            )
            publish_delta = max(
                0,
                publish_count
                - int(state.get("live_canvas_plane_publish_count_at_start", publish_count) or 0),
            )
            rejected_delta = max(
                0,
                rejected_count
                - int(state.get("live_canvas_plane_rejected_count_at_start", rejected_count) or 0),
            )
            plane_sequence_delta = max(
                0,
                plane_sequence
                - int(state.get("live_canvas_plane_sequence_at_start", plane_sequence) or 0),
            )
            active_visual_run = _text(visual.get("active_run_id"))
            host_active_run = _text(demand.get("active_run_id"))
            active_run_writer = bool(visual.get("active_run_writer_present", False))
            resident_writer = bool(visual.get("resident_writer_present", False))
            projection_sequence = int(
                visual.get("publication_sequence", 0) or 0
            )
            last_visual_reason = _text(last_result.get("reason"))

            if error:
                detail = f"Resident observation 报错：{error}"
            elif mode == "LOW_FREQUENCY" and not worker_alive:
                detail = (
                    "Resident LOW_FREQUENCY worker 未运行；"
                    f" effective={effective} observations+={count_delta}。"
                )
            elif active_run_writer:
                ownership = active_visual_run or "-"
                if not host_active_run:
                    detail = (
                        "Resident observation 可运行，但 authoritative visual 仍被已结束/失联的 "
                        f"canonical run writer 占用（run={ownership}）；"
                        "这是 visual authority handoff 未释放，不是 Canvas 或 Draw Region 问题。"
                    )
                else:
                    detail = (
                        "authoritative visual 当前仍由 canonical active run 占用"
                        f"（run={ownership}）；Resident frame 会按单 writer 规则被拒绝。"
                    )
            elif subscribers <= 0:
                detail = (
                    "Live Canvas 订阅未保留在 authoritative shared-frame plane；"
                    f" subscribers={subscribers} observations+={count_delta}。"
                )
            elif count_delta > 0 and publish_delta == 0 and rejected_delta > 0:
                detail = (
                    "Resident observation 正在推进，但 RGB frame 在 authoritative data plane 被拒绝；"
                    f" observations+={count_delta} rejected+={rejected_delta} "
                    f"resident_writer={'YES' if resident_writer else 'NO'} "
                    f"last={last_visual_reason or '-'}。"
                )
            elif count_delta > 0 and publish_delta == 0:
                detail = (
                    "Resident observation 正在推进，但没有 RGB frame 到达 authoritative data plane；"
                    f" observations+={count_delta} subscribers={subscribers}。"
                    "应继续检查 CaptureBackend frame publish，而不是增加 UI observe/capture loop。"
                )
            elif publish_delta > 0 or plane_sequence_delta > 0:
                detail = (
                    "authoritative shared-frame plane 已发布新 RGB frame，"
                    "但 Live Canvas consumer 尚未接受它；"
                    f" publish+={publish_delta} plane_seq+={plane_sequence_delta} "
                    f"projection_seq={projection_sequence} last={last_visual_reason or '-'}。"
                )
            else:
                detail = (
                    "Resident Live Preview 尚未发布 authoritative RGB frame；"
                    f" mode={mode} effective={effective} "
                    f"worker={'RUNNING' if worker_alive else 'STOPPED'} "
                    f"observations+={count_delta} subscribers={subscribers} "
                    f"publish+={publish_delta} rejected+={rejected_delta} "
                    f"last={last_visual_reason or '-'}。"
                )
            technical_details_output.setPlainText(detail)
            live_canvas_status.setText(
                (f"测量「{measurement_key}」" if measurement_key else "准备测量")
                + "正在等待首帧，无需继续重复点击。请核对窗口与观察配置，原因见高级工具中的「详情」。"
            )
        except Exception as exc:
            live_canvas_status.setText(
                "测量仍在等待首帧，读取实时画面状态失败。"
                f"{type(exc).__name__} · {exc}"
            )

    def start_live_canvas(*, prime_once: bool = False) -> None:
        if state["gameplay_view_mode"] != "LIVE":
            return
        try:
            target = _read_live_window_target("gameplay.start_live", always=True)
            _sync_visual_context(target)
            if not _live_target_ready(target):
                if state["live_canvas_view_state"] in {"LIVE", "FROZEN"}:
                    stop_live_canvas()
                live_start_button.setEnabled(False)
                live_freeze_button.setEnabled(False)
                live_stop_button.setEnabled(False)
                live_frame_refs["latest"] = live_frame_refs["frozen"] = None
                live_canvas.clear_frame(_target_recovery_message(target))
                live_canvas_status.setText("窗口未就绪，请核对左侧窗口绑定。")
                return

            live_frame_refs["frozen"] = None
            live_frame_refs["latest"] = None
            live_canvas.clear_interaction()
            state["live_canvas_interaction"] = {}
            canvas_interaction_output.clear()
            subscription = dict(live_client.start() or {})
            subscription_plane = (
                dict(subscription.get("subscription") or {})
                if isinstance(subscription.get("subscription"), Mapping)
                else {}
            )
            state["live_canvas_plane_publish_count_at_start"] = int(
                subscription_plane.get("publish_count", 0) or 0
            )
            state["live_canvas_plane_rejected_count_at_start"] = int(
                subscription_plane.get("rejected_count", 0) or 0
            )
            state["live_canvas_plane_sequence_at_start"] = int(
                subscription_plane.get("publication_sequence", 0) or 0
            )
            state["live_canvas_view_state"] = "LIVE"
            state["live_canvas_auto_frozen"] = False
            state["live_canvas_hidden_ticks"] = 0
            state["live_canvas_producer_stalled"] = False
            if state["project_resource_admitted"] and state["project_execution_admitted"]:
                _refresh_project_layer_overlays()
            set_canvas_tool()

            # One explicit human Resume/Prepare action may prime the already
            # configured ON_DEMAND Resident observation exactly once before
            # leasing LOW_FREQUENCY preview cadence.  This is not a UI capture
            # loop, not a second producer, and not a scheduler: it reuses the
            # same Resident observation authority that the old L10 path proved
            # in real gameplay.
            prime_result: dict[str, Any] = {}
            if prime_once:
                try:
                    before = dict(controller.environment_snapshot() or {})
                    state["live_canvas_observation_count_at_start"] = int(
                        before.get("observation_count", 0) or 0
                    )
                    demand = dict(
                        controller.authoritative_visual_demand_snapshot() or {}
                    )
                    source = _text(before.get("source_blueprint_path"))
                    can_prime = bool(
                        not bool(demand.get("perception_pause_active", False))
                        and not bool(before.get("active_task", False))
                        and _text(before.get("configured_mode")).upper() == "ON_DEMAND"
                        and source
                    )
                    if can_prime:
                        _read_live_window_target("gameplay.observation.once.before", always=True)
                        try:
                            prime_result = dict(controller.observe_once() or {})
                        finally:
                            _sync_visual_context(_read_live_window_target("gameplay.observation.once.after", always=True))
                        state["observation"] = dict(prime_result)
                        poll_live_canvas()
                except Exception as exc:
                    state["live_canvas_last_error"] = (
                        f"preview_prime:{type(exc).__name__}: {exc}"
                    )

            preview_environment = _ensure_live_preview_cadence()
            _display_observation_error(preview_environment)
            target = _read_live_window_target("gameplay.observation.preview.after", always=True)
            _sync_visual_context(target)
            if not _live_target_ready(target):
                stop_live_canvas()
                live_canvas_status.setText("窗口未就绪，请核对左侧窗口绑定。")
                return
            preview_worker_alive = bool(
                preview_environment.get("observation_thread_alive", False)
            )
            preview_mode = _text(
                preview_environment.get("configured_mode")
            ).upper()
            producer_stalled = bool(
                preview_mode == "LOW_FREQUENCY"
                and not preview_worker_alive
                and not bool(preview_environment.get("active_task", False))
            )
            state["live_canvas_producer_stalled"] = producer_stalled
            _refresh_canvas_authoring_controls()
            live_start_button.setEnabled(bool(producer_stalled))
            frame_ready = (
                live_frame_refs.get("latest") is not None
                and getattr(live_frame_refs.get("latest"), "buffer", None) is not None
            )
            # Freeze authoring is admitted only after this subscription has
            # actually received one authoritative RGB frame reference.
            live_freeze_button.setEnabled(bool(frame_ready and not producer_stalled))
            live_stop_button.setEnabled(True)
            preview_interval = int(
                preview_environment.get("low_frequency_interval_ms", 0) or 0
            )
            live_canvas_status.setText(
                "画面更新已停止，请点击「恢复实时画面」。"
                if producer_stalled else
                f"实时画面已连接，更新间隔 {preview_interval} 毫秒。"
                if preview_mode == "LOW_FREQUENCY" else "实时画面已连接，等待新画面。"
            )
            live_timer.start()
            poll_live_canvas()
        except Exception as exc:
            state["live_canvas_last_error"] = f"{type(exc).__name__}: {exc}"
            live_start_button.setEnabled(True)
            live_stop_button.setEnabled(False)
            if "CONTROL_UNKNOWN_OPERATION" in str(exc):
                live_canvas_status.setText(
                    "请重启后台服务，再恢复实时画面。"
                )
            else:
                live_canvas_status.setText(
                    f"连接画面失败：{type(exc).__name__}: {exc}"
                )

    def freeze_live_canvas(*, automatic: bool = False) -> None:
        """Hold the last rendered frame/overlays and remove pixel demand.

        Freeze is consumer-side only. It unsubscribes this Canvas from A0.3 so
        future producer frames incur no pixel copy for this consumer, while the
        QWidget keeps the already-owned last bytearray/frame visible.
        """

        if state["gameplay_view_mode"] != "LIVE":
            return
        abort_recording("Live 冻结；未保存片段已中止")
        if not automatic:
            # Revalidate the actual target and age even when a previously
            # rendered frame still exists; Freeze cannot pin a stale reference.
            poll_live_canvas()
            # Close the UI race where a retained QImage was visible but the
            # current subscription had not yet received an authoring-capable
            # shared-memory frame reference.  A manual Freeze must fail open
            # back to LIVE instead of entering a dead FROZEN state whose region
            # can be drawn but whose Author buttons can never enable.
            if live_frame_refs.get("latest") is None:
                poll_live_canvas()
            candidate = live_frame_refs.get("latest")
            if candidate is None or getattr(candidate, "buffer", None) is None:
                state["live_canvas_view_state"] = "LIVE"
                state["live_canvas_auto_frozen"] = False
                live_start_button.setEnabled(False)
                live_freeze_button.setEnabled(False)
                live_stop_button.setEnabled(True)
                if not live_timer.isActive():
                    live_timer.start()
                live_canvas_status.setText(
                    "尚未收到可用于标定的新画面，请等「冻结画面」亮起后再点击。"
                )
                _refresh_canvas_authoring_controls()
                return

        live_timer.stop()
        # Stop polling before retaining the reusable bytearray so it cannot be
        # rewritten under a frozen authoring candidate.  Automatic visibility
        # freeze deliberately receives no authoring-capable frame reference.
        live_frame_refs["frozen"] = (
            None if automatic else live_frame_refs.get("latest")
        )
        live_frame_refs["latest"] = None
        live_canvas.clear_interaction()
        state["live_canvas_interaction"] = {}
        canvas_interaction_output.clear()
        try:
            live_client.stop()
        except Exception as exc:
            state["live_canvas_last_error"] = f"{type(exc).__name__}: {exc}"
        state["live_canvas_view_state"] = "FROZEN"
        state["live_canvas_auto_frozen"] = bool(automatic)
        # The selected freeze-first tool was deliberately disarmed while LIVE.
        # Manual Freeze is the admission boundary; reactivate the same selected
        # tool now so the next human drag/click is bound to this exact frame.
        if not automatic:
            left_tabs.setCurrentIndex(left_tools_tab_index)
        set_canvas_tool()
        _refresh_canvas_authoring_controls()
        live_start_button.setEnabled(True)
        live_freeze_button.setEnabled(False)
        live_stop_button.setEnabled(True)
        live_canvas_status.setText(
            "窗口隐藏时已自动冻结，仅供查看。后台感知未暂停。"
            if automatic else "画面已冻结。请在左侧框选区域或点选识别框。后台感知未暂停。"
        )

    def stop_live_canvas() -> None:
        abort_recording("Live 已停止；未保存片段已中止")
        live_timer.stop()
        try:
            live_client.stop()
        except Exception as exc:
            state["live_canvas_last_error"] = f"{type(exc).__name__}: {exc}"
        state["live_canvas_view_state"] = "STOPPED"
        state["live_canvas_auto_frozen"] = False
        _restore_live_preview_cadence_if_owned()
        state["live_canvas_hidden_ticks"] = 0
        live_frame_refs["latest"] = None
        live_frame_refs["frozen"] = None
        _refresh_canvas_authoring_controls()
        live_start_button.setEnabled(True)
        live_freeze_button.setEnabled(False)
        live_stop_button.setEnabled(False)
        live_canvas.clear_frame(
            "已停止显示实时画面。"
        )
        state["live_canvas_overlay"] = {}
        state["live_canvas_overlay_revision"] = 0
        state["live_canvas_base_status"] = ""
        live_canvas_status.setText(
            "点击「恢复实时画面」可重新查看当前窗口。"
        )

    def set_overlay_demand() -> None:
        mode = _text(overlay_demand_select.currentData()) or "LIVE"
        state["live_canvas_overlay_demand"] = mode
        if mode == "HIDE":
            live_canvas.clear_scene_overlays()
            demand_status.setText(
                "已隐藏识别框，后台感知保持不变。"
            )
        elif mode == "HOLD":
            demand_status.setText(
                "已保留当前识别框，后台感知保持不变。"
            )
        else:
            demand_status.setText(
                "识别框跟随最新场景状态更新，不会额外采集或识别。"
            )

    def pause_resident_perception() -> None:
        try:
            result = dict(
                controller.authoritative_visual_perception_pause() or {}
            )
            state["visual_demand"] = result
            accepted = bool(result.get("accepted", False))
            reason = _text(result.get("reason")) or "-"
            demand_status.setText(
                (
                    "Resident perception pause accepted · "
                    if accepted
                    else "Resident perception pause rejected · "
                )
                + reason
                + "。Canonical active run 永远不会被这个按钮暂停。"
            )
        except Exception as exc:
            demand_status.setText(
                f"Resident perception pause failed: {type(exc).__name__}: {exc}"
            )

    def resume_resident_perception() -> None:
        try:
            result = dict(
                controller.authoritative_visual_perception_resume() or {}
            )
            state["visual_demand"] = result
            accepted = bool(result.get("accepted", False))
            reason = _text(result.get("reason")) or "-"
            demand_status.setText(
                (
                    "Resident perception resume accepted · "
                    if accepted
                    else "Resident perception resume rejected · "
                )
                + reason
            )
        except Exception as exc:
            demand_status.setText(
                f"Resident perception resume failed: {type(exc).__name__}: {exc}"
            )

    def monitor_visual_visibility_demand() -> None:
        """Auto-freeze only presentation demand after ~1s hidden/minimized.

        This local timer never asks Resident to pause perception. When the dialog
        becomes visible again, only an automatically frozen view auto-resumes;
        manual Freeze stays frozen.
        """

        if state["gameplay_view_mode"] != "LIVE":
            return
        visible = bool(dialog.isVisible() and not dialog.isMinimized())
        view_state = _text(state.get("live_canvas_view_state")) or "STOPPED"
        if not visible and view_state == "LIVE":
            ticks = int(state.get("live_canvas_hidden_ticks", 0) or 0) + 1
            state["live_canvas_hidden_ticks"] = ticks
            if ticks >= 2:
                freeze_live_canvas(automatic=True)
            return
        if visible:
            state["live_canvas_hidden_ticks"] = 0
            if (
                view_state == "FROZEN"
                and bool(state.get("live_canvas_auto_frozen", False))
            ):
                start_live_canvas()

    def cleanup_live_canvas(*_args: Any) -> None:
        recording_state["closed"] = True
        abort_recording("Gameplay 已关闭；未保存片段已中止")
        replay_view.set_active(False)
        poller.stop()
        live_timer.stop()
        visibility_timer.stop()
        canvas_layout_timer.stop()
        live_frame_refs["latest"] = None
        live_frame_refs["frozen"] = None
        try:
            live_client.stop()
        except Exception:
            pass
        _restore_live_preview_cadence_if_owned()

    live_timer.timeout.connect(poll_live_canvas)
    visibility_timer.timeout.connect(monitor_visual_visibility_demand)

    def configure_observation() -> None:
        try:
            _require_project_authoring_owner()
            _require_declared_project_target()
            path = _text(observation_path.text())
            if not path:
                raise GameplayTrialWorkbenchError("Observation Blueprint path is required")
            inspection = _inspect_observation_with_resident_reentry(path)
            state["observation_blueprint_inspection"] = dict(inspection)
            _set_observation_graph_status(inspection)
            provider_id = _text(inspection.get("provider_id"))
            if provider_id:
                state["selected_capture_provider"] = provider_id
            layer_stack = _project_observation_layer_stack_for(path)
            result = controller.configure_observation(
                source_blueprint_path=path,
                mode="ON_DEMAND",
                observation_layer_paths=list(
                    layer_stack.get("layer_paths", []) or []
                ),
            )
            state["observation"] = {}
            state["last_preflight"] = {}
            _refresh_project_layer_overlays(path)
            _refresh_layer_stack_ui(path)
            scene_output.setPlainText(
                _pretty(
                    {
                        "observation_graph": inspection,
                        "project_observation_layer_stack": layer_stack,
                        "configured_observation": result,
                    }
                )
            )
            if _text(state.get("live_canvas_view_state")) == "LIVE":
                _ensure_live_preview_cadence()
            refresh_product_facts()
        except Exception as exc:
            fail("Configure Observation", exc)

    def start_trial() -> None:
        if state["gameplay_view_mode"] != "LIVE":
            return
        try:
            request, preflight = run_assembly_preflight()
            if not bool(preflight.get("ready", False)):
                raise GameplayTrialWorkbenchError(
                    "Gameplay assembly preflight failed; inspect the Preflight panel"
                )
            result = controller.start_practice_session(request=request)
            session = result.get("session") if isinstance(result, Mapping) else {}
            if isinstance(session, Mapping):
                state["session_id"] = _text(session.get("session_id"))
                if state["session_id"]:
                    state["execution_context_retired"] = False
            _set_plain_text_preserving_view(decision_output, _pretty(result))
            QTimer.singleShot(150, refresh_safe)
        except Exception as exc:
            fail("Start Real Gameplay Trial", exc)

    def evaluate_vertical_slice() -> dict[str, Any]:
        session = controller.practice_session_status()
        session_id = _text(session.get("session_id"))
        if not session_id:
            raise GameplayTrialWorkbenchError("No AP1 session is available")
        query = controller.query_practice_episodes(
            session_id=session_id,
            limit=1000,
        )
        records_raw = query.get("records") if isinstance(query, Mapping) else []
        records = [
            dict(item)
            for item in list(records_raw or [])
            if isinstance(item, Mapping)
        ]
        evidence = project_real_game_vertical_slice_evidence(
            session=session,
            episodes=records,
        )
        state["vertical_slice_evidence"] = evidence
        _set_plain_text_preserving_view(vertical_slice_output, _pretty(evidence))
        return evidence

    def evaluate_vertical_slice_safe() -> None:
        try:
            evaluate_vertical_slice()
        except Exception as exc:
            _set_plain_text_preserving_view(vertical_slice_output, f"{type(exc).__name__}: {exc}")

    def current_controllable_session_id() -> str:
        facts = dict(state.get("facts", {}) or {})
        session = (
            dict(facts.get("session") or {})
            if isinstance(facts.get("session"), Mapping)
            else {}
        )
        sid = _text(session.get("session_id"))
        session_state = _text(session.get("state")) or "IDLE"
        if (
            sid
            and not bool(session.get("terminal", False))
            and session_state in {"RUNNING", "PAUSED"}
        ):
            return sid
        return ""

    def command(label: str, method: Any) -> None:
        if label == "Resume" and state["gameplay_view_mode"] != "LIVE":
            return
        session_id = current_controllable_session_id()
        if not session_id:
            message = "当前没有运行中的任务。请完成左侧向导中的准备工作后再开始试跑。"
            outcome_summary_output.setPlainText(message)
            _refresh_session_control_states(
                dict(state.get("facts", {}).get("session", {}) or {})
                if isinstance(state.get("facts"), Mapping)
                else {}
            )
            return
        try:
            if label == "Resume":
                _require_project_execution_target()
                if state["execution_context_retired"]:
                    raise GameplayTrialWorkbenchError("GAMEPLAY_SESSION_CONTEXT_RETIRED: 旧会话不能沿用变更前的窗口或项目权限；请停止旧会话并重新准入。")
            result = method(session_id=session_id)
            _set_plain_text_preserving_view(decision_output, _pretty(result))
            QTimer.singleShot(100, refresh_safe)
        except Exception as exc:
            fail(label, exc)

    def change_gameplay_view(_index: int) -> None:
        mode = str(view_mode_select.currentData())
        if mode == state["gameplay_view_mode"]:
            return
        if mode == "REPLAY":
            # Reuse the exact existing unsubscribe/cadence-release path. Frozen
            # candidates, overlays and frame references must retire first.
            state["live_canvas_last_error"] = ""
            stop_live_canvas()
            if state["live_canvas_last_error"]:
                view_mode_select.blockSignals(True)
                view_mode_select.setCurrentIndex(0)
                view_mode_select.blockSignals(False)
                live_canvas_status.setText("无法确认实时画面已停止，暂时不能回放。 " + state["live_canvas_last_error"])
                return
        if mode == 'LIVE' and replay_view.teaching_editor.has_unsaved_edits():
            if not replay_view.teaching_editor.confirm_discard():
                view_mode_select.blockSignals(True)
                view_mode_select.setCurrentIndex(view_mode_select.findData('REPLAY'))
                view_mode_select.blockSignals(False)
                return
        state["gameplay_view_mode"] = mode
        is_live = mode == "LIVE"
        target_skill_button.setEnabled(is_live and state["project_execution_admitted"])
        view_stack.setCurrentWidget(live_scroll if is_live else replay_view)
        live_canvas_status.setVisible(is_live)
        live_control_strip.setVisible(is_live)
        window_group.setEnabled(is_live)
        observation_preparation.setEnabled(is_live and state["project_resource_admitted"])
        setup_group.setEnabled(is_live and state["project_resource_admitted"])
        input_method_group.setEnabled(is_live and state["project_resource_admitted"] and state["project_execution_admitted"])
        advanced_live_group.setEnabled(is_live)
        left_tabs.setTabEnabled(left_tools_tab_index, is_live)
        left_tabs.setTabEnabled(left_layers_tab_index, is_live)
        semantic_facts_fresh_preview.setEnabled(is_live)
        right_tabs.setTabVisible(right_replay_tab_index, not is_live)
        right_tabs.tabBar().setVisible(not is_live or advanced_toggle.isChecked())
        teaching_shown = not is_live and replay_view.teaching_button.isChecked()
        right_tabs.setTabVisible(right_teaching_tab_index, teaching_shown)
        right_tabs.setCurrentIndex(right_result_tab_index if is_live else (
            right_teaching_tab_index if teaching_shown else right_replay_tab_index))
        replay_view.set_active(not is_live)
        _refresh_canvas_authoring_controls()
        # Replay browsing does not require an executable PP1/Blueprint. Reuse
        # the existing Guide error boundary so missing setup cannot interrupt
        # subscription cleanup or the return to Live.
        _refresh_guided_progression_safe()
        _refresh_session_control_states(state.get("facts", {}).get("session", {}))
        if is_live:
            # Explicit view selection resumes only the existing Live consumer.
            # It never submits a gameplay run or consumes saved Replay pixels.
            start_live_canvas()
        poll_recording_status()

    view_mode_select.currentIndexChanged.connect(change_gameplay_view)
    advanced_toggle.toggled.connect(_set_advanced_surface_visible)
    _set_advanced_surface_visible(False)

    refresh_profiles_button.clicked.connect(
        lambda: (
            refresh_profiles(),
            refresh_safe(),
        )
    )
    create_pp1_button.clicked.connect(create_pp1_from_bound_target)
    installed_skill_selection_button.clicked.connect(create_pp1_from_bound_target)
    body_action_button.clicked.connect(author_body_action)
    body_vocabulary_button.clicked.connect(open_body_vocabulary)
    def refresh_registered_resources() -> None:
        _reload_project_context_defaults_from_disk()
        observation_path.setText(context_observation_blueprint_path)
        state["observation_blueprint_inspection"] = {}
        state["last_preflight"] = {}
        show_project_observation_source()

    def manage_runtime_resources(tab=0):
        from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
        binder = getattr(parent, "bind_product_window_dialog", None)
        resources = RuntimeResourcesDialog(dialog, controller, bind_window=binder)
        refresh_home = getattr(parent, "refresh_project_home", None)
        if refresh_home is not None:
            resources.project_changed.connect(refresh_home)
        resources.project_changed.connect(refresh_registered_resources)
        resources.tabs.setCurrentIndex(tab)
        resources.exec()
        refresh_safe()

    observation_apply_button.clicked.connect(lambda: manage_runtime_resources())
    observation_meter_button.clicked.connect(author_meter_observation_profile)
    observation_use_saved_button.clicked.connect(lambda: manage_runtime_resources(2))
    refresh_io_button.clicked.connect(
        lambda: (
            refresh_gameplay_io_catalog(),
            diagnostics_tabs.setCurrentWidget(io_diagnostics_output),
        )
    )
    output_backend_select.currentIndexChanged.connect(
        lambda _index: refresh_output_backend_status()
    )
    profile_select.currentIndexChanged.connect(
        lambda _index: (
            refresh_skill_pool_safe(),
            _render_guided_progression(),
        )
    )
    guide_refresh_button.clicked.connect(_refresh_guided_progression_safe)
    guide_next_button.clicked.connect(_route_guided_next_action)
    verified_skill_review_button.clicked.connect(review_verified_gameplay_skills_safe)
    layer_refresh_button.clicked.connect(
        lambda: _refresh_layer_stack_ui(observation_path.text())
    )
    semantic_facts_refresh.clicked.connect(inspect_observation_facts)
    semantic_facts_fresh_preview.clicked.connect(fresh_preview_observation_facts)
    layer_table.itemSelectionChanged.connect(_on_layer_selection_changed)
    layer_toggle_button.clicked.connect(_toggle_selected_layer)
    layer_reauthor_button.clicked.connect(_reauthor_selected_layer_on_canvas)
    layer_delete_button.clicked.connect(_delete_selected_layer)
    add_goal_button.clicked.connect(add_goal)
    edit_goal_button.clicked.connect(edit_goal)
    remove_goal_button.clicked.connect(remove_goal)
    goal_table.cellDoubleClicked.connect(lambda _row, _column: edit_goal())
    preflight_button.clicked.connect(preflight_safe)
    refresh_button.clicked.connect(refresh_safe)
    vertical_slice_button.clicked.connect(evaluate_vertical_slice_safe)
    live_start_button.clicked.connect(
        lambda: start_live_canvas(prime_once=True)
    )
    bound_window_preview_button.clicked.connect(preview_current_bound_window)

    recognition_source_button.clicked.connect(lambda: manage_runtime_resources(1))
    temporal_profile_button.clicked.connect(configure_temporal_recognition)
    def open_target_skills():
        if state["gameplay_view_mode"] != "LIVE" or not state["project_execution_admitted"]:
            return
        from automation_studio.ui_qt.gameplay_target_skill import GameplayTargetSkillDialog
        target_dialog = GameplayTargetSkillDialog(controller, dialog)
        target_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        target_dialog.show()
    target_skill_button.clicked.connect(open_target_skills)
    recognition_evidence_button.clicked.connect(show_recognition_scene_state)
    recognition_interval.valueChanged.connect(
        lambda value: state.update(live_preview_interval_ms=int(value))
    )
    window_reresolve_button.clicked.connect(reresolve_current_window)

    def select_permission_context(_index: int) -> None:
        _sync_visual_context(dict(controller.window_target_status() or {}))
        _refresh_session_control_states(state.get("facts", {}).get("session", {}))

    profile_select.currentIndexChanged.connect(select_permission_context)
    live_model_admission_button.clicked.connect(admit_current_observation_models)
    canvas_fit_button.clicked.connect(set_canvas_fit)
    canvas_one_to_one_button.clicked.connect(set_canvas_one_to_one)
    canvas_zoom_out_button.clicked.connect(lambda: adjust_canvas_zoom(-0.25))
    canvas_zoom_in_button.clicked.connect(lambda: adjust_canvas_zoom(0.25))
    workspace_splitter.splitterMoved.connect(lambda _pos, _index: _apply_canvas_zoom())
    live_freeze_button.clicked.connect(
        lambda: freeze_live_canvas(automatic=False)
    )
    live_stop_button.clicked.connect(stop_live_canvas)
    overlay_demand_select.currentIndexChanged.connect(set_overlay_demand)
    perception_pause_button.clicked.connect(pause_resident_perception)
    perception_resume_button.clicked.connect(resume_resident_perception)
    visual_button.clicked.connect(refresh_live_evidence)
    observe_button.clicked.connect(observe_once)
    canvas_tool_select.currentIndexChanged.connect(set_canvas_tool)
    select_region_button.clicked.connect(
        lambda: canvas_tool_select.setCurrentIndex(canvas_tool_select.findData(INTERACTION_REGION))
    )
    select_detection_button.clicked.connect(
        lambda: canvas_tool_select.setCurrentIndex(canvas_tool_select.findData(INTERACTION_ACCEPTED_DETECTION))
    )
    canvas_clear_button.clicked.connect(clear_canvas_interaction)
    canvas_meter_button.clicked.connect(author_meter_from_frozen_region)
    canvas_template_button.clicked.connect(author_template_from_frozen_region)
    canvas_target_button.clicked.connect(author_dynamic_target_from_frozen_detection)
    canvas_hard_sample_button.clicked.connect(add_wrong_detection_hard_sample)
    live_canvas.interactionCommitted.connect(on_canvas_interaction)
    set_canvas_tool()
    _refresh_canvas_authoring_controls()
    configure_observation_button.clicked.connect(configure_observation)
    start_button.clicked.connect(start_trial)
    pause_button.clicked.connect(
        lambda: command("Pause", controller.pause_practice_session)
    )
    resume_button.clicked.connect(
        lambda: command("Resume", controller.resume_practice_session)
    )
    takeover_button.clicked.connect(
        lambda: command("Human Takeover", controller.takeover_practice_session)
    )
    stop_button.clicked.connect(
        lambda: command("Stop", controller.cancel_practice_session)
    )
    emergency_button.clicked.connect(
        lambda: command("Emergency Stop", controller.emergency_stop_practice_session)
    )

    if context_observation_blueprint_path:
        observation_graph_status.setText(
            "Project Context 已选择 Observation Blueprint："
            f"{Path(context_observation_blueprint_path).name}。"
            "尚未自动切换 Resident；点击 Configure ON_DEMAND 后会显式恢复该 Base 的 Project Observation Layer Stack。"
        )
    elif bool(
        project_context_defaults.get("observation_blueprint_configured", False)
    ):
        observation_graph_status.setText(
            "Project Context 的 Observation Blueprint 当前不可解析："
            + str(
                project_context_defaults.get(
                    "observation_blueprint_status", "UNKNOWN"
                )
            )
            + "。不会静默采用 Resident 当前 Blueprint；请先修复 Project 资产。"
        )

    show_project_observation_source()
    _sync_visual_context(_read_live_window_target("gameplay.initialize", always=True))
    if state["project_resource_admitted"] and state["project_execution_admitted"]:
        _refresh_project_layer_overlays(
            context_observation_blueprint_path or observation_path.text()
        )
    _refresh_layer_stack_ui(
        context_observation_blueprint_path or observation_path.text(),
        preserve_selection=False,
    )

    try:
        refresh_gameplay_io_catalog()
        refresh_profiles()
        refresh_skill_pool_safe()
        refresh_product_facts()
        _refresh_guided_progression_safe()
    except Exception as exc:
        _set_plain_text_preserving_view(decision_output, f"{type(exc).__name__}: {exc}")
        _refresh_guided_progression_safe()

    canvas_layout_timer = QTimer(dialog)
    canvas_layout_timer.setInterval(250)
    canvas_layout_timer.timeout.connect(_apply_canvas_zoom)

    poller = QTimer(dialog)
    poller.setInterval(1000)
    poller.timeout.connect(refresh_safe)
    poller.timeout.connect(replay_view.refresh_source)
    poller.timeout.connect(poll_recording_status)
    live_timer.timeout.connect(poll_recording_status)
    from automation_studio.ui_qt.visible_refresh_timer import bind_visible_refresh
    dialog._facts_refresh_lifetime = bind_visible_refresh(dialog, poller)
    dialog._layout_refresh_lifetime = bind_visible_refresh(dialog, canvas_layout_timer)
    dialog.finished.connect(dialog._facts_refresh_lifetime.close)
    dialog.finished.connect(dialog._layout_refresh_lifetime.close)
    dialog._v490_poll_timer = poller  # keep Qt ownership/reference explicit
    dialog._cend_canvas_layout_timer = canvas_layout_timer
    dialog._a04_live_canvas_timer = live_timer
    dialog._a04_live_canvas_client = live_client
    dialog._a07_visibility_demand_timer = visibility_timer
    dialog.finished.connect(cleanup_live_canvas)
    dialog.finished.connect(lambda *_args: replay_view.set_active(False))
    show_workbench(parent, "gameplay_trial", dialog)
    visibility_timer.start()
    # Subscribe after the window is visible. Failure is non-authoritative and
    # stays in the Canvas status line; it never blocks normal Gameplay controls.
    QTimer.singleShot(0, start_live_canvas)
    return dialog
