from __future__ import annotations

from pathlib import Path

from automation_studio.toy_scene_state import (
    TOY_SCENE_STATE_CONTRACT,
    TOY_SCENE_STATE_SCHEMA,
    render_toy_scene_state,
    run_toy_scene_state_matrix,
    validate_toy_scene_state,
    write_toy_scene_state,
)


def test_toy_scene_state_matrix_contract() -> None:
    payload = run_toy_scene_state_matrix()
    valid, errors = validate_toy_scene_state(payload)
    assert valid, errors
    assert payload["schema_version"] == TOY_SCENE_STATE_SCHEMA
    assert payload["contract"] == TOY_SCENE_STATE_CONTRACT
    assert payload["ok"] is True
    assert payload["real_input"] is False
    assert payload["continuous_real_input"] is False
    assert payload["ordinary_runner_integration"] is False
    assert payload["game_window_required"] is False
    assert payload["target_stable_across_frames"] is True
    assert payload["short_target_loss_tolerated"] is True
    assert payload["long_target_loss_stops_behavior"] is True
    assert payload["expired_scene_state_rejected"] is True
    assert payload["stale_detection_event_rejected"] is True
    assert payload["player_missing_rejects_drive"] is True
    assert payload["passed_scenario_count"] == payload["scenario_count"]


def test_toy_scene_state_render_and_write(tmp_path: Path) -> None:
    payload = run_toy_scene_state_matrix()
    text = render_toy_scene_state(payload)
    assert "Toy SceneState Foundation" in text
    assert "target stable across frames: True" in text
    assert "expired SceneState rejected: True" in text
    json_path, text_path = write_toy_scene_state(payload, tmp_path)
    assert json_path.is_file()
    assert text_path.is_file()
    assert "toy_scene_state_report_v0_1" in json_path.read_text(encoding="utf-8")
    assert "Toy SceneState Foundation" in text_path.read_text(encoding="utf-8")
