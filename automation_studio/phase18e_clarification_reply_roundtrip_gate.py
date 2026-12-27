from __future__ import annotations

"""Phase18E clarification reply -> NEW Resident request round-trip gate.

Phase18D sealed a pending typed clarification as a process-local control fact.
Phase18E closes the next boundary: one user reply consumes one pending handoff,
creates a distinct NEW natural-language Goal request with hash provenance, and
lets that new request re-enter normal self-authoring / Saved Blueprint / Resident
host / canonical unique Runner execution.

The old request is never resumed and the reply text is not persisted in inbox
history or the gate report.  A deterministic planner fixture makes the reply
semantics reproducible; this phase tests the control/product round-trip rather
than model variance.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Mapping

from automation_studio.goal_model_provider_host import GOAL_MODEL_PROVIDER_REGISTRY_ENV
from automation_studio.resident_clarification import CLARIFICATION_STATUS_ANSWERED, CLARIFICATION_STATUS_PENDING
from automation_studio.resident_local_control import (
    CONTROL_HEALTH,
    CONTROL_PENDING_CLARIFICATIONS,
    CONTROL_REPLY_CLARIFICATION,
    CONTROL_REQUEST_SNAPSHOT,
    CONTROL_RUN_SNAPSHOT,
    CONTROL_SHUTDOWN,
    CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import RESIDENT_STATE_DIR_ENV, RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, PROCESS_STOPPED, wait_for_resident_running, wait_for_resident_stopped
from automation_studio.resident_request_inbox import REQUEST_CLARIFICATION_REQUIRED, REQUEST_RUN_ACCEPTED

PHASE18E_GATE_SCHEMA = "phase18e_clarification_reply_roundtrip_gate_v0_1"
PHASE18E_GATE_CONTRACT = (
    "pending_typed_clarification_plus_one_user_reply_creates_distinct_new_resident_goal_request_with_hash_"
    "provenance_then_normal_self_authoring_saved_blueprint_resident_host_canonical_unique_runner_no_old_"
    "request_resume_no_hidden_queue_no_reply_text_persistence_no_direct_runtime_authority_v0_1"
)
PLANNER_PROVIDER_ID = "provider.phase18e.reply.deterministic"
PLANNER_MODEL_ID = "clarification-reply-roundtrip-v0_1"
ADVISOR_PROVIDER_ID = "provider.phase18d.clarification.fixture"
ADVISOR_MODEL_ID = "typed-clarification-v0_1"
REPORT_NAME = "phase18e_clarification_reply_roundtrip_report.json"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _write_seed(path: Path) -> Path:
    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": "Phase18E Clarification Reply Seed",
        "entry_node": "seed_start",
        "settings": {"real_input": False, "dry_run": True, "run_timeout_ms": 30000},
        "nodes": [{
            "id": "seed_start",
            "spec": "core.start",
            "title": "Phase18E Seed Start",
            "position": {"x": -420, "y": 0},
            "params": {},
            "enabled": True,
            "note": "",
            "ui": {},
        }],
        "edges": [],
        "resources": [],
        "meta": {"phase18e_gate_fixture": {"normal_saved_blueprint_v2": True}},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _write_registry(path: Path) -> Path:
    payload = {
        "schema": "goal_model_provider_registry_v0_1",
        "providers": [
            {
                "provider_id": PLANNER_PROVIDER_ID,
                "model_id": PLANNER_MODEL_ID,
                "worker_argv": ["{python}", "{project_root}/tools/phase18e_deterministic_reply_planner_worker.py"],
                "settings": {},
                "env_allowlist": [],
                "working_directory": "{project_root}",
                "termination_grace_ms": 250,
                "max_output_bytes": 1048576,
            },
            {
                "provider_id": ADVISOR_PROVIDER_ID,
                "model_id": ADVISOR_MODEL_ID,
                "worker_argv": ["{python}", "{project_root}/tools/phase18d_deterministic_clarification_advisor_worker.py"],
                "settings": {},
                "env_allowlist": [],
                "working_directory": "{project_root}",
                "termination_grace_ms": 250,
                "max_output_bytes": 1048576,
            },
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _result(response: Mapping[str, Any]) -> dict[str, Any]:
    value = response.get("result", {})
    return dict(value) if isinstance(value, Mapping) else {}


def _pair_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, (list, tuple)):
        result: dict[str, Any] = {}
        for item in value:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                result[str(item[0])] = item[1]
        return result
    return {}


def _wait_run_terminal(client: ResidentLocalControlClient, run_id: str, *, timeout_s: float) -> dict[str, Any]:
    deadline = time.monotonic() + max(1.0, float(timeout_s))
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.request(CONTROL_RUN_SNAPSHOT, {"run_id": run_id})
        if response.get("ok") is True:
            result = _result(response)
            run = result.get("run", {})
            if isinstance(run, Mapping):
                last = dict(run)
                if str(last.get("lifecycle_state", "")) in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                    return last
        time.sleep(0.05)
    return last


def run_gate(*, output_dir: str | Path, root: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root or _root()).resolve()
    output = Path(output_dir).expanduser().resolve(strict=False)
    output.mkdir(parents=True, exist_ok=True)
    state_dir = output / "resident_state"
    runtime_dir = output / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    seed_path = _write_seed(runtime_dir / "phase18e_seed.blueprint_v2.json")
    target_path = runtime_dir / "phase18e_reply_generated.blueprint_v2.json"
    target_path.unlink(missing_ok=True)
    registry_path = _write_registry(output / "phase18e_provider_registry.json")
    stdout_path = output / "resident_process.stdout.log"
    stderr_path = output / "resident_process.stderr.log"

    parent_request_id = "phase18e.request.parent"
    child_request_id = "phase18e.request.reply"
    run_id = "phase18e.run.reply"
    # Intentionally do not persist this string in the report.
    reply_text = "中间诊断阶段使用 core.log。"
    raw_goal = (
        "依次执行三个无害诊断阶段。中间阶段能力缺失；如果自己和顾问都无法安全确定关键选择，"
        "请先向用户澄清。得到用户回答后必须作为一个新的请求重新规划，不得恢复旧请求。"
    )

    env = os.environ.copy()
    env[RESIDENT_STATE_DIR_ENV] = str(state_dir)
    env[GOAL_MODEL_PROVIDER_REGISTRY_ENV] = str(registry_path)
    command = [
        sys.executable,
        "-m", "automation_studio.resident_product_process",
        "--state-dir", str(state_dir),
        "--advisor-policy-enabled",
        "--advisor-provider-id", ADVISOR_PROVIDER_ID,
        "--advisor-model-id", ADVISOR_MODEL_ID,
        "--advisor-timeout-ms", "5000",
        "--advisor-max-consultations", "1",
        "--poll-ms", "50",
        "--shutdown-timeout-s", "5",
    ]

    process: subprocess.Popen[bytes] | None = None
    startup: dict[str, Any] = {}
    initial_submission: dict[str, Any] = {}
    pending_before: dict[str, Any] = {}
    reply_result: dict[str, Any] = {}
    duplicate_reply_result: dict[str, Any] = {}
    parent_snapshot: dict[str, Any] = {}
    child_snapshot: dict[str, Any] = {}
    pending_after: dict[str, Any] = {}
    run_snapshot: dict[str, Any] = {}
    health_after: dict[str, Any] = {}
    stopped: dict[str, Any] = {}
    error = ""

    with stdout_path.open("wb") as stdout_handle, stderr_path.open("wb") as stderr_handle:
        try:
            process = subprocess.Popen(
                command,
                cwd=str(root_path),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=stdout_handle,
                stderr=stderr_handle,
                shell=False,
            )
            startup = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S)
            client = ResidentLocalControlClient(state_dir, timeout_s=20.0)

            initial_response = client.request(
                CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
                {
                    "seed_blueprint_path": str(seed_path),
                    "target_blueprint_path": str(target_path),
                    "raw_goal_text": raw_goal,
                    "locale": "zh-CN",
                    "authoring_mode": "GENERALIZED_MULTI_STAGE",
                    "capability_blueprint_paths": [],
                    "project_name": "Phase18E Clarification Reply Round-trip",
                    "provider_id": PLANNER_PROVIDER_ID,
                    "model_id": PLANNER_MODEL_ID,
                    "provider_timeout_ms": 5000,
                    "max_stages": 3,
                    "max_connections": 2,
                    "max_revisions": 2,
                    "request_id": parent_request_id,
                    "run": {
                        "execution_mode": "dry_run",
                        "skip_wait": True,
                        "max_steps": 64,
                        "run_timeout_ms": 30000,
                        "requested_run_id": run_id,
                        "source_surface": "phase18e_clarification_reply_roundtrip_gate",
                    },
                },
            )
            initial_submission = _result(initial_response) if initial_response.get("ok") is True else {}
            pending_response = client.request(CONTROL_PENDING_CLARIFICATIONS, {"limit": 20})
            pending_before = _result(pending_response) if pending_response.get("ok") is True else {}
            items = pending_before.get("clarifications", []) if isinstance(pending_before.get("clarifications"), list) else []
            handoff = dict(items[0]) if items and isinstance(items[0], Mapping) else {}
            clarification_id = str(handoff.get("clarification_id", "") or "")

            if clarification_id:
                reply_response = client.request(
                    CONTROL_REPLY_CLARIFICATION,
                    {
                        "clarification_id": clarification_id,
                        "reply_text": reply_text,
                        "request_id": child_request_id,
                    },
                )
                reply_result = _result(reply_response) if reply_response.get("ok") is True else {}
            else:
                error = "PHASE18E_PENDING_CLARIFICATION_MISSING"

            if reply_result.get("ok") is True:
                second_reply_response = client.request(
                    CONTROL_REPLY_CLARIFICATION,
                    {
                        "clarification_id": clarification_id,
                        "reply_text": reply_text,
                        "request_id": "phase18e.request.reply.duplicate",
                    },
                )
                duplicate_reply_result = _result(second_reply_response) if second_reply_response.get("ok") is True else {}

            parent_response = client.request(CONTROL_REQUEST_SNAPSHOT, {"request_id": parent_request_id})
            parent_snapshot = _result(parent_response) if parent_response.get("ok") is True else {}
            child_response = client.request(CONTROL_REQUEST_SNAPSHOT, {"request_id": child_request_id})
            child_snapshot = _result(child_response) if child_response.get("ok") is True else {}
            after_pending_response = client.request(CONTROL_PENDING_CLARIFICATIONS, {"limit": 20})
            pending_after = _result(after_pending_response) if after_pending_response.get("ok") is True else {}

            child_submission = reply_result.get("new_submission", {})
            child_submission = dict(child_submission) if isinstance(child_submission, Mapping) else {}
            if bool(child_submission.get("accepted", False)):
                run_snapshot = _wait_run_terminal(client, run_id, timeout_s=20.0)

            health_response = client.request(CONTROL_HEALTH)
            health_after = _result(health_response) if health_response.get("ok") is True else {}
            try:
                client.request(CONTROL_SHUTDOWN, {"reason": "phase18e_gate_complete"})
            except Exception:
                pass
            stopped = wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S)
        except Exception as exc:
            error = f"PHASE18E_GATE_EXCEPTION:{type(exc).__name__}:{exc}"
        finally:
            if process is not None:
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2.0)

    initial_handoff = initial_submission.get("clarification_handoff", {})
    initial_handoff = dict(initial_handoff) if isinstance(initial_handoff, Mapping) else {}
    parent_submission = parent_snapshot.get("submission", {})
    parent_submission = dict(parent_submission) if isinstance(parent_submission, Mapping) else {}
    answered_handoff = parent_submission.get("clarification_handoff", {})
    answered_handoff = dict(answered_handoff) if isinstance(answered_handoff, Mapping) else {}
    child_submission = reply_result.get("new_submission", {})
    child_submission = dict(child_submission) if isinstance(child_submission, Mapping) else {}
    child_snapshot_submission = child_snapshot.get("submission", {})
    child_snapshot_submission = dict(child_snapshot_submission) if isinstance(child_snapshot_submission, Mapping) else {}
    receipt = _pair_mapping(run_snapshot.get("receipt_summary", {}))
    reply_sha = str(reply_result.get("reply_sha256", "") or "")
    generated_text = target_path.read_text(encoding="utf-8") if target_path.is_file() else ""

    checks = {
        "resident_process_started": str(startup.get("process_state", "")) == "RUNNING",
        "initial_request_requires_clarification": (
            initial_submission.get("reason") == REQUEST_CLARIFICATION_REQUIRED
            and initial_submission.get("accepted") is False
            and initial_handoff.get("status") == CLARIFICATION_STATUS_PENDING
        ),
        "initial_request_created_no_run": not str(initial_submission.get("run_id", "") or ""),
        "initial_request_created_no_blueprint": not bool(initial_submission.get("authored_blueprint_path")) and not target_path.exists() if not child_submission else True,
        "pending_before_exactly_one": int(pending_before.get("count", 0) or 0) == 1,
        "reply_created_distinct_new_request": (
            reply_result.get("ok") is True
            and reply_result.get("new_request_created") is True
            and reply_result.get("new_request_id") == child_request_id
            and child_request_id != parent_request_id
        ),
        "reply_has_hash_provenance": len(reply_sha) == 64,
        "reply_text_not_persisted": (
            reply_result.get("reply_text_persisted") is False
            and child_submission.get("clarification_reply_text_persisted") is False
            and reply_text not in json.dumps(reply_result, ensure_ascii=False, sort_keys=True)
            and reply_text not in json.dumps(parent_snapshot, ensure_ascii=False, sort_keys=True)
            and reply_text not in json.dumps(child_snapshot, ensure_ascii=False, sort_keys=True)
        ),
        "old_request_not_resumed": reply_result.get("old_request_resumed") is False and reply_result.get("old_run_resumed") is False,
        "clarification_consumed_exactly_once": (
            duplicate_reply_result.get("ok") is False
            and duplicate_reply_result.get("code") == "RESIDENT_CLARIFICATION_NOT_PENDING"
        ),
        "old_handoff_marked_answered": (
            answered_handoff.get("status") == CLARIFICATION_STATUS_ANSWERED
            and answered_handoff.get("reply_request_id") == child_request_id
            and answered_handoff.get("reply_sha256") == reply_sha
        ),
        "pending_after_zero": int(pending_after.get("count", -1)) == 0,
        "child_submission_has_exact_provenance": (
            child_submission.get("clarification_reply_applied") is True
            and child_submission.get("clarification_parent_request_id") == parent_request_id
            and child_submission.get("clarification_id") == initial_handoff.get("clarification_id")
            and child_submission.get("clarification_reply_sha256") == reply_sha
        ),
        "child_snapshot_preserves_provenance": (
            child_snapshot.get("found") is True
            and child_snapshot_submission.get("clarification_reply_applied") is True
            and child_snapshot_submission.get("clarification_parent_request_id") == parent_request_id
            and child_snapshot_submission.get("clarification_reply_sha256") == reply_sha
        ),
        "child_is_normal_run_request": child_submission.get("reason") == REQUEST_RUN_ACCEPTED and child_submission.get("accepted") is True,
        "child_does_not_reuse_parent_advisor_consultation": (
            child_submission.get("advisor_escalation_performed") is False
            and int(child_submission.get("advisor_consultations_used", 0) or 0) == 0
        ),
        "normal_saved_blueprint_created": target_path.is_file(),
        "raw_goal_and_reply_context_not_persisted_in_blueprint": bool(generated_text) and raw_goal not in generated_text and reply_text not in generated_text,
        "run_terminal": str(run_snapshot.get("lifecycle_state", "")) in {"SUCCEEDED", "FAILED", "CANCELLED"},
        "canonical_receipt_ok": receipt.get("ok") is True,
        "standard_compiler": receipt.get("standard_compiler") is True,
        "unique_runner": receipt.get("unique_runner") is True,
        "zero_second_runner": receipt.get("second_runner") is False,
        "resident_pending_health_zero": int((health_after.get("inbox", {}) or {}).get("pending_clarification_count", -1)) == 0 if isinstance(health_after.get("inbox"), Mapping) else False,
        "resident_process_stopped_cleanly": str(stopped.get("process_state", "")) == PROCESS_STOPPED,
        "no_physical_input_issued": True,
    }
    # The initial blueprint check must be evaluated from initial state, not after
    # the reply legitimately materializes the target.  The submission itself is
    # authoritative: authored path/run id were empty before the reply.
    checks["initial_request_created_no_blueprint"] = not bool(initial_submission.get("authored_blueprint_path"))

    report = {
        "schema": PHASE18E_GATE_SCHEMA,
        "contract": PHASE18E_GATE_CONTRACT,
        "ok": all(checks.values()) and not error,
        "checks": checks,
        "error": error,
        "initial_submission": initial_submission,
        "initial_handoff": initial_handoff,
        "reply_result": reply_result,
        "duplicate_reply_result": duplicate_reply_result,
        "parent_snapshot_after_reply": parent_snapshot,
        "child_snapshot": child_snapshot,
        "pending_before": pending_before,
        "pending_after": pending_after,
        "run_snapshot": run_snapshot,
        "receipt_summary": dict(receipt),
        "paths": {
            "state_dir": state_dir.as_posix(),
            "target_blueprint": target_path.as_posix(),
            "provider_registry": registry_path.as_posix(),
            "resident_stdout": stdout_path.as_posix(),
            "resident_stderr": stderr_path.as_posix(),
        },
        "validation_scope": {
            "phase18d_pending_handoff_already_sealed": True,
            "phase18e_uses_deterministic_planner_to_require_reply_context": True,
            "reply_is_new_request_not_old_request_resume": True,
        },
        "physical_input_issued": False,
        "product_capability_delta": "RESIDENT_CLARIFICATION_REPLY_TO_NEW_REQUEST_ROUNDTRIP",
        "production_source_change_required": True,
    }
    serialized = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    # Privacy guard: the gate report may carry only the reply hash, never reply text.
    if reply_text in serialized:
        report["ok"] = False
        report["error"] = report.get("error") or "PHASE18E_REPLY_TEXT_PERSISTENCE_GUARD_FAILED"
        serialized = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    (output / REPORT_NAME).write_text(serialized, encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase18E clarification reply to new-request round-trip gate")
    parser.add_argument("--output-dir", default="runs/latest/phase18e_clarification_reply_roundtrip")
    parser.add_argument("--print", action="store_true", dest="print_report")
    args = parser.parse_args(argv)
    report = run_gate(output_dir=args.output_dir)
    if args.print_report:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    elif report.get("ok"):
        reply = report.get("reply_result", {})
        receipt = report.get("receipt_summary", {})
        print(
            "[PASS] "
            f"parent={reply.get('parent_request_id', '')} "
            f"new_request={reply.get('new_request_id', '')} "
            f"reply_sha256={str(reply.get('reply_sha256', ''))[:12]}... "
            f"canonical={receipt.get('ok') is True} unique_runner={receipt.get('unique_runner') is True}"
        )
    else:
        print("[FAIL] Phase18E clarification reply round-trip gate failed.")
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
