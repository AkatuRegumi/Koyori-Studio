from __future__ import annotations

"""Ownership table for the runtime_plan package facade.

No runtime module is imported here.  The package root resolves these canonical
exports lazily so importing a concrete submodule (for example
automation_studio.runtime_plan.compiler) does not execute the rest of the
runtime/tooling graph as an accidental side effect.
"""

PACKAGE_EXPORT_GROUPS: dict[str, tuple[str, ...]] = {
    "automation_studio.runtime_plan.compiler": (
        "compile_blueprint_v2_to_runtime_plan",
    ),
    "automation_studio.runtime_plan.diagnostics": (
        "RUNTIME_PLAN_COMPILE_ERROR_SCHEMA",
        "GENERIC_EVENT_EDGE_RUNTIME_SEMANTICS_NOT_AVAILABLE",
        "CANONICAL_SUBBLUEPRINT_INSTANCE_COMPILATION_NOT_AVAILABLE",
        "RuntimePlanCompileDiagnostic",
        "RuntimePlanCompileError",
    ),
    "automation_studio.runtime_plan.models": (
        "RuntimeEdge",
        "RuntimeInputBinding",
        "RuntimeNode",
        "RuntimePlan",
        "RuntimeResource",
        "RuntimeWatcher",
        "RuntimeSubBlueprintPortBinding",
        "RuntimeSubBlueprintRoute",
        "RuntimeSubBlueprintCallPlan",
    ),
    "automation_studio.subblueprint_runtime_call_plan": (
        "SUBBLUEPRINT_RUNTIME_CALL_PLAN_CONTRACT",
        "SUBBLUEPRINT_RUNTIME_CALL_PLAN_EXECUTION_ENABLED",
        "SUBBLUEPRINT_RUNTIME_CALL_PLAN_MAX_DEPTH",
        "build_runtime_subblueprint_call_plans",
        "validate_runtime_subblueprint_call_plan",
        "render_runtime_subblueprint_call_plan",
        "write_runtime_subblueprint_call_plan",
    ),
    "automation_studio.runtime_plan.event_bus": (
        "DetectionEvent",
        "EventBus",
        "build_detection_events_from_recognition_results",
        "EVENT_CONSUMER_GUARD_SCHEMA_VERSION",
    ),
    "automation_studio.runtime_plan.run_control": (
        "RunControl",
        "create_run_control",
    ),
    "automation_studio.runtime_plan.state_machine": (
        "StateMachineRuntime",
        "STATE_MACHINE_SCHEMA_VERSION",
        "MONITOR_SCOPE_SCHEMA_VERSION",
    ),
    "automation_studio.runtime_plan.runner": (
        "RuntimeInputResult",
        "RuntimeProbeResult",
        "RuntimeRunResult",
        "RuntimeTraceEvent",
        "run_minimal_runtime_plan",
    ),
    "automation_studio.runtime_plan.ocr_runtime": (
        "OCR_RUNTIME_FOUNDATION_CONTRACT",
        "OCR_BACKEND_REQUEST_SCHEMA",
        "OCR_BACKEND_RESULT_SCHEMA",
        "OCR_RECOGNITION_RESULT_CONTRACT",
        "OCR_RUNTIME_OP",
        "OCR_RUNTIME_SPEC",
        "OCRBackendRequest",
        "OCRBackendResult",
        "OCRExecutor",
        "build_ocr_backend_request",
        "build_ocr_recognition_result",
        "validate_ocr_recognition_result",
    ),
    "automation_studio.runtime_plan.yolo_runtime": (
        "YOLO_RUNTIME_FOUNDATION_CONTRACT",
        "YOLO_BACKEND_REQUEST_SCHEMA",
        "YOLO_BACKEND_RESULT_SCHEMA",
        "YOLO_RECOGNITION_RESULT_CONTRACT",
        "YOLO_RUNTIME_OP",
        "YOLO_RUNTIME_SPEC",
        "YOLO_MODEL_RESOURCE_TYPE",
        "YOLOBackendRequest",
        "YOLOBackendResult",
        "YOLOExecutor",
        "build_yolo_backend_request",
        "build_yolo_recognition_result",
        "validate_yolo_recognition_result",
    ),
    "automation_studio.runtime_plan.serializer": (
        "save_runtime_plan",
    ),
    "automation_studio.runtime_plan.service_requirements": (
        "analyze_runtime_service_requirements",
        "render_runtime_service_requirements_text",
        "write_runtime_service_requirements",
        "check_runtime_service_requirement_audit",
        "RUNTIME_SERVICE_REQUIREMENT_SCHEMA",
        "WORKER_BOUNDARY_CONTRACT",
        "WORKER_ELIGIBILITY_SCHEMA",
    ),
    "automation_studio.runtime_plan.capture_contract": (
        "CaptureProviderTransientIdle",
        "FrameSnapshot",
        "HeadlessCaptureProvider",
        "analyze_capture_provider_contract",
        "render_capture_provider_audit_text",
        "write_capture_provider_audit",
        "CAPTURE_PROVIDER_AUDIT_SCHEMA",
        "CAPTURE_PROVIDER_SPLIT_CONTRACT",
        "HEADLESS_FRAME_SCHEMA",
        "TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE",
    ),
}

PACKAGE_EXPORT_OWNERS: dict[str, str] = {
    name: module_name
    for module_name, names in PACKAGE_EXPORT_GROUPS.items()
    for name in names
}
