"""Sample canonical application runs for Stage A4 qualification."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import gc
import json
import os
from pathlib import Path
import threading
import time

from automation_studio.bounded_stage_telemetry import BoundedStageTelemetry
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest, CanonicalApplicationRunService,
)
from automation_studio.device_health_body import NvidiaSmiTelemetryProvider, SystemDeviceTelemetryProvider


EXAMPLE = Path("examples/desktop_cross_app_calculator_to_notepad.blueprint_v2.json")
EVENT_CAPACITY = 64
COMPLETED_CAPACITY = 8


def _elapsed_ms(start: float, end: float) -> float:
    return (end - start) * 1000


class AcceptanceReport:
    def __init__(self, mode: str):
        self.mode = mode
        self.timing = BoundedStageTelemetry(raw_record_limit=64, rolling_window_size=512)
        self.memory = SystemDeviceTelemetryProvider(())
        self.gpu = NvidiaSmiTelemetryProvider()
        self.samples = []
        self.runs = []
        self.failures = []

    def sample(self, label: str) -> None:
        from automation_studio.torture_suite import _handle_count

        gc.collect()
        memory = self.memory._process_memory()
        gpu = self.gpu.sample(now_ms=int(time.time() * 1000))
        used_by_process = [
            process["used_gpu_memory_mib"]
            for component in gpu["components"]
            for process in component["identity"].get("compute_processes", ())
            if process["pid"] == os.getpid() and process["used_gpu_memory_mib"] is not None
        ]
        self.samples.append({
            "label": label, "completed_runs": len(self.runs),
            "working_set_bytes": memory[0] if memory else None,
            "private_usage_bytes": memory[1] if memory and os.name == "nt" else None,
            "os_handles": _handle_count(), "python_threads": threading.active_count(),
            "gc_objects": len(gc.get_objects()),
            "process_vram_mib": sum(used_by_process) if used_by_process else None,
            "vram_status": "AVAILABLE" if used_by_process else "UNAVAILABLE",
        })

    def record(self, host, outcome, case, *, expect_ok, expected_state=None, release=True,
               expected_reason="", requires_observation=False) -> None:
        diagnostics = outcome.service_diagnostics
        cleanup = diagnostics.get("canonical_terminal_cleanup", {})
        capture = diagnostics.get("capture_backend_product", {}).get("perception", {}).get("capture", {})
        input_runtime = diagnostics.get("supervised_desktop_io", {})
        activity = diagnostics.get("player1_physical_activity", {})
        closed = {
            item["name"]: item["close_attempted"] and item["close_ok"]
            for item in cleanup.get("items", ()) if item["present"]
        }
        closed["player1_activity"] = activity.get("closed") if activity else None
        clean = host.physical_hid_input_ownership.clean
        safety = host.application_safety_snapshot()
        bounded = all([
            len(outcome.runtime_events) <= EVENT_CAPACITY,
            input_runtime.get("receipt_count", 0) <= input_runtime.get("receipt_retention_capacity", 0),
            capture.get("active_lease_count", 0) == 0,
            capture.get("retained_lease_record_count", 0) == 0,
            capture.get("frame_data_plane", {}).get("frame_queue_depth", 0) == 0,
            capture.get("bus_stats", {}).get("storage_size", 0) == 0,
        ])
        row = {
            "case": case, "run_id": outcome.run_id, "ok": outcome.receipt.ok,
            "run_state": outcome.receipt.run_state, "error": outcome.receipt.error,
            "execution_scope": outcome.receipt.execution_settings.get("execution_scope"),
            "ownership_clean": clean, "active_runs": safety["active_run_count"],
            "quarantined": safety["quarantined"], "closed": closed,
            "cleanup_complete": cleanup.get("cleanup_complete"),
            "terminal_input_release_confirmed": cleanup.get("terminal_input_release_confirmed"),
            "retention": {
                "bounded_at_terminal": bounded,
                "events_retained": len(outcome.runtime_events),
                "input_receipts_retained": input_runtime.get("receipt_count", 0),
                "input_receipts_total": input_runtime.get("receipt_lifetime_count", 0),
                "input_receipts_capacity": input_runtime.get("receipt_retention_capacity"),
                "frames_published": capture.get("published_frame_count", 0),
                "active_frame_leases": capture.get("active_lease_count"),
                "frame_bus_storage_at_terminal": capture.get("bus_stats", {}).get("storage_size"),
            },
        }
        self.runs.append(row)
        checks = {
            "outcome": outcome.receipt.ok is expect_ok,
            "state": expected_state is None or outcome.receipt.run_state == expected_state,
            "one_runner": outcome.receipt.unique_runner and not outcome.second_runner,
            "cleanup": cleanup.get("cleanup_complete") is release,
            "release": cleanup.get("terminal_input_release_confirmed") is release and clean is release,
            "resources_closed": all(value is not False for value in closed.values())
                and (not requires_observation or
                     all(closed.get(name) is True for name in ("capture", "ocr", "player1_activity"))),
            "active_and_quarantine": safety["active_run_count"] == 0 and safety["quarantined"] is not release,
            "retention": bounded,
        }
        if expected_reason:
            checks["rejection_reason"] = (
                expected_reason in str(outcome.receipt.error)
                or (outcome.result is not None and expected_reason in str(outcome.result.input_results))
                or (outcome.result is not None and expected_reason in str(outcome.result.target_unavailable_signals))
                or any(expected_reason in event.get("detail", "") for event in outcome.runtime_events)
            )
        for name, passed in checks.items():
            if not passed:
                self.failures.append({"case": case, "run_id": outcome.run_id, "check": name})

        if outcome.result is not None:
            ready = {receipt["binding_id"]: receipt["issued_at_ns"] for receipt in outcome.result.target_ready_receipts}
            committed = {}
            for receipt in outcome.result.target_consumption_receipts:
                generation = receipt.get("target_handoff_generation")
                if generation is None:
                    continue
                consumed = receipt["consumed_at_ns"]
                committed[generation] = consumed / 1_000_000_000
                issued = ready.get(receipt["binding_id"])
                if issued is not None:
                    self.timing.record(stages_ms={"ready_to_handoff_ms": (consumed - issued) / 1_000_000})
            first_capture = {}
            for result in outcome.result.recognition_results.values():
                frame = result.get("frame_manifest", {})
                generation = frame.get("metadata", {}).get("target_handoff_generation")
                stamp = frame.get("captured_at_monotonic")
                if generation is not None and stamp is not None:
                    generation = int(generation)
                    first_capture[generation] = min(float(stamp), first_capture.get(generation, float(stamp)))
            for generation, stamp in first_capture.items():
                if generation in committed:
                    self.timing.record(stages_ms={
                        "handoff_to_fresh_ocr_frame_ms": _elapsed_ms(committed[generation], stamp),
                    })

        for receipt in input_runtime.get("receipts", ()):
            metadata = receipt["input_result"].get("metadata", {})
            target = metadata.get("action_target", {}).get("metadata", {})
            captured = target.get("source_frame_captured_at_monotonic")
            admission = metadata.get("output_dispatch_final_admission", {})
            issue = metadata.get("output_dispatch_lifecycle", {}).get("issued_at_monotonic")
            if captured is not None and issue is not None and admission.get("admitted") is True:
                self.timing.record(
                    stages_ms={"capture_to_dispatch_ms": _elapsed_ms(float(captured), issue)},
                    ages_ms={"frame_age_at_final_admission_ms":
                             _elapsed_ms(float(captured), admission["issue_boundary_monotonic"])},
                )

    def summary(self) -> dict:
        samples = [sample for sample in self.samples if sample["label"] != "before_warmup"]
        cases = dict(Counter(row["case"] for row in self.runs))
        deltas = {}
        if samples:
            for key in ("working_set_bytes", "private_usage_bytes", "os_handles", "python_threads",
                        "gc_objects", "process_vram_mib"):
                values = [sample[key] for sample in samples]
                deltas[key] = ({
                    "final_minus_warmup": values[-1] - values[0],
                    "peak_minus_warmup": max(values) - values[0],
                } if all(value is not None for value in values) else None)
        return {
            "schema": "a4_stability_acceptance_v0_1",
            "mode": self.mode,
            "qualification": ("ISOLATED_SOAK_FAILED" if self.failures else
                              "ISOLATED_SOAK_PASSED" if "bounded_retention" in cases else
                              "ISOLATED_CHECKS_PASSED") if self.mode == "isolated" else "WINDOWS_LIVE_PENDING",
            "windows_live": "PENDING_OPERATOR_ACCEPTANCE",
            "passed_checks": not self.failures,
            "run_count": len(self.runs),
            "cases": cases,
            "completed_view_retention": COMPLETED_CAPACITY,
            "resource_samples": self.samples, "deltas_after_warmup": deltas,
            "timing": self.timing.summary(), "runs": self.runs, "failures": self.failures,
        }


def run_live_probe(path: Path, rounds: int, report: AcceptanceReport, folder: Path) -> None:
    host = CanonicalApplicationRunService(completed_retention=COMPLETED_CAPACITY, journal_path=folder / "run_journal.sqlite3")
    report.sample("before_warmup")
    for index in range(rounds):
        request = CanonicalApplicationRunRequest(
            path, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
            event_retention=EVENT_CAPACITY, strategy_memory_commit_authorized=False,
            source_surface="a4_live_probe",
        )
        outcome = host.run(request)
        report.record(host, outcome, "windows_live_probe", expect_ok=True)
        del outcome
        report.sample("after_warmup" if index == 0 else f"round_{index + 1}")
        if report.failures:
            break
    host.close_task_journal()
    report.sample("after_host_close")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("isolated", "live-probe"), default="isolated")
    parser.add_argument("--blueprint", type=Path)
    parser.add_argument("--confirm-real-input", action="store_true")
    parser.add_argument("--rounds", type=int)
    args = parser.parse_args(argv)
    live = args.mode == "live-probe"
    if live and (os.name != "nt" or not args.confirm_real_input or not args.blueprint):
        parser.error("live-probe requires Windows, --blueprint and --confirm-real-input")
    if not live and (args.blueprint or args.confirm_real_input):
        parser.error("--blueprint and --confirm-real-input are exclusive to live-probe")
    rounds = args.rounds if args.rounds is not None else (3 if live else 48)
    if rounds < (1 if live else 40):
        parser.error("isolated qualification requires at least 40 rounds")
    folder = Path("runs") / datetime.now().strftime("a4_%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True)
    report = AcceptanceReport(args.mode)
    if live:
        run_live_probe(args.blueprint, rounds, report, folder)
    else:
        from dev_harness.a4_scenarios import run_isolated

        run_isolated(folder, rounds, report)
    path = folder / "acceptance.json"
    path.write_text(json.dumps(report.summary(), ensure_ascii=False, indent=2), encoding="utf-8")
    print(path.resolve())
    return int(bool(report.failures))


if __name__ == "__main__":
    raise SystemExit(main())
