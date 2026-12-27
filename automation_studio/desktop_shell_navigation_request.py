from __future__ import annotations

"""Ephemeral C-end navigation handoff from Resident Conversation to Desktop Shell.

This module carries one explicit user-click navigation request to the already
existing Desktop Shell Learning Control Center. It is intentionally not a
learning workflow, review queue, durable product truth, or execution surface.

The request contains only the exact LWX workflow subject identity plus the
currently recommended Inspector route. Desktop Shell still re-reads current
LWX1/LWX2 truth before selecting the Inspector page, so this file cannot approve
review, author a Blueprint, arm verification, run input, admit, or promote.
"""

import json
import os
from pathlib import Path
import time
import uuid
from typing import Any, Mapping


DESKTOP_SHELL_NAVIGATION_REQUEST_SCHEMA = "koyori_desktop_shell_navigation_request_v0_1"
DESKTOP_SHELL_NAVIGATION_REQUEST_CONTRACT = (
    "single_slot_ephemeral_explicit_user_click_navigation_to_existing_learning_control_center_"
    "exact_lwx_subject_identity_current_inspector_route_hint_shell_revalidates_current_lwx_truth_"
    "no_review_submit_no_blueprint_authoring_no_verification_arm_no_run_no_input_no_admission_"
    "no_promotion_no_workflow_truth_no_hidden_queue_v0_1"
)
DESKTOP_SHELL_NAVIGATION_REQUEST_FILENAME = "koyori_desktop_shell_navigation.request.json"
DESKTOP_SHELL_NAVIGATION_MAX_AGE_MS = 60_000
DESKTOP_SHELL_NAVIGATION_FUTURE_SKEW_MS = 5_000

LEARNING_REVIEW_INSPECTOR_ROUTES = frozenset(
    {
        "grounding_review",
        "candidate_review",
        "verification_admission",
    }
)


class DesktopShellNavigationRequestError(ValueError):
    pass


def _text(value: Any, *, field: str) -> str:
    result = str(value or "").strip()
    if (
        not result
        or len(result) > 2048
        or any(ord(ch) < 32 for ch in result)
    ):
        raise DesktopShellNavigationRequestError(
            f"DESKTOP_SHELL_NAVIGATION_{field.upper()}_INVALID"
        )
    return result


def _request_path(state_dir: str | Path) -> Path:
    return Path(state_dir).expanduser().resolve(strict=False) / DESKTOP_SHELL_NAVIGATION_REQUEST_FILENAME


def _now_ms(value: int | None = None) -> int:
    return int(time.time() * 1000) if value is None else int(value)


def publish_learning_review_navigation_request(
    *,
    state_dir: str | Path,
    workflow_subject_id: str,
    recommended_inspector_route: str,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Publish one replaceable explicit navigation intent for Desktop Shell.

    This is a single-slot ephemeral UI rendezvous, not a queue. Repeated user
    clicks replace the previous unconsumed navigation request.
    """

    subject_id = _text(workflow_subject_id, field="workflow_subject_id")
    route = _text(recommended_inspector_route, field="recommended_inspector_route")
    if route not in LEARNING_REVIEW_INSPECTOR_ROUTES:
        raise DesktopShellNavigationRequestError(
            "DESKTOP_SHELL_NAVIGATION_INSPECTOR_ROUTE_UNSUPPORTED"
        )
    created_at_ms = _now_ms(now_ms)
    if created_at_ms <= 0:
        raise DesktopShellNavigationRequestError(
            "DESKTOP_SHELL_NAVIGATION_CREATED_AT_INVALID"
        )

    payload = {
        "schema": DESKTOP_SHELL_NAVIGATION_REQUEST_SCHEMA,
        "contract": DESKTOP_SHELL_NAVIGATION_REQUEST_CONTRACT,
        "request_id": "shell.navigation." + uuid.uuid4().hex,
        "request_kind": "learning_review",
        "source_surface": "resident_conversation",
        "workflow_subject_id": subject_id,
        "recommended_inspector_route": route,
        "created_at_ms": created_at_ms,
        "explicit_user_click": True,
        "review_submitted": False,
        "blueprint_materialized": False,
        "verification_armed": False,
        "canonical_run_submitted": False,
        "input_dispatched": False,
        "admission_submitted": False,
        "capability_promoted": False,
        "workflow_truth_created": False,
    }

    path = _request_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return dict(payload)


def consume_learning_review_navigation_request(
    *,
    state_dir: str | Path,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Consume at most one fresh request.

    The slot is removed before validation/use so a malformed, stale, or rejected
    request cannot turn into a repeated hidden navigation loop.
    """

    path = _request_path(state_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        return {}

    try:
        path.unlink()
    except OSError:
        # Fail closed: if single-consumption cannot be established, do not route.
        return {}

    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(value, Mapping):
        return {}
    payload = dict(value)
    if payload.get("schema") != DESKTOP_SHELL_NAVIGATION_REQUEST_SCHEMA:
        return {}
    if payload.get("request_kind") != "learning_review":
        return {}
    if payload.get("source_surface") != "resident_conversation":
        return {}
    if payload.get("explicit_user_click") is not True:
        return {}

    try:
        subject_id = _text(payload.get("workflow_subject_id"), field="workflow_subject_id")
        route = _text(
            payload.get("recommended_inspector_route"),
            field="recommended_inspector_route",
        )
    except DesktopShellNavigationRequestError:
        return {}
    if route not in LEARNING_REVIEW_INSPECTOR_ROUTES:
        return {}

    created_at_ms = int(payload.get("created_at_ms", 0) or 0)
    current_ms = _now_ms(now_ms)
    if (
        created_at_ms <= 0
        or created_at_ms > current_ms + DESKTOP_SHELL_NAVIGATION_FUTURE_SKEW_MS
        or current_ms - created_at_ms > DESKTOP_SHELL_NAVIGATION_MAX_AGE_MS
    ):
        return {}

    return {
        **payload,
        "workflow_subject_id": subject_id,
        "recommended_inspector_route": route,
        "consumed": True,
        "age_ms": max(0, current_ms - created_at_ms),
    }


__all__ = [
    "DESKTOP_SHELL_NAVIGATION_REQUEST_SCHEMA",
    "DESKTOP_SHELL_NAVIGATION_REQUEST_CONTRACT",
    "DESKTOP_SHELL_NAVIGATION_REQUEST_FILENAME",
    "DESKTOP_SHELL_NAVIGATION_MAX_AGE_MS",
    "LEARNING_REVIEW_INSPECTOR_ROUTES",
    "DesktopShellNavigationRequestError",
    "publish_learning_review_navigation_request",
    "consume_learning_review_navigation_request",
]
