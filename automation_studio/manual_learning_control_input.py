from __future__ import annotations

"""Manual-learning control-plane input identity and evidence sanitation.

The system-wide completion chord belongs to Koyori's learning control plane, not to
what the human is demonstrating.  The low-level human-input observer intentionally
runs while the exact target stays foreground, so the chord can be visible to that
observer before Resident stops the recording.  This module provides one version-
independent, product-control identity plus bounded helpers for excluding only the
terminal reserved chord from demonstration evidence.

It does not dispatch input, own Runtime/Runner authority, or infer the demonstrated
semantic action.
"""

from copy import deepcopy
from typing import Any, Mapping, Sequence


MANUAL_LEARNING_COMPLETE_HOTKEY = "Ctrl+Alt+Shift+F10"
MANUAL_LEARNING_COMPLETE_CONTROLS = frozenset(
    {"VK_CONTROL", "VK_MENU", "VK_SHIFT", "VK_F10"}
)
MANUAL_LEARNING_COMPLETE_REQUIRED_KEY_DOWNS = MANUAL_LEARNING_COMPLETE_CONTROLS
MANUAL_LEARNING_CONTROL_INPUT_CONTRACT = (
    "manual_learning_reserved_terminal_completion_chord_is_control_plane_not_demonstration_"
    "evidence_exact_terminal_suffix_only_no_semantic_action_guessing_no_runtime_runner_input_authority_v0_1"
)


def manual_learning_completion_suffix_sequences(
    events: Sequence[Mapping[str, Any]],
) -> tuple[int, ...]:
    """Return original event sequences belonging to the exact terminal completion chord.

    The reserved system-wide chord may be observed as only key-down events because
    WM_HOTKEY can trigger Resident's stop path before the user releases the keys.  It
    may also contain the matching key-up events if they arrive before the observer is
    disarmed.  We first bound the terminal run to reserved keyboard controls, then
    select the *shortest valid suffix* that still contains modifier key-downs followed
    by F10 key-down.  This prevents an immediately preceding demonstrated F10/modifier
    action from being swallowed merely because it uses a reserved control too.
    """

    normalized = [dict(item) for item in events if isinstance(item, Mapping)]
    if not normalized:
        return ()

    run_start = len(normalized)
    while run_start > 0:
        item = normalized[run_start - 1]
        if str(item.get("device", "")) != "keyboard":
            break
        if str(item.get("control", "")) not in MANUAL_LEARNING_COMPLETE_CONTROLS:
            break
        if str(item.get("action", "")) not in {"key_down", "key_up"}:
            break
        run_start -= 1

    terminal_run = normalized[run_start:]
    if not terminal_run:
        return ()

    selected: list[dict[str, Any]] | None = None
    for local_start in range(len(terminal_run) - 1, -1, -1):
        suffix = terminal_run[local_start:]
        if str(suffix[0].get("action", "")) != "key_down":
            continue

        first_down_index: dict[str, int] = {}
        for index, item in enumerate(suffix):
            if str(item.get("action", "")) != "key_down":
                continue
            control = str(item.get("control", ""))
            first_down_index.setdefault(control, index)

        if not MANUAL_LEARNING_COMPLETE_REQUIRED_KEY_DOWNS.issubset(first_down_index):
            continue
        f10_index = first_down_index["VK_F10"]
        if any(
            first_down_index[control] >= f10_index
            for control in ("VK_CONTROL", "VK_MENU", "VK_SHIFT")
        ):
            continue

        # A key-up before this suffix's first key-down for the same control belongs
        # to preceding activity, not to the completion chord.  Starting later would
        # already have failed the required-key-down check, so reject such overlap.
        invalid_overlap = False
        for index, item in enumerate(suffix):
            if str(item.get("action", "")) != "key_up":
                continue
            control = str(item.get("control", ""))
            if index < first_down_index.get(control, len(suffix) + 1):
                invalid_overlap = True
                break
        if invalid_overlap:
            continue

        selected = suffix
        break

    if selected is None:
        return ()

    sequences: list[int] = []
    for item in selected:
        try:
            sequences.append(int(item["sequence"]))
        except (KeyError, TypeError, ValueError):
            return ()
    return tuple(sequences)


def strip_manual_learning_completion_suffix_for_commit(
    events: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], tuple[int, ...]]:
    """Return commit-ready events with only the reserved terminal chord removed.

    Committed HD1 episodes require contiguous sequence numbers, so the returned copy
    is re-sequenced after exclusion.  The original excluded sequence identities are
    returned separately for diagnostics/audit.
    """

    excluded = set(manual_learning_completion_suffix_sequences(events))
    kept: list[dict[str, Any]] = []
    for raw in events:
        item = deepcopy(dict(raw))
        try:
            original_sequence = int(item["sequence"])
        except (KeyError, TypeError, ValueError):
            original_sequence = -1
        if original_sequence in excluded:
            continue
        item["sequence"] = len(kept)
        kept.append(item)
    return kept, tuple(sorted(excluded))


__all__ = [
    "MANUAL_LEARNING_COMPLETE_CONTROLS",
    "MANUAL_LEARNING_COMPLETE_HOTKEY",
    "MANUAL_LEARNING_COMPLETE_REQUIRED_KEY_DOWNS",
    "MANUAL_LEARNING_CONTROL_INPUT_CONTRACT",
    "manual_learning_completion_suffix_sequences",
    "strip_manual_learning_completion_suffix_for_commit",
]
