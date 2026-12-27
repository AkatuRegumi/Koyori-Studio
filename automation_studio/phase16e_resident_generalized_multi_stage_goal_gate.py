from __future__ import annotations

"""Phase 16E real Resident generalized multi-stage Goal product gate.

This gate proves the missing product seam after sealed Phase16A-D:

Resident typed Goal ingress
-> schema-constrained local model candidate/replanning only
-> Phase16 authoring-only preparation
-> normal Saved Blueprint v2
-> ResidentApplicationHost
-> CanonicalApplicationRunService
-> standard compiler / unique Runner
-> terminal cleanup
-> fresh low-frequency Resident cruise resume.

No model output becomes RuntimePlan state and this module introduces no Runner,
Executor, input backend, shell authority, or product-specific execution path.
"""

import argparse
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Mapping
from urllib import error as urlerror
from urllib import request as urlrequest

from automation_studio.app_version import APP_VERSION
from automation_studio.goal_model_provider_host import (
    GOAL_MODEL_PROVIDER_REGISTRY_ENV,
    create_default_bounded_goal_model_provider_host,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_application_host import (
    HOST_STATE_IDLE,
    HOST_STATE_QUARANTINED,
    ResidentApplicationHost,
)
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ACTIVE_TASK,
    OBSERVATION_MODE_LOW_FREQUENCY,
)
from automation_studio.resident_request_inbox import (
    AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
    REQUEST_RUN_ACCEPTED,
    ResidentNaturalLanguageGoalRequest,
    ResidentRequestInbox,
    ResidentRunOptions,
)

PHASE16E_GATE_SCHEMA = "phase16e_resident_generalized_multi_stage_goal_gate_v0_1"
PHASE16E_GATE_CONTRACT = (
    "resident_explicit_generalized_multi_stage_goal_schema_constrained_local_provider_candidate_only_"
    "phase16_authoring_only_preparation_normal_saved_blueprintv2_then_existing_resident_host_"
    "canonical_application_service_standard_compiler_unique_runner_terminal_cleanup_fresh_cruise_"
    "resume_no_second_runtime_no_direct_runner_no_runtimeplan_from_model_no_input_no_shell_v0_1"
)
PROVIDER_ID = "provider.ollama.local"
MODEL_ID = "qwen2.5:7b-instruct"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
CRUISE_BLUEPRINT = "examples/koyori_resident_virtual_desktop_context.blueprint_v2.json"
REPORT_JSON = "phase16e_resident_generalized_multi_stage_goal_gate.json"
REPORT_TXT = "phase16e_resident_generalized_multi_stage_goal_gate.txt"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _wait_until(predicate, *, timeout_s: float, interval_s: float = 0.02) -> bool:
    deadline = time.monotonic() + max(0.01, float(timeout_s))
    while time.monotonic() < deadline:
        try:
            if bool(predicate()):
                return True
        except Exception:
            pass
        time.sleep(max(0.001, float(interval_s)))
    try:
        return bool(predicate())
    except Exception:
        return False


def _write_minimal_seed(path: Path) -> Path:
    """Create a normal minimal Saved Blueprint fixture for authoring composition.

    The fixture contains only the standard core.start anchor.  Phase16 materializes
    the model-proposed stages into a new normal Saved Blueprint; no runtime shortcut
    or test-only node implementation is introduced.
    """

    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": "Phase 16E Resident Multi-stage Goal Seed",
        "entry_node": "seed_start",
        "settings": {
            "real_input": False,
            "dry_run": True,
            "run_timeout_ms": 30000,
        },
        "nodes": [
            {
                "id": "seed_start",
                "spec": "core.start",
                "title": "Phase 16E Seed Start",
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
            "phase16e_gate_fixture": {
                "schema": "phase16e_gate_seed_fixture_v0_1",
                "normal_saved_blueprint_v2": True,
                "runtime_plan_persisted": False,
                "runner_created": False,
            }
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _ollama_tags(*, timeout_s: float = 3.0) -> tuple[list[str], str]:
    req = urlrequest.Request(
        DEFAULT_OLLAMA_BASE_URL.rstrip("/") + "/api/tags",
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "AutomationStudio-Phase16E-Gate/1"},
    )
    try:
        with urlrequest.urlopen(req, timeout=timeout_s) as response:
            raw = response.read()
    except urlerror.HTTPError as exc:
        return [], f"OLLAMA_HTTP_ERROR:{exc.code}"
    except urlerror.URLError as exc:
        return [], f"OLLAMA_NETWORK_ERROR:{exc.reason}"
    except Exception as exc:
        return [], f"OLLAMA_TAGS_ERROR:{type(exc).__name__}:{exc}"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return [], f"OLLAMA_TAGS_JSON_INVALID:{type(exc).__name__}:{exc}"
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return [], "OLLAMA_TAGS_PAYLOAD_INVALID"
    names: list[str] = []
    for item in payload["models"]:
        if isinstance(item, dict):
            name = str(item.get("name", "") or item.get("model", "") or "").strip()
            if name:
                names.append(name)
    return names, ""


def readiness_report(*, root: Path | None = None) -> dict[str, Any]:
    root = Path(root or _root()).resolve()
    registry_path = str(os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV, "") or "").strip()
    provider_host = create_default_bounded_goal_model_provider_host(project_root=root)
    provider = provider_host.resolve(PROVIDER_ID, MODEL_ID)
    diagnostics = provider_host.diagnostics()
    models, ollama_error = _ollama_tags()
    checks = {
        "provider_registry_env_present": bool(registry_path),
        "provider_registry_not_blocked": diagnostics.get("registry_blocked") is False,
        "local_qwen_registered": provider is not None,
        "ollama_reachable": not ollama_error,
        "qwen_model_present": MODEL_ID in set(models),
        "resident_cruise_blueprint_present": (root / CRUISE_BLUEPRINT).is_file(),
        "multi_stage_worker_present": (root / "provider_workers/ollama_goal_model_worker.py").is_file(),
    }
    return {
        "schema": PHASE16E_GATE_SCHEMA,
        "contract": PHASE16E_GATE_CONTRACT,
        "app_version": APP_VERSION,
        "mode": "readiness",
        "ok": all(checks.values()),
        "checks": checks,
        "provider": {
            "provider_id": PROVIDER_ID,
            "model_id": MODEL_ID,
            "registry_path": registry_path,
            "diagnostics": diagnostics,
        },
        "ollama": {
            "base_url": DEFAULT_OLLAMA_BASE_URL,
            "error": ollama_error,
            "required_model_present": MODEL_ID in set(models),
            "model_count": len(models),
        },
    }


def _view_payload(view: Any) -> dict[str, Any]:
    if view is None:
        return {}
    to_dict = getattr(view, "to_dict", None)
    if callable(to_dict):
        try:
            result = to_dict()
            return dict(result) if isinstance(result, Mapping) else {}
        except Exception:
            return {}
    return {}


def run_real_live_gate(*, output_dir: Path, root: Path | None = None) -> dict[str, Any]:
    root = Path(root or _root()).resolve()
    output_dir = Path(output_dir).expanduser().resolve(strict=False)
    output_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir = output_dir / "runtime_saved_blueprints"
    runtime_dir.mkdir(parents=True, exist_ok=True)

    seed_path = _write_minimal_seed(runtime_dir / "phase16e_seed.blueprint_v2.json")
    target_path = runtime_dir / "phase16e_resident_multi_stage.blueprint_v2.json"
    try:
        if target_path.exists():
            target_path.unlink()
    except OSError:
        pass

    provider_host = create_default_bounded_goal_model_provider_host(project_root=root)
    host = ResidentApplicationHost()
    inbox = ResidentRequestInbox(
        host,
        registry=default_registry(),
        provider_host=provider_host,
        project_root=root,
    )
    run_id = "phase16e_resident_multi_stage_live"
    request_id = "phase16e.request.live"
    active_task_observed = False
    cruise_before: dict[str, Any] = {}
    cruise_after: dict[str, Any] = {}
    submission_payload: dict[str, Any] = {}
    try:
        host.configure_environment_observation(
            mode=OBSERVATION_MODE_LOW_FREQUENCY,
            source_blueprint_path=root / CRUISE_BLUEPRINT,
            low_frequency_interval_ms=1000,
        )
        first_cruise = _wait_until(
            lambda: host.environment_snapshot().observation_count >= 1,
            timeout_s=8.0,
        )
        before = host.environment_snapshot()
        cruise_before = before.to_dict()
        before_session = before.active_observation_session_id
        before_generation = before.observation_generation
        before_activity = dict(before.current_capture_activity or {})

        # Explicitly ask for a known three-stage composition. core.wait's normal
        # default is one second, which makes the Resident ACTIVE_TASK handoff
        # observable without any test-specific runtime implementation.
        request = ResidentNaturalLanguageGoalRequest(
            seed_blueprint_path=seed_path,
            target_blueprint_path=target_path,
            raw_goal_text=(
                "请把目标拆成三个顺序阶段，只使用现有能力：第一阶段使用 core.log，"
                "第二阶段使用 core.wait，第三阶段使用 core.log。"
                "使用每个阶段已经发布的 success 到下一个阶段 exec_in 的执行连接。"
                "不要创建新能力，也不要执行任何工具、输入或 Shell。"
            ),
            locale="zh-CN",
            authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
            capability_blueprint_paths=(),
            required_stage_capability_ids=("core.log", "core.wait", "core.log"),
            project_name="Phase 16E Resident Generalized Multi-stage Goal Live Gate",
            provider_id=PROVIDER_ID,
            model_id=MODEL_ID,
            provider_timeout_ms=90_000,
            max_stages=3,
            max_connections=2,
            max_revisions=2,
            request_id=request_id,
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=False,
                max_steps=32,
                run_timeout_ms=30_000,
                requested_run_id=run_id,
                source_surface="phase16e_resident_generalized_multi_stage_goal_gate",
            ),
        )
        submission = inbox.submit(request)
        submission_payload = submission.to_dict()

        if submission.accepted:
            active_task_observed = _wait_until(
                lambda: host.environment_snapshot().effective_mode == OBSERVATION_MODE_ACTIVE_TASK,
                timeout_s=3.0,
                interval_s=0.01,
            )

        terminal = _wait_until(
            lambda: host.health().state in {HOST_STATE_IDLE, HOST_STATE_QUARANTINED}
            and not host.health().run_thread_alive,
            timeout_s=40.0,
        )
        health = host.health()
        view = host.snapshot(run_id)
        view_payload = _view_payload(view)

        fresh_cruise_resumed = False
        if health.state == HOST_STATE_IDLE:
            fresh_cruise_resumed = _wait_until(
                lambda: (
                    host.environment_snapshot().effective_mode == OBSERVATION_MODE_LOW_FREQUENCY
                    and bool(host.environment_snapshot().active_observation_session_id)
                    and host.environment_snapshot().active_observation_session_id != before_session
                    and host.environment_snapshot().observation_generation > before_generation
                ),
                timeout_s=8.0,
            )
        after = host.environment_snapshot()
        cruise_after = after.to_dict()
        after_activity = dict(after.current_capture_activity or {})

        receipt = dict(getattr(view, "receipt_summary", {}) or {}) if view is not None else {}
        compile_status = str(getattr(getattr(view, "compile_status", None), "status", ""))
        materialization_status = str(
            getattr(getattr(view, "materialization_status", None), "status", "")
        )
        runner_status = str(getattr(getattr(view, "runner_status", None), "status", ""))
        provider_diagnostics = provider_host.diagnostics()

        saved_ok = target_path.is_file()
        saved_payload: dict[str, Any] = {}
        if saved_ok:
            try:
                saved_payload = json.loads(target_path.read_text(encoding="utf-8"))
            except Exception:
                saved_payload = {}
        node_specs = [
            str(item.get("spec", ""))
            for item in saved_payload.get("nodes", [])
            if isinstance(item, dict)
        ]
        edge_kinds = [
            str(item.get("kind", ""))
            for item in saved_payload.get("edges", [])
            if isinstance(item, dict)
        ]
        saved_text = target_path.read_text(encoding="utf-8") if target_path.is_file() else ""

        checks = {
            "initial_cruise_observed": bool(first_cruise),
            "initial_cruise_low_frequency": before.effective_mode == OBSERVATION_MODE_LOW_FREQUENCY,
            "initial_cruise_profile": str(before_activity.get("profile", "")) == "CRUISE",
            "request_accepted": submission.accepted is True and submission.reason == REQUEST_RUN_ACCEPTED,
            "explicit_multi_stage_mode": submission.authoring_mode == AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
            "decomposition_performed": submission.decomposition_performed is True,
            "normal_saved_blueprint_created": bool(saved_ok),
            "expected_three_stage_capabilities_materialized": (
                node_specs.count("core.log") >= 2 and node_specs.count("core.wait") >= 1
            ),
            "normal_exec_connections_materialized": edge_kinds.count("exec") >= 3,
            "raw_goal_not_persisted": request.raw_goal_text not in saved_text,
            "resident_active_task_handoff_observed": bool(active_task_observed),
            "terminal_reached": bool(terminal),
            "host_not_quarantined": health.state != HOST_STATE_QUARANTINED,
            "compile_completed": compile_status == "completed",
            "materialization_completed": materialization_status == "completed",
            "runner_completed": runner_status == "completed",
            "canonical_standard_compiler": receipt.get("standard_compiler") is True,
            "canonical_unique_runner": receipt.get("unique_runner") is True,
            "no_second_runner": receipt.get("second_runner") is False,
            "provider_candidate_only": provider_diagnostics.get("direct_execution") is False,
            "provider_no_real_input": provider_diagnostics.get("real_input") is False,
            "provider_no_shell": provider_diagnostics.get("shell_from_model_output") is False,
            "provider_no_blueprint_mutation": provider_diagnostics.get("blueprint_mutation") is False,
            "provider_zero_residue": provider_diagnostics.get("active_worker_count") == 0,
            "fresh_cruise_resumed": bool(fresh_cruise_resumed),
            "final_cruise_low_frequency": after.effective_mode == OBSERVATION_MODE_LOW_FREQUENCY,
            "final_cruise_profile": str(after_activity.get("profile", "")) == "CRUISE",
            "final_host_idle": health.state == HOST_STATE_IDLE,
        }
        return {
            "schema": PHASE16E_GATE_SCHEMA,
            "contract": PHASE16E_GATE_CONTRACT,
            "app_version": APP_VERSION,
            "mode": "real_live",
            "ok": all(checks.values()),
            "checks": checks,
            "submission": submission_payload,
            "run_id": run_id,
            "request_id": request_id,
            "authored_blueprint_path": target_path.as_posix(),
            "authored_node_specs": node_specs,
            "authored_edge_kinds": edge_kinds,
            "product_run_view": view_payload,
            "receipt_summary": receipt,
            "provider_host": provider_diagnostics,
            "cruise_before": cruise_before,
            "cruise_after": cruise_after,
            "architecture": {
                "resident_host_owns_execution": True,
                "normal_saved_blueprint_v2": True,
                "standard_compiler_required": True,
                "unique_runner_required": True,
                "model_runtimeplan_authority": False,
                "model_direct_execution": False,
                "second_runtime": False,
            },
        }
    except Exception as exc:
        return {
            "schema": PHASE16E_GATE_SCHEMA,
            "contract": PHASE16E_GATE_CONTRACT,
            "app_version": APP_VERSION,
            "mode": "real_live",
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "submission": submission_payload,
            "provider_host": provider_host.diagnostics(),
            "cruise_before": cruise_before,
            "cruise_after": cruise_after,
        }
    finally:
        try:
            host.shutdown()
        except Exception:
            pass


def _write_report(payload: Mapping[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir = Path(output_dir).expanduser().resolve(strict=False)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / REPORT_JSON
    txt_path = output_dir / REPORT_TXT
    json_path.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checks = dict(payload.get("checks", {}) or {})
    lines = [
        "Automation Studio / Koyori Phase 16E Resident Generalized Multi-stage Goal Gate",
        "=" * 78,
        f"APP_VERSION: {payload.get('app_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"Mode: {payload.get('mode', '')}",
        f"OK: {payload.get('ok', False)}",
        "",
        "Checks:",
    ]
    lines.extend(
        f"{'PASS' if bool(value) else 'FAIL'}  {name}"
        for name, value in checks.items()
    )
    submission = payload.get("submission", {})
    if isinstance(submission, Mapping) and submission:
        reason = str(submission.get("reason", "") or "").strip()
        detail = str(submission.get("detail", "") or "").strip()
        if reason or detail:
            lines.extend(["", "Submission:"])
            if reason:
                lines.append(f"Reason: {reason}")
            if detail:
                lines.append(f"Detail: {detail}")
    if payload.get("error"):
        lines.extend(["", f"Error: {payload.get('error')}"])
    lines.extend(["", f"JSON: {json_path}"])
    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, txt_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Phase 16E Resident generalized multi-stage Goal product gate"
    )
    parser.add_argument("--check", action="store_true", help="check local provider/Ollama readiness")
    parser.add_argument("--real-live", action="store_true", help="run the real local-Qwen Resident gate")
    parser.add_argument("--print", action="store_true", dest="print_report", help="print text report")
    parser.add_argument(
        "--output-dir",
        default="runs/latest/phase16e_resident_generalized_multi_stage_goal",
        help="gate report directory",
    )
    args = parser.parse_args(argv)
    root = _root()
    output_dir = root / Path(args.output_dir)
    if args.real_live:
        payload = run_real_live_gate(output_dir=output_dir, root=root)
    else:
        payload = readiness_report(root=root)
    json_path, txt_path = _write_report(payload, output_dir)
    if args.print_report:
        sys.stdout.write(txt_path.read_text(encoding="utf-8"))
        sys.stdout.flush()
    elif args.check:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return 0 if bool(payload.get("ok", False)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
