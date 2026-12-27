from __future__ import annotations

from pathlib import Path

from automation_studio.manual_learning_control_input import (
    MANUAL_LEARNING_COMPLETE_HOTKEY,
    manual_learning_completion_suffix_sequences,
    strip_manual_learning_completion_suffix_for_commit,
)


def _events(*, releases: bool) -> list[dict]:
    rows = [
        {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_P"},
        {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_P"},
        {"sequence": 2, "offset_ms": 500, "device": "keyboard", "action": "key_down", "control": "VK_CONTROL"},
        {"sequence": 3, "offset_ms": 520, "device": "keyboard", "action": "key_down", "control": "VK_MENU"},
        {"sequence": 4, "offset_ms": 540, "device": "keyboard", "action": "key_down", "control": "VK_SHIFT"},
        {"sequence": 5, "offset_ms": 560, "device": "keyboard", "action": "key_down", "control": "VK_F10"},
    ]
    if releases:
        rows.extend([
            {"sequence": 6, "offset_ms": 580, "device": "keyboard", "action": "key_up", "control": "VK_F10"},
            {"sequence": 7, "offset_ms": 600, "device": "keyboard", "action": "key_up", "control": "VK_SHIFT"},
            {"sequence": 8, "offset_ms": 620, "device": "keyboard", "action": "key_up", "control": "VK_MENU"},
            {"sequence": 9, "offset_ms": 640, "device": "keyboard", "action": "key_up", "control": "VK_CONTROL"},
        ])
    return rows


def test_hotfix11_exact_reserved_terminal_chord_is_identified_with_or_without_release_events() -> None:
    assert MANUAL_LEARNING_COMPLETE_HOTKEY == "Ctrl+Alt+Shift+F10"
    assert manual_learning_completion_suffix_sequences(_events(releases=False)) == (2, 3, 4, 5)
    assert manual_learning_completion_suffix_sequences(_events(releases=True)) == tuple(range(2, 10))


def test_hotfix11_nonterminal_or_partial_chord_is_not_removed() -> None:
    partial = _events(releases=False)[:-1]
    assert manual_learning_completion_suffix_sequences(partial) == ()
    not_terminal = _events(releases=False) + [
        {"sequence": 6, "offset_ms": 700, "device": "keyboard", "action": "key_down", "control": "VK_X"}
    ]
    assert manual_learning_completion_suffix_sequences(not_terminal) == ()


def test_hotfix11_commit_view_resequences_without_mutating_source() -> None:
    source = _events(releases=False)
    clean, excluded = strip_manual_learning_completion_suffix_for_commit(source)
    assert [item["control"] for item in clean] == ["VK_P", "VK_P"]
    assert [item["sequence"] for item in clean] == [0, 1]
    assert excluded == (2, 3, 4, 5)
    assert [item["sequence"] for item in source] == list(range(6))


def test_hotfix11_shell_uses_shared_product_control_identity_and_mapper_has_no_acceptance_key_branch() -> None:
    shell = Path("automation_studio/koyori_desktop_shell.py").read_text(encoding="utf-8")
    mapper = Path("automation_studio/human_demonstration_primitive_mapper.py").read_text(encoding="utf-8")
    target = Path("tools/learning_workflow_ux_acceptance_target.py").read_text(encoding="utf-8")
    assert "from automation_studio.manual_learning_control_input import MANUAL_LEARNING_COMPLETE_HOTKEY" in shell
    assert "manual_learning_completion_suffix_sequences" in mapper
    assert '== "VK_P"' not in mapper
    assert "lwx_acceptance_open_hatch" not in mapper
    assert "Koyori LWX6 Manual Hatch Acceptance Target" not in mapper
    assert "VK_MANUAL = 0x50  # P" in target

def test_reserved_key_activity_immediately_before_completion_chord_is_preserved() -> None:
    events = [
        {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_F10"},
        {"sequence": 1, "offset_ms": 130, "device": "keyboard", "action": "key_up", "control": "VK_F10"},
        {"sequence": 2, "offset_ms": 500, "device": "keyboard", "action": "key_down", "control": "VK_CONTROL"},
        {"sequence": 3, "offset_ms": 520, "device": "keyboard", "action": "key_down", "control": "VK_MENU"},
        {"sequence": 4, "offset_ms": 540, "device": "keyboard", "action": "key_down", "control": "VK_SHIFT"},
        {"sequence": 5, "offset_ms": 560, "device": "keyboard", "action": "key_down", "control": "VK_F10"},
    ]
    assert manual_learning_completion_suffix_sequences(events) == (2, 3, 4, 5)
    kept, excluded = strip_manual_learning_completion_suffix_for_commit(events)
    assert excluded == (2, 3, 4, 5)
    assert [(item["action"], item["control"]) for item in kept] == [
        ("key_down", "VK_F10"),
        ("key_up", "VK_F10"),
    ]
    assert [item["sequence"] for item in kept] == [0, 1]

