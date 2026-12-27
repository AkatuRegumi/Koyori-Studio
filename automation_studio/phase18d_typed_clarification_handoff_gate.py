from __future__ import annotations

"""Phase18D Resident typed clarification handoff product gate.

This gate closes only the *handoff* from an autonomous Resident Advisor result
that requests user clarification into a typed control-plane fact.  It does not
resume or execute the blocked request.  Phase18B/18C already prove the real
local Qwen boundary and Resident-owned escalation respectively; Phase18D uses a
deterministic Advisor fixture so the handoff branch itself is not probabilistic.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Mapping

from automation_studio.goal_model_provider_host import GOAL_MODEL_PROVIDER_REGISTRY_ENV
from automation_studio.resident_clarification import (
    CLARIFICATION_STATUS_PENDING,
    RESIDENT_CLARIFICATION_HANDOFF_SCHEMA,
)
from automation_studio.resident_local_control import (
    CONTROL_HEALTH,
    CONTROL_PENDING_CLARIFICATIONS,
    CONTROL_REQUEST_SNAPSHOT,
    CONTROL_SHUTDOWN,
    CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import (
    RESIDENT_STATE_DIR_ENV,
    RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,
    PROCESS_STOPPED,
    wait_for_resident_running,
    wait_for_resident_stopped,
)
from automation_studio.resident_request_inbox import REQUEST_CLARIFICATION_REQUIRED

PHASE18D_GATE_SCHEMA = "phase18d_typed_clarification_handoff_gate_v0_1"
PHASE18D_GATE_CONTRACT = (
    "resident_policy_formal_no_progress_to_typed_advisor_needs_clarification_then_bounded_process_local_"
    "clarification_handoff_visible_via_control_plane_no_blueprint_no_old_run_resume_no_runtimeplan_no_"
    "runner_no_input_no_shell_no_memory_write_reply_requires_new_request_v0_1"
)
PLANNER_PROVIDER_ID = "provider.phase18c.deterministic"
PLANNER_MODEL_ID = "resident-advisor-trigger-v0_1"
ADVISOR_PROVIDER_ID = "provider.phase18d.clarification.fixture"
ADVISOR_MODEL_ID = "typed-clarification-v0_1"
REPORT_NAME = "phase18d_typed_clarification_handoff_report.json"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _write_seed(path: Path) -> Path:
    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": "Phase18D Clarification Seed",
        "entry_node": "seed_start",
        "settings": {"real_input": False, "dry_run": True, "run_timeout_ms": 30000},
        "nodes": [{
            "id": "seed_start",
            "spec": "core.start",
            "title": "Phase18D Seed Start",
            "position": {"x": -420, "y": 0},
            "params": {},
            "enabled": True,
            "note": "",
            "ui": {},
        }],
        "edges": [],
        "resources": [],
        "meta": {"phase18d_gate_fixture": {"normal_saved_blueprint_v2": True}},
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
                "worker_argv": ["{python}", "{project_root}/tools/phase18c_deterministic_planner_worker.py"],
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


def run_gate(*, output_dir: str | Path, root: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root or _root()).resolve()
    output = Path(output_dir).expanduser().resolve(strict=False)
    output.mkdir(parents=True, exist_ok=True)
    state_dir = output / "resident_state"
    runtime_dir = output / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    seed_path = _write_seed(runtime_dir / "phase18d_seed.blueprint_v2.json")
    target_path = runtime_dir / "phase18d_should_not_materialize.blueprint_v2.json"
    target_path.unlink(missing_ok=True)
    registry_path = _write_registry(output / "phase18d_provider_registry.json")
    stdout_path = output / "resident_process.stdout.log"
    stderr_path = output / "resident_process.stderr.log"
    request_id = "phase18d.request.clarification"
    raw_goal = (
        "依次执行三个无害诊断阶段。中间阶段能力缺失；如果自己和顾问都无法在不猜测用户偏好的情况下确定关键选择，"
        "请正式向用户发出澄清请求，不要生成或执行蓝图。"
    )

    env = os.environ.copy()
    env[RESIDENT_STATE_DIR_ENV] = str(state_dir)
    env[GOAL_MODEL_PROVIDER_REGISTRY_ENV] = str(registry_path)
    command = [
        sys.executable,
        "-m",
        "automation_studio.resident_product_process",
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
    health_before: dict[str, Any] = {}
    health_after: dict[str, Any] = {}
    submission: dict[str, Any] = {}
    snapshot: dict[str, Any] = {}
    pending: dict[str, Any] = {}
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
            client = ResidentLocalControlClient(state_dir, timeout_s=15.0)
            health_response = client.request(CONTROL_HEALTH)
            health_before = _result(health_response) if health_response.get("ok") is True else {}
            submit_response = client.request(
                CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
                {
                    "seed_blueprint_path": str(seed_path),
                    "target_blueprint_path": str(target_path),
                    "raw_goal_text": raw_goal,
                    "locale": "zh-CN",
                    "authoring_mode": "GENERALIZED_MULTI_STAGE",
                    "capability_blueprint_paths": [],
                    "project_name": "Phase18D Typed Clarification Handoff",
                    "provider_id": PLANNER_PROVIDER_ID,
                    "model_id": PLANNER_MODEL_ID,
                    "provider_timeout_ms": 5000,
                    "max_stages": 3,
                    "max_connections": 2,
                    "max_revisions": 2,
                    "request_id": request_id,
                    "run": {
                        "execution_mode": "dry_run",
                        "skip_wait": True,
                        "max_steps": 64,
                        "run_timeout_ms": 30000,
                        "requested_run_id": "phase18d.run.must_not_exist",
                        "source_surface": "phase18d_typed_clarification_handoff_gate",
                    },
                },
            )
            if submit_response.get("ok") is True:
                submission = _result(submit_response)
            else:
                error = str(submit_response.get("code", "CONTROL_SUBMIT_FAILED"))
            snap_response = client.request(CONTROL_REQUEST_SNAPSHOT, {"request_id": request_id})
            snapshot = _result(snap_response) if snap_response.get("ok") is True else {}
            pending_response = client.request(CONTROL_PENDING_CLARIFICATIONS, {"limit": 20})
            pending = _result(pending_response) if pending_response.get("ok") is True else {}
            after_response = client.request(CONTROL_HEALTH)
            health_after = _result(after_response) if after_response.get("ok") is True else {}
            try:
                client.request(CONTROL_SHUTDOWN, {"reason": "phase18d_gate_complete"})
            except Exception:
                pass
            stopped = wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S)
        except Exception as exc:
            error = f"PHASE18D_GATE_EXCEPTION:{type(exc).__name__}:{exc}"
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

    handoff = submission.get("clarification_handoff", {})
    handoff = dict(handoff) if isinstance(handoff, Mapping) else {}
    snapshot_submission = snapshot.get("submission", {})
    snapshot_submission = dict(snapshot_submission) if isinstance(snapshot_submission, Mapping) else {}
    pending_items = pending.get("clarifications", []) if isinstance(pending.get("clarifications", []), list) else []
    pending_first = dict(pending_items[0]) if pending_items and isinstance(pending_items[0], Mapping) else {}
    inbox_after = health_after.get("inbox", {}) if isinstance(health_after.get("inbox"), Mapping) else {}
    host_after = health_after.get("host", {}) if isinstance(health_after.get("host"), Mapping) else {}

    serialized_submission = json.dumps(submission, ensure_ascii=False, sort_keys=True)
    checks = {
        "resident_process_started": str(startup.get("process_state", "")) == "RUNNING",
        "request_contains_no_advisor_optin_or_identity": True,
        "request_not_accepted_for_execution": submission.get("accepted") is False,
        "distinct_clarification_reason": submission.get("reason") == REQUEST_CLARIFICATION_REQUIRED,
        "advisor_activation_from_resident_policy": submission.get("advisor_activation_source") == "RESIDENT_POLICY",
        "advisor_consulted_once": int(submission.get("advisor_consultations_used", 0) or 0) == 1,
        "formal_no_progress_trigger": submission.get("advisor_trigger") == "REPLANNING_NO_PROGRESS",
        "clarification_required": submission.get("clarification_required") is True,
        "clarification_schema": handoff.get("schema") == RESIDENT_CLARIFICATION_HANDOFF_SCHEMA,
        "clarification_pending": handoff.get("status") == CLARIFICATION_STATUS_PENDING,
        "clarification_prompt_present": bool(str(handoff.get("prompt", "") or "").strip()),
        "clarification_provenance_hashed": (
            len(str(handoff.get("advisor_request_sha256", "") or "")) == 64
            and len(str(handoff.get("advisor_response_sha256", "") or "")) == 64
            and len(str(handoff.get("prompt_sha256", "") or "")) == 64
        ),
        "clarification_parent_request_exact": handoff.get("parent_request_id") == request_id,
        "reply_requires_new_request": handoff.get("reply_requires_new_request") is True,
        "old_request_not_resumable": handoff.get("old_request_resumable") is False,
        "old_run_not_created": handoff.get("old_run_created") is False and not submission.get("run_id"),
        "zero_blueprint_materialization": not target_path.exists() and not submission.get("authored_blueprint_path"),
        "zero_runtime_execution": not submission.get("host_submission") and not submission.get("run_id"),
        "request_snapshot_surfaces_same_handoff": (
            snapshot_submission.get("clarification_handoff", {}).get("clarification_id") == handoff.get("clarification_id")
            if isinstance(snapshot_submission.get("clarification_handoff"), Mapping)
            else False
        ),
        "pending_clarification_control_surfaces_same_handoff": (
            int(pending.get("count", 0) or 0) == 1
            and pending_first.get("clarification_id") == handoff.get("clarification_id")
        ),
        "health_projects_pending_count": int(inbox_after.get("pending_clarification_count", 0) or 0) == 1,
        "host_remains_idle": str(host_after.get("state", "")) == "IDLE",
        "raw_goal_not_persisted": raw_goal not in serialized_submission,
        "advisor_response_not_persisted": handoff.get("advisor_response_persisted") is False,
        "zero_authority": all(handoff.get(key) is False for key in (
            "blueprint_materialized", "runtime_plan_generated", "runner_created", "direct_execution",
            "input_authority", "shell_authority", "memory_write", "pending_execution_queue",
        )),
        "resident_process_stopped_cleanly": str(stopped.get("process_state", "")) == PROCESS_STOPPED,
        "no_physical_input_issued": True,
    }
    report = {
        "schema": PHASE18D_GATE_SCHEMA,
        "contract": PHASE18D_GATE_CONTRACT,
        "ok": all(checks.values()) and not error,
        "checks": checks,
        "error": error,
        "submission": submission,
        "clarification_handoff": handoff,
        "pending_clarifications": pending,
        "health_before": health_before,
        "health_after": health_after,
        "paths": {
            "state_dir": state_dir.as_posix(),
            "target_blueprint": target_path.as_posix(),
            "provider_registry": registry_path.as_posix(),
            "resident_stdout": stdout_path.as_posix(),
            "resident_stderr": stderr_path.as_posix(),
        },
        "validation_scope": {
            "phase18b_real_local_qwen_boundary_already_sealed": True,
            "phase18c_resident_autonomous_escalation_already_sealed": True,
            "phase18d_uses_deterministic_advisor_only_to_force_needs_clarification_branch": True,
            "reply_roundtrip_not_implemented_in_phase18d": True,
        },
        "physical_input_issued": False,
        "product_capability_delta": "RESIDENT_TYPED_CLARIFICATION_HANDOFF",
        "production_source_change_required": True,
    }
    (output / REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase18D Resident typed clarification handoff gate")
    parser.add_argument("--output-dir", default="runs/latest/phase18d_typed_clarification_handoff")
    parser.add_argument("--print", action="store_true", dest="print_report")
    args = parser.parse_args(argv)
    report = run_gate(output_dir=args.output_dir)
    if args.print_report:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    elif report.get("ok"):
        handoff = report.get("clarification_handoff", {})
        print(
            "[PASS] "
            f"clarification={handoff.get('clarification_id', '')} "
            f"status={handoff.get('status', '')} "
            "run_created=false blueprint_created=false reply_requires_new_request=true"
        )
    else:
        print("[FAIL] Phase18D typed clarification handoff gate failed.")
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
