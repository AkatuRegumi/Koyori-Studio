from __future__ import annotations

"""Shared Guided Teaching action vocabulary and realization metadata.

This module is the single product-level contract for action kinds currently
realizable by Guided Teaching.  It contains source-neutral action identifiers,
normal primitive mapping metadata, parameter contracts, display metadata and
bounded deterministic Conversation phrases.

Keeping these facts together prevents a new action kind from being declared in
one layer while silently falling through a click/double-click ``if`` ladder in
another.  The contract itself owns no execution authority.
"""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any


ACTION_CLICK = "click"
ACTION_DOUBLE_CLICK = "double_click"


@dataclass(frozen=True)
class GuidedTeachingActionSpec:
    action_kind: str
    display_label: str
    runtime_op: str
    required_capabilities: tuple[str, ...]
    allowed_params: tuple[str, ...]
    default_params: tuple[tuple[str, Any], ...]
    conversation_patterns: tuple[str, ...] = ()
    conversation_reason_code: str = ""


GUIDED_TEACHING_ACTION_SPECS: dict[str, GuidedTeachingActionSpec] = {
    ACTION_CLICK: GuidedTeachingActionSpec(
        action_kind=ACTION_CLICK,
        display_label="点击",
        runtime_op="click_target",
        required_capabilities=("input_action", "mouse_action", "action_target_consumer"),
        allowed_params=("button", "duration"),
        default_params=(("button", "left"), ("duration", 0.0)),
        conversation_patterns=(
            r"点击(?:它|这个|一下)?",
            r"点(?:它|这个|一下)",
            r"(?<!double)(?<!double )(?<!double-)click it",
        ),
        conversation_reason_code="GTP3_EXPLICIT_CLICK_ACTION_PROPOSED",
    ),
    ACTION_DOUBLE_CLICK: GuidedTeachingActionSpec(
        action_kind=ACTION_DOUBLE_CLICK,
        display_label="双击",
        runtime_op="double_click_target",
        required_capabilities=("input_action", "mouse_action", "action_target_consumer", "complex_input"),
        allowed_params=("button", "interval_ms"),
        default_params=(("button", "left"), ("interval_ms", 80)),
        conversation_patterns=(
            r"双击(?:它|这个|一下)?",
            r"double[ -]?click(?:\s+(?:it|this))?",
        ),
        conversation_reason_code="GTP3_EXPLICIT_DOUBLE_CLICK_ACTION_PROPOSED",
    ),
}

SUPPORTED_ACTION_KINDS = frozenset(GUIDED_TEACHING_ACTION_SPECS)
CONVERSATIONAL_ACTION_KINDS = frozenset(
    action_kind
    for action_kind, spec in GUIDED_TEACHING_ACTION_SPECS.items()
    if spec.conversation_patterns
)


def guided_teaching_action_spec(action_kind: str) -> GuidedTeachingActionSpec | None:
    return GUIDED_TEACHING_ACTION_SPECS.get(str(action_kind or "").strip())


def guided_teaching_action_label(action_kind: str) -> str:
    normalized = str(action_kind or "").strip()
    spec = guided_teaching_action_spec(normalized)
    return spec.display_label if spec is not None else normalized


def guided_teaching_action_default_params(action_kind: str) -> dict[str, Any]:
    spec = guided_teaching_action_spec(action_kind)
    if spec is None:
        return {}
    return deepcopy(dict(spec.default_params))


__all__ = [
    "ACTION_CLICK",
    "ACTION_DOUBLE_CLICK",
    "GuidedTeachingActionSpec",
    "GUIDED_TEACHING_ACTION_SPECS",
    "SUPPORTED_ACTION_KINDS",
    "CONVERSATIONAL_ACTION_KINDS",
    "guided_teaching_action_spec",
    "guided_teaching_action_label",
    "guided_teaching_action_default_params",
]
