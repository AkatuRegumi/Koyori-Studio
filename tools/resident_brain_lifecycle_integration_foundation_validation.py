from __future__ import annotations

"""V4.445.0 focused validation through the normal Resident product composition.

The validator does not construct BE/EC owners.  It launches the same
``automation_studio.resident_product_process`` product entry, supplying only a
trusted temporary Brain provider registry/config and the existing read-only
Resident observation Blueprint.  The product process itself must materialize,
start, advance and stop the replaceable Brain lifecycle.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.app_version import APP_VERSION
from automation_studio.resident_product_process import RESIDENT_STATUS_FILENAME


RUN_ROOT = ROOT / "runs" / "latest" / "v445_resident_brain_lifecycle_integration_foundation" / "real"
STATE_DIR = RUN_ROOT / "resident_state"
REPORT_PATH = RUN_ROOT / "v445_resident_brain_lifecycle_integration_foundation_report.json"
STATUS_PATH = STATE_DIR / RESIDENT_STATUS_FILENAME
FIXTURE = ROOT / "tools" / "be2_brain_provider_worker_fixture.py"
OBSERVATION_BLUEPRINT = ROOT / "examples" / "koyori_resident_virtual_desktop_context.blueprint_v2.json"


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"JSON object required: {path}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _assert(condition: bool, code: str) -> None:
    if not condition:
        raise RuntimeError(code)


def main() -> int:
    if APP_VERSION != "V4.445.0":
        print(f"[FAIL] V445_APP_VERSION_MISMATCH:{APP_VERSION}")
        return 2
    if RUN_ROOT.exists():
        shutil.rmtree(RUN_ROOT)
    RUN_ROOT.mkdir(parents=True, exist_ok=True)

    registry_path = RUN_ROOT / "brain_provider_registry.json"
    config_path = RUN_ROOT / "resident_brain_lifecycle.json"
    _write_json(
        registry_path,
        {
            "schema": "brain_provider_registry_v0_1",
            "providers": [
                {
                    "provider_id": "fixture.resident-lifecycle",
                    "model_id": "fixture.v445",
                    "worker_argv": ["{python}", str(FIXTURE)],
                    "settings": {
                        "mode": "resident_lifecycle_observe_then_complete",
                        "summary_prefix": "V4.445 normal Resident product",
                    },
                    "network_scope": "NONE",
                    "supported_sensory_kinds": [],
                    "termination_grace_ms": 250,
                }
            ],
        },
    )
    _write_json(
        config_path,
        {
            "schema": "resident_brain_lifecycle_config_v0_1",
            "enabled": True,
            "provider_registry_path": str(registry_path),
            "provider_id": "fixture.resident-lifecycle",
            "model_id": "fixture.v445",
            "provider_timeout_ms": 10000,
            "max_turns": 4,
            "max_elapsed_ms": 60000,
            "turn_ttl_ms": 30000,
            "observation_deadline_ms": 10000,
            "goal_ref": "goal:resident-brain:embodiment-readiness",
            "goal_summary": (
                "Validate that the normal Resident product owns one replaceable Brain task, "
                "returns one fresh observation to it and invokes the next Brain turn."
            ),
        },
    )

    command = [
        sys.executable,
        "-m",
        "automation_studio.resident_product_process",
        "--state-dir",
        str(STATE_DIR),
        "--observation-mode",
        "ON_DEMAND",
        "--observation-blueprint",
        str(OBSERVATION_BLUEPRINT),
        "--brain-lifecycle-config",
        str(config_path),
        "--poll-ms",
        "50",
        "--shutdown-timeout-s",
        "5",
        "--lifetime-seconds",
        "6",
    ]
    started = time.monotonic()
    completed = subprocess.run(
        command,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    elapsed_ms = int((time.monotonic() - started) * 1000)

    report: dict[str, Any] = {
        "schema": "v445_resident_brain_lifecycle_integration_foundation_validation_v0_1",
        "app_version": APP_VERSION,
        "ok": False,
        "command": command,
        "returncode": int(completed.returncode),
        "elapsed_ms": elapsed_ms,
        "stdout_tail": completed.stdout[-8000:],
        "stderr_tail": completed.stderr[-8000:],
        "status_path": str(STATUS_PATH),
        "normal_product_entry": "automation_studio.resident_product_process",
        "validation_constructed_brain_topology": False,
        "validation_kept_brain_alive": False,
        "second_runtime_created": False,
        "second_runner_created": False,
    }

    try:
        _assert(completed.returncode == 0, f"V445_RESIDENT_PRODUCT_EXIT:{completed.returncode}")
        _assert(STATUS_PATH.exists(), "V445_RESIDENT_STATUS_MISSING")
        status = _read_json(STATUS_PATH)
        brain = status.get("resident_brain_lifecycle", {})
        _assert(isinstance(brain, dict), "V445_BRAIN_LIFECYCLE_STATUS_MISSING")
        provider = brain.get("provider", {}) if isinstance(brain.get("provider"), dict) else {}
        active_perception = brain.get("active_perception", {}) if isinstance(brain.get("active_perception"), dict) else {}
        session = brain.get("session", {}) if isinstance(brain.get("session"), dict) else {}

        _assert(status.get("process_state") == "STOPPED", "V445_RESIDENT_NOT_STOPPED")
        _assert(status.get("resident_brain_lifecycle_materialized") is True, "V445_PRODUCT_OWNER_NOT_MATERIALIZED")
        _assert(status.get("resident_brain_lifecycle_product_owned") is True, "V445_PRODUCT_OWNER_FLAG_FALSE")
        _assert(status.get("resident_brain_lifecycle_validation_owned") is False, "V445_VALIDATION_OWNS_LIFETIME")
        _assert(brain.get("enabled") is True, "V445_BRAIN_NOT_ENABLED")
        _assert(brain.get("state") == "COMPLETED", f"V445_BRAIN_NOT_COMPLETED:{brain.get('state')}:{brain.get('last_error')}")
        _assert(int(brain.get("turn_count", 0) or 0) >= 2, "V445_SECOND_BRAIN_TURN_MISSING")
        _assert(brain.get("same_be4_session_across_turns") is True, "V445_BE4_SESSION_CONTINUITY_FAILED")
        _assert(brain.get("next_brain_turn_after_observation") is True, "V445_RESULT_DID_NOT_RETURN_TO_NEXT_TURN")
        _assert(int(brain.get("observation_count", 0) or 0) == 1, "V445_OBSERVATION_COUNT_INVALID")
        _assert(session.get("status") == "COMPLETED", "V445_BE4_TASK_NOT_COMPLETED")
        _assert(int(session.get("turns_started", 0) or 0) >= 2, "V445_BE4_SECOND_TURN_NOT_STARTED")
        _assert(int(provider.get("started_count", 0) or 0) >= 2, "V445_PROVIDER_SECOND_TURN_NOT_STARTED")
        _assert(int(provider.get("active_worker_count", -1)) == 0, "V445_PROVIDER_WORKER_LEAK")
        _assert(int(active_perception.get("owner_invocation_count", 0) or 0) == 1, "V445_OBSERVATION_OWNER_COUNT_INVALID")
        _assert(brain.get("normal_resident_product_owner") is True, "V445_NORMAL_PRODUCT_OWNER_FALSE")
        _assert(brain.get("validation_owned_lifetime") is False, "V445_VALIDATION_LIFETIME_FALSE_REQUIRED")
        _assert(brain.get("runtime_plan_authority") is False, "V445_BRAIN_RUNTIMEPLAN_AUTHORITY")
        _assert(brain.get("runner_authority") is False, "V445_BRAIN_RUNNER_AUTHORITY")
        _assert(brain.get("input_authority") is False, "V445_BRAIN_INPUT_AUTHORITY")
        _assert(brain.get("tool_dispatch_authority") is False, "V445_BRAIN_TOOL_AUTHORITY")
        _assert(brain.get("memory_write_authority") is False, "V445_BRAIN_MEMORY_AUTHORITY")
        _assert(brain.get("network_authority") is False, "V445_BRAIN_NETWORK_AUTHORITY")
        _assert(brain.get("hidden_scheduler_present") is False, "V445_HIDDEN_SCHEDULER_PRESENT")
        _assert(status.get("resident_brain_lifecycle_second_runtime") is False, "V445_SECOND_RUNTIME_PRESENT")
        _assert(status.get("resident_brain_lifecycle_second_runner") is False, "V445_SECOND_RUNNER_PRESENT")

        report.update(
            {
                "ok": True,
                "primary_state_delta": (
                    "normal Resident product composition owns a bounded replaceable Brain lifecycle; "
                    "one legal EC1 observation result returns to the same BE4 task and triggers the next Brain turn"
                ),
                "resident_process_state": status.get("process_state"),
                "brain": brain,
            }
        )
        _write_json(REPORT_PATH, report)
        print(
            "[OK] V4.445.0 Resident Brain Lifecycle Integration Foundation passed: "
            f"turns={brain.get('turn_count')} observation_count={brain.get('observation_count')} "
            f"same_session={brain.get('same_be4_session_across_turns')}"
        )
        print(f"[REPORT] {REPORT_PATH.relative_to(ROOT)}")
        return 0
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        if STATUS_PATH.exists():
            try:
                report["status"] = _read_json(STATUS_PATH)
            except Exception as status_exc:
                report["status_read_error"] = f"{type(status_exc).__name__}: {status_exc}"
        _write_json(REPORT_PATH, report)
        print(f"[FAIL] {report['error']}")
        print(f"[REPORT] {REPORT_PATH.relative_to(ROOT)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
