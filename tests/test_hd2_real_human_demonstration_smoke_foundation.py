from __future__ import annotations

from pathlib import Path
import os
import subprocess
import sys

import pytest

from tools.hd2_real_human_demonstration_smoke import validate_recorded_episode_for_smoke


def _episode() -> dict:
    events = []
    seq = 0
    for control in ("VK_A", "VK_D", "VK_SPACE", "VK_ESCAPE"):
        events.append({"sequence": seq, "offset_ms": seq * 10, "device": "keyboard", "action": "key_down", "control": control})
        seq += 1
        events.append({"sequence": seq, "offset_ms": seq * 10, "device": "keyboard", "action": "key_up", "control": control})
        seq += 1
    events.append({"sequence": seq, "offset_ms": seq * 10, "device": "mouse", "action": "mouse_down", "control": "left", "x": 10, "y": 20, "coordinate_space": "bound_client"})
    seq += 1
    events.append({"sequence": seq, "offset_ms": seq * 10, "device": "mouse", "action": "mouse_up", "control": "left", "x": 10, "y": 20, "coordinate_space": "bound_client"})
    return {
        "episode_id": "hd2.real.test",
        "content_hash": "sha256:" + "1" * 64,
        "input_events": events,
        "scene_anchors": [
            {"phase": "before", "fresh": True},
            {"phase": "during", "fresh": True},
            {"phase": "after", "fresh": True},
        ],
    }


def test_hd2_real_smoke_episode_validation_requires_real_boundary_shape() -> None:
    result = validate_recorded_episode_for_smoke(_episode())
    assert result["ok"] is True
    assert result["input_event_count"] == 10
    assert result["keyboard_event_count"] == 8
    assert result["mouse_event_count"] == 2
    assert result["scene_phases"] == ["before", "during", "after"]
    assert result["target_window_filter_console_enter_rejected"] is True
    assert result["raw_input_is_capability_truth"] is False


def test_hd2_real_smoke_rejects_console_enter_leak() -> None:
    episode = _episode()
    episode["input_events"].append({
        "sequence": len(episode["input_events"]),
        "offset_ms": 120,
        "device": "keyboard",
        "action": "key_down",
        "control": "VK_RETURN",
    })
    with pytest.raises(RuntimeError, match="CONSOLE_ENTER_LEAKED"):
        validate_recorded_episode_for_smoke(episode)


def test_hd2_real_smoke_rejects_missing_during_scene() -> None:
    episode = _episode()
    episode["scene_anchors"] = [episode["scene_anchors"][0], episode["scene_anchors"][-1]]
    with pytest.raises(RuntimeError, match="BEFORE_DURING_AFTER"):
        validate_recorded_episode_for_smoke(episode)


def test_hd2_real_smoke_is_external_control_plane_harness_not_second_recording_stack() -> None:
    source = Path("tools/hd2_real_human_demonstration_smoke.py").read_text(encoding="utf-8")
    assert "ResidentLocalControlClient" in source
    assert "CONTROL_HUMAN_DEMONSTRATION_BEGIN" in source
    assert "CONTROL_HUMAN_DEMONSTRATION_END" in source
    assert "HumanDemonstrationRecordingSessionService(" not in source
    assert "SetWindowsHookExW" not in source
    assert "SendInput" not in source
    assert "pyautogui" not in source
    assert "pynput" not in source
    assert "runtime_plan.runner" not in source
    assert "CanonicalApplicationRunService" not in source
    assert "LearnedCapabilityRegistry" not in source


def test_hd2_real_smoke_uses_existing_resident_fresh_observation_configuration() -> None:
    source = Path("tools/hd2_real_human_demonstration_smoke.py").read_text(encoding="utf-8")
    assert "CONTROL_CONFIGURE_OBSERVATION" in source
    assert "koyori_resident_virtual_desktop_context.blueprint_v2.json" in source
    assert "LOW_FREQUENCY" in source or "OBSERVATION_MODE_LOW_FREQUENCY" in source
    assert "scene_sample_interval_ms" in source
    assert "CONTROL_ENVIRONMENT_SNAPSHOT" in source
    assert "_restore_observation" in source


def test_hd2_real_smoke_launcher_explicitly_declares_no_generated_input() -> None:
    text = Path("scripts/run_hd2_real_human_demonstration_smoke_keep_open.bat").read_text(encoding="utf-8")
    assert "REAL HUMAN INPUT" in text
    assert "does NOT generate keyboard or mouse input" in text
    assert "hd2_real_human_demonstration_smoke.py" in text


def test_hd2_real_smoke_direct_tool_bootstraps_project_root_before_product_imports() -> None:
    source = Path("tools/hd2_real_human_demonstration_smoke.py").read_text(encoding="utf-8")
    root_marker = "ROOT = Path(__file__).resolve().parents[1]"
    path_marker = "sys.path.insert(0, str(ROOT))"
    product_import = "from automation_studio.human_demonstration_episode_evidence import"
    assert root_marker in source
    assert path_marker in source
    assert source.index(root_marker) < source.index(product_import)
    assert source.index(path_marker) < source.index(product_import)


def test_hd2_real_smoke_direct_script_entry_imports_from_project_root() -> None:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "tools/hd2_real_human_demonstration_smoke.py", "--help"],
        cwd=Path.cwd(),
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Koyori HD2 first real human demonstration smoke" in completed.stdout


def test_hd2_real_smoke_waits_for_console_enter_release_before_restoring_target_focus() -> None:
    source = Path("tools/hd2_real_human_demonstration_smoke.py").read_text(encoding="utf-8")
    input_marker = 'input("Press ENTER here only AFTER completing the target-window demonstration... ")'
    release_marker = "_wait_for_virtual_key_release(VK_RETURN)"
    restore_marker = "_bring_to_front(hwnd)"
    input_pos = source.index(input_marker)
    release_pos = source.index(release_marker, input_pos)
    restore_pos = source.index(restore_marker, release_pos)
    assert input_pos < release_pos < restore_pos
    assert "HD2_SMOKE_CONSOLE_ENTER_RELEASE_TIMEOUT" in source
    assert "GetAsyncKeyState" in source
