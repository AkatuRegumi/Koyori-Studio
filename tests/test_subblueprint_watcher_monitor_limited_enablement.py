from __future__ import annotations

from automation_studio.nodes.builtin import default_registry
from automation_studio.subblueprint_watcher_monitor_limited_enablement import (
    SUBBLUEPRINT_WATCHER_MONITOR_EXACT_OPS,
    SUBBLUEPRINT_WATCHER_MONITOR_EXACT_SPECS,
    run_subblueprint_watcher_monitor_limited_enablement_matrix,
    validate_subblueprint_watcher_monitor_limited_enablement,
)


def test_subblueprint_watcher_monitor_limited_matrix(tmp_path) -> None:
    result = run_subblueprint_watcher_monitor_limited_enablement_matrix(
        tmp_path / "matrix", default_registry()
    )
    assert result.ok
    assert result.ready
    assert validate_subblueprint_watcher_monitor_limited_enablement(
        result, matrix=True
    ) == []
    assert {item.name for item in result.scenarios} == {
        "default_off_rejected",
        "safe_sync_watcher_monitor_success",
        "claim_release_after_ack_failure",
        "sibling_scope_isolation",
        "unauthorized_nodespec_rejected",
        "stale_ttl_rejected",
        "cancelled_cleanup",
        "stopped_cleanup",
        "timeout_cleanup",
        "unauthorized_runtime_op_rejected",
        "deep_failure_cross_document_trace",
    }


def test_subblueprint_watcher_monitor_allowlists_are_exact() -> None:
    assert SUBBLUEPRINT_WATCHER_MONITOR_EXACT_SPECS == {
        "watcher.template_match",
        "monitor.poll_once",
    }
    assert SUBBLUEPRINT_WATCHER_MONITOR_EXACT_OPS == {
        "watcher_template_match",
        "monitor_poll_once",
    }
