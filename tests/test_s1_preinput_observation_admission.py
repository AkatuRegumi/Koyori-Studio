"""Canonical S1 safety regression with recording sensor/input I/O only."""
import time

import pytest

from tests.test_s1_strategy_memory_product_loop import (
    FAMILIES, _RecordingWorld, _run_once, _saved_task, isolated_product_data,
)


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("fault", ["expired", "source_generation", "materialization", "unobserved"])
def test_invalid_before_observation_never_issues_or_learns(tmp_path, monkeypatch, family, fault):
    observe = _RecordingWorld.observe

    def sensor(self, phase="", **kwargs):
        raw = observe(self, phase=phase, **kwargs)
        if phase == "before_action":
            scene = raw["scene_state"]
            if fault == "expired":
                scene["expires_at_ms"] = int(time.monotonic() * 1000) - 1
            elif fault == "source_generation":
                scene["perception"]["frame_manifest"]["source_generation"] += 1
            elif fault == "materialization":
                scene["perception"]["frame_manifest"]["materialization_id"] += ":changed"
            else:
                parent, key = self.field.split(".")
                scene[parent].pop(key)
        return raw

    monkeypatch.setattr(_RecordingWorld, "observe", sensor)
    path = _saved_task(tmp_path, family)
    repository = tmp_path / "strategy.json"
    result = _run_once(path, repository, family)
    assert result["actions"] == []
    assert result["after"]["revision"] == 0 and not repository.exists()
    assert not result["episodes"]
    assert not any(c.get("committed") for c in result["commits"])
    assert result["driver_clean"]
    assert result["receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    detail = result["dispatch"]["dispatch"]["dispatch_receipt"]["detail"]
    expected = {
        "expired": "SEMANTIC_ACTION_BEFORE_SCENE_NOT_FRESH",
        "source_generation": "SEMANTIC_ACTION_BEFORE_SCENE_SOURCE_CHANGED",
        "materialization": "SEMANTIC_ACTION_BEFORE_SCENE_SOURCE_CHANGED",
        "unobserved": "SEMANTIC_ACTION_VERIFICATION_PATH_UNOBSERVED_BEFORE_INPUT",
    }
    assert detail == expected[fault]
