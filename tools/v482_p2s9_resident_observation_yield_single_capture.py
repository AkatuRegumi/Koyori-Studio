from __future__ import annotations

"""Recording-only V4.482 P2S9 single-capture Player-2 product gate.

The sealed P2S8 supervised learned-skill fixture is reused as validation data.
The actual P2S9 product path uses ResidentEnvironmentContext LOW_FREQUENCY
observation, performs one fresh observation, yields that session through the
existing active-task handoff, executes the learned skill through the sealed
P2S8/P2S6/P2S3 canonical body, then resumes a fresh low-frequency observation
session. No real OS input is emitted.
"""

import argparse
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ACTIVE_TASK,
    OBSERVATION_MODE_LOW_FREQUENCY,
    ResidentEnvironmentContext,
)
from automation_studio.resident_player2_live_execution import (
    ResidentPlayer2LiveExecutionMaterializer,
)
from automation_studio.resident_player2_single_capture_handoff import (
    ResidentSingleCapturePlayer2ActionHandoffService,
)
from tools import v481_p2s8_supervised_learned_skill as p2s8


class _ObservationRuntime:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.count = 0
        self.closed = False
        self.close_reasons: list[str] = []

    @property
    def scene_state_provider(self):
        def _provider() -> dict[str, Any]:
            if self.closed:
                raise RuntimeError("capture after close")
            self.count += 1
            frame = f"{self.session_id}:{self.count}"
            return {
                "ok": True,
                "scene_state": {
                    "schema": "p2s9_toy_scene_v0_1",
                    "frame_id": frame,
                    "fresh": True,
                    "semantic_action": "open_menu",
                    "facts": {
                        "recommended_semantic_action": "open_menu",
                        "current_need": "open_menu",
                        "open_menu": {"ok": True},
                    },
                    "perception": {
                        "frame_manifest": {
                            "frame_id": frame,
                            "captured_at_monotonic": time.monotonic(),
                            "materialization_id": self.session_id,
                            "source_generation": 1,
                            "backend_generation": 1,
                            "device_generation": 1,
                            "window_generation": 1,
                            "coordinate_space": "screen",
                        }
                    },
                },
            }

        return _provider

    def close(self, reason: str = "") -> None:
        self.closed = True
        self.close_reasons.append(reason)

    def summary(self) -> dict[str, Any]:
        return {
            "closed": self.closed,
            "active_lease_count": 0,
            "session_id": self.session_id,
            "count": self.count,
        }


class _ObservationFactory:
    def __init__(self) -> None:
        self.created: list[_ObservationRuntime] = []
        self.lock = threading.Lock()

    def __call__(self, _path: Path, session_id: str) -> _ObservationRuntime:
        runtime = _ObservationRuntime(session_id)
        with self.lock:
            self.created.append(runtime)
        return runtime


class _RecordingInputService(p2s8._RecordingInputService):
    def __init__(self, context: ResidentEnvironmentContext) -> None:
        super().__init__()
        self._context = context
        self.body_observation_quiesced = False
        self.body_snapshot: dict[str, Any] = {}

    def execute(self, request):
        snapshot = self._context.snapshot()
        self.body_snapshot = snapshot.to_dict()
        self.body_observation_quiesced = bool(
            snapshot.effective_mode == OBSERVATION_MODE_ACTIVE_TASK
            and snapshot.active_task
            and not snapshot.observation_thread_alive
            and not snapshot.active_observation_session_id
        )
        return super().execute(request)


def _wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise RuntimeError("P2S9_TOY_WAIT_TIMEOUT")


def run(output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)

    clock = p2s8._Clock()
    activity = Player1PhysicalActivityService(
        quiet_period_ms=200,
        now_ms=clock,
        backend=p2s8._ActivityBackend(),
    )
    activity.start()
    clock.advance(201)

    fixture_tmp = tempfile.TemporaryDirectory(prefix="koyori_v482_p2s9_")
    library = LearnedBehaviorLibraryRepository(Path(fixture_tmp.name) / "library")
    p2s8._install_skill(library)
    registry = LearnedCapabilityRegistryRepository(
        library.root,
        library_repository=library,
    )
    registry.synchronize()

    factory = _ObservationFactory()
    context = ResidentEnvironmentContext(
        session_factory=factory,
        minimum_low_frequency_interval_ms=10,
        now_ms=clock,
    )
    context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=ROOT / V4254_MINIMAL_PROJECT,
        low_frequency_interval_ms=10,
    )
    _wait_until(
        lambda: context.snapshot().observation_count >= 1
        and bool(context.snapshot().active_observation_session_id)
    )
    before = context.snapshot()
    first_session = before.active_observation_session_id

    live = ResidentPlayer2LiveExecutionMaterializer(
        session_permission=True,
        window_target_lease_provider=None,
        window_target_lease_validator=None,
    )
    application = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=application, environment_context=context, journal_path=Path(fixture_tmp.name) / "journal.json", unresolved_work_path=Path(fixture_tmp.name) / "unresolved.json")
    handoff = ResidentSingleCapturePlayer2ActionHandoffService(
        registry,
        context.observe_fresh_once,
        activity,
        live,
        application_run_owner=host,
        max_turns_per_session=8,
    )
    kernel = BrainTaskKernel()
    session = kernel.create_session(
        session_id="brain.task.session.p2s9.toy",
        goal_ref="goal:p2s9:toy",
        goal_summary="Use supervised learned Player-2 skill with one capture authority.",
        constraints=(
            "Fresh Resident observation must yield before the canonical body.",
        ),
        now_ms=clock(),
    )
    work = p2s8._work(session, clock)
    input_service = _RecordingInputService(context)
    window_service = p2s8._WindowService()

    result = handoff.consume(
        kernel,
        session_id=session.session_id,
        work_ref=work.work_ref,
        services=RuntimeServiceBundle(
            input_service=input_service,
            input_window_service=window_service,
            capture_window_service=window_service,
            input_now_ms=clock,
            input_sleep_fn=lambda _seconds: None,
        ),
        now_ms=clock(),
        max_candidates=8,
        max_steps=20,
        run_timeout_ms=5_000,
    )

    after = context.snapshot()
    requests = list(input_service.requests)
    first = requests[0] if requests else None
    p2s4 = result.p2s4_outcome
    p2s3 = p2s4.player2_outcome if p2s4 is not None else None
    selected = p2s3.skill_plan.selected_display_name if p2s3 is not None else ""
    be5 = p2s3.turn.dispatch.be5_result if p2s3 is not None and p2s3.turn is not None else None
    run_snapshot = application.snapshot(be5.run_id) if be5 is not None else None
    p2s9_diag = handoff.diagnostics()

    report = {
        "schema": "v482_p2s9_resident_observation_yield_single_capture_report_v0_1",
        "ok": bool(
            result.executed
            and result.status == "EXECUTED_CLEAN"
            and len(requests) == 1
            and first is not None
            and first.action == "key_press"
            and first.key == "f2"
            and first.backend == "foreground_pyautogui"
            and input_service.body_observation_quiesced
            and selected == "Open Menu Supervised Reusable Skill"
            and first_session
            and after.active_observation_session_id
            and after.active_observation_session_id != first_session
            and after.effective_mode == OBSERVATION_MODE_LOW_FREQUENCY
            and after.observation_thread_alive
            and p2s9_diag.get("observation_timestamp_bridge_count") == 1
            and not after.active_task
            and run_snapshot is not None and run_snapshot.terminal
            and be5.terminal_cleanup_receipt.get("terminal_input_release_confirmed") is True
            and host.journal_snapshot()["history"][-1]["execution_mode"]
            == APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
            and handoff.physical_hid_input_ownership.clean
        ),
        "status": result.status,
        "selected_skill": selected,
        "real_dispatch_count": len(requests),
        "backend": str(getattr(first, "backend", "") or "") if first is not None else "",
        "key": str(getattr(first, "key", "") or "") if first is not None else "",
        "body_observation_quiesced": input_service.body_observation_quiesced,
        "shared_observation_turn_clock": True,
        "first_observation_session": first_session,
        "resumed_observation_session": after.active_observation_session_id,
        "fresh_session_after_body": bool(
            after.active_observation_session_id
            and after.active_observation_session_id != first_session
        ),
        "observation_runtime_count": len(factory.created),
        "first_observation_runtime_closed": bool(
            factory.created and factory.created[0].closed
        ),
        "observation_timestamp_bridge_count": p2s9_diag.get(
            "observation_timestamp_bridge_count"
        ),
        "active_task_scope_open": after.active_task,
        "application_run_id": be5.run_id if be5 is not None else "",
        "terminal_input_release_confirmed": be5.terminal_cleanup_receipt.get("terminal_input_release_confirmed") if be5 is not None else False,
        "last_mode": host.journal_snapshot()["history"][-1]["execution_mode"] if run_snapshot is not None else "",
        "input_clean": handoff.physical_hid_input_ownership.clean,
        "second_capture_producer": p2s9_diag.get("second_capture_producer"),
        "second_runner": p2s9_diag.get("second_runner"),
    }

    host.shutdown()
    activity.close(timeout_s=0.1)
    fixture_tmp.cleanup()

    report_path = output_dir / "v482_p2s9_resident_observation_yield_single_capture_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        default=str(
            ROOT / "runs" / "latest" / "v482_p2s9_resident_observation_yield_single_capture"
        ),
    )
    args = parser.parse_args()
    output_dir = Path(args.output_dir).resolve()
    report = run(output_dir)
    print(
        "[P2S9 PRODUCT] "
        f"ok={report['ok']} status={report['status']} selected={report['selected_skill']!r} "
        f"real_dispatches={report['real_dispatch_count']} backend={report['backend']} "
        f"key={report['key']} body_quiesced={report['body_observation_quiesced']} "
        f"session_changed={report['fresh_session_after_body']} "
        f"timestamp_bridge={report['observation_timestamp_bridge_count']} "
        f"run_id={report['application_run_id']} "
        f"input_clean={report['input_clean']} second_capture={report['second_capture_producer']} "
        f"second_runner={report['second_runner']}"
    )
    print(
        "[REPORT] "
        + str(
            output_dir
            / "v482_p2s9_resident_observation_yield_single_capture_report.json"
        )
    )
    if report["ok"]:
        print(
            "[OK] P2S9 Resident observation yielded before Player-2 body and resumed fresh after terminal cleanup."
        )
        return 0
    print("[ERROR] P2S9 single-capture Player-2 product path failed.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
