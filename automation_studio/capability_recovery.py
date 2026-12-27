"""Saved import routing and receipt names for bounded recognition recovery."""

RECOVERY_ENTRY = "recognition_retry_entry"
RECOVERY_CLOSURE = "recovery_dependency_closure"
RECOVERY_PORT = "recognition_miss"
RECOVERY_MISS = "CAPABILITY_RECOGNITION_MISS"
RECOVERY_BUDGET = "max_recovery_attempts"
RECOVERY_COUNTER = "composition_recovery_attempts"
RECOVERY_EXHAUSTED = "COMPOSED_RECOVERY_BUDGET_EXHAUSTED"
RETRY_EXHAUSTED = "COMPOSED_STEP_RETRY_LIMIT_EXHAUSTED"

RECOVERABLE_RECOGNITION_SPECS = frozenset(
    f"vision.{name}" for name in (
        "template_match", "wait_template_match", "multi_template_match", "wait_multi_template_match",
        "color_match", "wait_color_match", "multi_color_match", "wait_multi_color_match",
        "ocr_read", "yolo_detect",
    )
)
