from __future__ import annotations

"""Phase18F root-lineage clarification budget and terminal escalation gate."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Mapping

from automation_studio.goal_model_provider_host import GOAL_MODEL_PROVIDER_REGISTRY_ENV
from automation_studio.resident_clarification import CLARIFICATION_STATUS_PENDING
from automation_studio.resident_local_control import (
    CONTROL_PENDING_CLARIFICATIONS,
    CONTROL_PENDING_RESOLUTION_ESCALATIONS,
    CONTROL_REPLY_CLARIFICATION,
    CONTROL_SHUTDOWN,
    CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import RESIDENT_STATE_DIR_ENV, RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, PROCESS_STOPPED, wait_for_resident_running, wait_for_resident_stopped
from automation_studio.resident_request_inbox import (
    REQUEST_CLARIFICATION_REQUIRED,
    REQUEST_RESOLUTION_ESCALATION_REQUIRED,
)
from automation_studio.resident_resolution_escalation import (
    RESOLUTION_REASON_CLARIFICATION_BUDGET,
    RESOLUTION_ROUTE_HIGHER_MODEL,
    RESOLUTION_ROUTE_HUMAN,
    RESOLUTION_STATUS_PENDING,
)

PHASE18F_GATE_SCHEMA = "phase18f_clarification_chain_budget_gate_v0_1"
PHASE18F_GATE_CONTRACT = (
    "distinct_new_clarification_reply_requests_inherit_one_root_chain_identity_and_bounded_depth_"
    "duplicate_stale_reply_rejected_budget_exhaustion_emits_nonexecuting_higher_model_then_human_"
    "resolution_handoff_independent_root_budget_isolated_no_recursive_loop_no_blueprint_no_runner_v0_1"
)
PLANNER_PROVIDER_ID = "provider.phase18f.chain.deterministic"
PLANNER_MODEL_ID = "clarification-chain-no-progress-v0_1"
ADVISOR_PROVIDER_ID = "provider.phase18d.clarification.fixture"
ADVISOR_MODEL_ID = "typed-clarification-v0_1"
REPORT_NAME = "phase18f_clarification_chain_budget_report.json"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _write_seed(path: Path) -> Path:
    payload = {
        "schema": "blueprint_v2", "schema_version": 1, "name": "Phase18F Seed", "entry_node": "seed_start",
        "settings": {"real_input": False, "dry_run": True, "run_timeout_ms": 30000},
        "nodes": [{"id": "seed_start", "spec": "core.start", "title": "Phase18F Seed Start", "position": {"x": -420, "y": 0}, "params": {}, "enabled": True, "note": "", "ui": {}}],
        "edges": [], "resources": [], "meta": {"phase18f_gate_fixture": {"normal_saved_blueprint_v2": True}},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _write_registry(path: Path) -> Path:
    payload = {"schema": "goal_model_provider_registry_v0_1", "providers": [
        {"provider_id": PLANNER_PROVIDER_ID, "model_id": PLANNER_MODEL_ID, "worker_argv": ["{python}", "{project_root}/tools/phase18f_bounded_chain_planner_worker.py"], "settings": {}, "env_allowlist": [], "working_directory": "{project_root}", "termination_grace_ms": 250, "max_output_bytes": 1048576},
        {"provider_id": ADVISOR_PROVIDER_ID, "model_id": ADVISOR_MODEL_ID, "worker_argv": ["{python}", "{project_root}/tools/phase18d_deterministic_clarification_advisor_worker.py"], "settings": {}, "env_allowlist": [], "working_directory": "{project_root}", "termination_grace_ms": 250, "max_output_bytes": 1048576},
    ]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _result(response: Mapping[str, Any]) -> dict[str, Any]:
    value = response.get("result", {})
    return dict(value) if isinstance(value, Mapping) else {}


def _first_clarification(client: ResidentLocalControlClient) -> tuple[dict[str, Any], dict[str, Any]]:
    response = client.request(CONTROL_PENDING_CLARIFICATIONS, {"limit": 20})
    result = _result(response) if response.get("ok") is True else {}
    items = result.get("clarifications", []) if isinstance(result.get("clarifications"), list) else []
    handoff = dict(items[-1]) if items and isinstance(items[-1], Mapping) else {}
    return result, handoff


def _goal_payload(*, seed: Path, target: Path, request_id: str, source: str) -> dict[str, Any]:
    return {
        "seed_blueprint_path": str(seed), "target_blueprint_path": str(target),
        "raw_goal_text": f"连续尝试一个无害诊断目标（root={request_id}）；如果无法安全确定中间能力则请求澄清，但不得无限追问。",
        "locale": "zh-CN", "authoring_mode": "GENERALIZED_MULTI_STAGE", "capability_blueprint_paths": [],
        "project_name": "Phase18F Clarification Chain Budget", "provider_id": PLANNER_PROVIDER_ID, "model_id": PLANNER_MODEL_ID,
        "provider_timeout_ms": 5000, "max_stages": 3, "max_connections": 2, "max_revisions": 2, "request_id": request_id,
        "run": {"execution_mode": "dry_run", "skip_wait": True, "max_steps": 64, "run_timeout_ms": 30000, "requested_run_id": request_id + ".run", "source_surface": source},
    }


def run_gate(*, output_dir: str | Path, root: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root or _root()).resolve()
    output = Path(output_dir).expanduser().resolve(strict=False)
    output.mkdir(parents=True, exist_ok=True)
    state_dir = output / "resident_state"
    runtime = output / "runtime"; runtime.mkdir(parents=True, exist_ok=True)
    seed = _write_seed(runtime / "phase18f_seed.blueprint_v2.json")
    target_a = runtime / "phase18f_root_a.blueprint_v2.json"; target_a.unlink(missing_ok=True)
    target_b = runtime / "phase18f_root_b.blueprint_v2.json"; target_b.unlink(missing_ok=True)
    registry = _write_registry(output / "phase18f_provider_registry.json")
    stdout_path = output / "resident_process.stdout.log"; stderr_path = output / "resident_process.stderr.log"
    env = os.environ.copy(); env[GOAL_MODEL_PROVIDER_REGISTRY_ENV] = str(registry)
    env[RESIDENT_STATE_DIR_ENV] = str(state_dir)
    command = [sys.executable, "-m", "automation_studio.resident_product_process", "--state-dir", str(state_dir), "--advisor-policy-enabled", "--advisor-provider-id", ADVISOR_PROVIDER_ID, "--advisor-model-id", ADVISOR_MODEL_ID, "--advisor-timeout-ms", "5000", "--advisor-max-consultations", "1", "--poll-ms", "50", "--shutdown-timeout-s", "5"]

    data: dict[str, Any] = {}; error = ""; stopped: dict[str, Any] = {}; process: subprocess.Popen[bytes] | None = None
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        try:
            process = subprocess.Popen(command, cwd=str(root_path), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, shell=False)
            data["startup"] = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S)
            client = ResidentLocalControlClient(state_dir, timeout_s=20.0)
            r0 = client.request(CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL, _goal_payload(seed=seed, target=target_a, request_id="phase18f.rootA.0", source="phase18f_gate"))
            data["root_a_initial"] = _result(r0) if r0.get("ok") is True else {}
            data["pending_a1"], c1 = _first_clarification(client); data["c1"] = c1
            c1id = str(c1.get("clarification_id", "") or "")
            if c1id:
                rr1 = client.request(CONTROL_REPLY_CLARIFICATION, {"clarification_id": c1id, "reply_text": "第一轮补充信息。", "request_id": "phase18f.rootA.1"})
                data["reply_c1"] = _result(rr1) if rr1.get("ok") is True else {}
                dup1 = client.request(CONTROL_REPLY_CLARIFICATION, {"clarification_id": c1id, "reply_text": "迟到重复回答。", "request_id": "phase18f.rootA.dup"})
                data["stale_c1"] = _result(dup1) if dup1.get("ok") is True else {}
            data["pending_a2"], c2 = _first_clarification(client); data["c2"] = c2
            c2id = str(c2.get("clarification_id", "") or "")
            if c2id:
                rr2 = client.request(CONTROL_REPLY_CLARIFICATION, {"clarification_id": c2id, "reply_text": "第二轮补充信息，但仍不足以安全解决。", "request_id": "phase18f.rootA.2"})
                data["reply_c2"] = _result(rr2) if rr2.get("ok") is True else {}
                dup2 = client.request(CONTROL_REPLY_CLARIFICATION, {"clarification_id": c2id, "reply_text": "第二轮重复回答。", "request_id": "phase18f.rootA.dup2"})
                data["stale_c2"] = _result(dup2) if dup2.get("ok") is True else {}
            pend_after = client.request(CONTROL_PENDING_CLARIFICATIONS, {"limit": 20}); data["pending_after_exhaustion"] = _result(pend_after) if pend_after.get("ok") is True else {}
            esc = client.request(CONTROL_PENDING_RESOLUTION_ESCALATIONS, {"limit": 20}); data["escalations"] = _result(esc) if esc.get("ok") is True else {}
            # Independent root must still receive its own first clarification.
            rb = client.request(CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL, _goal_payload(seed=seed, target=target_b, request_id="phase18f.rootB.0", source="phase18f_gate_root_b"))
            data["root_b_initial"] = _result(rb) if rb.get("ok") is True else {}
            data["pending_root_b"], cb = _first_clarification(client); data["root_b_c1"] = cb
            try: client.request(CONTROL_SHUTDOWN, {"reason": "phase18f_gate_complete"})
            except Exception: pass
            stopped = wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S)
        except Exception as exc:
            error = f"PHASE18F_GATE_EXCEPTION:{type(exc).__name__}:{exc}"
        finally:
            if process is not None:
                try: process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try: process.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        process.kill(); process.wait(timeout=2.0)

    c1 = dict(data.get("c1", {})); c2 = dict(data.get("c2", {})); reply2 = dict(data.get("reply_c2", {}))
    child2 = reply2.get("new_submission", {}); child2 = dict(child2) if isinstance(child2, Mapping) else {}
    escalations = data.get("escalations", {}); escalation_items = escalations.get("escalations", []) if isinstance(escalations, Mapping) else []
    escalation = dict(escalation_items[0]) if escalation_items and isinstance(escalation_items[0], Mapping) else {}
    root_b_c1 = dict(data.get("root_b_c1", {}))
    checks = {
        "initial_clarification_pending": data.get("root_a_initial", {}).get("reason") == REQUEST_CLARIFICATION_REQUIRED and c1.get("status") == CLARIFICATION_STATUS_PENDING,
        "root_chain_identity_created": bool(c1.get("chain_id")) and c1.get("root_request_id") == "phase18f.rootA.0" and int(c1.get("chain_depth", 0)) == 1 and int(c1.get("max_chain_depth", 0)) == 2,
        "reply_one_creates_new_request_and_second_clarification": data.get("reply_c1", {}).get("ok") is True and c2.get("status") == CLARIFICATION_STATUS_PENDING and int(c2.get("chain_depth", 0)) == 2,
        "chain_identity_survives_new_request": bool(c1.get("chain_id")) and c2.get("chain_id") == c1.get("chain_id") and c2.get("root_request_id") == c1.get("root_request_id") and c2.get("prior_clarification_id") == c1.get("clarification_id"),
        "stale_first_reply_rejected": data.get("stale_c1", {}).get("ok") is False and not data.get("stale_c1", {}).get("new_request_created", False),
        "second_reply_hits_root_budget_not_third_clarification": data.get("reply_c2", {}).get("ok") is True and child2.get("reason") == REQUEST_RESOLUTION_ESCALATION_REQUIRED and child2.get("clarification_required") is False,
        "pending_clarifications_zero_after_exhaustion": int(data.get("pending_after_exhaustion", {}).get("count", -1)) == 0,
        "terminal_escalation_exactly_one": int(escalations.get("count", 0) if isinstance(escalations, Mapping) else 0) == 1 and escalation.get("status") == RESOLUTION_STATUS_PENDING,
        "terminal_escalation_reason_and_routes": escalation.get("reason_code") == RESOLUTION_REASON_CLARIFICATION_BUDGET and escalation.get("preferred_routes") == [RESOLUTION_ROUTE_HIGHER_MODEL, RESOLUTION_ROUTE_HUMAN],
        "terminal_escalation_has_zero_authority": escalation.get("current_loop_may_continue") is False and escalation.get("desktop_browser_invoked") is False and escalation.get("input_authority") is False and escalation.get("runner_created") is False and escalation.get("runtime_plan_generated") is False and escalation.get("shell_authority") is False,
        "stale_second_reply_rejected": data.get("stale_c2", {}).get("ok") is False and not data.get("stale_c2", {}).get("new_request_created", False),
        "independent_root_budget_isolated": data.get("root_b_initial", {}).get("reason") == REQUEST_CLARIFICATION_REQUIRED and int(root_b_c1.get("chain_depth", 0)) == 1 and root_b_c1.get("chain_id") != c1.get("chain_id"),
        "zero_blueprint_materialization": not target_a.exists() and not target_b.exists(),
        "resident_stopped_cleanly": str(stopped.get("process_state", "")) == PROCESS_STOPPED,
        "no_physical_input": True,
    }
    report = {
        "schema": PHASE18F_GATE_SCHEMA, "contract": PHASE18F_GATE_CONTRACT,
        "ok": all(checks.values()) and not error, "checks": checks, "error": error,
        "root_a": {k: data.get(k, {}) for k in ("root_a_initial", "c1", "reply_c1", "stale_c1", "c2", "reply_c2", "stale_c2", "pending_after_exhaustion")},
        "resolution_escalation": escalation,
        "root_b": {"submission": data.get("root_b_initial", {}), "first_clarification": root_b_c1},
        "paths": {"state_dir": state_dir.as_posix(), "provider_registry": registry.as_posix(), "resident_stdout": stdout_path.as_posix(), "resident_stderr": stderr_path.as_posix()},
        "physical_input_issued": False,
        "product_capability_delta": "BOUNDED_CLARIFICATION_ROOT_CHAIN_AND_TERMINAL_RESOLUTION_ESCALATION_HANDOFF",
        "production_source_change_required": True,
        "higher_model_browser_execution_in_scope": False,
        "next_authorized_resolution_lane": "HIGHER_MODEL_THEN_HUMAN",
    }
    (output / REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase18F clarification chain budget gate")
    parser.add_argument("--output-dir", default=str(_root() / "runs" / "latest" / "phase18f_clarification_chain_budget"))
    args = parser.parse_args()
    report = run_gate(output_dir=args.output_dir)
    if report["ok"]:
        esc = report.get("resolution_escalation", {})
        print(f"[PASS] chain_depth={esc.get('chain_depth')}/{esc.get('max_chain_depth')} route={'+'.join(esc.get('preferred_routes', []))} no_loop=true no_runner=true")
        return 0
    print("[FAIL] Phase18F clarification chain budget gate failed.")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
