from pathlib import Path

from automation_studio.runtime_plan.watcher_vision_event_lifecycle import (
    WATCHER_VISION_EVENT_LIFECYCLE_CONTRACT,
    WATCHER_VISION_EVENT_LIFECYCLE_SCHEMA,
    build_watcher_vision_event_lifecycle_preflight,
    check_watcher_vision_event_lifecycle_preflight,
    render_watcher_vision_event_lifecycle_text,
    write_watcher_vision_event_lifecycle_report,
)


def test_watcher_vision_event_lifecycle_contract():
    payload = build_watcher_vision_event_lifecycle_preflight()
    assert payload["schema_version"] == WATCHER_VISION_EVENT_LIFECYCLE_SCHEMA
    assert payload["contract"] == WATCHER_VISION_EVENT_LIFECYCLE_CONTRACT
    assert payload["runtime_routing_enabled"] is False
    assert payload["fresh_consumed"] is True
    assert payload["stale_rejected"] is True
    assert payload["scope_mismatch_rejected"] is True
    assert payload["stale_target_reused"] is False
    assert payload["event_count"] == 3
    assert check_watcher_vision_event_lifecycle_preflight(payload) == []


def test_watcher_vision_event_lifecycle_text_and_write(tmp_path: Path):
    payload = build_watcher_vision_event_lifecycle_preflight()
    text = render_watcher_vision_event_lifecycle_text(payload)
    assert "Watcher Vision Event Lifecycle" in text
    assert "fresh_consumed=True" in text
    assert "stale_rejected=True" in text
    assert "scope_mismatch_rejected=True" in text
    assert "event_stale_or_expired" in text
    assert "scope_mismatch" in text
    paths = write_watcher_vision_event_lifecycle_report(payload, output_dir=tmp_path)
    assert (tmp_path / "watcher_vision_event_lifecycle_stale_guard.json").exists()
    assert (tmp_path / "watcher_vision_event_lifecycle_stale_guard.txt").exists()
    assert set(paths) == {"watcher_vision_event_lifecycle_stale_guard.json", "watcher_vision_event_lifecycle_stale_guard.txt"}
