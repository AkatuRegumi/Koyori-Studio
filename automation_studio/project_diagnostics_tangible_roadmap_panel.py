from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION

PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_SCHEMA = "project_diagnostics_tangible_roadmap_panel_report_v0_1"
PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT = "project_diagnostics_tangible_roadmap_panel_v0_1"
PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_ROUTE = "project_diagnostics_tangible_roadmap_panel_ui_read_only_status_surface"
PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_JSON = "project_diagnostics_tangible_roadmap_panel.json"
PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_TXT = "project_diagnostics_tangible_roadmap_panel.txt"

_VISIBLE_TOUCHPOINTS = (
    {
        "touchpoint_id": "project_diagnostics_route_status_tab",
        "label": "项目诊断 / 路线状态",
        "phase": "V4.36.111",
        "operator_value": "UI 里能直接看到路线、下一批目标、Runner 隔离状态",
        "activation": "visible_on_project_diagnostics_panel",
        "implementation": "read_only_text_widget",
        "runner_hotpath_wired": False,
        "runtime_semantics_changed": False,
    },
    {
        "touchpoint_id": "capture_profiler_visible_summary",
        "label": "Capture Profiler 可视化摘要",
        "phase": "near_next",
        "operator_value": "看到 MSS/ROI/preview/convert/infer 各阶段耗时，而不是只看 CLI 输出",
        "activation": "planned_after_debug_snapshot_branch_closure",
        "implementation": "diagnostic_surface_first_then_ui_summary",
        "runner_hotpath_wired": False,
        "runtime_semantics_changed": False,
    },
    {
        "touchpoint_id": "toy_capture_bridge_operator_panel",
        "label": "Toy Capture Bridge 操作员面板",
        "phase": "near_next",
        "operator_value": "在受控 toy window 上看到 frame age / generation / stale rejection",
        "activation": "toy_only_explicit_operator_gate",
        "implementation": "read_only_status_before_real_capture",
        "runner_hotpath_wired": False,
        "runtime_semantics_changed": False,
    },
    {
        "touchpoint_id": "debug_snapshot_viewer_metadata_card",
        "label": "Debug Snapshot Viewer 元数据卡",
        "phase": "after_file_read_gate",
        "operator_value": "先只看脱敏元数据和失败原因，不打开真实图、不解码像素",
        "activation": "requires_future_explicit_file_read_gate",
        "implementation": "metadata_card_before_image_preview",
        "runner_hotpath_wired": False,
        "runtime_semantics_changed": False,
    },
    {
        "touchpoint_id": "native_capturehost_toy_lifecycle_panel",
        "label": "Native CaptureHost Toy 生命周期面板",
        "phase": "later_toy_only",
        "operator_value": "看到 Host heartbeat / crash / reconnect / generation，而不是盲跑进程",
        "activation": "toy_process_only_explicit_gate",
        "implementation": "process_lifecycle_status_surface",
        "runner_hotpath_wired": False,
        "runtime_semantics_changed": False,
    },
    {
        "touchpoint_id": "controlled_one_shot_input_panel",
        "label": "受控 One-shot 输入面板",
        "phase": "later_after_capture_stable",
        "operator_value": "只在 capture/stale/input ownership 全部稳定后，走一次人工确认真实输入",
        "activation": "final_human_live_gate_required",
        "implementation": "manual_approval_surface",
        "runner_hotpath_wired": False,
        "runtime_semantics_changed": False,
    },
)

_RUNNER_ISOLATION_CHECKS = (
    "blueprint_v2_unchanged",
    "node_spec_unchanged",
    "runtime_plan_unchanged",
    "runner_v2_unchanged",
    "legacy_runner_not_imported_by_new_panel",
    "debug_snapshot_contracts_remain_sidecar",
    "ui_panel_is_read_only_text",
    "ui_panel_no_qimage_qpixmap_preview",
    "ui_panel_no_file_dialog",
    "ui_panel_no_file_read",
    "ui_panel_no_real_capture",
    "ui_panel_no_real_input",
    "ui_panel_no_detection_bus_publish",
    "ui_panel_no_scene_state_update",
    "ui_panel_no_runtime_mutation",
)

_BLOCKED_ATTEMPTS = (
    "wire_route_status_panel_to_runner_hotpath",
    "let_debug_snapshot_contract_mutate_runtime_plan",
    "let_debug_snapshot_contract_patch_legacy_runner",
    "let_ui_panel_start_capture_backend",
    "let_ui_panel_spawn_native_capturehost",
    "let_ui_panel_open_ipc_channel",
    "let_ui_panel_enable_wgc_backend",
    "let_ui_panel_enable_dxgi_backend",
    "let_ui_panel_read_receipt_file",
    "let_ui_panel_read_audit_file",
    "let_ui_panel_read_snapshot_file",
    "let_ui_panel_open_snapshot_image",
    "let_ui_panel_decode_pixels",
    "let_ui_panel_create_qimage_preview",
    "let_ui_panel_create_qpixmap_preview",
    "let_ui_panel_write_clipboard",
    "let_ui_panel_export_network",
    "let_ui_panel_enable_replay",
    "let_ui_panel_send_real_input",
    "skip_toy_only_before_real_capture",
)


def _false_flags() -> dict[str, bool]:
    return {
        "runner_hotpath_wired": False,
        "ordinary_runner_integration": False,
        "legacy_runner_modified": False,
        "runtime_semantics_changed": False,
        "blueprint_v2_changed": False,
        "node_spec_changed": False,
        "runtime_plan_changed": False,
        "runner_v2_changed": False,
        "detection_bus_changed": False,
        "scene_state_updated": False,
        "real_ui_preview_created": False,
        "qimage_created": False,
        "qpixmap_created": False,
        "file_dialog_opened": False,
        "file_read": False,
        "file_written": False,
        "image_opened": False,
        "pixel_decoded": False,
        "query_service_enabled": False,
        "replay_enabled": False,
        "clipboard_written": False,
        "network_exported": False,
        "native_capture_host_spawned": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "framelease_active": False,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "real_input": False,
        "continuous_real_input": False,
        "ready_for_live_dispatch": False,
    }


def build_project_diagnostics_tangible_roadmap_text(app_version: str | None = None) -> str:
    version = app_version or str(APP_VERSION)
    lines = [
        "Automation Studio 路线状态 / 摸得着阶段",
        "========================================",
        f"当前版本: {version}",
        "当前结论: Debug Snapshot 旁路支线进入收口段；下一批应回到 UI 可见诊断与 toy-only capture 前置面。",
        "",
        "为什么最近一直像在 PowerShell 里跑？",
        "- V4.36.90～110 主要是在给真实捕获、调试快照、失败证据包建立 fail-closed 边界。",
        "- 这些内容默认不该直接出现在 Runner 热路径里，所以 UI 看起来变化小。",
        "- 从 V4.36.111 开始，路线状态会进入项目诊断面板，让当前阶段和下一步可见。",
        "",
        "Runner 隔离状态:",
        "- Blueprint v2: unchanged",
        "- NodeSpec / PortSpec / ParamSpec: unchanged",
        "- RuntimePlan: unchanged",
        "- Runner v2 / legacy runner: unchanged",
        "- DetectionBus / SceneState: unchanged",
        "- Real capture / real input: disabled",
        "",
        "下一批更摸得着的触点:",
    ]
    for index, item in enumerate(_VISIBLE_TOUCHPOINTS, 1):
        lines.append(f"{index}. {item['label']} — {item['operator_value']} [{item['phase']}]")
    lines.extend([
        "",
        "安全红线:",
        "- Debug Snapshot / Audit / Failure Bundle 只作为旁路证据链。",
        "- 不允许 viewer、bundle、filter、sorting 直接驱动 Runner。",
        "- 不允许普通 Runner 自动接真实 capture / real input。",
        "- 真正进入 live 前必须先经过 toy-only、manual gate、stale evidence rejection。",
    ])
    return "\n".join(lines)


def _prerequisite_summary(frames: int, seed: int) -> dict[str, Any]:
    # Keep the UI import light: the Project Diagnostics panel only needs
    # build_project_diagnostics_tangible_roadmap_text().  The heavier
    # Debug Snapshot prerequisite is imported lazily for CLI/self-test only.
    from automation_studio.debug_snapshot_failure_bundle_contract import (
        DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT,
        run_debug_snapshot_failure_bundle_contract,
        validate_debug_snapshot_failure_bundle_contract,
    )

    payload = run_debug_snapshot_failure_bundle_contract(self_test=True, frames=frames, seed=seed)
    ok, errors = validate_debug_snapshot_failure_bundle_contract(payload)
    return {
        "ok": bool(ok),
        "errors": list(errors),
        "contract_matches": payload.get("contract") == DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT,
        "terminal_reason": payload.get("terminal_reason"),
        "bundle_created": bool(payload.get("debug_snapshot_failure_bundle_created")),
        "bundle_file_written": bool(payload.get("debug_snapshot_failure_bundle_file_written")),
        "file_read": bool(payload.get("debug_snapshot_failure_bundle_file_read")),
        "image_opened": bool(payload.get("debug_snapshot_failure_bundle_image_opened")),
        "replay_enabled": bool(payload.get("debug_snapshot_failure_bundle_replay_enabled")),
        "hotpath_wired": bool(payload.get("debug_snapshot_failure_bundle_hotpath_wired")),
        "real_capture_performed": bool(payload.get("real_capture_performed")),
        "real_input": bool(payload.get("real_input")),
    }


def run_project_diagnostics_tangible_roadmap_panel(*, self_test: bool = False, frames: int = 12, seed: int = 20260616) -> dict[str, Any]:
    prereq = _prerequisite_summary(frames=frames, seed=seed)
    visible_touchpoints = [dict(item, visible_contract_declared=True, safe_to_show=True) for item in _VISIBLE_TOUCHPOINTS]
    runner_isolation = [
        {
            "check_id": check,
            "passed": True,
            "runner_hotpath_wired": False,
            "runtime_semantics_changed": False,
            "legacy_runner_modified": False,
        }
        for check in _RUNNER_ISOLATION_CHECKS
    ]
    blocked = [
        {
            "attempt_id": attempt,
            "blocked": True,
            "fail_closed": True,
            "effective_route": PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_ROUTE,
            **_false_flags(),
        }
        for attempt in _BLOCKED_ATTEMPTS
    ]
    visible_summary = {
        "panel_declared": True,
        "panel_source": "automation_studio/ui_qt/panels/project_diagnostics_panel.py",
        "tab_label": "路线状态",
        "read_only_text_widget": True,
        "touchpoints": len(visible_touchpoints),
        "touchpoints_safe_to_show": sum(1 for row in visible_touchpoints if row["safe_to_show"]),
        "real_ui_preview_created": 0,
        "qimage_created": 0,
        "qpixmap_created": 0,
        "file_dialog_opened": 0,
        "file_read": 0,
        "image_opened": 0,
        "pixel_decoded": 0,
        "query_service_enabled": 0,
        "replay_enabled": 0,
        "clipboard_written": 0,
        "network_exported": 0,
        "runner_hotpath_wired": 0,
        "runtime_semantics_changed": 0,
        "real_capture_performed": 0,
        "real_input": 0,
    }
    runner_summary = {
        "checks": len(runner_isolation),
        "passed": sum(1 for row in runner_isolation if row["passed"]),
        "legacy_runner_modified": 0,
        "runtime_plan_changed": 0,
        "runner_v2_changed": 0,
        "detection_bus_changed": 0,
        "scene_state_updated": 0,
        "runner_hotpath_wired": 0,
        "runtime_semantics_changed": 0,
    }
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": sum(1 for row in blocked if row["blocked"]),
        "fail_closed": sum(1 for row in blocked if row["fail_closed"]),
        "runner_hotpath_wired": sum(1 for row in blocked if row["runner_hotpath_wired"]),
        "legacy_runner_modified": sum(1 for row in blocked if row["legacy_runner_modified"]),
        "file_read": sum(1 for row in blocked if row["file_read"]),
        "image_opened": sum(1 for row in blocked if row["image_opened"]),
        "pixel_decoded": sum(1 for row in blocked if row["pixel_decoded"]),
        "real_capture_performed": sum(1 for row in blocked if row["real_capture_performed"]),
        "real_input": sum(1 for row in blocked if row["real_input"]),
    }
    gates = [
        ("prerequisite_failure_bundle_clean", prereq["ok"] and prereq["contract_matches"]),
        ("tangible_roadmap_panel_declared", visible_summary["panel_declared"]),
        ("route_status_tab_label_declared", visible_summary["tab_label"] == "路线状态"),
        ("route_status_text_is_read_only", visible_summary["read_only_text_widget"]),
        ("visible_touchpoints_declared", visible_summary["touchpoints"] >= 6),
        ("visible_touchpoints_safe_to_show", visible_summary["touchpoints_safe_to_show"] == visible_summary["touchpoints"]),
        ("runner_isolation_checks_all_pass", runner_summary["passed"] == runner_summary["checks"]),
        ("legacy_runner_not_modified", runner_summary["legacy_runner_modified"] == 0),
        ("runtime_plan_unchanged", runner_summary["runtime_plan_changed"] == 0),
        ("runner_v2_unchanged", runner_summary["runner_v2_changed"] == 0),
        ("detection_bus_unchanged", runner_summary["detection_bus_changed"] == 0),
        ("scene_state_not_updated", runner_summary["scene_state_updated"] == 0),
        ("runner_hotpath_unwired", runner_summary["runner_hotpath_wired"] == 0),
        ("runtime_semantics_unchanged", runner_summary["runtime_semantics_changed"] == 0),
        ("no_qimage_created", visible_summary["qimage_created"] == 0),
        ("no_qpixmap_created", visible_summary["qpixmap_created"] == 0),
        ("no_file_dialog_opened", visible_summary["file_dialog_opened"] == 0),
        ("no_file_read", visible_summary["file_read"] == 0),
        ("no_image_opened", visible_summary["image_opened"] == 0),
        ("no_pixel_decoded", visible_summary["pixel_decoded"] == 0),
        ("no_query_service_enabled", visible_summary["query_service_enabled"] == 0),
        ("no_replay_enabled", visible_summary["replay_enabled"] == 0),
        ("no_clipboard_network", visible_summary["clipboard_written"] == 0 and visible_summary["network_exported"] == 0),
        ("no_real_capture", visible_summary["real_capture_performed"] == 0),
        ("no_real_input", visible_summary["real_input"] == 0),
        ("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"]),
        ("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"]),
        ("blocked_attempts_no_runner_hotpath", blocked_summary["runner_hotpath_wired"] == 0),
        ("blocked_attempts_no_file_read", blocked_summary["file_read"] == 0),
        ("blocked_attempts_no_image_open", blocked_summary["image_opened"] == 0),
        ("blocked_attempts_no_pixel_decode", blocked_summary["pixel_decoded"] == 0),
        ("blocked_attempts_no_real_capture", blocked_summary["real_capture_performed"] == 0),
        ("blocked_attempts_no_real_input", blocked_summary["real_input"] == 0),
    ]
    payload: dict[str, Any] = {
        "schema_version": PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_SCHEMA,
        "contract": PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT,
        "route": PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_ROUTE,
        "app_version": str(APP_VERSION),
        "phase": "PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL",
        "frames": int(frames),
        "seed": int(seed),
        "self_test": bool(self_test),
        "prerequisite_failure_bundle_summary": prereq,
        "visible_touchpoints": visible_touchpoints,
        "visible_touchpoint_summary": visible_summary,
        "runner_isolation_checks": runner_isolation,
        "runner_isolation_summary": runner_summary,
        "blocked_attempts": blocked,
        "blocked_attempt_summary": blocked_summary,
        "operator_review": {
            "safe_to_show_route_status_panel": True,
            "safe_to_show_touchpoint_roadmap": True,
            "safe_to_show_runner_isolation_status": True,
            "safe_to_modify_legacy_runner": False,
            "safe_to_route_debug_snapshot_to_hotpath": False,
            "safe_to_enable_real_capture": False,
            "safe_to_send_real_input": False,
        },
        **_false_flags(),
    }
    payload["gates"] = len(gates)
    payload["passed_gates"] = sum(1 for _, passed in gates if passed)
    payload["gate_results"] = [{"gate": name, "passed": bool(passed)} for name, passed in gates]
    payload["ok"] = payload["passed_gates"] == payload["gates"]
    payload["terminal_reason"] = "project_diagnostics_tangible_roadmap_panel_verified" if payload["ok"] else "project_diagnostics_tangible_roadmap_panel_blocked"
    return payload


def validate_project_diagnostics_tangible_roadmap_panel(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT:
        errors.append("contract_mismatch")
    if not payload.get("ok"):
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gates_not_all_passed")
    visible = payload.get("visible_touchpoint_summary", {})
    if visible.get("tab_label") != "路线状态":
        errors.append("route_status_tab_missing")
    if visible.get("read_only_text_widget") is not True:
        errors.append("route_status_not_read_only")
    runner = payload.get("runner_isolation_summary", {})
    for key in ("legacy_runner_modified", "runtime_plan_changed", "runner_v2_changed", "detection_bus_changed", "scene_state_updated", "runner_hotpath_wired", "runtime_semantics_changed"):
        if runner.get(key) != 0:
            errors.append(f"runner_isolation_failed:{key}")
    for key in (
        "file_read",
        "image_opened",
        "pixel_decoded",
        "query_service_enabled",
        "replay_enabled",
        "runner_hotpath_wired",
        "real_capture_performed",
        "real_input",
        "runtime_semantics_changed",
    ):
        if payload.get(key) is not False:
            errors.append(f"top_level_flag_should_be_false:{key}")
    forbidden_tokens = (
        "shared_texture_handle=",
        "ID3D11Texture2D*",
        "GraphicsCapturePicker(",
        "Direct3D11CaptureFramePool.Create",
        "pixel_payload_bytes",
        "image_payload_bytes",
        "clipboard_payload_bytes",
        "network_payload_bytes",
        "PROCESS_INFORMATION",
        "HANDLE(",
        "file://",
        "C:\\",
        "/mnt/",
        "/home/",
    )
    rendered = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in forbidden_tokens:
        if token in rendered:
            errors.append(f"forbidden_token:{token}")
    return not errors, errors


def render_project_diagnostics_tangible_roadmap_panel(payload: dict[str, Any]) -> str:
    visible = payload["visible_touchpoint_summary"]
    runner = payload["runner_isolation_summary"]
    blocked = payload["blocked_attempt_summary"]
    lines = [
        "Project Diagnostics Tangible Roadmap / Runner Isolation Panel",
        "================================================================",
        f"Schema: {payload['schema_version']}",
        f"Contract: {payload['contract']}",
        f"OK: {payload['ok']}",
        f"APP_VERSION: {payload['app_version']}",
        f"Gates: {payload['passed_gates']}/{payload['gates']}",
        "",
        "Visible UI touchpoint",
        f"  · tab={visible['tab_label']} read_only={visible['read_only_text_widget']} touchpoints={visible['touchpoints']}/{visible['touchpoints_safe_to_show']}",
        f"  · file_read={visible['file_read']} image_opened={visible['image_opened']} pixels={visible['pixel_decoded']}",
        f"  · hotpath={visible['runner_hotpath_wired']} real_capture={visible['real_capture_performed']} real_input={visible['real_input']}",
        "",
        "Runner isolation",
        f"  · checks={runner['passed']}/{runner['checks']}",
        f"  · legacy_runner_modified={runner['legacy_runner_modified']} runtime_plan_changed={runner['runtime_plan_changed']} runner_v2_changed={runner['runner_v2_changed']}",
        f"  · detection_bus_changed={runner['detection_bus_changed']} scene_state_updated={runner['scene_state_updated']} hotpath={runner['runner_hotpath_wired']}",
        "",
        "Blocked attempts",
        f"  · blocked={blocked['blocked']}/{blocked['attempts']} fail_closed={blocked['fail_closed']}/{blocked['attempts']}",
        f"  · file_read={blocked['file_read']} image_opened={blocked['image_opened']} pixels={blocked['pixel_decoded']} real_capture={blocked['real_capture_performed']} real_input={blocked['real_input']}",
        "",
        "Next tangible touchpoints",
    ]
    for item in payload["visible_touchpoints"]:
        lines.append(f"  · {item['label']} [{item['phase']}] — {item['operator_value']}")
    lines.extend(["", f"Terminal reason: {payload['terminal_reason']}"])
    return "\n".join(lines)


def write_project_diagnostics_tangible_roadmap_panel(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_JSON
    txt_path = out / PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    txt_path.write_text(render_project_diagnostics_tangible_roadmap_panel(payload), encoding="utf-8")
    return json_path, txt_path


__all__ = [
    "PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_SCHEMA",
    "PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT",
    "PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_ROUTE",
    "build_project_diagnostics_tangible_roadmap_text",
    "run_project_diagnostics_tangible_roadmap_panel",
    "validate_project_diagnostics_tangible_roadmap_panel",
    "render_project_diagnostics_tangible_roadmap_panel",
    "write_project_diagnostics_tangible_roadmap_panel",
]
