from __future__ import annotations

"""Phase18G bounded higher-model resolution + human fallback product gate."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Mapping

from automation_studio.goal_model_provider_host import GOAL_MODEL_PROVIDER_REGISTRY_ENV
from automation_studio.resident_clarification import CLARIFICATION_STATUS_PENDING
from automation_studio.resident_local_control import (
    CONTROL_HEALTH,
    CONTROL_PENDING_CLARIFICATIONS,
    CONTROL_PENDING_RESOLUTION_ESCALATIONS,
    CONTROL_REPLY_CLARIFICATION,
    CONTROL_REQUEST_SNAPSHOT,
    CONTROL_RUN_SNAPSHOT,
    CONTROL_SHUTDOWN,
    CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import RESIDENT_STATE_DIR_ENV, RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, PROCESS_STOPPED, wait_for_resident_running, wait_for_resident_stopped
from automation_studio.resident_request_inbox import REQUEST_CLARIFICATION_REQUIRED, REQUEST_RUN_ACCEPTED
from automation_studio.resident_resolution_escalation import (
    RESOLUTION_STATUS_HIGHER_MODEL_NEW_REQUEST,
    RESOLUTION_STATUS_HUMAN_REQUIRED,
)

PHASE18G_GATE_SCHEMA = "phase18g_higher_model_resolution_gate_v0_1"
PHASE18G_GATE_CONTRACT = (
    "clarification_root_budget_terminal_escalation_to_exactly_one_process_policy_higher_model_"
    "advisory_attempt_then_distinct_new_resident_goal_normal_saved_blueprint_standard_compile_"
    "canonical_unique_runner_or_explicit_human_intervention_no_recursive_model_no_browser_no_input_v0_1"
)
PLANNER_PROVIDER_ID = "provider.phase18g.planner.fixture"
PLANNER_MODEL_ID = "terminal-resolution-planner-v0_1"
ADVISOR_PROVIDER_ID = "provider.phase18d.clarification.fixture"
ADVISOR_MODEL_ID = "typed-clarification-v0_1"
HIGHER_PROVIDER_ID = "provider.phase18g.higher.fixture"
HIGHER_MODEL_ID = "bounded-higher-resolution-v0_1"
REPORT_NAME = "phase18g_higher_model_resolution_report.json"
FIXTURE_PROVIDER_TIMEOUT_MS = 15000
FIXTURE_CONTROL_TIMEOUT_S = 90.0


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _write_seed(path: Path) -> Path:
    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": "Phase18G Seed",
        "entry_node": "seed_start",
        "settings": {"real_input": False, "dry_run": True, "run_timeout_ms": 30000},
        "nodes": [{"id": "seed_start", "spec": "core.start", "title": "Phase18G Seed Start", "position": {"x": -420, "y": 0}, "params": {}, "enabled": True, "note": "", "ui": {}}],
        "edges": [],
        "resources": [],
        "meta": {"phase18g_gate_fixture": {"normal_saved_blueprint_v2": True}},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _write_registry(path: Path) -> Path:
    providers = [
        {"provider_id": PLANNER_PROVIDER_ID, "model_id": PLANNER_MODEL_ID, "worker_argv": ["{python}", "{project_root}/tools/phase18g_terminal_resolution_planner_worker.py"], "settings": {}, "env_allowlist": [], "working_directory": "{project_root}", "termination_grace_ms": 250, "max_output_bytes": 1048576},
        {"provider_id": ADVISOR_PROVIDER_ID, "model_id": ADVISOR_MODEL_ID, "worker_argv": ["{python}", "{project_root}/tools/phase18d_deterministic_clarification_advisor_worker.py"], "settings": {}, "env_allowlist": [], "working_directory": "{project_root}", "termination_grace_ms": 250, "max_output_bytes": 1048576},
        {"provider_id": HIGHER_PROVIDER_ID, "model_id": HIGHER_MODEL_ID, "worker_argv": ["{python}", "{project_root}/tools/phase18g_deterministic_higher_model_worker.py"], "settings": {}, "env_allowlist": [], "working_directory": "{project_root}", "termination_grace_ms": 250, "max_output_bytes": 1048576},
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": "goal_model_provider_registry_v0_1", "providers": providers}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _result(response: Mapping[str, Any]) -> dict[str, Any]:
    value = response.get("result", {})
    return dict(value) if isinstance(value, Mapping) else {}


def _pair_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, list):
        result: dict[str, Any] = {}
        for item in value:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                result[str(item[0])] = item[1]
        return result
    return {}


def _clarification_for_chain(
    client: ResidentLocalControlClient,
    *,
    root_request_id: str,
    expected_parent_request_id: str,
    expected_chain_depth: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return only the pending clarification belonging to the expected root chain.

    Phase18G is a product gate, so a global "last pending clarification" is not a
    safe correlation rule.  The lookup remains read-only and reports enough
    evidence to diagnose a missed/foreign clarification without guessing.
    """

    response = client.request(CONTROL_PENDING_CLARIFICATIONS, {"limit": 20})
    result = _result(response) if response.get("ok") is True else {}
    items = result.get("clarifications", []) if isinstance(result.get("clarifications"), list) else []
    candidates = [dict(item) for item in items if isinstance(item, Mapping)]
    matches = [
        item
        for item in candidates
        if str(item.get("root_request_id", "") or "") == root_request_id
        and str(item.get("parent_request_id", "") or "") == expected_parent_request_id
        and int(item.get("chain_depth", 0) or 0) == int(expected_chain_depth)
        and str(item.get("status", "") or "") == CLARIFICATION_STATUS_PENDING
    ]
    diagnostic = {
        "control_ok": response.get("ok") is True,
        "pending_count": int(result.get("count", len(candidates)) or 0),
        "match_count": len(matches),
        "expected_root_request_id": root_request_id,
        "expected_parent_request_id": expected_parent_request_id,
        "expected_chain_depth": int(expected_chain_depth),
        "candidate_identities": [
            {
                "clarification_id": str(item.get("clarification_id", "") or ""),
                "root_request_id": str(item.get("root_request_id", "") or ""),
                "parent_request_id": str(item.get("parent_request_id", "") or ""),
                "chain_depth": int(item.get("chain_depth", 0) or 0),
                "status": str(item.get("status", "") or ""),
            }
            for item in candidates
        ],
    }
    return (matches[-1] if matches else {}), diagnostic


def _wait_request(client: ResidentLocalControlClient, request_id: str, *, timeout_s: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.request(CONTROL_REQUEST_SNAPSHOT, {"request_id": request_id})
        if response.get("ok") is True:
            result = _result(response)
            submission = result.get("submission", {})
            if isinstance(submission, Mapping):
                last = dict(submission)
                if last:
                    return last
        time.sleep(0.05)
    return last


def _wait_run_terminal(client: ResidentLocalControlClient, run_id: str, *, timeout_s: float = 15.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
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


def _wait_host_submission_ready(
    client: ResidentLocalControlClient,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Wait through the Resident post-terminal handoff before the next gate submit.

    Canonical terminal is intentionally earlier than Resident host readiness: the
    host keeps ``active_run_id`` until read-only observation/cognition handoff
    completes.  Phase18G chains two independent product requests, so it must wait
    for the host-owned admission boundary instead of treating run terminal as an
    admission-ready signal.
    """

    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.request(CONTROL_HEALTH, {})
        if response.get("ok") is True:
            result = _result(response)
            host = result.get("host", {})
            if isinstance(host, Mapping):
                last = dict(host)
                canonical_safety = last.get("canonical_safety", {})
                quarantined = bool(
                    canonical_safety.get("quarantined", False)
                    if isinstance(canonical_safety, Mapping)
                    else False
                )
                if (
                    str(last.get("state", "") or "") == "IDLE"
                    and last.get("accepting_submissions") is True
                    and not str(last.get("active_run_id", "") or "")
                    and not bool(last.get("run_thread_alive", False))
                    and not quarantined
                ):
                    return last
        time.sleep(0.05)
    return last


def _goal_payload(*, seed: Path, target: Path, request_id: str, force_human: bool = False) -> dict[str, Any]:
    marker = " FORCE_HUMAN" if force_human else ""
    return {
        "seed_blueprint_path": str(seed),
        "target_blueprint_path": str(target),
        "raw_goal_text": f"连续尝试一个无害诊断目标；本地澄清预算耗尽后只能尝试一次更高模型，然后必须结束。root={request_id}{marker}",
        "locale": "zh-CN",
        "authoring_mode": "GENERALIZED_MULTI_STAGE",
        "capability_blueprint_paths": [],
        "project_name": "Phase18G Higher Model Resolution",
        "provider_id": PLANNER_PROVIDER_ID,
        "model_id": PLANNER_MODEL_ID,
        "provider_timeout_ms": FIXTURE_PROVIDER_TIMEOUT_MS,
        "max_stages": 3,
        "max_connections": 2,
        "max_revisions": 2,
        "request_id": request_id,
        "run": {"execution_mode": "dry_run", "skip_wait": True, "max_steps": 64, "run_timeout_ms": 30000, "requested_run_id": request_id + ".run", "source_surface": "phase18g_gate"},
    }


def _drive_two_clarifications(client: ResidentLocalControlClient, *, seed: Path, target: Path, root_id: str, force_human: bool) -> dict[str, Any]:
    data: dict[str, Any] = {}
    root_request_id = root_id + ".0"
    first = client.request(CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL, _goal_payload(seed=seed, target=target, request_id=root_request_id, force_human=force_human))
    data["initial_control_ok"] = first.get("ok") is True
    data["initial"] = _result(first) if first.get("ok") is True else {}

    c1, c1_lookup = _clarification_for_chain(
        client,
        root_request_id=root_request_id,
        expected_parent_request_id=root_request_id,
        expected_chain_depth=1,
    )
    data["c1"] = c1
    data["c1_lookup"] = c1_lookup
    if c1.get("clarification_id"):
        r1 = client.request(CONTROL_REPLY_CLARIFICATION, {"clarification_id": c1["clarification_id"], "reply_text": "第一轮补充信息。", "request_id": root_id + ".1"})
        data["reply1_control_ok"] = r1.get("ok") is True
        data["reply1"] = _result(r1) if r1.get("ok") is True else {}
    else:
        data["reply1_control_ok"] = False
        data["reply1"] = {}

    c2, c2_lookup = _clarification_for_chain(
        client,
        root_request_id=root_request_id,
        expected_parent_request_id=root_id + ".1",
        expected_chain_depth=2,
    )
    data["c2"] = c2
    data["c2_lookup"] = c2_lookup
    if c2.get("clarification_id"):
        r2 = client.request(CONTROL_REPLY_CLARIFICATION, {"clarification_id": c2["clarification_id"], "reply_text": "第二轮补充信息；如果仍不足，请不要继续追问。", "request_id": root_id + ".2"})
        data["reply2_control_ok"] = r2.get("ok") is True
        data["reply2"] = _result(r2) if r2.get("ok") is True else {}
    else:
        data["reply2_control_ok"] = False
        data["reply2"] = {}

    reply1_submission = data.get("reply1", {}).get("new_submission", {}) if isinstance(data.get("reply1"), Mapping) else {}
    reply1_submission = dict(reply1_submission) if isinstance(reply1_submission, Mapping) else {}
    reply2_submission = data.get("reply2", {}).get("new_submission", {}) if isinstance(data.get("reply2"), Mapping) else {}
    reply2_submission = dict(reply2_submission) if isinstance(reply2_submission, Mapping) else {}
    stage_checks = {
        "initial_control_ok": data.get("initial_control_ok") is True,
        "initial_clarification_required": data.get("initial", {}).get("reason") == REQUEST_CLARIFICATION_REQUIRED,
        "c1_correlated": bool(c1.get("clarification_id")) and int(c1_lookup.get("match_count", 0)) == 1,
        "reply1_control_ok": data.get("reply1_control_ok") is True and data.get("reply1", {}).get("ok") is True,
        "reply1_next_clarification_required": reply1_submission.get("reason") == REQUEST_CLARIFICATION_REQUIRED,
        "c2_correlated": bool(c2.get("clarification_id")) and int(c2_lookup.get("match_count", 0)) == 1,
        "reply2_control_ok": data.get("reply2_control_ok") is True and data.get("reply2", {}).get("ok") is True,
        "reply2_terminal_escalation_present": bool(reply2_submission.get("resolution_escalation_handoff")),
    }
    data["stage_checks"] = stage_checks
    data["stage_ok"] = all(stage_checks.values())
    return data


def run_gate(*, output_dir: str | Path, root: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root or _root()).resolve()
    output = Path(output_dir).expanduser().resolve(strict=False)
    output.mkdir(parents=True, exist_ok=True)
    state_dir = output / "resident_state"
    runtime = output / "runtime"; runtime.mkdir(parents=True, exist_ok=True)
    seed = _write_seed(runtime / "phase18g_seed.blueprint_v2.json")
    target_resolve = runtime / "phase18g_resolved.blueprint_v2.json"; target_resolve.unlink(missing_ok=True)
    target_human = runtime / "phase18g_human.blueprint_v2.json"; target_human.unlink(missing_ok=True)
    registry = _write_registry(output / "phase18g_provider_registry.json")
    stdout_path = output / "resident_process.stdout.log"; stderr_path = output / "resident_process.stderr.log"
    env = os.environ.copy(); env[GOAL_MODEL_PROVIDER_REGISTRY_ENV] = str(registry)
    env[RESIDENT_STATE_DIR_ENV] = str(state_dir)
    command = [
        sys.executable, "-m", "automation_studio.resident_product_process",
        "--state-dir", str(state_dir),
        "--advisor-policy-enabled", "--advisor-provider-id", ADVISOR_PROVIDER_ID, "--advisor-model-id", ADVISOR_MODEL_ID, "--advisor-timeout-ms", str(FIXTURE_PROVIDER_TIMEOUT_MS), "--advisor-max-consultations", "1",
        "--higher-model-resolution-enabled", "--higher-model-provider-id", HIGHER_PROVIDER_ID, "--higher-model-model-id", HIGHER_MODEL_ID, "--higher-model-timeout-ms", str(FIXTURE_PROVIDER_TIMEOUT_MS), "--higher-model-max-attempts", "1",
        "--poll-ms", "50", "--shutdown-timeout-s", "5",
    ]

    data: dict[str, Any] = {}; error = ""; stopped: dict[str, Any] = {}; process: subprocess.Popen[bytes] | None = None
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        try:
            process = subprocess.Popen(command, cwd=str(root_path), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, shell=False)
            data["startup"] = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S)
            client = ResidentLocalControlClient(state_dir, timeout_s=FIXTURE_CONTROL_TIMEOUT_S)
            health = client.request(CONTROL_HEALTH); data["health"] = _result(health) if health.get("ok") is True else {}

            # Root A: higher model resolves -> one distinct normal request -> canonical run.
            data["resolved_chain"] = _drive_two_clarifications(client, seed=seed, target=target_resolve, root_id="phase18g.resolve", force_human=False)
            reply2 = data["resolved_chain"].get("reply2", {})
            second_submission = reply2.get("new_submission", {}) if isinstance(reply2, Mapping) else {}
            second_submission = dict(second_submission) if isinstance(second_submission, Mapping) else {}
            esc = second_submission.get("resolution_escalation_handoff", {})
            esc = dict(esc) if isinstance(esc, Mapping) else {}
            data["resolved_escalation"] = esc
            higher_request_id = str(esc.get("higher_model_new_request_id", "") or "")
            higher_submission = _wait_request(client, higher_request_id) if higher_request_id else {}
            data["higher_submission"] = higher_submission
            run_id = str(higher_submission.get("run_id", "") or "")
            data["resolved_run"] = _wait_run_terminal(client, run_id) if run_id else {}
            data["resolved_host_ready"] = _wait_host_submission_ready(client) if run_id else {}

            # Root B: the one higher-model attempt explicitly yields to human.
            # Run terminal is not yet Resident submission-ready: the host intentionally
            # keeps the prior run active through post-terminal observation/cognition.
            data["human_chain"] = _drive_two_clarifications(client, seed=seed, target=target_human, root_id="phase18g.human", force_human=True)
            human_reply2 = data["human_chain"].get("reply2", {})
            human_submission = human_reply2.get("new_submission", {}) if isinstance(human_reply2, Mapping) else {}
            human_submission = dict(human_submission) if isinstance(human_submission, Mapping) else {}
            human_esc = human_submission.get("resolution_escalation_handoff", {})
            data["human_escalation"] = dict(human_esc) if isinstance(human_esc, Mapping) else {}
            pending = client.request(CONTROL_PENDING_RESOLUTION_ESCALATIONS, {"limit": 20}); data["actionable_escalations"] = _result(pending) if pending.get("ok") is True else {}
            pending_c = client.request(CONTROL_PENDING_CLARIFICATIONS, {"limit": 20}); data["pending_clarifications"] = _result(pending_c) if pending_c.get("ok") is True else {}
            try: client.request(CONTROL_SHUTDOWN, {"reason": "phase18g_gate_complete"})
            except Exception: pass
            stopped = wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S)
        except Exception as exc:
            error = f"PHASE18G_GATE_EXCEPTION:{type(exc).__name__}:{exc}"
        finally:
            if process is not None:
                try: process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try: process.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        process.kill(); process.wait(timeout=2.0)

    resolved_esc = dict(data.get("resolved_escalation", {}))
    human_esc = dict(data.get("human_escalation", {}))
    higher_submission = dict(data.get("higher_submission", {}))
    run_snapshot = dict(data.get("resolved_run", {}))
    receipt = _pair_mapping(run_snapshot.get("receipt_summary", {}))
    policy = data.get("health", {}).get("inbox", {}).get("higher_model_resolution_policy", {}) if isinstance(data.get("health"), Mapping) else {}
    checks = {
        "resident_process_started": bool(data.get("startup")),
        "higher_model_policy_enabled": isinstance(policy, Mapping) and policy.get("enabled") is True and int(policy.get("max_attempts", 0)) == 1,
        "resolved_chain_gate_steps_complete": data.get("resolved_chain", {}).get("stage_ok") is True,
        "human_chain_gate_steps_complete": data.get("human_chain", {}).get("stage_ok") is True,
        "resolved_chain_used_exactly_two_clarifications": int(resolved_esc.get("chain_depth", 0)) == 2 and int(resolved_esc.get("max_chain_depth", 0)) == 2,
        "resolved_escalation_one_higher_model_attempt": resolved_esc.get("status") == RESOLUTION_STATUS_HIGHER_MODEL_NEW_REQUEST and int(resolved_esc.get("higher_model_attempts_used", 0)) == 1 and int(resolved_esc.get("higher_model_attempt_remaining", -1)) == 0,
        "resolved_escalation_no_recursive_model_or_desktop": resolved_esc.get("recursive_higher_model_allowed") is False and resolved_esc.get("desktop_browser_invoked") is False and resolved_esc.get("input_authority") is False,
        "distinct_new_request_created": bool(resolved_esc.get("higher_model_new_request_id")) and resolved_esc.get("higher_model_new_request_id") == higher_submission.get("request_id"),
        "new_request_normal_product_path": higher_submission.get("accepted") is True and higher_submission.get("reason") == REQUEST_RUN_ACCEPTED and higher_submission.get("authoring_completed") is True,
        "canonical_receipt_ok": receipt.get("ok") is True and receipt.get("standard_compiler") is True and receipt.get("unique_runner") is True and receipt.get("second_runner") is False,
        "resolved_run_succeeded": run_snapshot.get("lifecycle_state") == "SUCCEEDED",
        "resolved_post_terminal_host_ready": bool(
            isinstance(data.get("resolved_host_ready"), Mapping)
            and str(data.get("resolved_host_ready", {}).get("state", "") or "") == "IDLE"
            and data.get("resolved_host_ready", {}).get("accepting_submissions") is True
            and not str(data.get("resolved_host_ready", {}).get("active_run_id", "") or "")
            and not bool(data.get("resolved_host_ready", {}).get("run_thread_alive", False))
        ),
        "human_path_terminal": human_esc.get("status") == RESOLUTION_STATUS_HUMAN_REQUIRED and human_esc.get("human_intervention_required") is True and int(human_esc.get("higher_model_attempts_used", 0)) == 1,
        "human_path_created_no_blueprint_or_runner": not target_human.exists() and not human_esc.get("higher_model_new_request_id") and human_esc.get("runner_created") is False,
        "human_path_no_recursive_loop": human_esc.get("recursive_clarification_allowed") is False and human_esc.get("recursive_higher_model_allowed") is False and human_esc.get("current_loop_may_continue") is False,
        "no_pending_local_clarification_after_terminal": int(data.get("pending_clarifications", {}).get("count", -1)) == 0,
        "human_intervention_remains_actionable": any(isinstance(item, Mapping) and item.get("status") == RESOLUTION_STATUS_HUMAN_REQUIRED for item in data.get("actionable_escalations", {}).get("escalations", [])),
        "resident_stopped_cleanly": str(stopped.get("process_state", "")) == PROCESS_STOPPED,
        "no_physical_input": True,
    }
    report = {
        "schema": PHASE18G_GATE_SCHEMA,
        "contract": PHASE18G_GATE_CONTRACT,
        "ok": all(checks.values()) and not error,
        "checks": checks,
        "error": error,
        "resolved_chain": data.get("resolved_chain", {}),
        "resolved_escalation": resolved_esc,
        "higher_model_new_submission": higher_submission,
        "resolved_receipt": receipt,
        "resolved_post_terminal_host": data.get("resolved_host_ready", {}),
        "human_chain": data.get("human_chain", {}),
        "human_escalation": human_esc,
        "actionable_escalations": data.get("actionable_escalations", {}),
        "fixture_timeouts": {"provider_timeout_ms": FIXTURE_PROVIDER_TIMEOUT_MS, "control_timeout_s": FIXTURE_CONTROL_TIMEOUT_S},
        "physical_input_issued": False,
        "product_capability_delta": "ONE_BOUNDED_HIGHER_MODEL_RESOLUTION_ATTEMPT_THEN_HUMAN_FALLBACK",
        "production_source_change_required": True,
        "desktop_browser_execution_in_scope": False,
        "next_desktop_lane": "SEPARATE_SUPERVISED_GENERIC_EXTERNAL_ADVISOR_HANDOFF",
        "paths": {"state_dir": state_dir.as_posix(), "provider_registry": registry.as_posix(), "resident_stdout": stdout_path.as_posix(), "resident_stderr": stderr_path.as_posix()},
    }
    (output / REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase18G bounded higher-model resolution gate")
    parser.add_argument("--output-dir", default=str(_root() / "runs" / "latest" / "phase18g_higher_model_resolution"))
    args = parser.parse_args()
    report = run_gate(output_dir=args.output_dir)
    if report["ok"]:
        esc = report.get("resolved_escalation", {})
        human = report.get("human_escalation", {})
        print(
            "[PASS] higher_attempts=%s resolved_new_request=%s canonical=true unique_runner=true human_fallback=%s no_loop=true"
            % (esc.get("higher_model_attempts_used"), bool(esc.get("higher_model_new_request_id")), human.get("status"))
        )
        return 0
    print("[FAIL] Phase18G higher-model resolution gate failed.")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
