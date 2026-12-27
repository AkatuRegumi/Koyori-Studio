from __future__ import annotations

"""Read-only salvage validator for an already-live LWX6 disposable session.

This tool exists only to recover acceptance evidence when the interactive examiner
is behind the product's durable workflow truth.  It never mutates the disposable
workspace, never submits learning/review/verification/admission work, and never
invokes RuntimePlan/Runner/Input.  The live isolated session must remain running
while this validator executes.
"""

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.disposable_product_workspace import DisposableProductWorkspace  # noqa: E402
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController  # noqa: E402
from automation_studio.learning_workflow_acceptance import (  # noqa: E402
    evaluate_learning_workflow_subject_acceptance,
)
from automation_studio.learning_workflow_projection import SOURCE_HUMAN  # noqa: E402
from automation_studio.resident_learned_capability_grounding_verification import (  # noqa: E402
    EVIDENCE_COMPLETE,
    RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT,
    RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA,
    STATE_FILENAME as HD12B_STATE_FILENAME,
)


SALVAGE_SCHEMA = "learning_workflow_ux_live_salvage_v0_1"
SALVAGE_CONTRACT = (
    "read_only_live_disposable_workspace_exact_subject_terminal_acceptance_recovery_"
    "durable_two_run_verification_installed_admission_review_before_fresh_resident_"
    "no_learning_review_verification_admission_runtimeplan_runner_capture_input_or_registry_authority_v0_1"
)
MANUAL_INTENT = "lwx_acceptance_open_hatch"


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _active_workspaces(project_root: Path) -> list[DisposableProductWorkspace]:
    base = project_root / "runs" / "latest" / "learning_workflow_ux_isolated_session"
    if not base.is_dir():
        return []
    result: list[DisposableProductWorkspace] = []
    for session_dir in sorted((p for p in base.iterdir() if p.is_dir()), reverse=True):
        root = session_dir / "workspace"
        try:
            workspace = DisposableProductWorkspace.open_existing(root)
        except Exception:
            continue
        result.append(workspace)
    return result


def _stage(subject: Mapping[str, Any], stage_id: str) -> dict[str, Any]:
    for raw in list(subject.get("stages", []) or []):
        if isinstance(raw, Mapping) and str(raw.get("stage_id", "") or "") == stage_id:
            return dict(raw)
    return {}


def _find_exact_subject(projection: Mapping[str, Any]) -> dict[str, Any]:
    matches: list[dict[str, Any]] = []
    for raw in list(projection.get("subjects", []) or []):
        if not isinstance(raw, Mapping):
            continue
        subject = dict(raw)
        semantic = subject.get("semantic_identity", {})
        if not isinstance(semantic, Mapping):
            continue
        if str(subject.get("source_kind", "") or "") != SOURCE_HUMAN:
            continue
        if str(semantic.get("intent_family", "") or "") != MANUAL_INTENT:
            continue
        matches.append(subject)
    if len(matches) != 1:
        raise RuntimeError(f"LWX6_LIVE_SALVAGE_EXACT_SUBJECT_COUNT:{len(matches)}")
    return matches[0]




def _terminal_arm_from_durable_state(
    workspace: DisposableProductWorkspace, subject: Mapping[str, Any]
) -> dict[str, Any]:
    """Recover exact terminal HD12B arm lineage without mutating the live Resident.

    Older already-running Residents expose only active ``armed_verifications`` via
    typed status.  After an arm reaches EVIDENCE_COMPLETE that active-only row
    disappears even though the durable arm remains in the product-owned state.
    The salvage process is a separate read-only process, so it may inspect that
    existing durable state file directly while the stuck live session remains open.
    """

    linked = dict(subject.get("linked_durable_facts", {}) or {})
    source_set_hash = str(linked.get("source_set_hash", "") or "")
    resolution_id = str(linked.get("resolution_id", "") or "")
    reviewed_sha = str(linked.get("reviewed_blueprint_sha256", "") or "")
    state_path = (
        workspace.resident_state_dir
        / "learned_capability_grounding_verification"
        / HD12B_STATE_FILENAME
    )
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"LWX6_LIVE_SALVAGE_HD12B_STATE_READ_FAILED:{exc}") from exc
    if not isinstance(payload, Mapping):
        raise RuntimeError("LWX6_LIVE_SALVAGE_HD12B_STATE_OBJECT_REQUIRED")
    state = dict(payload)
    if state.get("schema") != RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA:
        raise RuntimeError("LWX6_LIVE_SALVAGE_HD12B_STATE_SCHEMA_UNSUPPORTED")
    if state.get("contract") != RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT:
        raise RuntimeError("LWX6_LIVE_SALVAGE_HD12B_STATE_CONTRACT_UNSUPPORTED")

    matches: list[dict[str, Any]] = []
    for raw_source in list(state.get("sources", []) or []):
        if not isinstance(raw_source, Mapping):
            continue
        source = dict(raw_source)
        if str(source.get("source_set_hash", "") or "") != source_set_hash:
            continue
        for raw_arm in list(source.get("verification_arms", []) or []):
            if not isinstance(raw_arm, Mapping):
                continue
            arm = dict(raw_arm)
            if str(arm.get("source_capability_candidate_grounding_resolution_id", "") or "") != resolution_id:
                continue
            if str(arm.get("state", "") or "") != EVIDENCE_COMPLETE:
                continue
            if reviewed_sha and str(arm.get("blueprint_sha256", "") or "") != reviewed_sha:
                continue
            matches.append(arm)
    if len(matches) != 1:
        raise RuntimeError(f"LWX6_LIVE_SALVAGE_TERMINAL_ARM_COUNT:{len(matches)}")
    arm = matches[0]
    run_count = len(
        {
            str(item)
            for item in list(arm.get("captured_successful_run_ids", []) or [])
            if str(item).strip()
        }
    )
    return {
        "arm_id": str(arm.get("arm_id", "") or ""),
        "state": str(arm.get("state", "") or ""),
        "source_set_hash": str(arm.get("source_set_hash", "") or ""),
        "source_capability_candidate_grounding_resolution_id": str(
            arm.get("source_capability_candidate_grounding_resolution_id", "") or ""
        ),
        "blueprint_path": str(arm.get("blueprint_path", "") or ""),
        "blueprint_sha256": str(arm.get("blueprint_sha256", "") or ""),
        "captured_successful_run_count": run_count,
        "durable_state_path": str(state_path),
    }


def _run(project_root: Path) -> int:
    workspaces = _active_workspaces(project_root)
    if len(workspaces) != 1:
        print(f"[FAIL] expected exactly one active disposable LWX6 workspace, found {len(workspaces)}")
        return 2
    workspace = workspaces[0]
    controller = KoyoriDesktopShellController(
        project_root=project_root,
        state_dir=workspace.resident_state_dir,
        control_timeout_s=0.8,
        lifecycle_read_timeout_s=4.0,
    )
    status = controller.status()
    if not status.connected:
        print("[FAIL] isolated Resident is not connected; keep the stuck graduation session open while running salvage.")
        return 2

    projection = controller.learning_workflow_projection()
    subject = _find_exact_subject(projection)
    terminal_arm = _terminal_arm_from_durable_state(workspace, subject)
    # The already-running Hotfix14/15 Resident may expose only active ARMED rows,
    # so terminal projection can omit verification_arm_id after the arm becomes
    # EVIDENCE_COMPLETE.  Recover that exact durable lineage only inside this
    # read-only acceptance copy; the authoritative product state is not changed.
    acceptance_subject = json.loads(json.dumps(subject, ensure_ascii=False))
    acceptance_linked = dict(acceptance_subject.get("linked_durable_facts", {}) or {})
    if not str(acceptance_linked.get("verification_arm_id", "") or ""):
        acceptance_linked["verification_arm_id"] = str(terminal_arm.get("arm_id", "") or "")
        acceptance_subject["linked_durable_facts"] = acceptance_linked
    evaluation = evaluate_learning_workflow_subject_acceptance(
        acceptance_subject,
        expected_source_kind=SOURCE_HUMAN,
        expected_intent_family=MANUAL_INTENT,
    )
    verification = _stage(subject, "verification")
    admission = _stage(subject, "admission")
    verification_details = dict(verification.get("details", {}) or {})
    admission_details = dict(admission.get("details", {}) or {})
    verified_count = int(verification_details.get("verified_transition_run_count", 0) or 0)
    minimum_count = int(verification_details.get("minimum_causal_run_count", 0) or 0)
    linked = dict(subject.get("linked_durable_facts", {}) or {})
    recovered_verification_arm_id = str(
        linked.get("verification_arm_id", "") or terminal_arm.get("arm_id", "") or ""
    )

    candidate_status = controller.learned_candidate_status()
    candidate_pending = controller.candidate_pending_grounding()
    review_status = controller.demonstration_realization_review_status()

    resolution_id = str(linked.get("resolution_id", "") or "")
    supporting_subject_count = 0
    for raw in list(candidate_pending.get("candidates", []) or []):
        if not isinstance(raw, Mapping):
            continue
        if str(raw.get("hd10c_resolution_id", "") or "") != resolution_id:
            continue
        supporting_subject_count = int(raw.get("supporting_grounded_source_subject_count", 0) or 0)
        break

    review_id = str(linked.get("review_id", "") or "")
    review_record: dict[str, Any] = {}
    for raw in list(review_status.get("records", []) or []):
        if isinstance(raw, Mapping) and str(raw.get("review_id", "") or "") == review_id:
            review_record = dict(raw)
            break
    reviewed_at_ms = int(review_record.get("reviewed_at_ms", 0) or 0)
    resident_started_at_ms = int(status.started_at_ms)

    checks = {
        "workspace_is_disposable": workspace.marker_path.is_file(),
        "isolated_resident_connected": bool(status.connected),
        "exact_subject_installed": str(subject.get("workflow_state", "") or "") == "INSTALLED",
        "all_six_stage_acceptance_ok": bool(evaluation.get("ok", False)),
        "verification_stage_complete": str(verification.get("status", "") or "") == "COMPLETE",
        "verified_transition_run_count_satisfies_contract": minimum_count == 2 and verified_count >= minimum_count,
        "verification_arm_lineage_present": bool(recovered_verification_arm_id),
        "terminal_verification_arm_evidence_complete": str(terminal_arm.get("state", "") or "") == EVIDENCE_COMPLETE,
        "terminal_verification_arm_has_two_runs": int(terminal_arm.get("captured_successful_run_count", 0) or 0) >= 2,
        "verified_binding_lineage_present": bool(str(linked.get("verified_evidence_binding_id", "") or "")),
        "admission_stage_complete": str(admission.get("status", "") or "") == "COMPLETE",
        "library_membership_installed": bool(admission_details.get("library_membership_installed", False)),
        "three_independent_grounded_support_subjects": supporting_subject_count >= 3,
        "dr4_review_approved": str(review_record.get("status", "") or "") == "APPROVED",
        "reviewed_blueprint_hash_matches_lineage": bool(review_record)
        and str(review_record.get("final_blueprint_sha256", "") or "") == str(linked.get("reviewed_blueprint_sha256", "") or ""),
        # Strong restart proof available from durable/Resident timestamps: the
        # currently connected Resident started after the explicit DR4 approval,
        # while verification/admission facts now exist under that fresh process.
        "fresh_resident_started_after_dr4_review": reviewed_at_ms > 0 and resident_started_at_ms > reviewed_at_ms,
        "candidate_evidence_complete_arm_present": int(candidate_status.get("evidence_complete_arm_count", 0) or 0) >= 1,
    }
    ok = all(checks.values())
    stamp = time.strftime("%Y%m%d-%H%M%S")
    report = {
        "schema": SALVAGE_SCHEMA,
        "contract": SALVAGE_CONTRACT,
        "ok": ok,
        "created_at_ms": int(time.time() * 1000),
        "workspace": workspace.manifest(),
        "resident": status.to_dict(),
        "workflow_subject": subject,
        "subject_acceptance": evaluation,
        "verification": {
            "verified_transition_run_count": verified_count,
            "minimum_causal_run_count": minimum_count,
            "verification_arm_id": recovered_verification_arm_id,
            "verification_arm_source": (
                "workflow_projection"
                if str(linked.get("verification_arm_id", "") or "")
                else "durable_hd12b_state_read_only_recovery"
            ),
            "terminal_arm": terminal_arm,
            "evidence_complete_arm_count": int(candidate_status.get("evidence_complete_arm_count", 0) or 0),
        },
        "restart_resume_proof": {
            "dr4_review_id": review_id,
            "dr4_reviewed_at_ms": reviewed_at_ms,
            "current_resident_process_id": int(status.process_id),
            "current_resident_started_at_ms": resident_started_at_ms,
            "resident_started_after_dr4_review": bool(checks["fresh_resident_started_after_dr4_review"]),
        },
        "supporting_grounded_source_subject_count": supporting_subject_count,
        "checks": checks,
        "read_only": True,
        "mutation_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "review_authority": False,
        "verification_authority": False,
        "admission_authority": False,
        "registry_authority": False,
    }
    out_dir = project_root / "runs" / "latest" / "learning_workflow_ux_live_salvage" / stamp
    report_path = out_dir / "latest_report.json"
    latest_path = project_root / "runs" / "latest" / "learning_workflow_ux_live_salvage" / "latest_report.json"
    _atomic_json(report_path, report)
    _atomic_json(latest_path, report)

    if not ok:
        failed = [name for name, value in checks.items() if not value]
        print("[FAIL] live LWX6 salvage validation failed: " + ", ".join(failed))
        print(f"[INFO] report={report_path}")
        return 1

    print("[OK] LWX6 LIVE WORKSPACE SALVAGE ACCEPTANCE PASSED")
    print(f"[OK] exact Human subject is INSTALLED; durable verification={verified_count}/{minimum_count}; three grounded source subjects are present.")
    print("[OK] current Resident started after explicit DR4 approval, providing fresh-restart timing proof without replaying the nine Manual episodes.")
    print("[OK] validator was read-only and did not Ground/Review/Arm/Run/Admit or invoke RuntimePlan/Runner/Input.")
    print(f"[INFO] report={report_path}")
    print("[NEXT] Leave this window open, then stop the stuck original closure with Ctrl+C so its disposable workspace can clean up.")
    print("[NEXT] After cleanup/restoration, run exactly one Full Local Regression sealing gate.")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only salvage validation for the currently live LWX6 disposable workspace")
    parser.add_argument("--project-root", default=str(ROOT))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    return _run(Path(args.project_root).expanduser().resolve(strict=False))


if __name__ == "__main__":
    raise SystemExit(main())
