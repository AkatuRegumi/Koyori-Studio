from __future__ import annotations

"""Final Koyori product-closure live examiner.

Examiner-only harness. It owns only its disposable Win32 target windows and report
files. The human operates Koyori's ordinary Conversation / guided-review product
surfaces. This module never submits teaching operations, review decisions, goals,
Saved Blueprints, RuntimePlans, Runner calls, registry mutations, or input.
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

from automation_studio.guided_teaching_operation_contract import OP_LEARNING_PROGRESS
from automation_studio.resident_local_control import (
    CONTROL_DEVICE_HEALTH_ADMISSION,
    CONTROL_HEALTH,
    CONTROL_TEACHING_CONVERSATION_STATUS,
    CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT,
    CONTROL_TEACHING_TURN_DISPATCH_STATUS,
)
from tools.human_demonstration_learning_chapter_graduation_exam import (
    HOST_TITLE,
    _atomic_json,
    _client,
    _close_host,
    _control_result,
    _launch_host,
    _read_json,
    _resident_snapshot,
    _wait_state,
    evaluate_admission_progress,
    evaluate_negative,
    evaluate_restart,
    evaluate_scene_b,
)


FINAL_CLOSURE_EXAM_SCHEMA = "koyori_final_closure_acceptance_exam_v0_1"
FINAL_CLOSURE_EXAM_CONTRACT = (
    "examiner_only_two_independent_real_scenes_ordinary_conversation_natural_language_teaching_"
    "readonly_real_teaching_model_identity_request_result_and_exact_progress_dispatch_evidence_"
    "human_demonstration_existing_review_install_restart_natural_language_library_reuse_fresh_effect_"
    "negative_applicability_no_execution_no_internal_id_handoff_no_product_mutation_no_runner_no_input_v0_1"
)
DEFAULT_TIMEOUT_S = 45.0
TBS7_PROGRESS_SEMANTIC_PROBE = "前面那次有没有被算进学习进度？"


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _teaching_live_diagnostics(project_root: Path) -> dict[str, Any]:
    """Read-only TBS7 evidence from the ordinary Resident control plane."""

    client = _client(project_root, timeout_s=5.0)
    health = _control_result(client.request(CONTROL_HEALTH), operation="HEALTH")
    conversation = _control_result(
        client.request(CONTROL_TEACHING_CONVERSATION_STATUS),
        operation="TEACHING_CONVERSATION_STATUS",
    )
    dispatch_status = _control_result(
        client.request(CONTROL_TEACHING_TURN_DISPATCH_STATUS),
        operation="TEACHING_TURN_DISPATCH_STATUS",
    )
    brain_invoke_admission = _control_result(
        client.request(
            CONTROL_DEVICE_HEALTH_ADMISSION,
            {"workload": "brain_invoke", "device": ""},
        ),
        operation="DEVICE_HEALTH_ADMISSION",
    )

    # CONTROL_HEALTH exposes the two already-existing owner projections
    # directly rather than ResidentProductProcess._status_payload()'s derived
    # reasoning_resource_alignment convenience view.  Derive the same
    # diagnostics-only comparison here from those exact typed health facts.
    koyori_chat = _mapping(health.get("koyori_chat"))
    health_teaching_conversation = _mapping(health.get("teaching_conversation_mode"))
    ca1 = _mapping(koyori_chat.get("reasoning_resource"))
    teaching = _mapping(
        health_teaching_conversation.get("teaching_reasoning_resource")
    )
    ca1_host_ref = str(ca1.get("provider_host_instance_ref", "") or "")
    teaching_host_ref = str(teaching.get("provider_host_instance_ref", "") or "")
    ca1_registry = str(ca1.get("registry_path", "") or "")
    teaching_registry = str(teaching.get("registry_path", "") or "")
    same_provider_model = bool(
        ca1
        and teaching
        and str(ca1.get("provider_id", "") or "")
        == str(teaching.get("provider_id", "") or "")
        and str(ca1.get("model_id", "") or "")
        == str(teaching.get("model_id", "") or "")
    )
    same_host_instance = bool(
        ca1_host_ref and teaching_host_ref and ca1_host_ref == teaching_host_ref
    )
    same_registry = bool(
        ca1_registry and teaching_registry and ca1_registry == teaching_registry
    )
    alignment = {
        "available": bool(ca1 and teaching),
        "ca1": ca1,
        "teaching": teaching,
        "same_provider_host_instance": same_host_instance,
        "same_provider_model": same_provider_model,
        "same_registry": same_registry,
        "teaching_reuses_ca1_host_owned_resource": bool(
            same_host_instance and same_provider_model and same_registry
        ),
        "consultation_is_separate_optional_surface": True,
        "diagnostics_only": True,
        "execution_authority": False,
    }
    latest_turn = _mapping(conversation.get("latest_submitted_turn"))
    last_model_call = _mapping(conversation.get("last_model_call"))
    teaching_resource = _mapping(conversation.get("teaching_reasoning_resource"))
    latest_dispatch: dict[str, Any] = {}
    turn_id = str(latest_turn.get("turn_id", "") or "")
    if turn_id:
        latest_dispatch = _control_result(
            client.request(
                CONTROL_TEACHING_TURN_DISPATCH_SNAPSHOT,
                {"turn_id": turn_id},
            ),
            operation="TEACHING_TURN_DISPATCH_SNAPSHOT",
        )

    return {
        "process_id": int(health.get("process_id", 0) or 0),
        "process_state": "RUNNING",
        "reasoning_resource_alignment": {
            "available": bool(alignment.get("available", False)),
            "teaching_reuses_ca1_host_owned_resource": bool(
                alignment.get("teaching_reuses_ca1_host_owned_resource", False)
            ),
            "same_provider_host_instance": bool(
                alignment.get("same_provider_host_instance", False)
            ),
            "same_provider_model": bool(alignment.get("same_provider_model", False)),
            "same_registry": bool(alignment.get("same_registry", False)),
            "consultation_is_separate_optional_surface": bool(
                alignment.get("consultation_is_separate_optional_surface", False)
            ),
            "ca1": {
                "provider_id": str(ca1.get("provider_id", "") or ""),
                "model_id": str(ca1.get("model_id", "") or ""),
                "registry_path": str(ca1.get("registry_path", "") or ""),
                "provider_host_instance_ref": str(
                    ca1.get("provider_host_instance_ref", "") or ""
                ),
            },
            "teaching": {
                "provider_id": str(teaching.get("provider_id", "") or ""),
                "model_id": str(teaching.get("model_id", "") or ""),
                "registry_path": str(teaching.get("registry_path", "") or ""),
                "provider_host_instance_ref": str(
                    teaching.get("provider_host_instance_ref", "") or ""
                ),
            },
        },
        "conversation": {
            "available": bool(conversation.get("available", False)),
            "model_first_ordinary_teaching_semantics": bool(
                conversation.get("model_first_ordinary_teaching_semantics", False)
            ),
            "submitted_turn_record_count": int(
                conversation.get("submitted_turn_record_count", 0) or 0
            ),
            "latest_submitted_turn": latest_turn,
            "last_model_call": last_model_call,
            "teaching_reasoning_resource": {
                "provider_id": str(teaching_resource.get("provider_id", "") or ""),
                "model_id": str(teaching_resource.get("model_id", "") or ""),
                "provider_host_instance_ref": str(
                    teaching_resource.get("provider_host_instance_ref", "") or ""
                ),
            },
            "latest_submitted_turn_raw_user_text_exposed": bool(
                conversation.get("latest_submitted_turn_raw_user_text_exposed", True)
            ),
        },
        "brain_invoke_admission": brain_invoke_admission,
        "dispatch": {
            "dispatch_receipt_count": int(
                dispatch_status.get("dispatch_receipt_count", 0) or 0
            ),
            "latest": latest_dispatch,
        },
    }


def evaluate_reasoning_alignment(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    alignment = _mapping(snapshot.get("reasoning_resource_alignment"))
    ca1 = _mapping(alignment.get("ca1"))
    teaching = _mapping(alignment.get("teaching"))
    conversation = _mapping(snapshot.get("conversation"))
    conversation_resource = _mapping(conversation.get("teaching_reasoning_resource"))
    provider_id = str(teaching.get("provider_id", "") or "")
    model_id = str(teaching.get("model_id", "") or "")
    host_ref = str(teaching.get("provider_host_instance_ref", "") or "")
    ok = bool(
        int(snapshot.get("process_id", 0) or 0) > 0
        and alignment.get("available") is True
        and alignment.get("teaching_reuses_ca1_host_owned_resource") is True
        and alignment.get("same_provider_host_instance") is True
        and alignment.get("same_provider_model") is True
        and alignment.get("same_registry") is True
        and provider_id
        and model_id
        and host_ref
        and provider_id == str(ca1.get("provider_id", "") or "")
        and model_id == str(ca1.get("model_id", "") or "")
        and host_ref == str(ca1.get("provider_host_instance_ref", "") or "")
        and provider_id == str(conversation_resource.get("provider_id", "") or "")
        and model_id == str(conversation_resource.get("model_id", "") or "")
        and host_ref
        == str(conversation_resource.get("provider_host_instance_ref", "") or "")
        and conversation.get("model_first_ordinary_teaching_semantics") is True
        and conversation.get("latest_submitted_turn_raw_user_text_exposed") is False
    )
    return {
        "ok": ok,
        "provider_id": provider_id,
        "model_id": model_id,
        "provider_host_instance_ref": host_ref,
        "shared_ca1_teaching_host": bool(
            alignment.get("teaching_reuses_ca1_host_owned_resource", False)
        ),
        "model_first_ordinary_teaching_semantics": bool(
            conversation.get("model_first_ordinary_teaching_semantics", False)
        ),
        "raw_user_text_exposed_by_latest_turn_diagnostics": bool(
            conversation.get("latest_submitted_turn_raw_user_text_exposed", True)
        ),
    }


def evaluate_real_semantic_progress_turn(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    target_before: Mapping[str, Any],
    target_after: Mapping[str, Any],
) -> dict[str, Any]:
    before_conversation = _mapping(before.get("conversation"))
    after_conversation = _mapping(after.get("conversation"))
    latest = _mapping(after_conversation.get("latest_submitted_turn"))
    model_call = _mapping(after_conversation.get("last_model_call"))
    resource = _mapping(after_conversation.get("teaching_reasoning_resource"))
    dispatch = _mapping(_mapping(after.get("dispatch")).get("latest"))

    before_count = int(before_conversation.get("submitted_turn_record_count", 0) or 0)
    after_count = int(after_conversation.get("submitted_turn_record_count", 0) or 0)
    before_o = int(target_before.get("o_keydown_count", 0) or 0)
    after_o = int(target_after.get("o_keydown_count", 0) or 0)
    provider_id = str(resource.get("provider_id", "") or "")
    model_id = str(resource.get("model_id", "") or "")
    call_provider = str(model_call.get("provider_id", "") or "")
    call_model = str(model_call.get("model_id", "") or "")
    request_id = str(model_call.get("request_id", "") or "")
    result_ref = str(model_call.get("result_ref", "") or "")

    ok = bool(
        after_count > before_count
        and latest.get("admitted") is True
        and str(latest.get("admitted_operation", "") or "") == OP_LEARNING_PROGRESS
        and str(model_call.get("outcome", "") or "") == "MODEL_RESULT_AVAILABLE"
        and model_call.get("attempted") is True
        and model_call.get("issued") is True
        and model_call.get("completed") is True
        and model_call.get("timed_out") is False
        and model_call.get("cancelled") is False
        and request_id
        and result_ref
        and provider_id
        and model_id
        and call_provider == provider_id
        and call_model == model_id
        and dispatch.get("found") is True
        and str(dispatch.get("turn_id", "") or "")
        == str(latest.get("turn_id", "") or "")
        and str(dispatch.get("admitted_operation", "") or "") == OP_LEARNING_PROGRESS
        and int(dispatch.get("operation_invocation_count", 0) or 0) == 1
        and not _mapping(dispatch.get("actuation_context_used"))
        and after_o == before_o
    )
    return {
        "ok": ok,
        "submitted_turn_delta": after_count - before_count,
        "admitted_operation": str(latest.get("admitted_operation", "") or ""),
        "model_outcome": str(model_call.get("outcome", "") or ""),
        "model_call_attempted": bool(model_call.get("attempted", False)),
        "model_call_issued": bool(model_call.get("issued", False)),
        "model_call_completed": bool(model_call.get("completed", False)),
        "provider_id": call_provider,
        "model_id": call_model,
        "model_request_id": request_id,
        "model_result_ref": result_ref,
        "model_terminal_status": str(model_call.get("terminal_status", "") or ""),
        "model_error_code": str(model_call.get("error_code", "") or ""),
        "model_detail": str(model_call.get("detail", "") or ""),
        "dispatch_found": bool(dispatch.get("found", False)),
        "dispatch_operation": str(dispatch.get("admitted_operation", "") or ""),
        "dispatch_operation_invocation_count": int(
            dispatch.get("operation_invocation_count", 0) or 0
        ),
        "actuation_context_used": _mapping(dispatch.get("actuation_context_used")),
        "target_o_keydown_delta": after_o - before_o,
    }


def evaluate_second_semantic_variation(
    first: Mapping[str, Any],
    second: Mapping[str, Any],
) -> dict[str, Any]:
    first_conversation = _mapping(first.get("conversation"))
    second_conversation = _mapping(second.get("conversation"))
    first_call = _mapping(first_conversation.get("last_model_call"))
    second_call = _mapping(second_conversation.get("last_model_call"))
    second_turn = _mapping(second_conversation.get("latest_submitted_turn"))
    first_count = int(first_conversation.get("submitted_turn_record_count", 0) or 0)
    second_count = int(second_conversation.get("submitted_turn_record_count", 0) or 0)
    first_request = str(first_call.get("request_id", "") or "")
    second_request = str(second_call.get("request_id", "") or "")
    ok = bool(
        second_count > first_count
        and second_turn.get("admitted") is True
        and str(second_call.get("outcome", "") or "") == "MODEL_RESULT_AVAILABLE"
        and second_call.get("attempted") is True
        and second_call.get("issued") is True
        and second_call.get("completed") is True
        and first_request
        and second_request
        and second_request != first_request
    )
    return {
        "ok": ok,
        "submitted_turn_delta": second_count - first_count,
        "first_model_request_id": first_request,
        "second_model_request_id": second_request,
        "second_admitted_operation": str(
            second_turn.get("admitted_operation", "") or ""
        ),
        "second_model_outcome": str(second_call.get("outcome", "") or ""),
    }


def _run_exam(project_root: Path, timeout_s: float) -> int:  # pragma: no cover - Windows interactive only
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = (
        project_root
        / "runs"
        / "latest"
        / "koyori_final_closure_acceptance"
        / stamp
    )
    run_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "schema": FINAL_CLOSURE_EXAM_SCHEMA,
        "contract": FINAL_CLOSURE_EXAM_CONTRACT,
        "ok": False,
        "started_at_ms": int(time.time() * 1000),
        "ordinary_conversation_only": True,
        "user_entered_internal_ids_paths_json": False,
        "examiner_mutated_product_state": False,
        "examiner_invoked_runner": False,
        "examiner_dispatched_input": False,
        "natural_language_variation_required": True,
    }
    host = None
    try:
        baseline = _resident_snapshot(project_root)
        if int(baseline.get("process_id", 0) or 0) <= 0:
            raise RuntimeError("FINAL_CLOSURE_RESIDENT_NOT_RUNNING")
        teaching_baseline = _teaching_live_diagnostics(project_root)
        reasoning_eval = evaluate_reasoning_alignment(teaching_baseline)
        if not reasoning_eval["ok"]:
            raise RuntimeError(
                "TBS7_CA1_TEACHING_REASONING_ALIGNMENT_NOT_PROVEN:"
                + json.dumps(reasoning_eval, ensure_ascii=False)
            )
        report["baseline"] = baseline
        report["tbs7_reasoning_resource"] = {
            "diagnostics": teaching_baseline,
            "evaluation": reasoning_eval,
        }
        brain_admission = _mapping(teaching_baseline.get("brain_invoke_admission"))
        if brain_admission.get("admitted") is not True:
            raise RuntimeError(
                "TBS7_BRAIN_INVOKE_HEALTH_NOT_ADMITTED:"
                + json.dumps(brain_admission, ensure_ascii=False)
            )

        host, info, state_path = _launch_host(project_root, run_dir, "A")
        print("\nKoyori — Final Product Closure Acceptance")
        print("=" * 100)
        print(f"[SCENE A] Disposable real target ready: HWND={info['hwnd']} title={HOST_TITLE}")
        print("[RULE] Use ordinary Koyori product surfaces only. Do not type any internal id/path/json.")
        print("[ACTION]")
        print("  1) Open ordinary Conversation, enable its 教学模式, then naturally say: 我教你怎么打开这个面板")
        print("  2) Follow Koyori's guidance and complete the FIRST requested Human Demonstration.")
        input("[TBS7 CHECK] After the FIRST Human Demonstration is complete and Koyori is ready for another turn, press Enter here... ")
        target_before_query = _read_json(state_path)
        before_semantic_probe = _teaching_live_diagnostics(project_root)
        print("  3) Now ask about progress in your own natural wording.")
        print(f"     Suggested semantic probe: {TBS7_PROGRESS_SEMANTIC_PROBE}")
        print("     Do not copy an engineering operation name or press an internal test button.")
        input("[TBS7 CHECK] After Koyori has answered that progress question, press Enter here... ")
        after_semantic_probe = _teaching_live_diagnostics(project_root)
        target_after_query = _read_json(state_path)
        semantic_probe_eval = evaluate_real_semantic_progress_turn(
            before_semantic_probe,
            after_semantic_probe,
            target_before_query,
            target_after_query,
        )
        if not semantic_probe_eval["ok"]:
            raise RuntimeError(
                "TBS7_REAL_SEMANTIC_PROGRESS_TURN_NOT_PROVEN:"
                + json.dumps(semantic_probe_eval, ensure_ascii=False)
            )
        report["tbs7_real_semantic_progress_turn"] = {
            "before": before_semantic_probe,
            "after": after_semantic_probe,
            "target_before": target_before_query,
            "target_after": target_after_query,
            "evaluation": semantic_probe_eval,
        }
        print(
            "[OK] Real Teaching model request/result proven; the progress query "
            "dispatched only the progress operation and sent no O input."
        )
        print("  4) Continue teaching and deliberately vary your wording for the next repeat/continue request.")
        print("     Use your own wording rather than repeating the progress question or a memorized command.")
        input("[TBS7 CHECK] After Koyori has accepted and processed that second varied wording, press Enter here... ")
        second_semantic_probe = _teaching_live_diagnostics(project_root)
        second_variation_eval = evaluate_second_semantic_variation(
            after_semantic_probe,
            second_semantic_probe,
        )
        if not second_variation_eval["ok"]:
            raise RuntimeError(
                "TBS7_SECOND_SEMANTIC_VARIATION_NOT_PROVEN:"
                + json.dumps(second_variation_eval, ensure_ascii=False)
            )
        report["tbs7_second_semantic_variation"] = {
            "after": second_semantic_probe,
            "evaluation": second_variation_eval,
        }
        print("  5) Complete the remaining demonstrations using ordinary Koyori guidance.")
        print("  6) Use Koyori's ordinary clickable review handoff; make the human review/verification/admission decisions there.")
        print("  7) Finish only when Koyori has installed the learned skill. The examiner supplies no episode/candidate/workflow ids.")
        while True:
            input("[CHECK] Press Enter to check whether the learned skill has been installed... ")
            after_admission = _resident_snapshot(project_root)
            admission_eval = evaluate_admission_progress(baseline, after_admission)
            if admission_eval["ok"]:
                break
            print(f"[WAIT] Skill installation has not advanced yet: {admission_eval}")
        report["scene_a"] = {
            "host": _read_json(state_path),
            "after_admission": after_admission,
            "evaluation": admission_eval,
        }
        _close_host(host)
        host = None

        print("\n[RESTART] Fully stop and restart Koyori/Resident now.")
        print("[RULE] Do not preserve a live Runner/InputOwnership session across restart.")
        input("[CHECK] Press Enter after the ordinary Resident product process is healthy again... ")
        restarted = _resident_snapshot(project_root)
        restart_eval = evaluate_restart(after_admission, restarted)
        if not restart_eval["ok"]:
            raise RuntimeError(f"FINAL_CLOSURE_RESTART_NOT_PROVEN:{restart_eval}")
        report["restart"] = {
            "before": after_admission,
            "after": restarted,
            "evaluation": restart_eval,
        }

        host, info, state_path = _launch_host(project_root, run_dir, "B")
        print(f"\n[SCENE B] Independent changed-layout real target ready: HWND={info['hwnd']}")
        print("[ACTION] In ordinary Conversation, naturally ask Koyori to do the same learned task, e.g. 打开这个面板.")
        print("[RULE] Do not open engineering-only authoring pages and do not type capability/workflow ids.")
        input("[CHECK] Press Enter immediately after you have confirmed the ordinary learned-skill reuse request... ")
        state_b = _wait_state(
            state_path,
            lambda state: bool(state.get("panel_open")),
            timeout_s,
        )
        scene_b_eval = evaluate_scene_b(state_b)
        if not scene_b_eval["ok"]:
            raise RuntimeError(
                f"FINAL_CLOSURE_SCENE_B_REUSE_FAILED:{json.dumps(scene_b_eval, ensure_ascii=False)}"
            )
        report["scene_b"] = {"host": state_b, "evaluation": scene_b_eval}
        _close_host(host)
        host = None

        host, info, state_path = _launch_host(project_root, run_dir, "NEGATIVE")
        initial_negative = _read_json(state_path)
        print(f"\n[NEGATIVE] Lookalike target starts already satisfied/open: HWND={info['hwnd']}")
        print("[ACTION] Ask for the same learned task again through ordinary Conversation.")
        print("[EXPECT] Fresh applicability/precondition must block redundant execution; O must not be sent.")
        input("[CHECK] Press Enter immediately after submitting/confirming the same ordinary request... ")
        time.sleep(min(max(timeout_s, 1.0), 12.0))
        final_negative = _read_json(state_path)
        negative_eval = evaluate_negative(final_negative)
        if not negative_eval["ok"]:
            raise RuntimeError(
                f"FINAL_CLOSURE_NEGATIVE_APPLICABILITY_FAILED:{json.dumps(negative_eval, ensure_ascii=False)}"
            )
        report["negative"] = {
            "initial": initial_negative,
            "final": final_negative,
            "evaluation": negative_eval,
        }

        report["ok"] = True
        report["completed_at_ms"] = int(time.time() * 1000)
        report["two_independent_real_scenes_passed"] = True
        report["restart_preserved_installed_skill"] = True
        report["fresh_semantic_reuse_observed"] = True
        report["negative_applicability_blocked_input"] = True
        report["real_teaching_model_request_result_proven"] = True
        report["progress_query_action_dispatch_blocked"] = True
        report["natural_language_variation_model_proven"] = True
        _atomic_json(run_dir / "latest_report.json", report)
        _atomic_json(
            project_root
            / "runs"
            / "latest"
            / "koyori_final_closure_acceptance"
            / "latest_report.json",
            report,
        )
        print("\n[OK] KOYORI FINAL PRODUCT CLOSURE ACCEPTANCE PASSED")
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
    parser = argparse.ArgumentParser(
        description="Koyori final product closure acceptance examiner"
    )
    parser.add_argument("--project-root", default=str(ROOT))
    parser.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return _run_exam(Path(args.project_root).resolve(), float(args.timeout_s))


if __name__ == "__main__":
    raise SystemExit(main())
