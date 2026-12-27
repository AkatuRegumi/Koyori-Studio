from __future__ import annotations

"""Lazy compatibility export table for historical runtime_plan tooling.

The runtime_plan package root used to eagerly import historical dry-run, smoke and
shadow-route validation modules. That made every normal compiler/model import drag
old tooling implementations into the process even when no caller used them.

Keep root-level compatibility for historical importers, but resolve these symbols
only when explicitly requested. New code should import the owning module directly.
"""

LAZY_COMPAT_EXPORTS: dict[str, tuple[str, str]] = {
    # Historical SubBlueprint dry-run tooling.
    "SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT",
    ),
    "SUBBLUEPRINT_CALL_FRAME_DRY_RUN_ENABLED": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "SUBBLUEPRINT_CALL_FRAME_DRY_RUN_ENABLED",
    ),
    "SUBBLUEPRINT_CALL_FRAME_REAL_EXECUTION_ENABLED": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "SUBBLUEPRINT_CALL_FRAME_REAL_EXECUTION_ENABLED",
    ),
    "SUBBLUEPRINT_RUNNER_CALL_STACK_ENABLED": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "SUBBLUEPRINT_RUNNER_CALL_STACK_ENABLED",
    ),
    "SUBBLUEPRINT_CALL_FRAME_NESTED_CALL_ENABLED": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "SUBBLUEPRINT_CALL_FRAME_NESTED_CALL_ENABLED",
    ),
    "SubBlueprintCallFrameBinding": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "SubBlueprintCallFrameBinding",
    ),
    "SubBlueprintCallFrame": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "SubBlueprintCallFrame",
    ),
    "SubBlueprintCallFrameDryRunResult": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "SubBlueprintCallFrameDryRunResult",
    ),
    "run_subblueprint_call_frame_dry_run": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "run_subblueprint_call_frame_dry_run",
    ),
    "create_subblueprint_call_frame_demo": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "create_subblueprint_call_frame_demo",
    ),
    "validate_subblueprint_call_frame_dry_run": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "validate_subblueprint_call_frame_dry_run",
    ),
    "render_subblueprint_call_frame_dry_run": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "render_subblueprint_call_frame_dry_run",
    ),
    "write_subblueprint_call_frame_dry_run": (
        "automation_studio.subblueprint_call_frame_dry_run",
        "write_subblueprint_call_frame_dry_run",
    ),
    "SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT",
    ),
    "SUBBLUEPRINT_RECURSIVE_DRY_RUN_ENABLED": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SUBBLUEPRINT_RECURSIVE_DRY_RUN_ENABLED",
    ),
    "SUBBLUEPRINT_RECURSIVE_TEMPORARY_CALL_STACK_ENABLED": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SUBBLUEPRINT_RECURSIVE_TEMPORARY_CALL_STACK_ENABLED",
    ),
    "SUBBLUEPRINT_RECURSIVE_PERSISTENT_RUNNER_STACK_ENABLED": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SUBBLUEPRINT_RECURSIVE_PERSISTENT_RUNNER_STACK_ENABLED",
    ),
    "SUBBLUEPRINT_RECURSIVE_REAL_EXECUTION_ENABLED": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SUBBLUEPRINT_RECURSIVE_REAL_EXECUTION_ENABLED",
    ),
    "SUBBLUEPRINT_RECURSIVE_REAL_INPUT_ENABLED": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SUBBLUEPRINT_RECURSIVE_REAL_INPUT_ENABLED",
    ),
    "SUBBLUEPRINT_RECURSIVE_GLOBAL_WATCHER_SCHEDULER_ENABLED": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SUBBLUEPRINT_RECURSIVE_GLOBAL_WATCHER_SCHEDULER_ENABLED",
    ),
    "SubBlueprintRecursiveStackEvent": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SubBlueprintRecursiveStackEvent",
    ),
    "SubBlueprintRecursiveDryRunResult": (
        "automation_studio.subblueprint_recursive_dry_run",
        "SubBlueprintRecursiveDryRunResult",
    ),
    "run_subblueprint_recursive_dry_run": (
        "automation_studio.subblueprint_recursive_dry_run",
        "run_subblueprint_recursive_dry_run",
    ),
    "create_subblueprint_recursive_dry_run_demo": (
        "automation_studio.subblueprint_recursive_dry_run",
        "create_subblueprint_recursive_dry_run_demo",
    ),
    "validate_subblueprint_recursive_dry_run": (
        "automation_studio.subblueprint_recursive_dry_run",
        "validate_subblueprint_recursive_dry_run",
    ),
    "render_subblueprint_recursive_dry_run": (
        "automation_studio.subblueprint_recursive_dry_run",
        "render_subblueprint_recursive_dry_run",
    ),
    "write_subblueprint_recursive_dry_run": (
        "automation_studio.subblueprint_recursive_dry_run",
        "write_subblueprint_recursive_dry_run",
    ),

    # Historical headless smoke tooling.
    "SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA": (
        "automation_studio.runtime_plan.headless_screen_capture",
        "SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA",
    ),
    "SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT": (
        "automation_studio.runtime_plan.headless_screen_capture",
        "SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT",
    ),
    "SCREEN_MSS_HEADLESS_PROVIDER_ID": (
        "automation_studio.runtime_plan.headless_screen_capture",
        "SCREEN_MSS_HEADLESS_PROVIDER_ID",
    ),
    "build_screen_mss_headless_capture_smoke": (
        "automation_studio.runtime_plan.headless_screen_capture",
        "build_screen_mss_headless_capture_smoke",
    ),
    "render_screen_headless_capture_smoke_text": (
        "automation_studio.runtime_plan.headless_screen_capture",
        "render_screen_headless_capture_smoke_text",
    ),
    "write_screen_headless_capture_smoke_report": (
        "automation_studio.runtime_plan.headless_screen_capture",
        "write_screen_headless_capture_smoke_report",
    ),
    "check_screen_headless_capture_smoke_payload": (
        "automation_studio.runtime_plan.headless_screen_capture",
        "check_screen_headless_capture_smoke_payload",
    ),
    "GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING": (
        "automation_studio.runtime_plan.headless_template_runtime",
        "GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING",
    ),
    "GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA": (
        "automation_studio.runtime_plan.headless_template_runtime",
        "GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA",
    ),
    "build_gated_headless_template_runtime_smoke": (
        "automation_studio.runtime_plan.headless_template_runtime",
        "build_gated_headless_template_runtime_smoke",
    ),
    "render_gated_headless_template_runtime_text": (
        "automation_studio.runtime_plan.headless_template_runtime",
        "render_gated_headless_template_runtime_text",
    ),
    "write_gated_headless_template_runtime_report": (
        "automation_studio.runtime_plan.headless_template_runtime",
        "write_gated_headless_template_runtime_report",
    ),
    "check_gated_headless_template_runtime_payload": (
        "automation_studio.runtime_plan.headless_template_runtime",
        "check_gated_headless_template_runtime_payload",
    ),

    # Historical read-only shadow-route validation tooling.
    "DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SCHEMA": (
        "automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision",
        "DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SCHEMA",
    ),
    "DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_CONTRACT": (
        "automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision",
        "DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_CONTRACT",
    ),
    "DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY": (
        "automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision",
        "DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY",
    ),
    "build_detection_bus_monitor_multi_template_shadow_route_decision": (
        "automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision",
        "build_detection_bus_monitor_multi_template_shadow_route_decision",
    ),
    "check_detection_bus_monitor_multi_template_shadow_route_decision": (
        "automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision",
        "check_detection_bus_monitor_multi_template_shadow_route_decision",
    ),
    "render_detection_bus_monitor_multi_template_shadow_route_decision": (
        "automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision",
        "render_detection_bus_monitor_multi_template_shadow_route_decision",
    ),
    "write_detection_bus_monitor_multi_template_shadow_route_decision": (
        "automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision",
        "write_detection_bus_monitor_multi_template_shadow_route_decision",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SCHEMA": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SCHEMA",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_CONTRACT": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_CONTRACT",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_PARITY": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_PARITY",
    ),
    "build_detection_bus_monitor_wait_event_shadow_route_decision": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision",
        "build_detection_bus_monitor_wait_event_shadow_route_decision",
    ),
    "check_detection_bus_monitor_wait_event_shadow_route_decision": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision",
        "check_detection_bus_monitor_wait_event_shadow_route_decision",
    ),
    "render_detection_bus_monitor_wait_event_shadow_route_decision": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision",
        "render_detection_bus_monitor_wait_event_shadow_route_decision",
    ),
    "write_detection_bus_monitor_wait_event_shadow_route_decision": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision",
        "write_detection_bus_monitor_wait_event_shadow_route_decision",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_SCHEMA": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_SCHEMA",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CONTRACT": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CONTRACT",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CASE_CONTRACT": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CASE_CONTRACT",
    ),
    "build_detection_bus_monitor_wait_event_shadow_route_safety": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety",
        "build_detection_bus_monitor_wait_event_shadow_route_safety",
    ),
    "check_detection_bus_monitor_wait_event_shadow_route_safety": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety",
        "check_detection_bus_monitor_wait_event_shadow_route_safety",
    ),
    "render_detection_bus_monitor_wait_event_shadow_route_safety": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety",
        "render_detection_bus_monitor_wait_event_shadow_route_safety",
    ),
    "write_detection_bus_monitor_wait_event_shadow_route_safety": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety",
        "write_detection_bus_monitor_wait_event_shadow_route_safety",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_SCHEMA": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_SCHEMA",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_CONTRACT": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_CONTRACT",
    ),
    "DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_STAGE_CONTRACT": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness",
        "DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_STAGE_CONTRACT",
    ),
    "build_detection_bus_monitor_wait_event_promotion_readiness": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness",
        "build_detection_bus_monitor_wait_event_promotion_readiness",
    ),
    "check_detection_bus_monitor_wait_event_promotion_readiness": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness",
        "check_detection_bus_monitor_wait_event_promotion_readiness",
    ),
    "render_detection_bus_monitor_wait_event_promotion_readiness": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness",
        "render_detection_bus_monitor_wait_event_promotion_readiness",
    ),
    "write_detection_bus_monitor_wait_event_promotion_readiness": (
        "automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness",
        "write_detection_bus_monitor_wait_event_promotion_readiness",
    ),
}

LAZY_TOOLING_MODULES: tuple[str, ...] = (
    "automation_studio.runtime_plan.headless_template_probe",
    "automation_studio.runtime_plan.watcher_vision_headless_audit",
    "automation_studio.runtime_plan.bound_window_headless_preflight",
    "automation_studio.runtime_plan.bound_window_coordinate_parity",
    "automation_studio.runtime_plan.bound_window_watcher_template_routing",
    "automation_studio.runtime_plan.real_input_authorization",
    "automation_studio.runtime_plan.controlled_real_input",
    "automation_studio.runtime_plan.controlled_real_input_audit",
    "automation_studio.runtime_plan.detection_bus_preflight",
    "automation_studio.runtime_plan.unicode_template_path",
    "automation_studio.runtime_plan.detection_bus_watcher_template_publish",
    "automation_studio.runtime_plan.detection_bus_watcher_multi_template_publish",
    "automation_studio.runtime_plan.detection_bus_monitor_query_claim",
    "automation_studio.runtime_plan.detection_bus_monitor_multi_template_query_claim",
    "automation_studio.runtime_plan.detection_bus_monitor_multi_template_ack_legacy_accept",
    "automation_studio.runtime_plan.detection_bus_monitor_multi_template_result_projection",
    "automation_studio.runtime_plan.detection_bus_monitor_ack_legacy_accept",
)

LAZY_COMPAT_MODULES = frozenset(
    {
        *(module for module, _attr in LAZY_COMPAT_EXPORTS.values()),
        *LAZY_TOOLING_MODULES,
    }
)
