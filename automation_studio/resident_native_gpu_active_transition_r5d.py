from __future__ import annotations

"""R5D focused Resident cruise -> native GPU active-capture product gate.

The real Windows gate deliberately uses only normal Saved Blueprint resources,
the standard compiler, CanonicalApplicationRunService, ResidentApplicationHost,
and the existing unique Runner.  It creates temporary *test* Blueprint copies
only to insert a bounded Wait node so the active-task handoff can be observed;
no test-specific runtime or product execution path is introduced.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Mapping

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_activity_profile import (
    CAPTURE_PROFILE_ACTIVE_DESKTOP,
    CAPTURE_PROFILE_ACTIVE_WINDOW,
    CAPTURE_PROFILE_CRUISE,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.native_dxgi_gpu_surface import NATIVE_DXGI_GPU_PROVIDER_ID
from automation_studio.native_gpu_observer_g5 import (
    G5_DXGI_BLUEPRINT,
    G5_TOY_TITLE,
    G5_WGC_BLUEPRINT,
)
from automation_studio.native_wgc_gpu_surface import NATIVE_WGC_GPU_PROVIDER_ID
from automation_studio.resident_application_host import (
    HOST_STATE_IDLE,
    HOST_STATE_QUARANTINED,
    ResidentApplicationHost,
)
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ACTIVE_TASK,
    OBSERVATION_MODE_LOW_FREQUENCY,
    ResidentEnvironmentContext,
)
from automation_studio.services.window_service import WindowService

R5D_SCHEMA = "resident_native_gpu_active_transition_r5d_v0_1"
R5D_CONTRACT = (
    "resident_low_frequency_cruise_yields_to_canonical_saved_blueprint_native_gpu_"
    "active_window_or_desktop_then_resumes_only_after_safe_terminal_cleanup_v0_1"
)
R5D_CRUISE_BLUEPRINT = "examples/koyori_resident_virtual_desktop_context.blueprint_v2.json"
R5D_REPORT_JSON = "resident_native_gpu_active_transition_r5d.json"
R5D_REPORT_TXT = "resident_native_gpu_active_transition_r5d.txt"


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        items = list(value)
        if all(
            isinstance(item, (list, tuple))
            and len(item) == 2
            and isinstance(item[0], str)
            for item in items
        ):
            return {str(item[0]): _thaw(item[1]) for item in items}
        return [_thaw(item) for item in items]
    return value


def _capture_details(view: Any) -> dict[str, Any]:
    summary = getattr(view, "capture_summary", None)
    details = getattr(summary, "details", ()) if summary is not None else ()
    thawed = _thaw(details)
    return dict(thawed) if isinstance(thawed, Mapping) else {}


def _activity(view: Any) -> dict[str, Any]:
    return dict(_capture_details(view).get("capture_activity", {}) or {})


def _wait_until(predicate, *, timeout_s: float, interval_s: float = 0.01) -> bool:
    deadline = time.monotonic() + max(0.01, float(timeout_s))
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(max(0.001, float(interval_s)))
    return bool(predicate())


def _write_hold_blueprint(source: Path, destination: Path, *, hold_seconds: float = 1.0) -> Path:
    payload = json.loads(source.read_text(encoding="utf-8"))
    nodes = list(payload.get("nodes", []) or [])
    edges = list(payload.get("edges", []) or [])
    if any(str(item.get("id", "")) == "r5d_hold" for item in nodes):
        raise ValueError("R5D temporary hold node identity already exists")
    success_edge = next(
        (
            item
            for item in edges
            if str(item.get("src_node", "")) == "scene"
            and str(item.get("src_port", "")) == "success"
        ),
        None,
    )
    if success_edge is None:
        raise ValueError("R5D source Blueprint has no scene success edge")
    original_dst = str(success_edge.get("dst_node", ""))
    original_dst_port = str(success_edge.get("dst_port", "exec_in") or "exec_in")
    success_edge["dst_node"] = "r5d_hold"
    success_edge["dst_port"] = "exec_in"
    nodes.append(
        {
            "id": "r5d_hold",
            "spec": "core.wait",
            "title": "R5D Active Capture Observation Hold",
            "position": {"x": 760, "y": 160},
            "params": {"seconds": float(hold_seconds)},
            "enabled": True,
            "note": "Test-only bounded hold; execution remains standard Saved Blueprint -> compiler -> unique Runner.",
            "ui": {},
        }
    )
    edges.append(
        {
            "id": "r5d_hold_to_done",
            "kind": "exec",
            "src_node": "r5d_hold",
            "src_port": "success",
            "dst_node": original_dst,
            "dst_port": original_dst_port,
            "enabled": True,
            "label": "",
            "note": "",
        }
    )
    payload["nodes"] = nodes
    payload["edges"] = edges
    meta = dict(payload.get("meta", {}) or {})
    meta["r5d_test_only_hold_seconds"] = float(hold_seconds)
    meta["r5d_product_path_unchanged"] = True
    payload["meta"] = meta
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destination


def _wait_for_toy(service: WindowService, timeout_s: float = 10.0) -> bool:
    return _wait_until(
        lambda: any(G5_TOY_TITLE in str(item.title or "") for item in service.list_windows(include_noise=True)),
        timeout_s=timeout_s,
        interval_s=0.05,
    )


def _run_one_active_profile(
    *,
    host: ResidentApplicationHost,
    blueprint: Path,
    expected_profile: str,
    expected_provider: str,
    run_id: str,
    previous_cruise_session: str,
) -> dict[str, Any]:
    submitted = host.submit(
        CanonicalApplicationRunRequest(
            project_path=blueprint,
            execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
            operator_confirmed_real_input=False,
            requested_run_id=run_id,
            skip_wait=False,
            max_steps=128,
            run_timeout_ms=20_000,
            source_surface="r5d_windows_gate",
        )
    )
    if not submitted.accepted:
        return {
            "ok": False,
            "run_id": run_id,
            "error": f"submission rejected: {submitted.reason}",
        }

    active_task_observed = _wait_until(
        lambda: host.environment_snapshot().effective_mode == OBSERVATION_MODE_ACTIVE_TASK,
        timeout_s=3.0,
    )

    materialized_activity: dict[str, Any] = {}

    def _profile_visible() -> bool:
        nonlocal materialized_activity
        view = host.snapshot(run_id)
        if view is None:
            return False
        materialized_activity = _activity(view)
        return (
            str(materialized_activity.get("profile", "")) == expected_profile
            and str(materialized_activity.get("provider_id", "")) == expected_provider
            and bool(materialized_activity.get("runtime_materialized", False))
        )

    active_profile_observed = _wait_until(_profile_visible, timeout_s=8.0)

    terminal = _wait_until(
        lambda: host.health().state in {HOST_STATE_IDLE, HOST_STATE_QUARANTINED},
        timeout_s=20.0,
    )
    health = host.health()
    view = host.snapshot(run_id)
    terminal_details = _capture_details(view) if view is not None else {}
    terminal_activity = dict(terminal_details.get("capture_activity", {}) or {})
    perception = dict(terminal_details.get("perception", {}) or {})
    binding = dict(terminal_details.get("binding", {}) or {})
    transport = dict(terminal_details.get("capture_transport", {}) or {})
    provider = dict(terminal_details.get("provider", {}) or {})

    resumed = False
    fresh_cruise_session = ""
    if health.state == HOST_STATE_IDLE:
        resumed = _wait_until(
            lambda: (
                host.environment_snapshot().effective_mode == OBSERVATION_MODE_LOW_FREQUENCY
                and bool(host.environment_snapshot().active_observation_session_id)
                and host.environment_snapshot().active_observation_session_id != previous_cruise_session
            ),
            timeout_s=5.0,
        )
        fresh_cruise_session = host.environment_snapshot().active_observation_session_id

    lease_count = int(perception.get("active_lease_count", -1) or 0)
    checks = {
        "submission_accepted": bool(submitted.accepted),
        "resident_cruise_yielded": bool(active_task_observed),
        "active_native_profile_visible": bool(active_profile_observed),
        "terminal_reached": bool(terminal),
        "host_not_quarantined": health.state != HOST_STATE_QUARANTINED,
        "terminal_profile_matches": str(terminal_activity.get("profile", "")) == expected_profile,
        "terminal_provider_matches": str(binding.get("provider_id", "")) == expected_provider,
        "fallback_forbidden": (
            terminal_details.get("fallback") is False
            and str(transport.get("fallback_policy", "none")) == "none"
        ),
        "live_leases_zero": lease_count == 0,
        "cruise_resumed_after_safe_terminal": bool(resumed),
        "fresh_cruise_session": bool(fresh_cruise_session and fresh_cruise_session != previous_cruise_session),
    }
    if expected_profile == CAPTURE_PROFILE_ACTIVE_WINDOW:
        checks["window_runtime_identity_transient"] = (
            int(provider.get("runtime_resolved_hwnd", 0) or 0) > 0
            and provider.get("saved_hwnd_used_as_permanent_identity") is False
        )

    return {
        "ok": all(checks.values()),
        "run_id": run_id,
        "checks": checks,
        "active_activity": materialized_activity,
        "terminal_activity": terminal_activity,
        "binding": binding,
        "transport": transport,
        "provider": provider,
        "perception_active_lease_count": lease_count,
        "host_state": health.state,
        "cruise_session_after": fresh_cruise_session,
    }


def run_real_windows_gate(*, output_dir: Path) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {
            "schema": R5D_SCHEMA,
            "contract": R5D_CONTRACT,
            "app_version": APP_VERSION,
            "ok": False,
            "error": "R5D real Native GPU Resident transition gate requires Windows",
        }

    root = Path.cwd()
    wgc_host = root / "native/capture_host_wgc_gpu/bin/Release/automation_capture_host_wgc_gpu.exe"
    dxgi_host = root / "native/capture_host_dxgi_gpu/bin/Release/automation_capture_host_dxgi_gpu.exe"
    if not wgc_host.is_file() or not dxgi_host.is_file():
        return {
            "schema": R5D_SCHEMA,
            "contract": R5D_CONTRACT,
            "app_version": APP_VERSION,
            "ok": False,
            "error": "Both native WGC and DXGI hosts must be built before R5D real gate",
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir = output_dir / "runtime_saved_blueprints"
    wgc_blueprint = _write_hold_blueprint(
        root / G5_WGC_BLUEPRINT,
        runtime_dir / "r5d_active_window.blueprint_v2.json",
    )
    dxgi_blueprint = _write_hold_blueprint(
        root / G5_DXGI_BLUEPRINT,
        runtime_dir / "r5d_active_desktop.blueprint_v2.json",
    )

    toy: subprocess.Popen[str] | None = None
    host: ResidentApplicationHost | None = None
    try:
        toy = subprocess.Popen(
            [sys.executable, "-m", "automation_studio.native_gpu_observer_g5", "--toy-host"],
            cwd=root,
            text=True,
        )
        window_service = WindowService()
        if not _wait_for_toy(window_service):
            raise RuntimeError("R5D G5 external toy window did not become bindable")

        context = ResidentEnvironmentContext()
        host = ResidentApplicationHost(
            application_service=CanonicalApplicationRunService(),
            environment_context=context,
        )
        host.configure_environment_observation(
            mode=OBSERVATION_MODE_LOW_FREQUENCY,
            source_blueprint_path=root / R5D_CRUISE_BLUEPRINT,
            low_frequency_interval_ms=1_000,
        )
        if not _wait_until(lambda: host.environment_snapshot().observation_count >= 1, timeout_s=8.0):
            raise RuntimeError("R5D Resident cruise did not produce its first observation")
        cruise_before = host.environment_snapshot()
        cruise_activity = dict(cruise_before.current_capture_activity or {})
        cruise_checks = {
            "mode_low_frequency": cruise_before.effective_mode == OBSERVATION_MODE_LOW_FREQUENCY,
            "profile_cruise": str(cruise_activity.get("profile", "")) == CAPTURE_PROFILE_CRUISE,
            "backend_mss_virtual_desktop": str(cruise_activity.get("provider_id", "")) == "mss_virtual_desktop",
            "thread_alive": bool(cruise_before.observation_thread_alive),
            "session_present": bool(cruise_before.active_observation_session_id),
        }

        wgc = _run_one_active_profile(
            host=host,
            blueprint=wgc_blueprint,
            expected_profile=CAPTURE_PROFILE_ACTIVE_WINDOW,
            expected_provider=NATIVE_WGC_GPU_PROVIDER_ID,
            run_id="r5d_active_window",
            previous_cruise_session=cruise_before.active_observation_session_id,
        )
        cruise_after_wgc = host.environment_snapshot().active_observation_session_id
        dxgi = _run_one_active_profile(
            host=host,
            blueprint=dxgi_blueprint,
            expected_profile=CAPTURE_PROFILE_ACTIVE_DESKTOP,
            expected_provider=NATIVE_DXGI_GPU_PROVIDER_ID,
            run_id="r5d_active_desktop",
            previous_cruise_session=cruise_after_wgc,
        )

        safety = host.health().canonical_safety
        checks = {
            "cruise": all(cruise_checks.values()),
            "active_window": bool(wgc.get("ok", False)),
            "active_desktop": bool(dxgi.get("ok", False)),
            "canonical_unique_runner": bool(safety.get("unique_runner", False)) and not bool(safety.get("second_runner", True)),
            "final_host_idle": host.health().state == HOST_STATE_IDLE,
            "final_cruise_low_frequency": host.environment_snapshot().effective_mode == OBSERVATION_MODE_LOW_FREQUENCY,
        }
        return {
            "schema": R5D_SCHEMA,
            "contract": R5D_CONTRACT,
            "app_version": APP_VERSION,
            "ok": all(checks.values()),
            "real_windows_execution_verified_here": True,
            "checks": checks,
            "cruise_checks": cruise_checks,
            "cruise_activity": cruise_activity,
            "active_window": wgc,
            "active_desktop": dxgi,
            "final_environment": host.environment_snapshot().to_dict(),
            "final_safety": dict(host.health().canonical_safety),
        }
    except Exception as exc:
        return {
            "schema": R5D_SCHEMA,
            "contract": R5D_CONTRACT,
            "app_version": APP_VERSION,
            "ok": False,
            "real_windows_execution_verified_here": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        if host is not None:
            try:
                host.shutdown()
            except Exception:
                pass
        if toy is not None:
            try:
                toy.terminate()
                toy.wait(timeout=3.0)
            except Exception:
                try:
                    toy.kill()
                except Exception:
                    pass


def _write_report(payload: Mapping[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / R5D_REPORT_JSON
    txt_path = output_dir / R5D_REPORT_TXT
    json_path.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checks = dict(payload.get("checks", {}) or {})
    lines = [
        "Automation Studio / Koyori R5D Native GPU Active Transition",
        "=" * 72,
        f"APP_VERSION: {payload.get('app_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok', False)}",
        "",
        "Checks:",
    ]
    lines.extend(f"  {'PASS' if ok else 'FAIL'}  {name}" for name, ok in checks.items())
    if payload.get("error"):
        lines.extend(["", f"Error: {payload.get('error')}"])
    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, txt_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--real-live", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--print", dest="print_report", action="store_true")
    parser.add_argument("--output-dir", default="runs/latest/r5d_native_gpu_active_transition")
    args = parser.parse_args(argv)
    if not args.real_live:
        payload = {
            "schema": R5D_SCHEMA,
            "contract": R5D_CONTRACT,
            "app_version": APP_VERSION,
            "ok": True,
            "real_windows_execution_verified_here": False,
            "detail": "Use pytest focused gate for deterministic proof or --real-live on Windows.",
        }
    else:
        payload = run_real_windows_gate(output_dir=Path(args.output_dir))
    json_path, txt_path = _write_report(payload, Path(args.output_dir))
    if args.print_report:
        print(txt_path.read_text(encoding="utf-8"), end="")
        print(f"JSON: {json_path}")
    if args.check and payload.get("ok") is not True:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
