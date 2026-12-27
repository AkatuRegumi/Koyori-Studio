from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
import sys
from time import monotonic
from typing import Any, TYPE_CHECKING

from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics

from PySide6.QtCore import QObject, Signal, Slot

from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunOutcome,
    CanonicalApplicationRunTicket,
    execute_canonical_application_run,
    get_canonical_application_run_service,
)
from automation_studio.product_run_viewmodel import ProductRunViewModel
from automation_studio.run_health_summary import summarize_canonical_run

if TYPE_CHECKING:
    from automation_studio.bandit_parameter_tuning import BanditTrial


QT_VIEWMODEL_UI_MAX_HZ = 4.0
QT_VIEWMODEL_EMIT_MIN_INTERVAL_SECONDS = 1.0 / QT_VIEWMODEL_UI_MAX_HZ


@dataclass(frozen=True)
class RuntimeWorkerRequest:
    """Qt thread request for one already-reserved canonical application run.

    The Qt worker owns no RuntimePlan, Runner, RunControl, Provider or executor.
    It is only a thread carrier around the canonical application facade.
    """

    label: str
    ticket: CanonicalApplicationRunTicket
    source_run_path: str = "qt_product_run"
    cleanup_project_snapshot: str = ""
    report_output_dir: str = ""
    report_project_path: str = ""
    runtime_worker_version: str = "canonical_application_worker_v0_1"
    bandit_trial: BanditTrial | None = None
    compress_evidence: bool = False

    @property
    def run_id(self) -> str:
        return self.ticket.run_id


class RuntimePlanWorker(QObject):
    """Compatibility class name for the canonical Qt application worker.

    Historical UI code refers to ``RuntimePlanWorker``.  The class no longer
    receives or executes a RuntimePlan and never imports Runner/RunControl.
    """

    event_emitted = Signal(dict)  # Retained ABI surface; product runs emit ViewModel only.
    view_model_emitted = Signal(object)
    log_emitted = Signal(str)
    reports_ready = Signal(object)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, request: RuntimeWorkerRequest, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.request = request
        self._view_emit_lock = threading.Lock()
        self._last_view_emit_monotonic = 0.0
        self._last_view_lifecycle = ""
        self._last_view_revision = -1
        self._diagnostic_thread_id: int | None = None
        self._diagnostic_started = 0.0
        self._diagnostic_finished = False
        self._diagnostic_finished_at = 0.0

    def wait_diagnostic_snapshot(self) -> dict[str, Any]:
        """One explicit, bounded read; no Qt queued call to the blocked worker.

        Copy code locations only, never frame locals, arguments, source lines,
        user paths, pixels or input contents. This cannot wake/control Runner.
        """
        thread_id = self._diagnostic_thread_id
        frame = sys._current_frames().get(thread_id) if thread_id is not None else None
        stack = []
        try:
            while frame is not None and len(stack) < 24:
                stack.append({"module": Path(frame.f_code.co_filename).name,
                    "function": frame.f_code.co_name, "line": frame.f_lineno})
                frame = frame.f_back
        finally:
            del frame
        with self._view_emit_lock:
            lifecycle, revision = self._last_view_lifecycle, self._last_view_revision
        return {"run_id": self.request.run_id, "worker_started": self._diagnostic_started > 0,
            "worker_finished": self._diagnostic_finished, "stack_available": bool(stack),
            "elapsed_ms": max(0, int(((self._diagnostic_finished_at or monotonic()) - self._diagnostic_started) * 1000)) if self._diagnostic_started else 0,
            "last_emitted_lifecycle": lifecycle, "last_emitted_revision": revision,
            "requested_run_timeout_ms": getattr(getattr(self.request.ticket, "request", None), "run_timeout_ms", None),
            "stack": stack, "wait_reason": "UNKNOWN; code locations are evidence, not a diagnosis",
            "wake_source": "UNKNOWN; this snapshot sends no wake or input"}

    def _should_emit_view_model(self, view: ProductRunViewModel) -> bool:
        """Bound Qt projection rate without changing product execution.

        ProductRunViewModel snapshots can advance much faster than a complex
        canvas/debug surface can repaint.  The worker therefore keeps a
        latest-only GUI projection budget while always forwarding lifecycle
        changes and the terminal snapshot immediately.  Runner, ViewStore and
        service diagnostics retain every authoritative event.
        """
        now = monotonic()
        with self._view_emit_lock:
            lifecycle = str(view.lifecycle_state or "")
            lifecycle_changed = lifecycle != self._last_view_lifecycle
            interval_elapsed = (
                self._last_view_emit_monotonic <= 0.0
                or now - self._last_view_emit_monotonic
                >= QT_VIEWMODEL_EMIT_MIN_INTERVAL_SECONDS
            )
            should_emit = bool(view.terminal or lifecycle_changed or interval_elapsed)
            if not should_emit:
                return False
            if view.revision <= self._last_view_revision:
                return False
            self._last_view_emit_monotonic = now
            self._last_view_lifecycle = lifecycle
            self._last_view_revision = int(view.revision)
            return True

    @Slot()
    @interaction_diagnostics.trace_runner
    def run(self) -> None:
        request = self.request
        interaction_diagnostics.runner_event("qt_worker_started", request.run_id)
        self._diagnostic_thread_id = threading.get_ident()
        self._diagnostic_started = monotonic()
        self.log_emitted.emit(
            f"[CANONICAL_APP] start label={request.label} run_id={request.run_id} "
            f"source={request.source_run_path}"
        )

        def _view_callback(view: ProductRunViewModel) -> None:
            if self._should_emit_view_model(view):
                self.view_model_emitted.emit(view)

        try:
            outcome: CanonicalApplicationRunOutcome = execute_canonical_application_run(
                request.ticket,
                view_model_callback=_view_callback,
            )
            trial = request.bandit_trial
            bandit_result = None if trial is None else {
                "strategy_id": trial.arm.strategy_id, "l2_report_digest": trial.l2_report_digest,
                "commit": trial.record(get_canonical_application_run_service(), outcome, expected_run_id=request.run_id),
            }
            if request.report_output_dir:
                self.log_emitted.emit(f"[CANONICAL_APP] run_id={request.run_id} Runner 已结束，正在生成完整报告")
                try:
                    if outcome.result is not None:
                        outcome.result.metadata = dict(getattr(outcome.result, "metadata", {}) or {})
                        outcome.result.metadata.update(
                            canonical_application_receipt=outcome.receipt.to_dict(),
                            runtime_worker_thread=True, runtime_worker_mode="canonical_application_entry",
                            runtime_worker_source_run_path=request.source_run_path,
                            runtime_worker_fallback_reason="",
                        )
                    artifacts = write_runtime_debug_artifacts(outcome.result,
                        output_dir=request.report_output_dir, project_path=request.report_project_path,
                        canonical_outcome=outcome, compress_evidence=request.compress_evidence)
                except Exception as exc:
                    artifacts = {"error": f"{type(exc).__name__}: {exc}"}
                artifacts["run_health"] = summarize_canonical_run(outcome.receipt, outcome.result)
                artifacts["run_health_blueprint"] = request.report_project_path
                if bandit_result is not None:
                    artifacts["bandit_trial_result"] = bandit_result
                self.reports_ready.emit(artifacts)
            self.log_emitted.emit(
                f"[CANONICAL_APP] finish label={request.label} run_id={request.run_id} "
                f"ok={outcome.receipt.ok} lifecycle={outcome.view_model.lifecycle_state} "
                f"terminal_reason={outcome.receipt.terminal_reason}"
            )
            self.finished.emit(outcome)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            interaction_diagnostics.runner_event("qt_worker_finished", request.run_id)
            self._diagnostic_finished_at = monotonic()
            self._diagnostic_finished = True
            self._diagnostic_thread_id = None
            # The creating Qt surface owns snapshot cleanup after its queued
            # Outcome consumer has either pinned it for review or declined it.


def write_runtime_debug_artifacts(result, *, output_dir, project_path,
                                  canonical_outcome=None, compress_evidence=False) -> dict[str, Any]:
    """Write complete derived reports on the existing worker, never touch Qt widgets."""
    from automation_studio.run_reports import write_run_reports
    from automation_studio.debug_artifacts import write_debug_artifacts
    from automation_studio.debug_preview import write_debug_preview
    from automation_studio.debug_surface_summary import build_debug_surface_summary, write_debug_surface_summary
    from automation_studio.watcher_monitor_report import write_watcher_monitor_report
    from automation_studio.live_control_diagnostics_artifact import write_live_control_diagnostics_artifact

    surface = build_debug_surface_summary(result, project_path=project_path) if result is not None else None
    preloaded: dict[str, Any] = {}
    paths = write_run_reports(result, project_path=project_path, output_dir=output_dir,
        canonical_outcome=canonical_outcome, debug_surface_summary=surface,
        include_project_mirror=False, preloaded_into=preloaded, compress_evidence=compress_evidence)
    if result is not None:
        for writer in (write_debug_artifacts, write_debug_preview):
            writer(result, project_path=project_path, output_dir=output_dir,
                include_project_mirror=False, preloaded_into=preloaded)
        write_debug_surface_summary(result, project_path=project_path, output_dir=output_dir,
            summary=surface, preloaded_into=preloaded)
        write_watcher_monitor_report(result, project_path=project_path, output_dir=output_dir,
            include_project_mirror=False, preloaded_into=preloaded)
    diagnostics_path = ""
    if canonical_outcome is not None:
        diagnostics_path = str(write_live_control_diagnostics_artifact(run_id=canonical_outcome.run_id,
            service_diagnostics=canonical_outcome.service_diagnostics,
            output_root=Path(output_dir) / "live_control_timing"))
    return {"paths": paths, "preloaded": preloaded, "diagnostics_path": diagnostics_path, "output_dir": output_dir}


__all__ = [
    "RuntimeWorkerRequest",
    "RuntimePlanWorker",
    "QT_VIEWMODEL_UI_MAX_HZ",
    "QT_VIEWMODEL_EMIT_MIN_INTERVAL_SECONDS",
    "write_runtime_debug_artifacts",
]
