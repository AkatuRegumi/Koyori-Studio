from __future__ import annotations

"""Independent Ambient Learning (G2) graduation examiner.

The examiner owns only a harmless Win32 target and performs read-only Resident
status queries.  The human operates all Koyori product surfaces.  Examiner-only
private window messages may change the examiner's own target state so Ambient
Learning can observe a real visual transition without the examiner synthesizing
Koyori input, review, grounding, Blueprint, verification, or admission actions.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import ntpath
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.learning_session_provenance import (  # noqa: E402
    AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED,
    AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED,
    AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET,
    LEARNING_MODE_AUTONOMOUS_AMBIENT,
    LEARNING_STATE_ACTIVE,
    LEARNING_STATE_ARMED_PAUSED,
)
from automation_studio.resident_local_control import (  # noqa: E402
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_GROUNDING_REVIEW_RECEIPT,
    CONTROL_GROUNDING_REVIEW_STATUS,
    CONTROL_HEALTH,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS,
    CONTROL_LEARNING_STATUS,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import default_resident_state_dir  # noqa: E402


EXAM_SCHEMA = "ambient_learning_graduation_exam_v0_1"
EXAM_CONTRACT = (
    "independent_self_owned_external_target_examiner_readonly_resident_status_only_"
    "deferred_al1_idle_allowlist_pause_resume_plus_three_independent_product_ambient_sessions_"
    "real_visual_recurrence_gr2_human_review_existing_hd10c_hd10d_al2_explicit_human_primitive_"
    "correction_normal_saved_blueprint_existing_dr4_existing_hd12b_existing_hd10e_library_"
    "examiner_private_messages_only_mutate_own_target_no_learning_begin_stop_no_grounding_submit_"
    "no_realization_authoring_no_review_submit_no_verification_arm_no_admission_submit_no_goal_"
    "no_blueprint_submission_no_runtimeplan_no_runner_no_koyori_input_v0_1"
)
from tools.ambient_learning_graduation_target import (  # noqa: E402
    HOST_EXAMINER_ACK_ACTIVE,
    HOST_EXAMINER_ACK_INACTIVE,
    HOST_EXAMINER_SET_ACTIVE_MESSAGE,
    HOST_EXAMINER_SET_INACTIVE_MESSAGE,
    HOST_TITLE,
)

OBSERVATION_BLUEPRINT = "examples\\koyori_g2_ambient_lamp_semantic_observation.blueprint_v2.json"
DEFAULT_TIMEOUT_S = 45.0
IDLE_ACTIVE_TIMEOUT_S = 300.0
POST_TRANSITION_SAMPLE_TIMEOUT_S = 15.0
HUMAN_ARM_TIMEOUT_S = 300.0
HUMAN_SHORT_ACTION_TIMEOUT_S = 180.0
HUMAN_LONG_ACTION_TIMEOUT_S = 600.0
HOST_MESSAGE_TIMEOUT_MS = 5000
HOST_STATE_CONFIRM_TIMEOUT_S = 5.0
AGGREGATE_CONTROL_TIMEOUT_S = 8.0
POST_HUMAN_MUTATION_SNAPSHOT_TIMEOUT_S = 30.0
G2_EXPECTED_SEMANTIC_ROLE = "activate_ambient_lamp"
G2_EXPECTED_ENVIRONMENT_CONTRACT = "env.ui.ambient_lamp_control.v1"


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    temp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise RuntimeError(f"G2_JSON_OBJECT_REQUIRED:{path}")
    return dict(payload)


def _control_result(response: Mapping[str, Any], *, operation: str) -> dict[str, Any]:
    if response.get("ok") is not True:
        raise RuntimeError(f"G2_{operation}_FAILED:{response.get('reason', '')}:{response.get('result', {})}")
    result = response.get("result")
    if not isinstance(result, Mapping):
        raise RuntimeError(f"G2_{operation}_RESULT_REQUIRED")
    return dict(result)


def _client(project_root: Path, *, timeout_s: float = 3.0) -> ResidentLocalControlClient:
    return ResidentLocalControlClient(default_resident_state_dir(cwd=project_root), timeout_s=timeout_s)


def _learning_snapshot(project_root: Path) -> dict[str, Any]:
    """Read only the timing-critical Ambient Learning status surface.

    G2 session pacing must not depend on unrelated Grounding / Candidate / Review /
    Admission aggregate queries.  The product's 60-second idle gate remains the
    authority; this helper only narrows examiner polling to the existing read-only
    learning status endpoint.
    """

    learning = _control_result(
        _client(project_root).request(CONTROL_LEARNING_STATUS, {"refresh": True}),
        operation="LEARNING_STATUS",
    )
    eligibility = learning.get("eligibility") if isinstance(learning.get("eligibility"), Mapping) else {}
    orchestration = learning.get("orchestration") if isinstance(learning.get("orchestration"), Mapping) else {}
    return {
        "learning_armed": bool(learning.get("armed", False)),
        "learning_session_id": str(learning.get("session_id", "") or ""),
        "learning_mode": str(learning.get("mode", "") or ""),
        "learning_state": str(learning.get("state", "") or ""),
        "eligibility_reason": str(eligibility.get("reason", "") or ""),
        "foreground_process_executable": str(eligibility.get("foreground_process_executable", "") or ""),
        "user_idle_ms": int(eligibility.get("user_idle_ms", 0) or 0),
        "ambient_sample_count": int(orchestration.get("ambient_sample_count", 0) or 0),
    }


def _resident_snapshot(project_root: Path) -> dict[str, Any]:
    # Aggregate lifecycle projections can briefly wait behind an explicit durable
    # human mutation.  A single 3 s read timeout immediately after GR2 Grounded
    # must not turn a committed human decision into an examiner false negative.
    client = _client(project_root, timeout_s=AGGREGATE_CONTROL_TIMEOUT_S)
    health = _control_result(client.request(CONTROL_HEALTH), operation="HEALTH")
    learning = _control_result(client.request(CONTROL_LEARNING_STATUS, {"refresh": True}), operation="LEARNING_STATUS")
    consolidation = _control_result(
        client.request(CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS), operation="AMBIENT_CONSOLIDATION_STATUS"
    )
    grounding = _control_result(client.request(CONTROL_GROUNDING_REVIEW_STATUS), operation="GROUNDING_REVIEW_STATUS")
    verification = _control_result(
        client.request(CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS), operation="CANDIDATE_STATUS"
    )
    review = _control_result(
        client.request(CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS), operation="REALIZATION_REVIEW_STATUS"
    )
    admission = _control_result(
        client.request(CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS), operation="ADMISSION_STATUS"
    )
    eligibility = learning.get("eligibility") if isinstance(learning.get("eligibility"), Mapping) else {}
    orchestration = learning.get("orchestration") if isinstance(learning.get("orchestration"), Mapping) else {}
    return {
        "process_id": int(health.get("process_id", 0) or 0),
        "learning_armed": bool(learning.get("armed", False)),
        "learning_session_id": str(learning.get("session_id", "") or ""),
        "learning_mode": str(learning.get("mode", "") or ""),
        "learning_state": str(learning.get("state", "") or ""),
        "eligibility_reason": str(eligibility.get("reason", "") or ""),
        "foreground_process_executable": str(eligibility.get("foreground_process_executable", "") or ""),
        "user_idle_ms": int(eligibility.get("user_idle_ms", 0) or 0),
        "ambient_sample_count": int(orchestration.get("ambient_sample_count", 0) or 0),
        "ambient_observation_count": int(consolidation.get("observation_count", 0) or 0),
        "ambient_transition_count": int(consolidation.get("transition_count", 0) or 0),
        "ambient_visual_change_transition_count": int(consolidation.get("visual_change_transition_count", 0) or 0),
        "ambient_stable_pattern_count": int(consolidation.get("stable_pattern_count", 0) or 0),
        "ambient_grounding_review_submitted_pattern_count": int(
            consolidation.get("grounding_review_submitted_pattern_count", 0) or 0
        ),
        "grounding_pending_count": int(grounding.get("pending_request_count", 0) or 0),
        "grounding_completed_count": int(grounding.get("completed_request_count", 0) or 0),
        "verification_arm_count": int(verification.get("verification_arm_count", 0) or 0),
        "armed_verification_count": int(verification.get("armed_verification_count", 0) or 0),
        "evidence_complete_arm_count": int(verification.get("evidence_complete_arm_count", 0) or 0),
        "realization_review_record_count": int(review.get("record_count", 0) or 0),
        "realization_review_approved_count": int(review.get("approved_count", 0) or 0),
        "approved_admission_count": int(admission.get("approved_admission_count", 0) or 0),
        "library_membership_install_count": int(admission.get("library_membership_install_count", 0) or 0),
        "library_revision": int(admission.get("library_revision", -1) or -1),
        "armed_verifications": list(verification.get("armed_verifications", []) or []),
    }


def evaluate_al1_pause_resume(
    idle_paused: Mapping[str, Any], active: Mapping[str, Any], scope_paused: Mapping[str, Any]
) -> dict[str, Any]:
    idle_ok = (
        idle_paused.get("learning_mode") == LEARNING_MODE_AUTONOMOUS_AMBIENT
        and idle_paused.get("learning_state") == LEARNING_STATE_ARMED_PAUSED
        and idle_paused.get("eligibility_reason") == AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET
    )
    active_ok = (
        active.get("learning_mode") == LEARNING_MODE_AUTONOMOUS_AMBIENT
        and active.get("learning_state") == LEARNING_STATE_ACTIVE
        and active.get("eligibility_reason") == AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED
    )
    scope_ok = (
        scope_paused.get("learning_mode") == LEARNING_MODE_AUTONOMOUS_AMBIENT
        and scope_paused.get("learning_state") == LEARNING_STATE_ARMED_PAUSED
        and scope_paused.get("eligibility_reason") == AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED
    )
    return {"ok": bool(idle_ok and active_ok and scope_ok), "idle_pause_ok": idle_ok, "active_ok": active_ok, "scope_pause_ok": scope_ok}


def _ambient_pending_reviews(project_root: Path, *, limit: int = 100) -> dict[str, Any]:
    return _control_result(
        _client(project_root).request(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": int(limit)}),
        operation="GROUNDING_REVIEW_PENDING",
    )


def _ambient_review_receipt(project_root: Path, request_id: str) -> dict[str, Any]:
    return _control_result(
        _client(project_root).request(CONTROL_GROUNDING_REVIEW_RECEIPT, {"request_id": str(request_id)}),
        operation="GROUNDING_REVIEW_RECEIPT",
    )


def find_current_ambient_recurrence_request(
    pending: Mapping[str, Any], current_session_ids: list[str] | tuple[str, ...]
) -> dict[str, Any]:
    required = {str(value).strip() for value in current_session_ids if str(value).strip()}
    if len(required) < 3:
        return {}
    matches: list[dict[str, Any]] = []
    for raw in list(pending.get("pending_requests", []) or []):
        if not isinstance(raw, Mapping):
            continue
        request = dict(raw)
        if str(request.get("review_source_kind", "") or "") != "ambient_stable_recurrence_pattern":
            continue
        context = request.get("review_context") if isinstance(request.get("review_context"), Mapping) else {}
        source_sessions = {str(value).strip() for value in list(context.get("source_learning_session_ids", []) or []) if str(value).strip()}
        if not required.issubset(source_sessions):
            continue
        if int(context.get("distinct_learning_session_count", 0) or 0) < 3:
            continue
        if not str(context.get("transition_support_signature_hash", "") or "").startswith("sha256:"):
            continue
        matches.append(request)
    if not matches:
        return {}
    matches.sort(key=lambda item: (int(item.get("created_at_ms", 0) or 0), str(item.get("request_id", "") or "")), reverse=True)
    return matches[0]


def evaluate_current_ambient_recurrence(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    pending: Mapping[str, Any],
    current_session_ids: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    visual_delta = int(after.get("ambient_visual_change_transition_count", 0) or 0) - int(
        before.get("ambient_visual_change_transition_count", 0) or 0
    )
    request = find_current_ambient_recurrence_request(pending, current_session_ids)
    context = request.get("review_context") if isinstance(request.get("review_context"), Mapping) else {}
    return {
        "ok": visual_delta >= 3 and bool(request),
        "visual_change_transition_delta": visual_delta,
        "stable_pattern_count": int(after.get("ambient_stable_pattern_count", 0) or 0),
        "grounding_review_submitted_pattern_count": int(after.get("ambient_grounding_review_submitted_pattern_count", 0) or 0),
        "current_session_ids": sorted({str(value) for value in current_session_ids if str(value)}),
        "matching_request_id": str(request.get("request_id", "") or ""),
        "matching_review_subject_id": str(request.get("review_subject_id", "") or ""),
        "matching_source_pattern_hash": str(request.get("source_pattern_hash", "") or ""),
        "matching_distinct_learning_session_count": int(context.get("distinct_learning_session_count", 0) or 0),
    }


def _wait_current_ambient_recurrence(
    project_root: Path,
    *,
    baseline: Mapping[str, Any],
    current_session_ids: list[str],
    timeout_s: float,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last_snapshot: dict[str, Any] = {}
    last_pending: dict[str, Any] = {}
    last_eval: dict[str, Any] = {}
    while time.monotonic() < deadline:
        try:
            last_snapshot = _resident_snapshot(project_root)
            last_pending = _ambient_pending_reviews(project_root, limit=100)
            last_eval = evaluate_current_ambient_recurrence(baseline, last_snapshot, last_pending, current_session_ids)
            if last_eval.get("ok") is True:
                return last_snapshot, last_pending, last_eval
        except Exception:
            pass
        time.sleep(0.25)
    return last_snapshot, last_pending, last_eval


def _wait_grounding_receipt(project_root: Path, request_id: str, timeout_s: float) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        try:
            last = _ambient_review_receipt(project_root, request_id)
            if str(last.get("request_id", "") or "") == str(request_id):
                return last
        except Exception:
            pass
        time.sleep(0.25)
    return last


def _ambient_realization_candidates(project_root: Path) -> dict[str, Any]:
    return _control_result(
        _client(project_root, timeout_s=AGGREGATE_CONTROL_TIMEOUT_S).request(
            CONTROL_AMBIENT_REALIZATION_CANDIDATES, {}
        ),
        operation="AMBIENT_REALIZATION_CANDIDATES",
    )


def _realization_review_status(project_root: Path) -> dict[str, Any]:
    return _control_result(
        _client(project_root, timeout_s=AGGREGATE_CONTROL_TIMEOUT_S).request(
            CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS
        ),
        operation="REALIZATION_REVIEW_STATUS",
    )


def find_approved_g2_realization_review(
    realization: Mapping[str, Any], review_status: Mapping[str, Any]
) -> dict[str, Any]:
    source_set_hash = str(realization.get("source_set_hash", "") or "").strip()
    candidate_ids = {
        str(item.get("candidate_id", "") or "").strip()
        for item in list(realization.get("candidates", []) or [])
        if isinstance(item, Mapping)
        and str(item.get("source_kind", "") or "") == "ambient_learning"
        and str(item.get("semantic_action_role", "") or "") == G2_EXPECTED_SEMANTIC_ROLE
        and str(item.get("environment_contract_id", "") or "") == G2_EXPECTED_ENVIRONMENT_CONTRACT
        and str(item.get("candidate_id", "") or "").strip()
    }
    if not source_set_hash or not candidate_ids:
        return {}
    matches: list[dict[str, Any]] = []
    for raw in list(review_status.get("records", []) or []):
        if not isinstance(raw, Mapping):
            continue
        record = dict(raw)
        if str(record.get("status", "") or "") != "APPROVED":
            continue
        if str(record.get("review_decision", "") or "") != "approve":
            continue
        if str(record.get("source_set_hash", "") or "") != source_set_hash:
            continue
        if str(record.get("source_candidate_id", "") or "") not in candidate_ids:
            continue
        if not str(record.get("source_capability_candidate_grounding_resolution_id", "") or "").strip():
            continue
        if not str(record.get("final_blueprint_sha256", "") or "").startswith("sha256:"):
            continue
        if not str(record.get("target_path", "") or "").strip():
            continue
        matches.append(record)
    if not matches:
        return {}
    matches.sort(
        key=lambda item: (int(item.get("reviewed_at_ms", 0) or 0), str(item.get("review_id", "") or "")),
        reverse=True,
    )
    return matches[0]


def _wait_approved_g2_realization_review(project_root: Path, timeout_s: float) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last_realization: dict[str, Any] = {}
    last_review: dict[str, Any] = {}
    while time.monotonic() < deadline:
        try:
            last_realization = _ambient_realization_candidates(project_root)
            review_status = _realization_review_status(project_root)
            last_review = find_approved_g2_realization_review(last_realization, review_status)
            if last_review:
                return last_realization, last_review
        except Exception:
            pass
        time.sleep(0.25)
    return last_realization, last_review


def _normalized_path_identity(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return ntpath.normcase(ntpath.normpath(text.replace("/", "\\")))


def find_matching_g2_verification_arm(
    candidate_status: Mapping[str, Any], approved_review: Mapping[str, Any]
) -> dict[str, Any]:
    expected_source = str(approved_review.get("source_set_hash", "") or "")
    expected_resolution = str(
        approved_review.get("source_capability_candidate_grounding_resolution_id", "") or ""
    )
    expected_sha = str(approved_review.get("final_blueprint_sha256", "") or "")
    expected_path = _normalized_path_identity(approved_review.get("target_path"))
    if not all((expected_source, expected_resolution, expected_sha, expected_path)):
        return {}
    matches = []
    for raw in list(candidate_status.get("armed_verifications", []) or []):
        if not isinstance(raw, Mapping):
            continue
        arm = dict(raw)
        if str(arm.get("source_set_hash", "") or "") != expected_source:
            continue
        if str(arm.get("source_capability_candidate_grounding_resolution_id", "") or "") != expected_resolution:
            continue
        if str(arm.get("blueprint_sha256", "") or "") != expected_sha:
            continue
        if _normalized_path_identity(arm.get("blueprint_path")) != expected_path:
            continue
        matches.append(arm)
    if not matches:
        return {}
    matches.sort(key=lambda item: str(item.get("arm_id", "") or ""))
    return matches[0]


def _candidate_status(project_root: Path) -> dict[str, Any]:
    return _control_result(
        _client(project_root, timeout_s=AGGREGATE_CONTROL_TIMEOUT_S).request(
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS
        ),
        operation="CANDIDATE_STATUS",
    )


def _wait_matching_g2_verification_arm(
    project_root: Path, approved_review: Mapping[str, Any], timeout_s: float
) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last_status: dict[str, Any] = {}
    last_arm: dict[str, Any] = {}
    while time.monotonic() < deadline:
        try:
            last_status = _candidate_status(project_root)
            last_arm = find_matching_g2_verification_arm(last_status, approved_review)
            if last_arm:
                return last_status, last_arm
        except Exception:
            pass
        time.sleep(0.25)
    return last_status, last_arm


def evaluate_realization_admission_progress(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    realization_review_already_proven: bool = False,
) -> dict[str, Any]:
    review_delta = int(after.get("realization_review_record_count", 0) or 0) - int(before.get("realization_review_record_count", 0) or 0)
    approved_review_delta = int(after.get("realization_review_approved_count", 0) or 0) - int(
        before.get("realization_review_approved_count", 0) or 0
    )
    evidence_delta = int(after.get("evidence_complete_arm_count", 0) or 0) - int(before.get("evidence_complete_arm_count", 0) or 0)
    admission_delta = int(after.get("approved_admission_count", 0) or 0) - int(before.get("approved_admission_count", 0) or 0)
    membership_delta = int(after.get("library_membership_install_count", 0) or 0) - int(
        before.get("library_membership_install_count", 0) or 0
    )
    return {
        "ok": (bool(realization_review_already_proven) or (review_delta > 0 and approved_review_delta > 0))
        and evidence_delta > 0 and admission_delta > 0 and membership_delta > 0,
        "realization_review_already_proven": bool(realization_review_already_proven),
        "realization_review_delta": review_delta,
        "approved_realization_review_delta": approved_review_delta,
        "evidence_complete_arm_delta": evidence_delta,
        "approved_admission_delta": admission_delta,
        "library_membership_delta": membership_delta,
    }




def _snapshot_brief(snapshot: Mapping[str, Any]) -> str:
    return (
        f"armed={bool(snapshot.get('learning_armed', False))} "
        f"mode={snapshot.get('learning_mode', '')!s} "
        f"state={snapshot.get('learning_state', '')!s} "
        f"reason={snapshot.get('eligibility_reason', '')!s} "
        f"foreground={snapshot.get('foreground_process_executable', '')!s} "
        f"idle_ms={int(snapshot.get('user_idle_ms', 0) or 0)}"
    )


def _human_ready_gate(message: str) -> None:  # pragma: no cover - interactive only
    try:
        input(f"\n[READY] {message} Press Enter when ready to begin this step... ")
    except EOFError:
        # Non-interactive invocation can still rely on the bounded observation timeout.
        pass


def _wait_snapshot(project_root: Path, predicate: Callable[[Mapping[str, Any]], bool], timeout_s: float) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        try:
            last = _resident_snapshot(project_root)
            if predicate(last):
                return last
        except Exception:
            pass
        time.sleep(0.25)
    return last


def _wait_learning_snapshot(
    project_root: Path,
    predicate: Callable[[Mapping[str, Any]], bool],
    timeout_s: float,
) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last: dict[str, Any] = {}
    last_error = ""
    while time.monotonic() < deadline:
        try:
            last = _learning_snapshot(project_root)
            last_error = ""
            if predicate(last):
                return last
        except Exception as exc:
            last_error = f"{type(exc).__name__}:{exc}"
        time.sleep(0.25)
    if last_error:
        last = dict(last)
        last["examiner_last_learning_status_error"] = last_error
    return last


def _wait_state(path: Path, predicate: Callable[[Mapping[str, Any]], bool], timeout_s: float) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                last = _read_json(path)
                if predicate(last):
                    return last
            except Exception:
                pass
        time.sleep(0.1)
    return last


def _send_host_message_confirmed(
    hwnd: int,
    message: int,
    *,
    expected_pid: int,
    expected_ack: int,
) -> None:  # pragma: no cover - Windows only
    """Synchronously mutate only the examiner-owned target and require an ACK.

    ``PostMessageW`` only proves that Windows accepted a queue entry; it does not prove
    that the target window processed the private message.  G2 must not fail after a
    real 60-second idle wait because of that asynchronous gap.  ``SendMessageTimeoutW``
    keeps the same authority boundary (the examiner's own HWND only) while returning
    an explicit result from that HWND's WndProc.
    """

    if os.name != "nt":
        raise RuntimeError("G2_WINDOWS_REQUIRED")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    get_pid = user32.GetWindowThreadProcessId
    get_pid.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    get_pid.restype = wintypes.DWORD
    actual_pid = wintypes.DWORD(0)
    if not get_pid(wintypes.HWND(int(hwnd)), ctypes.byref(actual_pid)):
        raise RuntimeError(f"G2_HOST_PID_QUERY_FAILED:{ctypes.get_last_error()}")
    if int(actual_pid.value) != int(expected_pid):
        raise RuntimeError(f"G2_HOST_PID_MISMATCH:expected={expected_pid}:actual={actual_pid.value}")

    send = user32.SendMessageTimeoutW
    send.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    send.restype = ctypes.c_void_p
    SMTO_BLOCK = 0x0001
    SMTO_ABORTIFHUNG = 0x0002
    result = ctypes.c_size_t(0)
    ok = send(
        wintypes.HWND(int(hwnd)), wintypes.UINT(int(message)), 0, 0,
        SMTO_BLOCK | SMTO_ABORTIFHUNG, HOST_MESSAGE_TIMEOUT_MS, ctypes.byref(result),
    )
    if not ok:
        raise RuntimeError(f"G2_HOST_MESSAGE_TIMEOUT_OR_FAILURE:{ctypes.get_last_error()}")
    if int(result.value) != int(expected_ack):
        raise RuntimeError(f"G2_HOST_MESSAGE_ACK_MISMATCH:expected={expected_ack}:actual={result.value}")


def _launch_host(project_root: Path, run_dir: Path) -> tuple[subprocess.Popen, dict[str, Any], Path]:
    token = secrets.token_hex(16)
    state_file = run_dir / "ambient_target.host_state.json"
    base_python = str(getattr(sys, "_base_executable", "") or sys.executable)
    target_script = Path(__file__).resolve().with_name("ambient_learning_graduation_target.py")
    proc = subprocess.Popen(
        [base_python, str(target_script), "--state-file", str(state_file), "--token", token],
        cwd=project_root,
        stdout=subprocess.PIPE,
        stderr=(run_dir / "ambient_target.stderr.log").open("w", encoding="utf-8"),
        text=True,
        bufsize=1,
    )
    if proc.stdout is None:
        raise RuntimeError("G2_HOST_STDOUT_UNAVAILABLE")
    line = proc.stdout.readline().strip()
    info = json.loads(line) if line else {}
    if not isinstance(info, Mapping) or info.get("ok") is not True:
        raise RuntimeError(f"G2_HOST_START_FAILED:{info}")
    return proc, dict(info), state_file


def _close_host(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)


def _run_ambient_session(
    project_root: Path,
    *,
    session_index: int,
    host_info: Mapping[str, Any],
    state_path: Path,
    require_scope_pause: bool,
) -> dict[str, Any]:  # pragma: no cover - Windows interactive only
    hwnd = int(host_info["hwnd"])
    exe = str(host_info["process_executable"])
    allow_name = ntpath.basename(exe) or exe
    _send_host_message_confirmed(
        hwnd, HOST_EXAMINER_SET_INACTIVE_MESSAGE,
        expected_pid=int(host_info["pid"]), expected_ack=HOST_EXAMINER_ACK_INACTIVE,
    )
    _wait_state(state_path, lambda s: s.get("lamp_active") is False, HOST_STATE_CONFIRM_TIMEOUT_S)
    print(f"\n[AMBIENT SESSION {session_index}/3]")
    print("  In Desktop Shell -> Ambient Learning:")
    print(f"    Allowed App: {allow_name}")
    print(f"    (Target process path for reference: {exe})")
    print("    Idle threshold: 60 seconds")
    print("    Start read-only Ambient Learning, then click the Ambient Graduation target window.")
    print("    Do not touch mouse/keyboard after focusing the target. Examiner will wait for the real idle gate.")
    print("    The examiner does NOT grade how quickly you operate the UI; the timer below is only a generous safety bound.")
    _human_ready_gate(f"Ambient session {session_index}/3 setup is ready.")

    armed = _wait_learning_snapshot(
        project_root,
        lambda s: bool(s.get("learning_armed")) and s.get("learning_mode") == LEARNING_MODE_AUTONOMOUS_AMBIENT,
        HUMAN_ARM_TIMEOUT_S,
    )
    if not armed.get("learning_armed") or armed.get("learning_mode") != LEARNING_MODE_AUTONOMOUS_AMBIENT:
        print(f"[DIAG] Last learning snapshot before arm timeout: {_snapshot_brief(armed)}")
        raise RuntimeError(f"G2_SESSION_{session_index}_NOT_ARMED:{_snapshot_brief(armed)}")
    idle_paused = _wait_learning_snapshot(
        project_root,
        lambda s: s.get("learning_state") == LEARNING_STATE_ARMED_PAUSED
        and s.get("eligibility_reason") == AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET,
        HUMAN_SHORT_ACTION_TIMEOUT_S,
    )
    if idle_paused.get("eligibility_reason") != AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET:
        raise RuntimeError(f"G2_SESSION_{session_index}_IDLE_PAUSE_NOT_OBSERVED:{idle_paused}")
    print("[OK] ARMED_PAUSED / AMBIENT_IDLE_THRESHOLD_NOT_MET observed. Finish any remaining target focus now, then keep hands off the computer...")
    print("[INFO] Examiner allows up to 300 seconds here; only Koyori's real >=60-second idle eligibility gate is graded.")
    active = _wait_learning_snapshot(
        project_root,
        lambda s: s.get("learning_state") == LEARNING_STATE_ACTIVE
        and s.get("eligibility_reason") == AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED,
        IDLE_ACTIVE_TIMEOUT_S,
    )
    if active.get("learning_state") != LEARNING_STATE_ACTIVE:
        print(f"[DIAG] Last learning snapshot before ACTIVE timeout: {_snapshot_brief(active)}")
        raise RuntimeError(f"G2_SESSION_{session_index}_ACTIVE_NOT_REACHED:{active}")
    print(f"[OK] ACTIVE after idle={active.get('user_idle_ms', 0)} ms. Waiting for baseline samples...")
    active_sample_count = int(active.get("ambient_sample_count", 0) or 0)
    before_transition = _wait_learning_snapshot(
        project_root,
        lambda s: int(s.get("ambient_sample_count", 0) or 0) >= active_sample_count + 2,
        POST_TRANSITION_SAMPLE_TIMEOUT_S,
    )
    sample_before = int(before_transition.get("ambient_sample_count", active.get("ambient_sample_count", 0)) or 0)
    _send_host_message_confirmed(
        hwnd, HOST_EXAMINER_SET_ACTIVE_MESSAGE,
        expected_pid=int(host_info["pid"]), expected_ack=HOST_EXAMINER_ACK_ACTIVE,
    )
    host_active = _wait_state(state_path, lambda s: s.get("lamp_active") is True, HOST_STATE_CONFIRM_TIMEOUT_S)
    if host_active.get("lamp_active") is not True:
        raise RuntimeError(
            f"G2_SESSION_{session_index}_TARGET_TRANSITION_FAILED:"
            f"state={host_active}:hwnd={hwnd}:pid={host_info.get('pid')}"
        )
    after_transition = _wait_learning_snapshot(
        project_root,
        lambda s: int(s.get("ambient_sample_count", 0) or 0) >= sample_before + 2,
        POST_TRANSITION_SAMPLE_TIMEOUT_S,
    )
    if int(after_transition.get("ambient_sample_count", 0) or 0) < sample_before + 2:
        raise RuntimeError(f"G2_SESSION_{session_index}_POST_TRANSITION_SAMPLE_MISSING:{after_transition}")
    print("[OK] Real read-only Ambient samples observed across examiner-owned visual transition.")

    scope_paused: dict[str, Any] = {}
    if require_scope_pause:
        print("[ACTION] Switch specifically to File Explorer (explorer.exe), Notepad, or another process that is NOT python.exe.")
        print("         Do NOT switch to Koyori/Desktop Shell for this check: in the current development build it is also hosted by python.exe,")
        print("         so it remains inside the same application allowlist as the Graduation target. Do NOT stop Ambient yet.")
        scope_paused = _wait_learning_snapshot(
            project_root,
            lambda s: s.get("learning_state") == LEARNING_STATE_ARMED_PAUSED
            and s.get("eligibility_reason") == AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED,
            HUMAN_SHORT_ACTION_TIMEOUT_S,
        )
        if scope_paused.get("eligibility_reason") != AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED:
            foreground = str(scope_paused.get("foreground_process_executable", "") or "")
            if ntpath.basename(foreground).casefold() == allow_name.casefold():
                print(
                    f"[HINT] Foreground is still allowlisted as {allow_name}. "
                    "Koyori/Desktop Shell is not a valid pause target in this exam because it shares python.exe; use File Explorer (explorer.exe)."
                )
            raise RuntimeError(f"G2_SESSION_{session_index}_SCOPE_PAUSE_NOT_OBSERVED:{scope_paused}")
        print("[OK] ARMED_PAUSED / AMBIENT_FOREGROUND_APPLICATION_NOT_ALLOWED observed.")

    print("[ACTION] Return to Desktop Shell and press 'Stop Ambient Learning'.")
    stopped = _wait_learning_snapshot(project_root, lambda s: not bool(s.get("learning_armed")), HUMAN_SHORT_ACTION_TIMEOUT_S)
    if stopped.get("learning_armed"):
        raise RuntimeError(f"G2_SESSION_{session_index}_STOP_NOT_OBSERVED")
    _send_host_message_confirmed(
        hwnd, HOST_EXAMINER_SET_INACTIVE_MESSAGE,
        expected_pid=int(host_info["pid"]), expected_ack=HOST_EXAMINER_ACK_INACTIVE,
    )
    _wait_state(state_path, lambda s: s.get("lamp_active") is False, HOST_STATE_CONFIRM_TIMEOUT_S)
    return {"idle_paused": idle_paused, "active": active, "scope_paused": scope_paused, "after_transition": after_transition, "stopped": stopped}



def _latest_grounding_resume_report(project_root: Path) -> tuple[Path, dict[str, Any]]:
    root = project_root / "runs" / "latest" / "ambient_learning_graduation_exam"
    candidates = sorted(root.glob("*/latest_report.json"), reverse=True) if root.exists() else []
    for path in candidates:
        try:
            payload = _read_json(path)
        except Exception:
            continue
        if payload.get("schema") != EXAM_SCHEMA:
            continue
        recurrence = payload.get("ambient_recurrence") if isinstance(payload.get("ambient_recurrence"), Mapping) else {}
        evaluation = recurrence.get("evaluation") if isinstance(recurrence.get("evaluation"), Mapping) else {}
        request_id = str(evaluation.get("matching_request_id", "") or "")
        sessions = payload.get("sessions") if isinstance(payload.get("sessions"), list) else []
        current_session_ids = [
            str(item.get("active", {}).get("learning_session_id", "") or "")
            for item in sessions
            if isinstance(item, Mapping) and isinstance(item.get("active"), Mapping)
        ]
        al1 = payload.get("al1_product_gate") if isinstance(payload.get("al1_product_gate"), Mapping) else {}
        if evaluation.get("ok") is True and al1.get("ok") is True and request_id and len({x for x in current_session_ids if x}) == 3:
            return path, payload
    raise RuntimeError("G2_RESUME_NO_PRIOR_CURRENT_RUN_RECURRENCE_REPORT")


def _validate_grounded_resume_receipt(project_root: Path, report: Mapping[str, Any]) -> dict[str, Any]:
    recurrence = report.get("ambient_recurrence") if isinstance(report.get("ambient_recurrence"), Mapping) else {}
    evaluation = recurrence.get("evaluation") if isinstance(recurrence.get("evaluation"), Mapping) else {}
    request_id = str(evaluation.get("matching_request_id", "") or "")
    sessions = report.get("sessions") if isinstance(report.get("sessions"), list) else []
    current_session_ids = [
        str(item.get("active", {}).get("learning_session_id", "") or "")
        for item in sessions
        if isinstance(item, Mapping) and isinstance(item.get("active"), Mapping)
    ]
    if not request_id or len({x for x in current_session_ids if x}) != 3:
        raise RuntimeError("G2_RESUME_PRIOR_SESSION_PROOF_INVALID")
    receipt = _ambient_review_receipt(project_root, request_id)
    evidence = receipt.get("ambient_semantic_grounding_evidence") if isinstance(receipt.get("ambient_semantic_grounding_evidence"), Mapping) else {}
    source_sessions = {str(x) for x in list(evidence.get("source_learning_session_ids", []) or []) if str(x)}
    if str(receipt.get("request_id", "") or "") != request_id:
        raise RuntimeError("G2_RESUME_RECEIPT_REQUEST_MISMATCH")
    if str(evidence.get("review_disposition", "") or "") != "grounded":
        raise RuntimeError("G2_RESUME_RECEIPT_NOT_GROUNDED")
    if not set(current_session_ids).issubset(source_sessions):
        raise RuntimeError("G2_RESUME_RECEIPT_DOES_NOT_PROVE_PRIOR_THREE_SESSIONS")
    return receipt

def _run_exam(
    project_root: Path,
    timeout_s: float,
    *,
    resume_latest_after_grounding: bool = False,
    resume_latest_progress: bool = False,
) -> int:  # pragma: no cover - Windows interactive only
    if os.name != "nt":
        print("[FAIL] Ambient Graduation exam requires Windows.")
        return 2
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = project_root / "runs" / "latest" / "ambient_learning_graduation_exam" / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"schema": EXAM_SCHEMA, "contract": EXAM_CONTRACT, "ok": False, "started_at_ms": int(time.time() * 1000)}
    host = None
    try:
        baseline = _resident_snapshot(project_root)
        if baseline["process_id"] <= 0:
            raise RuntimeError("G2_RESIDENT_NOT_RUNNING")
        report["baseline"] = baseline
        host, host_info, state_path = _launch_host(project_root, run_dir)
        report["host"] = {k: host_info[k] for k in ("hwnd", "pid", "title", "process_executable")}

        print("\nAutomation Studio / Koyori — Ambient Learning Graduation Exam")
        print("=" * 108)
        print("[INFO] Examiner owns only this harmless target + read-only aggregate Resident status queries.")
        print("[INFO] Koyori must remain read-only during Ambient sessions. Examiner never begins/stops learning or submits reviews.")
        print(f"[TARGET] HWND={host_info['hwnd']} title={HOST_TITLE}")

        if resume_latest_after_grounding or resume_latest_progress:
            resume_path, resume_payload = _latest_grounding_resume_report(project_root)
            receipt = _validate_grounded_resume_receipt(project_root, resume_payload)
            recurrence = resume_payload.get("ambient_recurrence") if isinstance(resume_payload.get("ambient_recurrence"), Mapping) else {}
            evaluation = recurrence.get("evaluation") if isinstance(recurrence.get("evaluation"), Mapping) else {}
            review_request_id = str(evaluation.get("matching_request_id", "") or "")
            report["resume"] = {
                "accepted_prior_report": str(resume_path),
                "accepted_grounded_request_id": review_request_id,
                "prior_al1_product_gate": dict(resume_payload.get("al1_product_gate", {}) or {}),
                "prior_ambient_recurrence_evaluation": dict(evaluation),
                "prior_three_session_proof_preserved": True,
                "examiner_mutation_performed": False,
            }
            print(f"[RESUME] Accepted prior examiner-owned three-session Ambient closure: {resume_path}")
            print(f"[RESUME] Grounded GR2 receipt is already durable for request={review_request_id}")
            print("[RESUME] Skipping repeated 3 x 60-second Ambient sessions; continuing from the latest durable downstream checkpoint on the fresh examiner-owned target." if resume_latest_progress else "[RESUME] Skipping repeated 3 x 60-second Ambient sessions; continuing from realization on the fresh examiner-owned target.")
        else:
            print(f"[ALLOWLIST APP NAME] {ntpath.basename(str(host_info['process_executable'])) or host_info['process_executable']}")
            print(f"[TARGET PROCESS PATH] {host_info['process_executable']}")
            print("[INFO] Three independent product Ambient sessions are required. Each session waits the real 60-second idle gate.")

            sessions: list[dict[str, Any]] = []
            for index in range(1, 4):
                session = _run_ambient_session(
                    project_root,
                    session_index=index,
                    host_info=host_info,
                    state_path=state_path,
                    require_scope_pause=(index == 1),
                )
                sessions.append(session)
            report["sessions"] = sessions
            al1_eval = evaluate_al1_pause_resume(sessions[0]["idle_paused"], sessions[0]["active"], sessions[0]["scope_paused"])
            report["al1_product_gate"] = al1_eval
            if not al1_eval["ok"]:
                raise RuntimeError(f"G2_AL1_PRODUCT_GATE_FAILED:{al1_eval}")

            current_session_ids = [str(session.get("active", {}).get("learning_session_id", "") or "") for session in sessions]
            if len({value for value in current_session_ids if value}) != 3:
                raise RuntimeError(f"G2_THREE_DISTINCT_CURRENT_SESSION_IDS_NOT_PROVEN:{current_session_ids}")

            print("\n[WAIT] Waiting for LS4 recurrence that explicitly contains THIS run's three Ambient session ids...")
            recurrence_after, recurrence_pending, recurrence_eval = _wait_current_ambient_recurrence(
                project_root,
                baseline=baseline,
                current_session_ids=current_session_ids,
                timeout_s=max(timeout_s, 90.0),
            )
            report["ambient_recurrence"] = {
                "after": recurrence_after,
                "pending": recurrence_pending,
                "evaluation": recurrence_eval,
            }
            if not recurrence_eval.get("ok"):
                if int(recurrence_eval.get("visual_change_transition_delta", 0) or 0) >= 3:
                    print(
                        "[DIAG] This run recorded three visual-change transitions, but no pending Ambient GR2 request "
                        "yet proves all three current session ids under one exact support signature. "
                        "This may be transition-shape divergence or a consolidation delay; historical stable-pattern count deltas are not used."
                    )
                raise RuntimeError(f"G2_AMBIENT_RECURRENCE_NOT_PROVEN:{recurrence_eval}")
            review_request_id = str(recurrence_eval.get("matching_request_id", "") or "")
            review_subject_id = str(recurrence_eval.get("matching_review_subject_id", "") or "")
            print(
                "[OK] Current-run recurrence + Ambient GR2 pending review proven for all three session ids. "
                f"request={review_request_id}"
            )

            print("\n[HUMAN REVIEW] In Learning Control Center -> ② Grounding Review, refresh and select the Ambient LS4 request shown below.")
            print(f"  Request ID: {review_request_id}")
            print(f"  Review subject: {review_subject_id}")
            print("  Suggested semantic label: activate_ambient_lamp")
            print("  Transition: ambient lamp repeatedly changes from inactive to active")
            print("  Before: false")
            print("  After: true")
            print("  This is semantic interpretation only; do not claim which key caused it here.")
            receipt = _wait_grounding_receipt(project_root, review_request_id, HUMAN_LONG_ACTION_TIMEOUT_S)
            receipt_evidence = (
                receipt.get("ambient_semantic_grounding_evidence")
                if isinstance(receipt.get("ambient_semantic_grounding_evidence"), Mapping)
                else {}
            )
            if (
                str(receipt.get("request_id", "") or "") != review_request_id
                or str(receipt_evidence.get("review_disposition", "") or "") != "grounded"
            ):
                raise RuntimeError(f"G2_GR2_HUMAN_REVIEW_NOT_COMPLETED_FOR_CURRENT_REQUEST:{review_request_id}")

        grounded = _wait_snapshot(
            project_root,
            lambda snapshot: int(snapshot.get("process_id", 0) or 0) > 0,
            POST_HUMAN_MUTATION_SNAPSHOT_TIMEOUT_S,
        )
        if int(grounded.get("process_id", 0) or 0) <= 0:
            raise RuntimeError("G2_POST_GR2_RESIDENT_SNAPSHOT_NOT_AVAILABLE")
        report["grounding_completed"] = {"snapshot": grounded, "receipt": receipt}

        # Realization/DR4 approval is durable product state.  A restart-safe G2
        # resume must not force the human to create another HD10C/HD10D/DR4 artifact
        # merely to manufacture a counter delta.  Match the exact Ambient realization
        # candidate and approved DR4 record instead.
        review_before = grounded
        existing_realization: dict[str, Any] = {}
        approved_review: dict[str, Any] = {}
        if resume_latest_progress:
            try:
                existing_realization = _ambient_realization_candidates(project_root)
                approved_review = find_approved_g2_realization_review(
                    existing_realization, _realization_review_status(project_root)
                )
            except Exception:
                approved_review = {}
        if approved_review:
            report["resume"]["accepted_approved_dr4_review"] = dict(approved_review)
            print(
                "[RESUME] Existing approved Ambient DR4 realization is already durable: "
                f"review={approved_review.get('review_id', '')} target={approved_review.get('target_path', '')}"
            )
            print("[RESUME] Skipping repeated HD10C / HD10D / AL2 authoring / DR4 approval.")
        else:
            print("\n[REALIZATION] In ③ Candidate Ground / Review, refresh the NEW Ambient candidate and use:")
            print("  Capability ID: learned.capability.activate_ambient_lamp")
            print("  Intent family: activate_ambient_lamp")
            print("  Environment contract: env.ui.ambient_lamp_control.v1")
            print("  Learning scope: leave blank")
            print("  Composition family: ui_interaction")
            print("  Scene path: ui.ambient_lamp.active")
            print("  Before expected: false")
            print("  After expected: true")
            print("  Side-effect policy: SEND_INPUT")
            print("  Generate + submit HD10C, then generate + submit HD10D Review.")
            print("  In AL2 Ambient correction choose keyboard_press with params {\"key\":\"l\",\"duration\":0.0}, choose a NEW draft path, then generate.")
            print("  Open the NORMAL Blueprint in Blueprint Studio if desired, then Approve the existing DR4 review.")
            existing_realization, approved_review = _wait_approved_g2_realization_review(
                project_root, HUMAN_LONG_ACTION_TIMEOUT_S
            )
            if not approved_review:
                raise RuntimeError("G2_AL2_DRAFT_AND_DR4_APPROVAL_NOT_OBSERVED")
        report["realization_reviewed"] = {
            "candidate_projection": existing_realization,
            "approved_review": approved_review,
            "durable_identity_matched": True,
        }

        print("\n[VERIFICATION] Use DR5 handoff to the existing Verification/Admission tab.")
        print(f"  Bind the FRESH target window and configure read-only Observation Blueprint: {OBSERVATION_BLUEPRINT}")
        print(
            "  Approved DR4 review: "
            f"{approved_review.get('review_id', '')} -> {approved_review.get('target_path', '')}"
        )
        print("  Arm that approved NORMAL Saved Blueprint through the existing HD12B flow.")
        initial_candidate_status = _candidate_status(project_root)
        existing_arm = find_matching_g2_verification_arm(initial_candidate_status, approved_review)
        if existing_arm:
            report.setdefault("resume", {})["accepted_existing_hd12b_arm"] = dict(existing_arm)
            print(
                "[RESUME] Matching HD12B arm already exists for the exact approved Blueprint: "
                f"arm={existing_arm.get('arm_id', '')}"
            )
            _human_ready_gate(
                "Bind the fresh Graduation target and configure the Observation Blueprint; "
                "the existing exact HD12B arm will be reused."
            )
            armed_status, matching_arm = initial_candidate_status, existing_arm
        else:
            armed_status, matching_arm = _wait_matching_g2_verification_arm(
                project_root, approved_review, HUMAN_LONG_ACTION_TIMEOUT_S
            )
        if not matching_arm:
            raise RuntimeError(
                "G2_VERIFICATION_ARM_NOT_OBSERVED_FOR_APPROVED_REVIEW:"
                f"{approved_review.get('review_id', '')}"
            )
        report["verification_armed"] = {
            "status": armed_status,
            "matching_arm": matching_arm,
            "exact_approved_review_match": True,
        }

        _send_host_message_confirmed(
            int(host_info["hwnd"]), HOST_EXAMINER_SET_INACTIVE_MESSAGE,
            expected_pid=int(host_info["pid"]), expected_ack=HOST_EXAMINER_ACK_INACTIVE,
        )
        host_before_run = _wait_state(state_path, lambda s: s.get("lamp_active") is False, HOST_STATE_CONFIRM_TIMEOUT_S)
        first_key_count = int(host_before_run.get("l_keydown_count", 0) or 0)
        print("[ACTION] Submit the first NORMAL canonical product run from the existing Verification tab.")
        first_run = _wait_state(
            state_path,
            lambda s: int(s.get("l_keydown_count", 0) or 0) > first_key_count and s.get("lamp_active") is True,
            HUMAN_LONG_ACTION_TIMEOUT_S,
        )
        if int(first_run.get("l_keydown_count", 0) or 0) <= first_key_count:
            raise RuntimeError("G2_FIRST_CANONICAL_RUN_TARGET_EFFECT_NOT_OBSERVED")
        time.sleep(2.5)
        _send_host_message_confirmed(
            int(host_info["hwnd"]), HOST_EXAMINER_SET_INACTIVE_MESSAGE,
            expected_pid=int(host_info["pid"]), expected_ack=HOST_EXAMINER_ACK_INACTIVE,
        )
        _wait_state(state_path, lambda s: s.get("lamp_active") is False, HOST_STATE_CONFIRM_TIMEOUT_S)
        print("[OK] First target effect observed and examiner reset its own target after post-observation time.")
        print("[ACTION] Submit the second NORMAL canonical product run.")
        second_run = _wait_state(
            state_path,
            lambda s: int(s.get("l_keydown_count", 0) or 0) >= int(first_run.get("l_keydown_count", 0) or 0) + 1 and s.get("lamp_active") is True,
            HUMAN_LONG_ACTION_TIMEOUT_S,
        )
        if int(second_run.get("l_keydown_count", 0) or 0) < int(first_run.get("l_keydown_count", 0) or 0) + 1:
            raise RuntimeError("G2_SECOND_CANONICAL_RUN_TARGET_EFFECT_NOT_OBSERVED")

        evidence_complete = _wait_snapshot(
            project_root,
            lambda s: int(s.get("evidence_complete_arm_count", 0) or 0) > int(baseline.get("evidence_complete_arm_count", 0) or 0),
            90.0,
        )
        if int(evidence_complete.get("evidence_complete_arm_count", 0) or 0) <= int(baseline.get("evidence_complete_arm_count", 0) or 0):
            raise RuntimeError("G2_HD12B_EVIDENCE_COMPLETE_NOT_OBSERVED")
        report["verification_complete"] = evidence_complete

        print("[ACTION] In the existing HD10E Admission section, explicitly approve/install the new learned capability.")
        final = _wait_snapshot(
            project_root,
            lambda s: int(s.get("approved_admission_count", 0) or 0) > int(baseline.get("approved_admission_count", 0) or 0)
            and int(s.get("library_membership_install_count", 0) or 0) > int(baseline.get("library_membership_install_count", 0) or 0),
            HUMAN_LONG_ACTION_TIMEOUT_S,
        )
        final_eval = evaluate_realization_admission_progress(
            baseline,
            final,
            realization_review_already_proven=bool(approved_review),
        )
        report["final"] = {"snapshot": final, "evaluation": final_eval}
        if not final_eval["ok"]:
            raise RuntimeError(f"G2_FINAL_ADMISSION_NOT_PROVEN:{final_eval}")

        report["ok"] = True
        report["ended_at_ms"] = int(time.time() * 1000)
        _atomic_json(run_dir / "latest_report.json", report)
        print(f"\n[OK] AMBIENT LEARNING GRADUATION EXAM PASSED\n[INFO] report={run_dir / 'latest_report.json'}")
        return 0
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}:{exc}"
        report["ended_at_ms"] = int(time.time() * 1000)
        _atomic_json(run_dir / "latest_report.json", report)
        print(f"\n[FAIL] AMBIENT LEARNING GRADUATION EXAM FAILED: {type(exc).__name__}: {exc}")
        print(f"[INFO] report={run_dir / 'latest_report.json'}")
        return 1
    finally:
        _close_host(host)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent Koyori Ambient Learning Graduation examiner")
    parser.add_argument("--project-root", default=str(ROOT))
    parser.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument(
        "--resume-latest-after-grounding",
        action="store_true",
        help="Reuse the latest examiner-proven three-session recurrence only when its exact GR2 request already has a grounded durable receipt.",
    )
    parser.add_argument(
        "--resume-latest-progress",
        action="store_true",
        help="Reuse the latest proven three-session+grounded prefix and preserve an exact durable approved Ambient DR4 review / matching HD12B arm when already present.",
    )
    args = parser.parse_args(argv)
    return _run_exam(
        Path(args.project_root).expanduser().resolve(strict=False),
        float(args.timeout_s),
        resume_latest_after_grounding=bool(args.resume_latest_after_grounding),
        resume_latest_progress=bool(args.resume_latest_progress),
    )


if __name__ == "__main__":
    raise SystemExit(main())
