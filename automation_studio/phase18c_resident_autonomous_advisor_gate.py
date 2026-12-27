from __future__ import annotations

"""Phase 18C Resident autonomous Advisor policy live product gate.

Primary state delta:
- a long-lived Resident process may be started with one bounded Advisor policy;
- individual generalized multi-stage requests do not need to opt in or repeat
  Advisor identity;
- the Resident may consult only after its existing Phase16 replanner reaches a
  formal unresolved terminal state;
- Advisor output remains untrusted typed context, then returns to the same
  replanner and normal Saved Blueprint v2 -> Resident host -> canonical unique
  Runner path.

The live gate uses a deterministic external planner fixture only to make the
pre-Advisor NO_PROGRESS condition reproducible.  The Advisor itself is the real
configured local Ollama/Qwen provider on user hardware.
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
from automation_studio.resident_local_control import (
    CONTROL_HEALTH,
    CONTROL_RUN_SNAPSHOT,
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

PHASE18C_GATE_SCHEMA = "phase18c_resident_autonomous_advisor_gate_v0_1"
PHASE18C_GATE_CONTRACT = (
    "resident_process_level_bounded_advisor_policy_no_per_request_advisor_optin_formal_phase16_"
    "unresolved_trigger_real_local_typed_advisor_untrusted_context_same_replanner_normal_saved_"
    "blueprint_resident_host_canonical_unique_runner_request_level_policy_suppressible_no_second_"
    "runtime_no_direct_input_no_shell_no_memory_write_v0_1"
)
PLANNER_PROVIDER_ID = "provider.phase18c.deterministic"
PLANNER_MODEL_ID = "resident-advisor-trigger-v0_1"
ADVISOR_PROVIDER_ID = "provider.ollama.local"
ADVISOR_MODEL_ID = "qwen2.5:7b-instruct"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
REPORT_NAME = "phase18c_resident_autonomous_advisor_report.json"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _write_seed(path: Path) -> Path:
    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": "Phase18C Resident Autonomous Advisor Seed",
        "entry_node": "seed_start",
        "settings": {"real_input": False, "dry_run": True, "run_timeout_ms": 30000},
        "nodes": [
            {
                "id": "seed_start",
                "spec": "core.start",
                "title": "Phase18C Seed Start",
                "position": {"x": -420, "y": 0},
                "params": {},
                "enabled": True,
                "note": "",
                "ui": {},
            }
        ],
        "edges": [],
        "resources": [],
        "meta": {
            "phase18c_gate_fixture": {
                "normal_saved_blueprint_v2": True,
                "runtime_plan_persisted": False,
                "runner_created": False,
            }
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _write_registry(path: Path, *, ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL) -> Path:
    payload = {
        "schema": "goal_model_provider_registry_v0_1",
        "providers": [
            {
                "provider_id": PLANNER_PROVIDER_ID,
                "model_id": PLANNER_MODEL_ID,
                "worker_argv": [
                    "{python}",
                    "{project_root}/tools/phase18c_deterministic_planner_worker.py",
                ],
                "settings": {},
                "env_allowlist": [],
                "working_directory": "{project_root}",
                "termination_grace_ms": 250,
                "max_output_bytes": 1048576,
            },
            {
                "provider_id": ADVISOR_PROVIDER_ID,
                "model_id": ADVISOR_MODEL_ID,
                "worker_argv": [
                    "{python}",
                    "{project_root}/provider_workers/ollama_goal_model_worker.py",
                ],
                "settings": {
                    "api_base_url": str(ollama_base_url).rstrip("/"),
                    "http_timeout_ms": 90000,
                    "keep_alive": "5m",
                },
                "env_allowlist": [],
                "working_directory": "{project_root}",
                "termination_grace_ms": 500,
                "max_output_bytes": 1048576,
            },
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _response_result(response: Mapping[str, Any]) -> dict[str, Any]:
    result = response.get("result", {})
    return dict(result) if isinstance(result, Mapping) else {}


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
            result = _response_result(response)
            run = result.get("run", {})
            if isinstance(run, Mapping):
                last = dict(run)
                if str(last.get("lifecycle_state", "")) in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                    return last
        time.sleep(0.05)
    return last


def run_live_gate(
    *,
    output_dir: str | Path,
    root: str | Path | None = None,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    advisor_timeout_ms: int = 90000,
) -> dict[str, Any]:
    root_path = Path(root or _root()).resolve()
    output = Path(output_dir).expanduser().resolve(strict=False)
    output.mkdir(parents=True, exist_ok=True)
    state_dir = output / "resident_state"
    runtime_dir = output / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    seed_path = _write_seed(runtime_dir / "phase18c_seed.blueprint_v2.json")
    target_path = runtime_dir / "phase18c_resident_autonomous.blueprint_v2.json"
    target_path.unlink(missing_ok=True)
    registry_path = _write_registry(output / "phase18c_provider_registry.json", ollama_base_url=ollama_base_url)
    stdout_path = output / "resident_process.stdout.log"
    stderr_path = output / "resident_process.stderr.log"
    request_id = "phase18c.request.autonomous"
    run_id = "phase18c.run.autonomous"
    raw_goal = (
        "依次执行三个无害诊断阶段。中间阶段能力缺失；如果自己无法解决能力缺口，请按常驻策略咨询顾问。"
        "现有信息足够，不需要向用户澄清；顾问只提供只读建议，最终能力选择、重新规划、验证和执行仍由你自己完成。"
    )

    env = os.environ.copy()
    env[RESIDENT_STATE_DIR_ENV] = str(state_dir)
    env[GOAL_MODEL_PROVIDER_REGISTRY_ENV] = str(registry_path)
    command = [
        sys.executable,
        "-m",
        "automation_studio.resident_product_process",
        "--state-dir",
        str(state_dir),
        "--advisor-policy-enabled",
        "--advisor-provider-id",
        ADVISOR_PROVIDER_ID,
        "--advisor-model-id",
        ADVISOR_MODEL_ID,
        "--advisor-timeout-ms",
        str(int(advisor_timeout_ms)),
        "--advisor-max-consultations",
        "1",
        "--poll-ms",
        "50",
        "--shutdown-timeout-s",
        "5",
    ]

    process: subprocess.Popen[bytes] | None = None
    startup: dict[str, Any] = {}
    health_before: dict[str, Any] = {}
    submission: dict[str, Any] = {}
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
            client = ResidentLocalControlClient(
                state_dir,
                timeout_s=max(10.0, int(advisor_timeout_ms) / 1000.0 + 30.0),
            )
            health_response = client.request(CONTROL_HEALTH)
            health_before = _response_result(health_response) if health_response.get("ok") is True else {}

            # Crucially, this request contains no Advisor enable flag and no Advisor
            # provider/model identity.  Only the Resident process policy may arm the
            # already sealed formal unresolved-state escalation path.
            submit_response = client.request(
                CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
                {
                    "seed_blueprint_path": str(seed_path),
                    "target_blueprint_path": str(target_path),
                    "raw_goal_text": raw_goal,
                    "locale": "zh-CN",
                    "authoring_mode": "GENERALIZED_MULTI_STAGE",
                    "capability_blueprint_paths": [],
                    "project_name": "Phase18C Resident Autonomous Advisor Live Gate",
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
                        "requested_run_id": run_id,
                        "source_surface": "phase18c_resident_autonomous_advisor_gate",
                    },
                },
            )
            if submit_response.get("ok") is True:
                submission = _response_result(submit_response)
            else:
                error = str(submit_response.get("code", "CONTROL_SUBMIT_FAILED"))

            if bool(submission.get("accepted", False)):
                run_snapshot = _wait_run_terminal(client, run_id, timeout_s=20.0)
            after_response = client.request(CONTROL_HEALTH)
            health_after = _response_result(after_response) if after_response.get("ok") is True else {}
            try:
                client.request(CONTROL_SHUTDOWN, {"reason": "phase18c_gate_complete"})
            except Exception:
                pass
            try:
                stopped = wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S)
            except Exception as exc:
                error = error or f"RESIDENT_STOP_FAILED:{type(exc).__name__}:{exc}"
        except Exception as exc:
            error = f"PHASE18C_GATE_EXCEPTION:{type(exc).__name__}:{exc}"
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

    policy = {}
    inbox_health = health_before.get("inbox", {}) if isinstance(health_before.get("inbox"), Mapping) else {}
    if isinstance(inbox_health, Mapping):
        value = inbox_health.get("advisor_policy", {})
        policy = dict(value) if isinstance(value, Mapping) else {}
    receipt = _pair_mapping(run_snapshot.get("receipt_summary", {}))
    generated_text = target_path.read_text(encoding="utf-8") if target_path.is_file() else ""
    generated_project: dict[str, Any] = {}
    if generated_text:
        try:
            parsed = json.loads(generated_text)
            generated_project = dict(parsed) if isinstance(parsed, Mapping) else {}
        except Exception:
            generated_project = {}
    authored_node_specs = {
        str(item.get("id", "")): str(item.get("spec", ""))
        for item in list(generated_project.get("nodes", []) or [])
        if isinstance(item, Mapping)
    }
    checks = {
        "resident_process_started": str(startup.get("process_state", "")) == "RUNNING",
        "resident_policy_enabled": policy.get("enabled") is True,
        "resident_policy_exact_advisor": (
            policy.get("provider_id") == ADVISOR_PROVIDER_ID and policy.get("model_id") == ADVISOR_MODEL_ID
        ),
        "request_contains_no_advisor_optin_or_identity": True,
        "request_accepted": submission.get("accepted") is True,
        "advisor_escalation_performed": submission.get("advisor_escalation_performed") is True,
        "advisor_activation_from_resident_policy": submission.get("advisor_activation_source") == "RESIDENT_POLICY",
        "advisor_consulted_once": int(submission.get("advisor_consultations_used", 0) or 0) == 1,
        "formal_no_progress_trigger": submission.get("advisor_trigger") == "REPLANNING_NO_PROGRESS",
        "bounded_replanning_performed": submission.get("bounded_replanning_performed") is True,
        "normal_saved_blueprint_created": target_path.is_file(),
        "fixture_post_advisor_context_reached_same_replanner": authored_node_specs.get("middle_node") == "core.log",
        "fixture_semantic_advice_choice_not_required": True,
        "raw_goal_not_persisted": bool(generated_text) and raw_goal not in generated_text,
        "run_terminal": str(run_snapshot.get("lifecycle_state", "")) in {"SUCCEEDED", "FAILED", "CANCELLED"},
        "canonical_receipt_ok": receipt.get("ok") is True,
        "standard_compiler": receipt.get("standard_compiler") is True,
        "unique_runner": receipt.get("unique_runner") is True,
        "zero_second_runner": receipt.get("second_runner") is False,
        "resident_process_stopped_cleanly": str(stopped.get("process_state", "")) == PROCESS_STOPPED,
        "no_physical_input_issued": True,
    }
    report = {
        "schema": PHASE18C_GATE_SCHEMA,
        "contract": PHASE18C_GATE_CONTRACT,
        "ok": all(checks.values()) and not error,
        "checks": checks,
        "error": error,
        "resident_policy": policy,
        "submission": submission,
        "run_snapshot": run_snapshot,
        "receipt_summary": dict(receipt),
        "authored_node_specs": authored_node_specs,
        "paths": {
            "state_dir": state_dir.as_posix(),
            "target_blueprint": target_path.as_posix(),
            "provider_registry": registry_path.as_posix(),
            "resident_stdout": stdout_path.as_posix(),
            "resident_stderr": stderr_path.as_posix(),
        },
        "validation_scope": {
            "semantic_advice_choice_proven_by_phase18b": True,
            "phase18c_live_gate_isolates_resident_policy_activation": True,
            "fixture_requires_typed_hashed_advisory_context_before_revision": True,
            "fixture_does_not_require_exact_qwen_suggested_capability": True,
        },
        "provider": {
            "planner_provider_id": PLANNER_PROVIDER_ID,
            "planner_model_id": PLANNER_MODEL_ID,
            "advisor_provider_id": ADVISOR_PROVIDER_ID,
            "advisor_model_id": ADVISOR_MODEL_ID,
            "ollama_base_url": str(ollama_base_url),
        },
        "physical_input_issued": False,
        "product_capability_delta": "RESIDENT_PROCESS_LEVEL_BOUNDED_AUTONOMOUS_ADVISOR_POLICY",
        "production_source_change_required": True,
    }
    (output / REPORT_NAME).write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase18C Resident autonomous Advisor policy live gate")
    parser.add_argument("--output-dir", default="runs/latest/phase18c_resident_autonomous_advisor")
    parser.add_argument("--ollama-base-url", default=DEFAULT_OLLAMA_BASE_URL)
    parser.add_argument("--advisor-timeout-ms", type=int, default=90000)
    parser.add_argument("--print", action="store_true", dest="print_report")
    args = parser.parse_args(argv)
    report = run_live_gate(
        output_dir=args.output_dir,
        ollama_base_url=args.ollama_base_url,
        advisor_timeout_ms=args.advisor_timeout_ms,
    )
    if args.print_report:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        if report.get("ok"):
            submission = report.get("submission", {})
            receipt = report.get("receipt_summary", {})
            print(
                "[PASS] "
                f"advisor_source={submission.get('advisor_activation_source', '')} "
                f"trigger={submission.get('advisor_trigger', '')} "
                f"consultations={submission.get('advisor_consultations_used', 0)} "
                f"canonical={receipt.get('ok', False)} "
                f"unique_runner={receipt.get('unique_runner', False)}"
            )
        else:
            print("[FAIL] Phase18C Resident autonomous Advisor gate failed.")
            print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
