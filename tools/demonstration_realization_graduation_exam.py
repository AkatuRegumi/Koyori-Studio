from __future__ import annotations

"""Independent Demonstration Realization (DR) graduation examiner.

The examiner owns only its harmless external Win32 target, reads aggregate
product status, and judges target-side effects after the human uses Koyori's
NORMAL product surfaces.  It never authors a realization draft, submits review
or verification decisions, submits a Goal/Blueprint, invokes Runner, or sends
input.
"""

import argparse
import os
from pathlib import Path
import sys
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.resident_local_control import (  # noqa: E402
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_HEALTH,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import default_resident_state_dir  # noqa: E402
from tools.human_demonstration_learning_chapter_graduation_exam import (  # noqa: E402
    HOST_TITLE,
    _atomic_json,
    _close_host,
    _launch_host,
    _read_json,
    _wait_state,
    evaluate_negative,
    evaluate_restart,
    evaluate_scene_b,
)


EXAM_SCHEMA = "demonstration_realization_graduation_exam_v0_1"
EXAM_CONTRACT = (
    "independent_self_owned_external_target_examiner_human_uses_only_normal_product_surfaces_"
    "human_demo_grounding_dr1_dr2_dr3_normal_saved_blueprint_dr4_explicit_review_dr5_existing_hd12b_"
    "existing_hd10e_library_restart_changed_layout_semantic_reuse_negative_noop_"
    "examiner_status_reads_only_no_private_id_handoff_no_authoring_no_review_submit_no_verification_arm_"
    "no_admission_submit_no_goal_no_blueprint_submission_no_runtimeplan_no_runner_no_input_v0_1"
)
DEFAULT_TIMEOUT_S = 45.0
OBSERVATION_BLUEPRINT = "examples\\koyori_dr_graduation_indicator_semantic_observation.blueprint_v2.json"


def _control_result(response: Mapping[str, Any], *, operation: str) -> dict[str, Any]:
    if response.get("ok") is not True:
        raise RuntimeError(f"DRG_{operation}_FAILED:{response.get('reason', '')}:{response.get('result', {})}")
    result = response.get("result")
    if not isinstance(result, Mapping):
        raise RuntimeError(f"DRG_{operation}_RESULT_REQUIRED")
    return dict(result)


def _client(project_root: Path, *, timeout_s: float = 3.0) -> ResidentLocalControlClient:
    return ResidentLocalControlClient(default_resident_state_dir(cwd=project_root), timeout_s=timeout_s)


def _resident_snapshot(project_root: Path) -> dict[str, Any]:
    client = _client(project_root)
    health = _control_result(client.request(CONTROL_HEALTH), operation="HEALTH")
    review = _control_result(
        client.request(CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS),
        operation="REALIZATION_REVIEW_STATUS",
    )
    admission = _control_result(
        client.request(CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS),
        operation="ADMISSION_STATUS",
    )
    host = health.get("host") if isinstance(health.get("host"), Mapping) else {}
    return {
        "process_id": int(health.get("process_id", 0) or 0),
        "host_id": str(host.get("host_id", "") or ""),
        "host_epoch": str(host.get("host_epoch", "") or ""),
        "realization_review_revision": int(review.get("revision", 0) or 0),
        "realization_review_record_count": int(review.get("record_count", 0) or 0),
        "realization_review_approved_count": int(review.get("approved_count", 0) or 0),
        "realization_review_rejected_count": int(review.get("rejected_count", 0) or 0),
        "admission_count": int(admission.get("admission_count", 0) or 0),
        "approved_admission_count": int(admission.get("approved_admission_count", 0) or 0),
        "library_membership_install_count": int(admission.get("library_membership_install_count", 0) or 0),
        "library_revision": int(admission.get("library_revision", -1) or -1),
    }


def evaluate_scene_a_realization_progress(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    review_delta = int(after.get("realization_review_record_count", 0) or 0) - int(
        before.get("realization_review_record_count", 0) or 0
    )
    approved_review_delta = int(after.get("realization_review_approved_count", 0) or 0) - int(
        before.get("realization_review_approved_count", 0) or 0
    )
    approved_admission_delta = int(after.get("approved_admission_count", 0) or 0) - int(
        before.get("approved_admission_count", 0) or 0
    )
    membership_delta = int(after.get("library_membership_install_count", 0) or 0) - int(
        before.get("library_membership_install_count", 0) or 0
    )
    return {
        "ok": review_delta > 0 and approved_review_delta > 0 and approved_admission_delta > 0 and membership_delta > 0,
        "realization_review_delta": review_delta,
        "approved_realization_review_delta": approved_review_delta,
        "approved_admission_delta": approved_admission_delta,
        "library_membership_delta": membership_delta,
    }


def _resume_scene_a_after(report_path: Path) -> dict[str, Any]:
    previous = _read_json(report_path)
    if str(previous.get("schema", "") or "") != EXAM_SCHEMA:
        raise RuntimeError("DRG_RESUME_REPORT_SCHEMA_MISMATCH")
    scene_a = previous.get("scene_a")
    if not isinstance(scene_a, Mapping):
        raise RuntimeError("DRG_RESUME_SCENE_A_REQUIRED")
    evaluation = scene_a.get("evaluation")
    after = scene_a.get("after")
    if not isinstance(evaluation, Mapping) or evaluation.get("ok") is not True:
        raise RuntimeError("DRG_RESUME_SCENE_A_NOT_ACCEPTED")
    if not isinstance(after, Mapping):
        raise RuntimeError("DRG_RESUME_SCENE_A_SNAPSHOT_REQUIRED")
    return dict(after)


def evaluate_resume_durability(scene_a_after: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "realization_review_record_count",
        "realization_review_approved_count",
        "approved_admission_count",
        "library_membership_install_count",
        "library_revision",
    )
    regressions = {
        key: {"required_at_least": int(scene_a_after.get(key, 0) or 0), "current": int(current.get(key, 0) or 0)}
        for key in keys
        if int(current.get(key, 0) or 0) < int(scene_a_after.get(key, 0) or 0)
    }
    return {"ok": not regressions, "regressions": regressions}


def _run_exam(
    project_root: Path,
    timeout_s: float,
    *,
    resume_report: Path | None = None,
) -> int:  # pragma: no cover - Windows interactive only
    if os.name != "nt":
        print("[FAIL] DR Graduation exam requires Windows.")
        return 2
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = project_root / "runs" / "latest" / "demonstration_realization_graduation_exam" / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "schema": EXAM_SCHEMA,
        "contract": EXAM_CONTRACT,
        "ok": False,
        "started_at_ms": int(time.time() * 1000),
    }
    host = None
    try:
        if resume_report is None:
            baseline = _resident_snapshot(project_root)
            if baseline["process_id"] <= 0:
                raise RuntimeError("DRG_RESIDENT_NOT_RUNNING")
            report["baseline"] = baseline

            host, info, state_path = _launch_host(project_root, run_dir, "A")
            print("\nAutomation Studio / Koyori — Demonstration Realization Graduation Exam")
            print("=" * 108)
            print(f"[SCENE A] Self-owned external target ready: HWND={info['hwnd']} title={HOST_TITLE}")
            print("[GOAL] Teach a NEW semantic capability for this exam: activate_indicator / ui.indicator.active == true.")
            print(f"[OBSERVATION ASSET] {OBSERVATION_BLUEPRINT}")
            print("[IMPORTANT] The examiner never calls DR/HD authoring, review, verification, admission, Goal, run, Runner, or input operations.")
            print("[ACTION] Use only Koyori's NORMAL product surfaces:")
            print("  1) Manual Learning: explicitly bind this Scene A target, begin learning, press O once, keep target foreground, commit with Ctrl+Alt+Shift+F10.")
            print("  2) Grounding Review: explicitly Ground the recurrence evidence and give it the NEW semantic meaning activate_indicator / ui.indicator.active=true.")
            print("  3) Candidate Ground / Review: finish HD10C/HD10D product review, then use DR3 to generate a NORMAL Saved Blueprint draft.")
            print("  4) Open that same draft in Blueprint Studio, inspect/edit/save if needed, then explicitly DR4 Approve it.")
            print("  5) Click DR5 -> Arm existing HD12B.  In existing Verification / Admission, bind the DR observation Blueprint, run the approved draft twice through the canonical product path, then explicitly approve HD10E.")
            print("     The target toggles: each verified run must start INACTIVE. After a successful run, reset it manually with O only while no canonical run is active, then take a fresh SceneState before the next run.")
            print("[RULE] Do not run tools/hd*.py or run_hd*.bat and do not feed examiner-owned IDs into Koyori.")
            while True:
                input("[CHECK] Press Enter to check DR review + admission progress; if incomplete the examiner stays open... ")
                after_scene_a = _resident_snapshot(project_root)
                progress = evaluate_scene_a_realization_progress(baseline, after_scene_a)
                if progress["ok"]:
                    break
                print(f"[WAIT] DR Scene A closure is not complete yet: {progress}")
                print("[WAIT] Keep this examiner open and continue through NORMAL Koyori product surfaces.")
            report["scene_a"] = {
                "host": _read_json(state_path),
                "after": after_scene_a,
                "evaluation": progress,
            }
            _close_host(host)
            host = None
            restart_before = after_scene_a
        else:
            resume_path = resume_report.expanduser().resolve(strict=True)
            after_scene_a = _resume_scene_a_after(resume_path)
            current = _resident_snapshot(project_root)
            durability = evaluate_resume_durability(after_scene_a, current)
            if not durability["ok"]:
                raise RuntimeError(f"DRG_RESUME_DURABILITY_NOT_PRESERVED:{durability}")
            report["resumed_from_report"] = str(resume_path)
            report["scene_a"] = {
                "resumed": True,
                "source_report": str(resume_path),
                "after": after_scene_a,
                "evaluation": {"ok": True, "source": "prior_examiner_owned_scene_a_evidence"},
                "durability_at_resume": durability,
            }
            restart_before = current
            print("\nAutomation Studio / Koyori — Demonstration Realization Graduation Exam (resume)")
            print("=" * 108)
            print(f"[RESUME] Accepted prior examiner-owned Scene A closure: {resume_path}")
            print("[RESUME] Product durability is still present. A FRESH full Resident restart is required now before Scene B.")

        print("\n[RESTART GATE] Fully stop and restart Koyori/Resident now. Do not preserve live Runner/InputOwnership state.")
        input("[WHEN RESTARTED] Press Enter after the normal Resident product process is healthy again... ")
        restarted = _resident_snapshot(project_root)
        restart_eval = evaluate_restart(restart_before, restarted)
        if not restart_eval["ok"]:
            raise RuntimeError(f"DRG_RESTART_NOT_PROVEN:before={after_scene_a}:after={restarted}:{restart_eval}")
        report["restart"] = {"before": restart_before, "after": restarted, "evaluation": restart_eval}

        host, info, state_path = _launch_host(project_root, run_dir, "B")
        print(f"\n[SCENE B] Independent changed-layout target ready: HWND={info['hwnd']} title={HOST_TITLE}")
        print("[ACTION] Explicitly bind Scene B. In Learning Control Center -> ⑤ restart-safe semantic reuse:")
        print(f"         use {OBSERVATION_BLUEPRINT}")
        print("         submit a FRESH ordinary Goal: activate_indicator / ui.indicator.active == true.")
        print("         Let normal SA1 -> explicit SA2 -> SC4 -> Saved Blueprint -> canonical product run occur.")
        input("[START CHECK] Press Enter immediately after the fresh Goal has been admitted/submitted through the normal product surface... ")
        state_b = _wait_state(state_path, lambda s: bool(s.get("panel_open")), timeout_s)
        eval_b = evaluate_scene_b(state_b)
        if not eval_b["ok"]:
            raise RuntimeError(f"DRG_SCENE_B_REUSE_FAILED:{eval_b}")
        report["scene_b"] = {"host": state_b, "evaluation": eval_b}
        _close_host(host)
        host = None

        host, info, state_path = _launch_host(project_root, run_dir, "NEGATIVE")
        initial_negative = _read_json(state_path)
        print(f"\n[NEGATIVE] Lookalike target starts ALREADY ACTIVE: HWND={info['hwnd']}")
        print("[ACTION] Explicitly bind it and submit the SAME fresh Goal through the SAME semantic-reuse surface.")
        print("         Fresh SceneState already satisfies ui.indicator.active == true; SA1 must block execution and O must NOT be sent.")
        input("[START CHECK] Press Enter immediately after submitting the same Goal... ")
        time.sleep(min(max(timeout_s, 1.0), 12.0))
        final_negative = _read_json(state_path)
        eval_negative = evaluate_negative(final_negative)
        if not eval_negative["ok"]:
            raise RuntimeError(f"DRG_NEGATIVE_NOOP_FAILED:{eval_negative}")
        report["negative"] = {"initial": initial_negative, "final": final_negative, "evaluation": eval_negative}

        report.update(
            {
                "ok": True,
                "completed_at_ms": int(time.time() * 1000),
                "examiner_authored_realization_draft": False,
                "examiner_submitted_realization_review": False,
                "examiner_armed_verification": False,
                "examiner_submitted_admission": False,
                "examiner_submitted_goal": False,
                "examiner_submitted_blueprint": False,
                "examiner_invoked_runner": False,
                "examiner_dispatched_input": False,
            }
        )
        _atomic_json(run_dir / "latest_report.json", report)
        latest = project_root / "runs" / "latest" / "demonstration_realization_graduation_exam" / "latest_report.json"
        _atomic_json(latest, report)
        print("\n[OK] DEMONSTRATION REALIZATION GRADUATION EXAM PASSED")
        print(f"[INFO] report={run_dir / 'latest_report.json'}")
        return 0
    except Exception as exc:
        report["failure"] = f"{type(exc).__name__}:{exc}"
        report["completed_at_ms"] = int(time.time() * 1000)
        _atomic_json(run_dir / "latest_report.json", report)
        print(f"\n[FAIL] {type(exc).__name__}: {exc}")
        print(f"[INFO] report={run_dir / 'latest_report.json'}")
        return 1
    finally:
        _close_host(host)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Koyori Demonstration Realization graduation examiner")
    p.add_argument("--project-root", default=str(ROOT))
    p.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
    p.add_argument(
        "--resume-report",
        default="",
        help="Resume after an already-accepted Scene A using a prior examiner-owned report; a fresh restart is still required.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    resume_report = Path(args.resume_report) if str(args.resume_report).strip() else None
    return _run_exam(
        Path(args.project_root).resolve(),
        float(args.timeout_s),
        resume_report=resume_report,
    )


if __name__ == "__main__":
    raise SystemExit(main())
