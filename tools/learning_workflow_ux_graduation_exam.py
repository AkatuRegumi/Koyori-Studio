from __future__ import annotations

"""LWX6 normal-user Learning Workflow graduation examiner.

The examiner owns one harmless Human Demonstration target, reads the existing
LWX1 projection and target-side effects, and asks the human to use Koyori's normal
Learning Workflow UI. Ambient acquisition/grounding is not re-graduated here: the
current project truth already seals AL1 + AL2 + G2 Ambient Graduation, while LWX6
source gates continuously cover the shared Ambient projection/routing contracts.
The examiner never authors/reviews/arms/runs/admits anything for Koyori and never
feeds private target IDs into product workflow state.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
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

from automation_studio.disposable_product_workspace import (  # noqa: E402
    ACCEPTANCE_WORKSPACE_ROOT_ENV,
    APPLICATION_DATA_ROOT_ENV,
    GENERATED_BLUEPRINT_ROOT_ENV,
    RESIDENT_STATE_DIR_ENV,
    DisposableProductWorkspace,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController  # noqa: E402
from automation_studio.learning_workflow_acceptance import (  # noqa: E402
    evaluate_learning_workflow_pair_acceptance,
    evaluate_learning_workflow_subject_acceptance,
    find_new_exact_subject,
)
from automation_studio.learning_workflow_projection import SOURCE_AMBIENT, SOURCE_HUMAN  # noqa: E402
from automation_studio.supervised_semantic_state_pair_recurrence_evidence import (  # noqa: E402
    MIN_INDEPENDENT_GROUNDED_SUBJECTS as HD9E_MIN_INDEPENDENT_GROUNDED_SUBJECTS,
)
from automation_studio.supervised_transition_support_semantic_effect_correspondence_evidence import (  # noqa: E402
    MIN_INDEPENDENT_GROUNDED_SUBJECTS as HD9G_MIN_INDEPENDENT_GROUNDED_SUBJECTS,
)
from tools.learning_workflow_ux_acceptance_target import (  # noqa: E402
    HOST_EXAMINER_ACK_ACTIVE,
    HOST_EXAMINER_ACK_INACTIVE,
    HOST_EXAMINER_SET_ACTIVE_MESSAGE,
    HOST_EXAMINER_SET_INACTIVE_MESSAGE,
    MODE_AMBIENT,
    MODE_MANUAL,
)


EXAM_SCHEMA = "learning_workflow_ux_graduation_exam_v0_10"
EXAM_CONTRACT = (
    "independent_lwx6_normal_user_acceptance_examiner_requires_fresh_disposable_normal_product_workspace_"
    "one_self_owned_human_demonstration_target_"
    "human_demonstration_exercises_shared_learning_workflow_end_to_end_"
    "ambient_acquisition_and_grounding_inherit_al1_al2_g2_sealed_component_evidence_without_duplicate_live_regraduation_"
    "ambient_shared_lwx_projection_and_routing_remain_covered_by_current_source_gates_"
    "manual_recurrence_uses_lwx1_evidence_summary_product_reported_batch_size_three_independent_explicitly_grounded_manual_recurrence_subjects_and_exact_cross_cohort_transition_support_signature_alignment_"
    "pre_hd10c_candidate_source_kind_from_authoritative_upstream_grounded_subject_provenance_"
    "exact_subject_and_durable_lineage_reads_only_restart_resume_and_two_explicit_verification_runs_"
    "examiner_no_grounding_no_candidate_authoring_no_blueprint_review_no_verification_arm_no_run_"
    "restart_gate_is_retryable_until_fresh_resident_process_identity_changes_"
    "no_admission_no_runtimeplan_no_runner_no_product_input_exam_state_deleted_after_session_v0_9"
)
MANUAL_INTENT = "lwx_acceptance_open_hatch"
AMBIENT_INTENT = "lwx_acceptance_activate_beacon"
MANUAL_ENV = "env.ui.lwx_acceptance_manual_hatch.v1"
AMBIENT_ENV = "env.ui.lwx_acceptance_ambient_beacon.v1"
MANUAL_SCENE_PATH = "ui.acceptance.hatch.open"
AMBIENT_SCENE_PATH = "ui.acceptance.beacon.active"
MANUAL_OBSERVATION_BLUEPRINT = "examples\\koyori_lwx6_manual_hatch_semantic_observation.blueprint_v2.json"
AMBIENT_OBSERVATION_BLUEPRINT = "examples\\koyori_lwx6_ambient_beacon_semantic_observation.blueprint_v2.json"
DEFAULT_TIMEOUT_S = 240.0
AMBIENT_ACTIVE_HOLD_S = 4.0
HOST_MESSAGE_TIMEOUT_MS = 2000


def _resident_process_identity(status: Any) -> tuple[int, int]:
    """Return the durable-enough process identity used only by the examiner restart gate."""
    return (
        max(0, int(getattr(status, "process_id", 0) or 0)),
        max(0, int(getattr(status, "started_at_ms", 0) or 0)),
    )


def _fresh_resident_restart_proven(before: Any, after: Any) -> bool:
    """A fresh Resident must be connected and have a different pid/start identity.

    This helper has no product authority. It deliberately treats a premature human
    checkpoint acknowledgement as "not yet" rather than as a terminal exam failure.
    """
    after_pid, after_started = _resident_process_identity(after)
    if not bool(getattr(after, "connected", False)):
        return False
    if after_pid <= 0 or after_started <= 0:
        return False
    return _resident_process_identity(before) != (after_pid, after_started)


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise RuntimeError("LWX6_TARGET_STATE_OBJECT_REQUIRED")
    return dict(payload)


def _controller(project_root: Path) -> KoyoriDesktopShellController:
    return KoyoriDesktopShellController(project_root=project_root, control_timeout_s=1.0, lifecycle_read_timeout_s=6.0)


def _projection(project_root: Path) -> dict[str, Any]:
    return _controller(project_root).learning_workflow_projection()




def _acceptance_workspace() -> DisposableProductWorkspace:
    root = str(os.environ.get(ACCEPTANCE_WORKSPACE_ROOT_ENV, "") or "").strip()
    if not root:
        raise RuntimeError("LWX6_DISPOSABLE_ACCEPTANCE_WORKSPACE_REQUIRED")
    workspace = DisposableProductWorkspace.open_existing(root)
    expected = {
        RESIDENT_STATE_DIR_ENV: workspace.resident_state_dir,
        APPLICATION_DATA_ROOT_ENV: workspace.data_root,
        GENERATED_BLUEPRINT_ROOT_ENV: workspace.generated_blueprint_root,
    }
    for key, expected_path in expected.items():
        actual = str(os.environ.get(key, "") or "").strip()
        if not actual or Path(actual).expanduser().resolve(strict=False) != expected_path.resolve(strict=False):
            raise RuntimeError(f"LWX6_DISPOSABLE_WORKSPACE_ENV_MISMATCH:{key}")
    return workspace


def _validate_clean_acceptance_baseline(projection: Mapping[str, Any]) -> dict[str, int]:
    summary = _workflow_evidence_summary(projection)
    facts = {
        "source_count": int(summary.get("source_count", 0) or 0),
        "pending_grounding_review_count": int(summary.get("pending_grounding_review_count", 0) or 0),
        "candidate_count": int(summary.get("candidate_count", 0) or 0),
        "library_membership_install_count": int(summary.get("library_membership_install_count", 0) or 0),
        "subject_count": int(projection.get("subject_count", 0) or 0),
    }
    dirty = {key: value for key, value in facts.items() if value != 0}
    if dirty:
        raise RuntimeError(f"LWX6_DISPOSABLE_WORKSPACE_NOT_CLEAN:{dirty}")
    return facts

def _workflow_evidence_summary(projection: Mapping[str, Any]) -> dict[str, Any]:
    """Return the LWX1 durable evidence summary from the workflow projection.

    LWX1 intentionally nests learning-evidence aggregate facts under
    ``evidence_summary`` so the top-level workflow namespace stays reserved for
    subject/lineage projection facts.  The LWX6 examiner is read-only and must
    consume that public projection shape rather than reaching into Resident
    internals or assuming aggregate keys are duplicated at the top level.
    """
    raw = projection.get("evidence_summary", {}) if isinstance(projection, Mapping) else {}
    return dict(raw) if isinstance(raw, Mapping) else {}


def _workflow_evidence_int(projection: Mapping[str, Any], key: str) -> int:
    return int(_workflow_evidence_summary(projection).get(key, 0) or 0)

def _manual_grounded_support_requirement() -> int:
    """Return the shared HD9E/HD9G independent-grounded-subject threshold.

    The examiner only *reads* this deterministic product contract.  It never
    synthesizes grounded subjects or bypasses the existing GR1 human review.
    """
    hd9e = int(HD9E_MIN_INDEPENDENT_GROUNDED_SUBJECTS)
    hd9g = int(HD9G_MIN_INDEPENDENT_GROUNDED_SUBJECTS)
    if hd9e <= 0 or hd9g <= 0 or hd9e != hd9g:
        raise RuntimeError(f"LWX6_MANUAL_GROUNDED_SUPPORT_CONTRACT_UNUSABLE:hd9e={hd9e}:hd9g={hd9g}")
    return hd9e


def _grounding_request_id(subject: Mapping[str, Any]) -> str:
    facts = subject.get("linked_durable_facts", {}) if isinstance(subject, Mapping) else {}
    return str(facts.get("grounding_request_id", "") or "") if isinstance(facts, Mapping) else ""


def _workflow_subject_transition_support_signature(subject: Mapping[str, Any]) -> str:
    """Read the exact HD7/HD9A support signature exposed by LWX1 evidence details."""
    stages = subject.get("stages", []) if isinstance(subject, Mapping) else []
    for raw in stages if isinstance(stages, list) else []:
        if not isinstance(raw, Mapping) or str(raw.get("stage_id", "") or "") != "evidence":
            continue
        details = raw.get("details", {})
        if not isinstance(details, Mapping):
            return ""
        return str(details.get("transition_support_signature_hash", "") or "")
    return ""


def _manual_grounding_receipt_matching_claims(receipt: Mapping[str, Any]) -> list[dict[str, Any]]:
    projection = receipt.get("hd9b_projection", {}) if isinstance(receipt, Mapping) else {}
    claims = projection.get("supervised_semantic_grounding_claims", []) if isinstance(projection, Mapping) else []
    matches: list[dict[str, Any]] = []
    for raw in claims if isinstance(claims, list) else []:
        if not isinstance(raw, Mapping):
            continue
        if (
            str(raw.get("human_semantic_label", "") or "") == MANUAL_INTENT
            and str(raw.get("human_transition_description", "") or "") == "open hatch"
            and str(raw.get("human_before_state_description", "") or "") == "hatch_closed"
            and str(raw.get("human_after_state_description", "") or "") == "hatch_open"
        ):
            matches.append(dict(raw))
    return matches


def _manual_grounding_receipt_behavior_signature(receipt: Mapping[str, Any]) -> str:
    matches = _manual_grounding_receipt_matching_claims(receipt)
    signatures = sorted({str(item.get("transition_support_signature_hash", "") or "") for item in matches if str(item.get("transition_support_signature_hash", "") or "")})
    return signatures[0] if len(signatures) == 1 else ""


def _manual_grounding_receipt_matches_semantics(receipt: Mapping[str, Any]) -> bool:
    return bool(_manual_grounding_receipt_matching_claims(receipt))


def _wait_manual_grounding_receipt(
    controller: KoyoriDesktopShellController,
    *,
    request_id: str,
    timeout_s: float,
) -> dict[str, Any]:
    value = _wait_until(
        lambda: controller.grounding_review_receipt(request_id=request_id),
        lambda item: isinstance(item, Mapping) and _manual_grounding_receipt_matches_semantics(item),
        timeout_s,
    )
    if not isinstance(value, Mapping) or not _manual_grounding_receipt_matches_semantics(value):
        raise RuntimeError(f"LWX6_MANUAL_GROUNDING_RECEIPT_NOT_CONFIRMED:{request_id}")
    return dict(value)

def _ambient_grounding_receipt_matches_semantics(receipt: Mapping[str, Any]) -> bool:
    evidence = receipt.get("ambient_semantic_grounding_evidence", {}) if isinstance(receipt, Mapping) else {}
    if not isinstance(evidence, Mapping):
        return False
    return (
        str(evidence.get("review_disposition", "") or "").lower() == "grounded"
        and str(evidence.get("human_semantic_label", "") or "") == AMBIENT_INTENT
        and str(evidence.get("human_transition_description", "") or "") == "activate beacon"
        and str(evidence.get("human_before_state_description", "") or "") == "beacon_inactive"
        and str(evidence.get("human_after_state_description", "") or "") == "beacon_active"
    )


def _wait_ambient_grounding_receipt(
    controller: KoyoriDesktopShellController,
    *,
    request_id: str,
    timeout_s: float,
) -> dict[str, Any]:
    value = _wait_until(
        lambda: controller.grounding_review_receipt(request_id=request_id),
        lambda item: isinstance(item, Mapping) and _ambient_grounding_receipt_matches_semantics(item),
        timeout_s,
    )
    if not isinstance(value, Mapping) or not _ambient_grounding_receipt_matches_semantics(value):
        raise RuntimeError(f"LWX6_AMBIENT_GROUNDING_RECEIPT_NOT_CONFIRMED:{request_id}")
    return dict(value)

def _compact_learning_projection_diagnostics(controller: KoyoriDesktopShellController) -> dict[str, Any]:
    """Capture bounded read-only learning diagnostics before disposable cleanup."""
    try:
        payload = controller.learning_projection_status()
    except Exception as exc:
        return {"diagnostic_error": f"{type(exc).__name__}:{exc}"}
    keys = (
        "source_count",
        "source_state_counts",
        "automatic_batch_size",
        "automatic_grouping_eligible_ready_source_count",
        "automatic_grouping_ready_cohort_count",
        "largest_ready_cohort_size",
        "batch_count",
        "review_request_count",
        "projection_failed_count",
        "last_error",
    )
    result = {key: payload.get(key) for key in keys}
    try:
        pending = controller.candidate_pending_grounding()
        result["candidate_pending"] = {
            "source_set_hash": str(pending.get("source_set_hash", "") or ""),
            "candidate_count": int(pending.get("candidate_count", 0) or 0),
            "candidates": [
                {
                    "proposal_id": str(item.get("source_capability_candidate_proposal_id", "") or ""),
                    "labels": list(item.get("human_semantic_labels", []) or []),
                    "supporting_grounded_source_kinds": list(
                        item.get("supporting_grounded_source_kinds", []) or []
                    ),
                    "hd10c_grounded": bool(item.get("hd10c_grounded", False)),
                }
                for item in list(pending.get("candidates", []) or [])[:8]
                if isinstance(item, Mapping)
            ],
        }
    except Exception as exc:
        result["candidate_pending_error"] = f"{type(exc).__name__}:{exc}"
    try:
        workflow = controller.learning_workflow_projection()
        result["workflow_subjects"] = [
            {
                "workflow_subject_id": str(item.get("workflow_subject_id", "") or ""),
                "identity_scope": str(item.get("identity_scope", "") or ""),
                "source_kind": str(item.get("source_kind", "") or ""),
                "intent_family": str(
                    (item.get("semantic_identity", {}) if isinstance(item.get("semantic_identity"), Mapping) else {}).get(
                        "intent_family", ""
                    ) or ""
                ),
                "current_stage": str(item.get("current_stage", "") or ""),
            }
            for item in list(workflow.get("subjects", []) or [])[:12]
            if isinstance(item, Mapping)
        ]
    except Exception as exc:
        result["workflow_projection_error"] = f"{type(exc).__name__}:{exc}"
    return result


def _subject_ids(projection: Mapping[str, Any]) -> list[str]:
    raw = projection.get("subjects", []) if isinstance(projection, Mapping) else []
    return [
        str(item.get("workflow_subject_id", "") or "")
        for item in raw if isinstance(item, Mapping) and str(item.get("workflow_subject_id", "") or "")
    ] if isinstance(raw, list) else []


def _new_pre_candidate_subject(
    projection: Mapping[str, Any],
    *,
    baseline_ids: Sequence[str],
    source_kind: str,
) -> dict[str, Any]:
    baseline = {str(item or "") for item in baseline_ids if str(item or "")}
    matches: list[dict[str, Any]] = []
    raw = projection.get("subjects", []) if isinstance(projection, Mapping) else []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, Mapping):
            continue
        subject = dict(item)
        subject_id = str(subject.get("workflow_subject_id", "") or "")
        if not subject_id or subject_id in baseline:
            continue
        if str(subject.get("identity_scope", "") or "") != "pre_candidate_review":
            continue
        if str(subject.get("source_kind", "") or "") != str(source_kind or ""):
            continue
        matches.append(subject)
    matches.sort(key=lambda item: (int(item.get("created_at_ms", 0) or 0), str(item.get("workflow_subject_id", "") or "")), reverse=True)
    return matches[0] if matches else {}


def _wait_until(callback: Callable[[], Any], predicate: Callable[[Any], bool], timeout_s: float, poll_s: float = 0.35) -> Any:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    last: Any = None
    last_error = ""
    while time.monotonic() < deadline:
        try:
            last = callback()
            if predicate(last):
                return last
            last_error = ""
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(max(0.05, float(poll_s)))
    if last_error and isinstance(last, Mapping):
        value = dict(last)
        value["examiner_last_error"] = last_error
        return value
    return last


def _wait_target_state(path: Path, predicate: Callable[[Mapping[str, Any]], bool], timeout_s: float) -> dict[str, Any]:
    value = _wait_until(
        lambda: _read_json(path),
        lambda item: isinstance(item, Mapping) and predicate(item),
        timeout_s,
        0.1,
    )
    return dict(value) if isinstance(value, Mapping) else {}


def _launch_target(project_root: Path, run_dir: Path, mode: str) -> tuple[subprocess.Popen, dict[str, Any], Path]:
    token = secrets.token_hex(16)
    state_file = run_dir / f"{mode}_target.host_state.json"
    base_python = str(getattr(sys, "_base_executable", "") or sys.executable)
    target_script = Path(__file__).resolve().with_name("learning_workflow_ux_acceptance_target.py")
    stderr_path = run_dir / f"{mode}_target.stderr.log"
    stderr_handle = stderr_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [base_python, str(target_script), "--mode", mode, "--state-file", str(state_file), "--token", token],
        cwd=project_root,
        stdout=subprocess.PIPE,
        stderr=stderr_handle,
        text=True,
        bufsize=1,
    )
    setattr(proc, "_lwx6_stderr_handle", stderr_handle)
    if proc.stdout is None:
        raise RuntimeError("LWX6_TARGET_STDOUT_UNAVAILABLE")
    line = proc.stdout.readline().strip()
    info = json.loads(line) if line else {}
    if not isinstance(info, Mapping) or info.get("ok") is not True:
        raise RuntimeError(f"LWX6_TARGET_START_FAILED:{info}")
    return proc, dict(info), state_file


def _close_target(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
    finally:
        handle = getattr(proc, "_lwx6_stderr_handle", None)
        try:
            if handle is not None:
                handle.close()
        except Exception:
            pass


def _send_target_message(hwnd: int, message: int, *, expected_pid: int, expected_ack: int) -> None:  # pragma: no cover - Windows only
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    get_pid = user32.GetWindowThreadProcessId
    get_pid.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    get_pid.restype = wintypes.DWORD
    actual_pid = wintypes.DWORD(0)
    if not get_pid(wintypes.HWND(int(hwnd)), ctypes.byref(actual_pid)):
        raise RuntimeError(f"LWX6_TARGET_PID_QUERY_FAILED:{ctypes.get_last_error()}")
    if int(actual_pid.value) != int(expected_pid):
        raise RuntimeError(f"LWX6_TARGET_PID_MISMATCH:expected={expected_pid}:actual={actual_pid.value}")
    send = user32.SendMessageTimeoutW
    send.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    send.restype = ctypes.c_void_p
    result = ctypes.c_size_t(0)
    ok = send(
        wintypes.HWND(int(hwnd)), wintypes.UINT(int(message)), 0, 0,
        0x0001 | 0x0002, HOST_MESSAGE_TIMEOUT_MS, ctypes.byref(result),
    )
    if not ok:
        raise RuntimeError(f"LWX6_TARGET_MESSAGE_FAILED:{ctypes.get_last_error()}")
    if int(result.value) != int(expected_ack):
        raise RuntimeError(f"LWX6_TARGET_MESSAGE_ACK_MISMATCH:expected={expected_ack}:actual={result.value}")


def _set_target_active(info: Mapping[str, Any], active: bool) -> None:
    _send_target_message(
        int(info.get("hwnd", 0) or 0),
        HOST_EXAMINER_SET_ACTIVE_MESSAGE if active else HOST_EXAMINER_SET_INACTIVE_MESSAGE,
        expected_pid=int(info.get("pid", 0) or 0),
        expected_ack=HOST_EXAMINER_ACK_ACTIVE if active else HOST_EXAMINER_ACK_INACTIVE,
    )


def _find_subject(project_root: Path, *, baseline_ids: list[str], source_kind: str, intent: str) -> dict[str, Any]:
    projection = _projection(project_root)
    return find_new_exact_subject(
        projection,
        baseline_subject_ids=baseline_ids,
        expected_source_kind=source_kind,
        expected_intent_family=intent,
    )


def _wait_subject_stage(
    project_root: Path,
    *,
    baseline_ids: list[str],
    source_kind: str,
    intent: str,
    stage: str,
    timeout_s: float,
) -> dict[str, Any]:
    value = _wait_until(
        lambda: _find_subject(project_root, baseline_ids=baseline_ids, source_kind=source_kind, intent=intent),
        lambda subject: isinstance(subject, Mapping)
        and bool(subject)
        and str(subject.get("current_stage", "") or "") == stage,
        timeout_s,
    )
    return dict(value) if isinstance(value, Mapping) else {}


def _wait_subject_installed(
    project_root: Path,
    *,
    baseline_ids: list[str],
    source_kind: str,
    intent: str,
    timeout_s: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    subject = _wait_until(
        lambda: _find_subject(project_root, baseline_ids=baseline_ids, source_kind=source_kind, intent=intent),
        lambda item: isinstance(item, Mapping) and str(item.get("workflow_state", "") or "") == "INSTALLED",
        timeout_s,
    )
    value = dict(subject) if isinstance(subject, Mapping) else {}
    evaluation = evaluate_learning_workflow_subject_acceptance(
        value,
        expected_source_kind=source_kind,
        expected_intent_family=intent,
        baseline_subject_ids=baseline_ids,
    ) if value else {"ok": False, "failures": ["SUBJECT_NOT_FOUND"]}
    return value, evaluation


def _verification_stage_details(subject: Mapping[str, Any]) -> dict[str, Any]:
    stages = subject.get("stages", []) if isinstance(subject, Mapping) else []
    for raw in stages if isinstance(stages, list) else []:
        if not isinstance(raw, Mapping) or str(raw.get("stage_id", "") or "") != "verification":
            continue
        details = raw.get("details", {})
        return dict(details) if isinstance(details, Mapping) else {}
    return {}


def _verified_transition_run_count(subject: Mapping[str, Any]) -> int:
    return int(_verification_stage_details(subject).get("verified_transition_run_count", 0) or 0)


def _verification_arm_id(subject: Mapping[str, Any]) -> str:
    linked = subject.get("linked_durable_facts", {}) if isinstance(subject, Mapping) else {}
    return str(linked.get("verification_arm_id", "") or "") if isinstance(linked, Mapping) else ""


def _verification_effect_with_durable_checkpoint(
    *,
    project_root: Path,
    baseline_ids: list[str],
    source_kind: str,
    intent: str,
    workflow_subject_id: str,
    expected_before_count: int,
    state_path: Path,
    target_info: Mapping[str, Any],
    starting_key_count: int,
    timeout_s: float,
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Observe one target effect, then require exact durable HD12B progress before reset.

    The target remains active while Resident finishes its post-observation/evidence
    binding. This prevents the examiner's private reset from racing canonical
    semantic-effect capture. A visible target effect without an exact durable
    verification increment is retryable and is never counted as graduation
    evidence.
    """

    effect = _wait_target_state(
        state_path,
        lambda state: int(state.get("keydown_count", 0) or 0) > int(starting_key_count) and bool(state.get("active", False)),
        timeout_s,
    )
    if int(effect.get("keydown_count", 0) or 0) <= int(starting_key_count) or effect.get("active") is not True:
        _set_target_active(target_info, False)
        _wait_target_state(state_path, lambda state: state.get("active") is False, 5.0)
        return effect, {}, False

    expected_after_count = int(expected_before_count) + 1
    durable = _wait_until(
        lambda: _find_subject(
            project_root,
            baseline_ids=baseline_ids,
            source_kind=source_kind,
            intent=intent,
        ),
        lambda subject: isinstance(subject, Mapping)
        and str(subject.get("workflow_subject_id", "") or "") == workflow_subject_id
        and _verified_transition_run_count(subject) >= expected_after_count,
        min(max(float(timeout_s), 10.0), 45.0),
        0.2,
    )
    durable_subject = dict(durable) if isinstance(durable, Mapping) else {}
    durable_count = _verified_transition_run_count(durable_subject)

    # Examiner-private reset happens only after the durable post-observation path
    # had a chance to bind this exact canonical run.
    _set_target_active(target_info, False)
    reset = _wait_target_state(state_path, lambda state: state.get("active") is False, 5.0)
    if reset.get("active") is not False:
        raise RuntimeError("LWX6_TARGET_RESET_NOT_CONFIRMED")

    if durable_count != expected_after_count:
        return effect, durable_subject, False
    return effect, durable_subject, True


def _run_ambient_observation_session(
    project_root: Path,
    *,
    index: int,
    target_info: Mapping[str, Any],
    state_path: Path,
    timeout_s: float,
) -> dict[str, Any]:  # pragma: no cover - Windows interactive only
    _set_target_active(target_info, False)
    _wait_target_state(state_path, lambda state: state.get("active") is False, 5.0)
    print(f"\n[AMBIENT SESSION {index}/3]")
    print("  在 Desktop Shell -> 自动环境观察中：")
    print("  - allowlist 使用下方 TARGET PROCESS PATH")
    print("  - idle threshold = 60 秒")
    print("  - 点击开始后把此 target 保持前台，期间不要鼠标/键盘输入")
    print("  Examiner 只会在 Ambient 真正 ACTIVE 后改变自己窗口里的 beacon，不会给コヨリ发输入。")
    input("[READY] 配置并点击开始后按 Enter；随后请不要再碰输入设备，等待 ACTIVE... ")

    status = _wait_until(
        lambda: _controller(project_root).learning_status_for_ui(refresh=True),
        lambda value: isinstance(value, Mapping)
        and str(value.get("surface_kind", "") or "") == "ambient"
        and bool(value.get("armed", False))
        and str(value.get("phase", "") or "") == "ACTIVE"
        and int(value.get("idle_threshold_ms", 0) or 0) >= 60_000,
        max(timeout_s, 90.0),
        0.5,
    )
    if not isinstance(status, Mapping) or str(status.get("phase", "") or "") != "ACTIVE":
        raise RuntimeError(f"LWX6_AMBIENT_SESSION_NOT_ACTIVE:{index}:{status}")
    session_id = str(status.get("session_id", "") or "")
    print(f"[OK] Ambient ACTIVE · session={session_id or '—'} · examiner now changes only its beacon target.")
    _set_target_active(target_info, True)
    changed = _wait_target_state(state_path, lambda state: state.get("active") is True, 5.0)
    if changed.get("active") is not True:
        raise RuntimeError(f"LWX6_AMBIENT_TARGET_TRANSITION_NOT_CONFIRMED:{index}")
    time.sleep(AMBIENT_ACTIVE_HOLD_S)
    _set_target_active(target_info, False)
    _wait_target_state(state_path, lambda state: state.get("active") is False, 5.0)
    print("[ACTION] 现在可以恢复输入；点击‘停止自动观察’，完成这一个独立 Ambient session。")
    input("[STOPPED] 点击停止后按 Enter... ")
    stopped = _wait_until(
        lambda: _controller(project_root).learning_status_for_ui(refresh=True),
        lambda value: isinstance(value, Mapping) and not bool(value.get("armed", False)),
        20.0,
        0.35,
    )
    if isinstance(stopped, Mapping) and bool(stopped.get("armed", False)):
        raise RuntimeError(f"LWX6_AMBIENT_SESSION_STOP_NOT_CONFIRMED:{index}")
    return {
        "session_index": index,
        "session_id": session_id,
        "active_status": dict(status),
        "target_transition": changed,
        "examiner_product_mutation": False,
    }


def _run_exam(project_root: Path, timeout_s: float) -> int:  # pragma: no cover - Windows interactive only
    if os.name != "nt":
        print("[FAIL] LWX6 graduation exam requires Windows.")
        return 2

    workspace = _acceptance_workspace()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = project_root / "runs" / "latest" / "learning_workflow_ux_graduation_exam" / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    target_artifact_dir = workspace.target_artifact_root
    report: dict[str, Any] = {
        "schema": EXAM_SCHEMA,
        "contract": EXAM_CONTRACT,
        "ok": False,
        "started_at_ms": int(time.time() * 1000),
        "disposable_workspace": workspace.manifest(),
    }
    manual_proc: subprocess.Popen | None = None
    ambient_proc: subprocess.Popen | None = None
    try:
        controller = _controller(project_root)
        status = controller.status()
        if not status.connected or status.process_id <= 0:
            raise RuntimeError("LWX6_RESIDENT_NOT_RUNNING")
        baseline_projection = controller.learning_workflow_projection()
        clean_baseline = _validate_clean_acceptance_baseline(baseline_projection)
        baseline_ids = _subject_ids(baseline_projection)
        manual_batch_size = _workflow_evidence_int(baseline_projection, "automatic_batch_size")
        if manual_batch_size < 2 or manual_batch_size > 16:
            raise RuntimeError(f"LWX6_MANUAL_BATCH_SIZE_UNUSABLE:{manual_batch_size}")
        baseline_manual_source_count = _workflow_evidence_int(baseline_projection, "source_count")
        manual_grounded_support_required = _manual_grounded_support_requirement()
        print(
            f"[PREFLIGHT] LWX1 evidence_summary · source_count={baseline_manual_source_count} "
            f"manual_batch_size={manual_batch_size} "
            f"independent_grounded_support_required={manual_grounded_support_required}"
        )
        manual_cohort_hints = [
            f"lwx6_manual_hatch_{stamp.replace('-', '')}_c{index}"
            for index in range(1, manual_grounded_support_required + 1)
        ]
        report["baseline"] = {
            "resident_process_id": int(status.process_id),
            "workflow_subject_ids": baseline_ids,
            "projection_schema": str(baseline_projection.get("schema", "") or ""),
            "manual_source_count": baseline_manual_source_count,
            "manual_batch_size": manual_batch_size,
            "manual_grounded_support_required": manual_grounded_support_required,
            "manual_cohort_hints": list(manual_cohort_hints),
            "clean_disposable_baseline": clean_baseline,
        }

        print("\nAutomation Studio / Koyori — LWX6 Learning Workflow Normal-user Graduation")
        print("=" * 116)
        print(f"[WORKSPACE] disposable clean-room · {workspace.root}")
        print("[RULE] 本考试只接受隔离 Desktop Shell 的正常『学习工作流』入口。后方 Inspector 只能由『前往处理/自动准备并前往』带你进去。")
        print("[RULE] Examiner 只拥有自己的无害 target + read-only durable projection；不会替你 Ground/Review/Arm/Run/Admit。")

        # ------------------------------------------------------------------
        # Subject A: Human Demonstration, independent target/layout/semantics.
        # ------------------------------------------------------------------
        manual_proc, manual_info, manual_state_path = _launch_target(project_root, target_artifact_dir, MODE_MANUAL)
        report["manual_target"] = {"info": manual_info}
        print(f"\n[SUBJECT A · HUMAN DEMONSTRATION] HWND={manual_info['hwnd']} title={manual_info['title']}")
        print(
            f"[RECURRENCE] 每一个 Manual grounded subject 需要 {manual_batch_size} 个独立 Manual Learning episode；"
            f"HD9E/HD9G 还要求 {manual_grounded_support_required} 个独立、显式 Grounded 的 source subjects 才能形成 Candidate。"
        )
        print(
            f"[TOTAL] 本 Human acceptance 需要 {manual_grounded_support_required} 个 recurrence cohort × "
            f"{manual_batch_size} episodes = {manual_grounded_support_required * manual_batch_size} 次真实 Manual episode。"
        )
        print("[RULE] 每个 cohort 使用不同 non-semantic cohort hint；同一 cohort 内 hint 保持不变。三个 Grounding Review 使用完全相同的人类语义。")
        print("[BEHAVIOR RECURRENCE] 三个 Human Grounding subject 还必须携带同一个 exact transition-support signature；Examiner 只读核对，不替用户作语义决定。")

        known_subject_ids = set(baseline_ids)
        manual_demo_receipts: list[dict[str, Any]] = []
        manual_grounding_receipts: list[dict[str, Any]] = []
        manual_hd9b_hashes: list[str] = []
        manual_behavior_signature = ""
        expected_source_count = baseline_manual_source_count

        for cohort_index, manual_cohort_hint in enumerate(manual_cohort_hints, start=1):
            print(f"\n[MANUAL COHORT {cohort_index}/{manual_grounded_support_required}]")
            print(f"[COHORT HINT] 把 Desktop Shell 的『演示意图』填写为：{manual_cohort_hint}")
            print("              这个值只用于把本 cohort 的重复演示归组，不代表最终语义。")
            cohort_receipts: list[dict[str, Any]] = []
            for episode_index in range(1, manual_batch_size + 1):
                _set_target_active(manual_info, False)
                inactive = _wait_target_state(
                    manual_state_path,
                    lambda state: state.get("active") is False,
                    timeout_s,
                )
                if not inactive or inactive.get("active") is not False:
                    raise RuntimeError(
                        f"LWX6_MANUAL_TARGET_RESET_NOT_CONFIRMED:cohort={cohort_index}:episode={episode_index}"
                    )
                before_key_count = int(inactive.get("keydown_count", 0) or 0)
                print(
                    f"[DEMO {episode_index}/{manual_batch_size}] 回 Desktop Shell：绑定同一个 Hatch target，"
                    f"保持演示意图={manual_cohort_hint}，点击『开始手动学习』；目标进入录制后按 P 一次，"
                    "再保持目标前台按 Ctrl+Alt+Shift+F10 完成。"
                )
                input(
                    f"[DEMO {episode_index}/{manual_batch_size} COMMITTED] 正常 Manual Learning 已成功提交后按 Enter... "
                )
                target_after = _wait_target_state(
                    manual_state_path,
                    lambda state: int(state.get("keydown_count", 0) or 0) >= before_key_count + 1
                    and state.get("active") is True,
                    timeout_s,
                )
                if not target_after:
                    raise RuntimeError(
                        f"LWX6_MANUAL_TARGET_TRANSITION_NOT_CONFIRMED:cohort={cohort_index}:episode={episode_index}"
                    )
                expected_source_count += 1
                projection_after = _wait_until(
                    lambda: _projection(project_root),
                    lambda value: _workflow_evidence_int(value, "source_count") >= expected_source_count
                    if isinstance(value, Mapping)
                    else False,
                    timeout_s,
                )
                if (
                    not isinstance(projection_after, Mapping)
                    or _workflow_evidence_int(projection_after, "source_count") < expected_source_count
                ):
                    raise RuntimeError(
                        "LWX6_MANUAL_DURABLE_EVIDENCE_NOT_OBSERVED:"
                        f"cohort={cohort_index}:episode={episode_index}:expected_source_count={expected_source_count}"
                    )
                receipt = {
                    "cohort_index": cohort_index,
                    "episode_index": episode_index,
                    "cohort_hint": manual_cohort_hint,
                    "target_keydown_count": int(target_after.get("keydown_count", 0) or 0),
                    "observed_manual_source_count": _workflow_evidence_int(projection_after, "source_count"),
                    "workflow_completion_uses_count_delta": False,
                }
                cohort_receipts.append(receipt)
                manual_demo_receipts.append(receipt)

            manual_pending = _wait_until(
                lambda: _projection(project_root),
                lambda value: bool(
                    _new_pre_candidate_subject(
                        value,
                        baseline_ids=sorted(known_subject_ids),
                        source_kind=SOURCE_HUMAN,
                    )
                )
                if isinstance(value, Mapping)
                else False,
                timeout_s,
            )
            manual_pending_subject = _new_pre_candidate_subject(
                manual_pending if isinstance(manual_pending, Mapping) else {},
                baseline_ids=sorted(known_subject_ids),
                source_kind=SOURCE_HUMAN,
            )
            if not manual_pending_subject:
                report["manual_missing_grounding_diagnostics"] = _compact_learning_projection_diagnostics(controller)
                print(f"[DIAGNOSTIC] {report['manual_missing_grounding_diagnostics']}")
                raise RuntimeError(
                    f"LWX6_NEW_MANUAL_GROUNDING_SUBJECT_NOT_OBSERVED:cohort={cohort_index}"
                )

            pending_subject_id = str(manual_pending_subject.get("workflow_subject_id", "") or "")
            request_id = _grounding_request_id(manual_pending_subject)
            if not pending_subject_id or not request_id:
                raise RuntimeError(
                    f"LWX6_MANUAL_GROUNDING_SUBJECT_IDENTITY_INCOMPLETE:cohort={cohort_index}"
                )
            pending_behavior_signature = _workflow_subject_transition_support_signature(manual_pending_subject)
            if not pending_behavior_signature:
                raise RuntimeError(
                    f"LWX6_MANUAL_PENDING_BEHAVIOR_SIGNATURE_MISSING:cohort={cohort_index}:subject={pending_subject_id}"
                )
            if not manual_behavior_signature:
                manual_behavior_signature = pending_behavior_signature
                print(f"[BEHAVIOR SIGNATURE] anchor={manual_behavior_signature}")
            elif pending_behavior_signature != manual_behavior_signature:
                report["manual_cross_cohort_behavior_signature_mismatch"] = {
                    "cohort_index": cohort_index,
                    "expected": manual_behavior_signature,
                    "observed": pending_behavior_signature,
                    "workflow_subject_id": pending_subject_id,
                    "grounding_request_id": request_id,
                }
                print(f"[DIAGNOSTIC] {report['manual_cross_cohort_behavior_signature_mismatch']}")
                raise RuntimeError(
                    "LWX6_MANUAL_CROSS_COHORT_BEHAVIOR_SIGNATURE_MISMATCH:"
                    f"cohort={cohort_index}:expected={manual_behavior_signature}:observed={pending_behavior_signature}"
                )
            known_subject_ids.add(pending_subject_id)
            print(
                f"[OK] Cohort {cohort_index} 的新 Human Grounding Review 已出现："
                f"{pending_subject_id} · request={request_id}"
            )
            print("[NORMAL FLOW] 打开 Learning Control Center →『学习工作流』→ 前往处理。")
            print(
                "[GROUNDING REVIEW] Semantic label=lwx_acceptance_open_hatch · Transition=open hatch · "
                "Before=hatch_closed · After=hatch_open"
            )
            input(
                f"[COHORT {cohort_index} GROUNDED] 该 exact Human Grounding Review 已通过正常 UI 完整 Grounded 后按 Enter... "
            )
            grounding_receipt = _wait_manual_grounding_receipt(
                controller,
                request_id=request_id,
                timeout_s=timeout_s,
            )
            hd9b = grounding_receipt.get("hd9b_projection", {})
            hd9b_hash = str(hd9b.get("projection_hash", "") or "") if isinstance(hd9b, Mapping) else ""
            if not hd9b_hash:
                raise RuntimeError(
                    f"LWX6_MANUAL_HD9B_PROJECTION_HASH_MISSING:cohort={cohort_index}:request={request_id}"
                )
            if hd9b_hash in manual_hd9b_hashes:
                raise RuntimeError(
                    f"LWX6_MANUAL_GROUNDED_SOURCE_NOT_INDEPENDENT:cohort={cohort_index}:hd9b={hd9b_hash}"
                )
            receipt_behavior_signature = _manual_grounding_receipt_behavior_signature(grounding_receipt)
            if not receipt_behavior_signature:
                raise RuntimeError(
                    f"LWX6_MANUAL_GROUNDED_BEHAVIOR_SIGNATURE_AMBIGUOUS_OR_MISSING:cohort={cohort_index}:request={request_id}"
                )
            if receipt_behavior_signature != manual_behavior_signature:
                raise RuntimeError(
                    "LWX6_MANUAL_GROUNDED_BEHAVIOR_SIGNATURE_CHANGED:"
                    f"cohort={cohort_index}:expected={manual_behavior_signature}:observed={receipt_behavior_signature}"
                )
            manual_hd9b_hashes.append(hd9b_hash)
            manual_grounding_receipts.append({
                "cohort_index": cohort_index,
                "cohort_hint": manual_cohort_hint,
                "workflow_subject_id": pending_subject_id,
                "grounding_request_id": request_id,
                "hd9b_projection_hash": hd9b_hash,
                "transition_support_signature_hash": receipt_behavior_signature,
                "semantic_match_confirmed": True,
            })
            if cohort_index < manual_grounded_support_required:
                print(
                    f"[EXPECTED] 第 {cohort_index} 个 Grounded subject 已完成；Candidate 仍可能不存在。"
                    "『学习工作流』暂时为空表示正在等待更多独立 grounded support，不是丢失数据。继续下一个 cohort。"
                )

        if len(set(manual_hd9b_hashes)) != manual_grounded_support_required:
            raise RuntimeError(
                "LWX6_MANUAL_INDEPENDENT_GROUNDED_SUPPORT_NOT_PROVEN:"
                f"expected={manual_grounded_support_required}:observed={len(set(manual_hd9b_hashes))}"
            )

        report["manual_demonstration_recurrence"] = {
            "required_episode_count_per_cohort": manual_batch_size,
            "required_independent_grounded_subject_count": manual_grounded_support_required,
            "total_required_episode_count": manual_batch_size * manual_grounded_support_required,
            "cohort_hints": list(manual_cohort_hints),
            "cohort_hint_is_semantic_truth": False,
            "receipts": manual_demo_receipts,
            "grounding_receipts": manual_grounding_receipts,
            "unique_hd9b_projection_hashes": sorted(manual_hd9b_hashes),
            "exact_cross_cohort_transition_support_signature_hash": manual_behavior_signature,
            "behavior_signature_alignment_proven": bool(manual_behavior_signature),
            "examiner_product_mutation": False,
        }

        # Ambient acquisition / GR2 is intentionally not re-graduated here.
        # AL1 + AL2 + G2 Ambient Graduation is already a sealed component boundary
        # in CURRENT_CORE_ROADMAP_AND_HANDOFF.md. Repeating three live 60-second
        # idle sessions inside LWX6 duplicated a sealed acceptance and introduced
        # an examiner focus trap without increasing product coverage. LWX6 keeps
        # the current Ambient projection/routing regression gates, while the Human
        # lane exercises the same six-stage Learning Workflow end-to-end.
        report["ambient_component_evidence_reuse"] = {
            "sealed_component": "AL1 + AL2 + G2 Ambient Graduation",
            "sealed": True,
            "live_ambient_regraduation_performed": False,
            "shared_lwx_projection_routing_covered_by_source_gates": True,
            "duplicate_acceptance_avoided": True,
        }
        print("\n[INHERITED AMBIENT EVIDENCE] AL1 + AL2 + G2 Ambient Graduation 已封板；LWX6 不再重复三次 60 秒 Ambient 实机毕业。")
        print("[SCOPE] 当前 LWX6 继续用 Human Demonstration 真实走完共享六阶段 workflow；Ambient 的 LWX projection/routing 由当前 Gate 1/4 回归持续覆盖。")

        manual_candidate_projection = _wait_until(
            lambda: _projection(project_root),
            lambda value: bool(
                find_new_exact_subject(
                    value,
                    baseline_subject_ids=baseline_ids,
                    expected_source_kind=SOURCE_HUMAN,
                    expected_intent_family=MANUAL_INTENT,
                )
            )
            if isinstance(value, Mapping)
            else False,
            timeout_s,
        )
        manual_candidate_subject = find_new_exact_subject(
            manual_candidate_projection if isinstance(manual_candidate_projection, Mapping) else {},
            baseline_subject_ids=baseline_ids,
            expected_source_kind=SOURCE_HUMAN,
            expected_intent_family=MANUAL_INTENT,
        )
        if not manual_candidate_subject:
            report["manual_missing_candidate_diagnostics"] = _compact_learning_projection_diagnostics(controller)
            print(f"[DIAGNOSTIC] {report['manual_missing_candidate_diagnostics']}")
            raise RuntimeError("LWX6_NEW_MANUAL_CANDIDATE_SUBJECT_NOT_OBSERVED_AFTER_GROUNDED_SUPPORT")
        report["manual_candidate_subject"] = manual_candidate_subject
        print(
            f"\n[OK] {manual_grounded_support_required} 个独立 Human grounded subjects 已形成 Candidate："
            f"{manual_candidate_subject.get('workflow_subject_id','')}"
        )
        print("[NORMAL FLOW] 现在回 Learning Control Center →『学习工作流』；应显示 Human Candidate 的 Semantic Grounding 下一步。")
        print(f"[SEMANTIC] label / intent: {MANUAL_INTENT}")
        print(f"           environment contract: {MANUAL_ENV}")
        print(f"           Scene path: {MANUAL_SCENE_PATH} · before=false · after=true · side effect=SEND_INPUT")
        print(f"[VERIFICATION OBSERVATION] {MANUAL_OBSERVATION_BLUEPRINT}")
        print("[CHECKPOINT] 完成 Candidate Grounding → realization → 明确 DR4 Approve；当『学习工作流』显示 Verification 时回来。")
        input("[CHECK] Verification 阶段已出现后按 Enter... ")
        manual_subject = _wait_subject_stage(
            project_root,
            baseline_ids=baseline_ids,
            source_kind=SOURCE_HUMAN,
            intent=MANUAL_INTENT,
            stage="verification",
            timeout_s=timeout_s,
        )
        if not manual_subject:
            raise RuntimeError("LWX6_MANUAL_VERIFICATION_STAGE_NOT_OBSERVED")
        manual_subject_id = str(manual_subject.get("workflow_subject_id", "") or "")
        report["manual_before_restart"] = manual_subject

        old_status = _controller(project_root).status()
        old_pid, old_started_at_ms = _resident_process_identity(old_status)
        print("\n[RESTART / RESUME GATE] 现在对【隔离 Koyori】执行完整 fresh Resident + Desktop Shell 重启。不要保留 live Runner/InputOwnership。")
        print("请在隔离 Shell 托盘选择『停止 Resident 并退出』；外层 disposable-session launcher 会自动重启同一个 workspace 的 fresh Shell/Resident。")
        print("fresh Shell 出现后重新打开 Learning Control Center；『学习工作流』应从 durable facts 自动恢复这个 exact subject 到 Verification。")
        while True:
            input("[RESTARTED] fresh isolated Resident + Shell 已恢复且学习工作流已打开后按 Enter... ")
            restarted_status = _controller(project_root).status()
            if _fresh_resident_restart_proven(old_status, restarted_status):
                break
            current_pid, current_started_at_ms = _resident_process_identity(restarted_status)
            print(
                "[WAIT] fresh Resident restart 尚未被证明；本次 Enter 不会判考试失败。"
                f" old=pid:{old_pid}/started:{old_started_at_ms}"
                f" current=pid:{current_pid}/started:{current_started_at_ms}."
            )
            print("       请先在隔离 Shell 托盘执行『停止 Resident 并退出』，等待 launcher 报告 fresh isolated Resident online，再重新打开 Learning Control Center 后按 Enter。")
        resumed_projection = _projection(project_root)
        resumed = find_new_exact_subject(
            resumed_projection,
            baseline_subject_ids=baseline_ids,
            expected_source_kind=SOURCE_HUMAN,
            expected_intent_family=MANUAL_INTENT,
        )
        if str(resumed.get("workflow_subject_id", "") or "") != manual_subject_id or str(resumed.get("current_stage", "") or "") != "verification":
            raise RuntimeError(f"LWX6_EXACT_SUBJECT_RESUME_FAILED:{manual_subject_id}:{resumed}")
        report["manual_restart_resume"] = {
            "old_process_id": old_pid,
            "new_process_id": int(restarted_status.process_id),
            "workflow_subject_id": manual_subject_id,
            "resume_stage": str(resumed.get("current_stage", "") or ""),
        }

        _set_target_active(manual_info, False)
        _wait_target_state(manual_state_path, lambda state: state.get("active") is False, 5.0)

        # The workflow explicitly projects HD12B arm creation as a mechanical step.
        # Gate 7 must prove that durable arm before any visible target effect can count.
        while True:
            input(
                "\n[VERIFICATION PREP] 回『学习工作流』点击『自动准备并前往』绑定现有 HD12B Verification；"
                "进入④后确认当前 exact subject 已 armed，再按 Enter... "
            )
            prepared_subject = _find_subject(
                project_root,
                baseline_ids=baseline_ids,
                source_kind=SOURCE_HUMAN,
                intent=MANUAL_INTENT,
            )
            prepared_id = str(prepared_subject.get("workflow_subject_id", "") or "")
            prepared_arm_id = _verification_arm_id(prepared_subject)
            if (
                prepared_id == manual_subject_id
                and str(prepared_subject.get("current_stage", "") or "") == "verification"
                and prepared_arm_id
            ):
                print(f"[OK] exact HD12B Verification arm 已 durable：{prepared_arm_id}")
                break
            print(
                "[WAIT] 当前 exact subject 还没有 durable HD12B verification arm；本次 Enter 不计失败。"
                " 请回『学习工作流』使用『自动准备并前往』，不要直接跳到④执行真实输入。"
            )

        accepted_effects: list[dict[str, Any]] = []
        accepted_durable_subjects: list[dict[str, Any]] = []
        required_verified_count = 2
        current_verified_count = _verified_transition_run_count(prepared_subject)
        starting_key_count = int(_read_json(manual_state_path).get("keydown_count", 0) or 0)

        # Verification truth is the durable total for this exact subject, not
        # "two more runs after the examiner happens to reach this loop".  A user
        # can legitimately complete one canonical run immediately after the
        # product arm becomes durable and before the examiner prints its next
        # prompt.  In that case resume from the already-authoritative count and
        # request only the remaining run(s).  Never demand an impossible third
        # run after HD12B has already reached its two-run evidence-complete state.
        if current_verified_count > required_verified_count:
            raise RuntimeError(
                f"LWX6_VERIFICATION_COUNT_EXCEEDS_ACCEPTANCE_CONTRACT:{current_verified_count}"
            )
        if current_verified_count:
            print(
                f"[RESUME] exact durable HD12B verification 已有 {current_verified_count}/{required_verified_count}；"
                "examiner 只要求剩余次数，不重复已经完成的 canonical run。"
            )

        while current_verified_count < required_verified_count:
            verify_index = current_verified_count + 1
            while True:
                print(
                    f"\n[MANUAL VERIFY #{verify_index}] 在正常 workflow 的 Verification 下一步中明确授权第 {verify_index} 次 canonical real-input run。"
                )
                effect, durable_subject, counted = _verification_effect_with_durable_checkpoint(
                    project_root=project_root,
                    baseline_ids=baseline_ids,
                    source_kind=SOURCE_HUMAN,
                    intent=MANUAL_INTENT,
                    workflow_subject_id=manual_subject_id,
                    expected_before_count=current_verified_count,
                    state_path=manual_state_path,
                    target_info=manual_info,
                    starting_key_count=starting_key_count,
                    timeout_s=timeout_s,
                )
                starting_key_count = int(effect.get("keydown_count", starting_key_count) or starting_key_count)
                if not counted:
                    observed_count = _verified_transition_run_count(durable_subject)
                    # Another product-authorized canonical run may have completed
                    # while the examiner was waiting for the visible target edge.
                    # If the exact durable subject already reached the required
                    # total, accept that durable truth and stop prompting rather
                    # than asking for a third run that HD12B will never collect.
                    if observed_count >= required_verified_count:
                        current_verified_count = required_verified_count
                        print(
                            f"[RESUME] visible-edge handshake lagged, but exact durable HD12B verification is already "
                            f"{observed_count}/{required_verified_count}; no additional canonical run is required."
                        )
                        break
                    print(
                        f"[WAIT] 目标效果可能已出现，但 exact durable HD12B verification 未从 {current_verified_count} 推进到 {current_verified_count + 1}"
                        f"（当前={observed_count}）。examiner 已私有 reset target；本次不计数，也不会结束考试。"
                    )
                    print(
                        "       请在『学习工作流』刷新确认仍处于 Verification；必要时查看④的 arm/evidence error，然后再次明确授权同一编号的 canonical run。"
                    )
                    continue
                current_verified_count += 1
                accepted_effects.append(effect)
                accepted_durable_subjects.append(durable_subject)
                print(
                    f"[OK] 第 {verify_index} 次 target effect + exact durable HD12B verification 已共同确认 "
                    f"({current_verified_count}/{required_verified_count})，随后由 examiner 私有 reset。"
                )
                break

        print("[OK] 两次 durable canonical verification 均完成。回到 workflow，显式完成 Admission / install。")
        while True:
            input("[ADMITTED] 『学习工作流』显示完成/已安装后按 Enter... ")
            manual_installed = _find_subject(
                project_root,
                baseline_ids=baseline_ids,
                source_kind=SOURCE_HUMAN,
                intent=MANUAL_INTENT,
            )
            if str(manual_installed.get("workflow_state", "") or "") != "INSTALLED":
                print(
                    "[WAIT] exact subject 还没有 durable install；本次 Enter 不会判考试失败。"
                    " 请通过正常 workflow 完成显式 Admission / install 后再按 Enter。"
                )
                continue
            manual_eval = evaluate_learning_workflow_subject_acceptance(
                manual_installed,
                expected_source_kind=SOURCE_HUMAN,
                expected_intent_family=MANUAL_INTENT,
                baseline_subject_ids=baseline_ids,
            )
            if bool(manual_eval.get("ok", False)):
                break
            raise RuntimeError(f"LWX6_MANUAL_SUBJECT_NOT_ACCEPTED:{manual_eval}")
        report["manual_acceptance"] = {
            "subject": manual_installed,
            "evaluation": manual_eval,
            "verification_target_effects": accepted_effects,
            "verification_durable_subjects": accepted_durable_subjects,
        }
        _close_target(manual_proc)
        manual_proc = None

        # ------------------------------------------------------------------
        # Section closure: one real shared-workflow graduation + sealed Ambient
        # component inheritance. The Ambient acquisition/GR2/realization chapter
        # is already independently sealed; LWX6 does not duplicate that expensive
        # live acceptance. Current Gate 1/4 tests still prove Ambient subjects use
        # the same LWX projection/source-kind/routing contracts.
        # ------------------------------------------------------------------
        report["section_closure"] = {
            "ok": True,
            "human_normal_user_shared_workflow_graduated": True,
            "ambient_component_seal_inherited": True,
            "ambient_component_seal": "AL1 + AL2 + G2 Ambient Graduation",
            "ambient_live_regraduation_performed": False,
            "ambient_lwx_projection_routing_regression_required": True,
            "same_six_stage_workflow_contract": True,
        }

        report.update(
            {
                "ok": True,
                "completed_at_ms": int(time.time() * 1000),
                "normal_user_learning_workflow_surface_required": True,
                "examiner_submitted_grounding_or_candidate": False,
                "examiner_authored_or_reviewed_blueprint": False,
                "examiner_armed_verification": False,
                "examiner_submitted_canonical_run": False,
                "examiner_submitted_admission": False,
                "examiner_invoked_runtimeplan_or_runner": False,
                "examiner_dispatched_product_input": False,
                "count_delta_completion_used": False,
            }
        )
        _atomic_json(run_dir / "latest_report.json", report)
        latest = project_root / "runs" / "latest" / "learning_workflow_ux_graduation_exam" / "latest_report.json"
        _atomic_json(latest, report)
        print("\n[OK] LWX6 NORMAL-USER LEARNING WORKFLOW GRADUATION PASSED")
        print("[OK] Human Demonstration completed the shared six-stage normal-user workflow; sealed AL1+AL2+G2 Ambient evidence is inherited without duplicate live re-graduation.")
        print(f"[INFO] report={run_dir / 'latest_report.json'}")
        print("[NEXT] Run one Full Local Regression sealing gate. Only after that PASS is LWX sealed and CP1 allowed.")
        return 0
    except Exception as exc:
        report["failure"] = f"{type(exc).__name__}:{exc}"
        report["completed_at_ms"] = int(time.time() * 1000)
        try:
            _atomic_json(run_dir / "latest_report.json", report)
        except Exception:
            pass
        print(f"\n[FAIL] {type(exc).__name__}: {exc}")
        print(f"[INFO] report={run_dir / 'latest_report.json'}")
        return 1
    finally:
        _close_target(manual_proc)
        _close_target(ambient_proc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Koyori LWX6 normal-user Learning Workflow graduation examiner")
    parser.add_argument("--project-root", default=str(ROOT))
    parser.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
    args = parser.parse_args(argv)
    return _run_exam(Path(args.project_root).expanduser().resolve(strict=False), float(args.timeout_s))


if __name__ == "__main__":
    raise SystemExit(main())
