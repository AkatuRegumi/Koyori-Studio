from __future__ import annotations

CANONICAL_APPLICATION_RUN_SUCCESS_PREFIX = "[OK] canonical application run finished mode="
CANONICAL_APPLICATION_NORMAL_SUCCESS_MARKER = f"{CANONICAL_APPLICATION_RUN_SUCCESS_PREFIX}normal"
CANONICAL_APPLICATION_SELF_CHECK_SUCCESS_MARKER = f"{CANONICAL_APPLICATION_RUN_SUCCESS_PREFIX}self_check"


def canonical_application_run_success_marker(mode: str) -> str:
    normalized_mode = str(mode or "").strip()
    if not normalized_mode:
        raise ValueError("mode must be non-empty")
    return f"{CANONICAL_APPLICATION_RUN_SUCCESS_PREFIX}{normalized_mode}"


def format_canonical_application_run_success(
    *,
    mode: str,
    run_id: str,
    state: str,
    elapsed_ms: int | float,
    visited: object,
) -> str:
    marker = canonical_application_run_success_marker(mode)
    return (
        f"{marker} run_id={run_id} state={state} "
        f"elapsed_ms={elapsed_ms} visited={visited}"
    )
