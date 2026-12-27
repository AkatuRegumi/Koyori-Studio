from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QApplication
import pytest

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_LIVE_AUTO,
    APPLICATION_SAFETY_QUARANTINED,
    CanonicalApplicationAdmissionError,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_application_host import (
    HOST_QUARANTINED,
    HOST_STATE_IDLE,
    HOST_STATE_QUARANTINED,
    ResidentApplicationHost,
)
from automation_studio.resident_local_control import (
    CONTROL_HEALTH_SUMMARY,
    CONTROL_RECOVER_SAFETY_QUARANTINE,
    CONTROL_SAFETY_STATUS,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.resident_local_control_cli import main as control_cli_main
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.resident_run_journal import (
    ABORTED_HOST_RESTART,
    HOST_RESTART_INPUT_SAFETY_UNCERTAIN,
    ResidentRunJournalError,
    ResidentRunJournalRepository,
)
from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel
from automation_studio.ui_qt.widgets.safety_recovery_dialog import OperatorSafetyRecoveryDialog

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "tests" / "fixtures" / "phase15b_minimal_project.json"
if not PROJECT.exists():
    from tests.test_phase15c_resident_crash_restart_reconciliation import PROJECT as PHASE15C_PROJECT

    PROJECT = PHASE15C_PROJECT


def _dry_request(run_id: str) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=PROJECT,
        execution_mode=APPLICATION_MODE_DRY_RUN,
        requested_run_id=run_id,
        skip_wait=True,
        max_steps=32,
        source_surface="stage_b_safety_recovery_test",
    )


def _seed_crashed_real_input_run(
    journal_path: Path,
    *,
    run_id: str = "crashed-real-run-1",
    old_epoch: str = "old-epoch-1",
    old_pid: int = 999999,
    started_at_ms: int | None = None,
) -> ResidentRunJournalRepository:
    effective_started = int(time.time() * 1000) + 1000 if started_at_ms is None else int(started_at_ms)
    repo = ResidentRunJournalRepository(journal_path)
    repo.begin_host_epoch(
        host_epoch=old_epoch,
        host_id="old-host-node",
        process_id=old_pid,
        started_at_ms=effective_started,
    )
    repo.mark_host_state(host_epoch=old_epoch, state="RUNNING", updated_at_ms=effective_started + 20)
    repo.mark_run_admitted(
        host_epoch=old_epoch,
        run_id=run_id,
        execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        source_blueprint_path=str(PROJECT),
        task_id="task-old",
        goal_ref="goal-old",
        goal_revision="1",
        may_have_real_input=True,
        admitted_at_ms=effective_started + 50,
    )
    return repo


def _wait_host_idle(host: ResidentApplicationHost, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        h = host.health()
        if h.state == HOST_STATE_IDLE and not h.active_run_id:
            return
        time.sleep(0.01)
    raise AssertionError(f"host did not become idle: {host.health().to_dict()}")


def test_stage_b_normal_operator_recovery_preserves_history_and_requires_fresh_admission(
    tmp_path: Path,
) -> None:
    journal = tmp_path / "resident_journal.json"
    _seed_crashed_real_input_run(journal, run_id="crashed-run-01", old_epoch="epoch-old-01", old_pid=999998)

    # First restart reconciles crash and enters QUARANTINED
    host1 = ResidentApplicationHost(journal_path=journal)
    try:
        assert host1.health().state == HOST_STATE_QUARANTINED
        assert host1.health().accepting_submissions is False
        rejected1 = host1.submit(_dry_request("after-crash-1"))
        assert not rejected1.accepted and rejected1.reason == HOST_QUARANTINED
        host1.shutdown()
    except Exception:
        host1.shutdown()
        raise

    # Second restart BEFORE operator recovery must REMAIN quarantined and remember original run/epoch
    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service, journal_path=journal)
    try:
        status = host.safety_recovery_status()
        assert status["quarantined"] is True
        assert status["blocked_reason"] == HOST_RESTART_INPUT_SAFETY_UNCERTAIN
        assert status["blocked_run_id"] == "crashed-run-01"
        assert status["blocked_host_epoch"] == "epoch-old-01"
        assert status["input_safety_uncertain"] is True
        assert status["terminal_input_release_confirmed"] is False
        assert status["old_host_stopped_verified"] is True
        assert status["physical_ownership_clean"] is True
        assert status["recovery_allowed"] is True
        assert status["resumes_old_run"] is False
        assert status["forges_old_release_confirmation"] is False

        # Refuses without explicit operator_confirmed=True
        with pytest.raises(CanonicalApplicationAdmissionError, match="OPERATOR_CONFIRMATION_REQUIRED"):
            host.recover_from_safety_quarantine(operator_confirmed=False)
        assert host.health().state == HOST_STATE_QUARANTINED

        # Operator explicitly confirms after verification
        recovered = host.recover_from_safety_quarantine(
            operator_confirmed=True,
            expected_blocked_run_id="crashed-run-01",
            expected_host_epoch=status["current_host_epoch"],
            operator_note="Verified physical keyboard/mouse clean and old host dead",
        )
        assert recovered["recovered"] is True
        assert recovered["quarantined"] is False
        assert recovered["host_state"] == HOST_STATE_IDLE
        assert recovered["accepting_submissions"] is True
        assert recovered["resumes_old_run"] is False
        assert recovered["forges_old_release_confirmation"] is False
        assert recovered["fresh_admission_required_for_next_run"] is True
        assert host.health().state == HOST_STATE_IDLE

        # Historical crashed run & unconfirmed release fact MUST stay intact forever!
        journal_data = ResidentRunJournalRepository(journal).read()
        old_rows = [row for row in journal_data["history"] if row.get("run_id") == "crashed-run-01"]
        assert len(old_rows) == 1
        old_row = old_rows[0]
        assert old_row["terminal_confirmed"] is True
        assert old_row["terminal_reason"] == ABORTED_HOST_RESTART
        assert old_row["input_safety_uncertain"] is True
        assert bool(old_row.get("terminal_input_release_confirmed", False)) is False
        assert old_row["runtime_resume_attempted"] is False
        assert journal_data["safety"]["blocked"] is False
        assert len(journal_data.get("safety_recoveries", [])) == 1
        rec_audit = journal_data["safety_recoveries"][0]
        assert rec_audit["operator_confirmed"] is True
        assert rec_audit["blocked_run_id"] == "crashed-run-01"
        assert rec_audit["blocked_host_epoch"] == "epoch-old-01"
        assert rec_audit["historical_run_preserved_uncertain"] is True
        assert rec_audit["forged_historical_release_confirmation"] is False

        # Recovery must NEVER grant real-input authorization to future requests!
        unconfirmed_live = CanonicalApplicationRunRequest(
            project_path=PROJECT,
            execution_mode=APPLICATION_MODE_LIVE_AUTO,
            operator_confirmed_real_input=False,
            requested_run_id="fresh-live-without-confirm",
        )
        with pytest.raises(ValueError, match="LIVE_EXECUTION_OPERATOR_PERMISSION_REQUIRED"):
            host.submit(unconfirmed_live)

        # Fresh dry-run request gets a fresh run_id and executes via unique Runner
        fresh = host.submit(_dry_request("fresh-run-after-recovery"))
        assert fresh.accepted is True
        assert fresh.run_id == "fresh-run-after-recovery"
        _wait_host_idle(host)
        host.shutdown()
    finally:
        if host.health().state != "STOPPED":
            host.shutdown()

    # Third restart after clean shutdown remains SAFE while preserving uncertain historical run & recovery audit
    host3 = ResidentApplicationHost(journal_path=journal)
    try:
        assert host3.health().state == HOST_STATE_IDLE
        assert host3.health().accepting_submissions is True
        persisted = ResidentRunJournalRepository(journal).read()
        old_rows = [row for row in persisted["history"] if row.get("run_id") == "crashed-run-01"]
        assert len(old_rows) == 1 and old_rows[0]["input_safety_uncertain"] is True
        assert len(persisted["safety_recoveries"]) == 1
    finally:
        host3.shutdown()


def test_stage_b_rejects_concurrent_old_host_permission_unknown_hid_held_stale_and_interrupt(
    tmp_path: Path,
) -> None:
    # 1. Real concurrent OS subprocess alive -> must refuse recovery until it actually terminates!
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        journal = tmp_path / "concurrent_journal.json"
        _seed_crashed_real_input_run(journal, run_id="run-live-old", old_epoch="ep-live", old_pid=proc.pid)
        service = CanonicalApplicationRunService()
        host = ResidentApplicationHost(application_service=service, journal_path=journal)
        try:
            snap_live = host.safety_recovery_status()
            assert snap_live["old_host_stopped_verified"] is False
            assert snap_live["recovery_allowed"] is False
            assert any("OLD_HOST_PROCESS_STILL_ACTIVE" in b for b in snap_live["recovery_blockers"])
            from automation_studio.ui_qt.widgets.safety_recovery_dialog import format_safety_recovery_summary
            summary = format_safety_recovery_summary(snap_live)
            assert f"PID {proc.pid}）仍在后台运行" in summary and "重新核验安全条件" in summary
            with pytest.raises(CanonicalApplicationAdmissionError, match="OLD_HOST_PROCESS_STILL_ACTIVE"):
                host.recover_from_safety_quarantine(operator_confirmed=True)
            assert host.health().state == HOST_STATE_QUARANTINED

            # Permission / OS access unknown (None) -> fail closed
            snap_perm = host.safety_recovery_status(old_host_liveness_probe=lambda _p, _t: None)
            assert snap_perm["old_host_stopped_verified"] is None
            assert any("OLD_HOST_LIVENESS_UNKNOWN" in b for b in snap_perm["recovery_blockers"])
            with pytest.raises(CanonicalApplicationAdmissionError, match="OLD_HOST_LIVENESS_UNKNOWN"):
                host.recover_from_safety_quarantine(
                    operator_confirmed=True,
                    old_host_liveness_probe=lambda _p, _t: None,
                )

            # Stop the old subprocess -> now old host is genuinely dead!
            proc.terminate()
            proc.wait(timeout=5)

            # 2. Physical HID ownership still held -> fail closed
            service._physical_hid_input_ownership.acquire("leftover_owner")
            service._physical_hid_input_ownership.key_down("leftover_owner", "w")
            snap_hid = host.safety_recovery_status()
            assert snap_hid["physical_ownership_clean"] is False
            assert "PHYSICAL_HID_OWNERSHIP_STILL_HELD" in snap_hid["recovery_blockers"]
            with pytest.raises(CanonicalApplicationAdmissionError, match="PHYSICAL_HID_OWNERSHIP_STILL_HELD"):
                host.recover_from_safety_quarantine(operator_confirmed=True)
            service._physical_hid_input_ownership.release_owner("leftover_owner", "test_manual_release")

            # 3. Physical release verifier reports stuck physical key -> fail closed
            with pytest.raises(CanonicalApplicationAdmissionError, match="KEY_STILL_DEPRESSED"):
                host.recover_from_safety_quarantine(
                    operator_confirmed=True,
                    physical_release_verifier=lambda: {"ok": False, "input_clean": False, "reason": "KEY_STILL_DEPRESSED"},
                )

            # 4. Stale UI snapshot / wrong epoch or wrong blocked run_id -> fail closed
            with pytest.raises(CanonicalApplicationAdmissionError, match="SAFETY_RECOVERY_STALE_HOST_EPOCH"):
                host.recover_from_safety_quarantine(
                    operator_confirmed=True,
                    expected_host_epoch="stale-epoch-xyz",
                )
            with pytest.raises(CanonicalApplicationAdmissionError, match="SAFETY_RECOVERY_STALE_RUN_ID"):
                host.recover_from_safety_quarantine(
                    operator_confirmed=True,
                    expected_blocked_run_id="wrong-run-id",
                )

            # 5. Interrupted / journal write failure keeps quarantine intact!
            orig_ack = host._journal.acknowledge_safety_recovery

            def _failing_ack(**kwargs: Any) -> dict[str, Any]:
                raise ResidentRunJournalError("SIMULATED_POWER_LOSS_DURING_RECOVERY")

            host._journal.acknowledge_safety_recovery = _failing_ack  # type: ignore[method-assign]
            with pytest.raises(ResidentRunJournalError, match="SIMULATED_POWER_LOSS_DURING_RECOVERY"):
                host.recover_from_safety_quarantine(operator_confirmed=True)
            assert host.health().state == HOST_STATE_QUARANTINED
            assert service.application_safety_snapshot()["quarantined"] is True
            host._journal.acknowledge_safety_recovery = orig_ack  # type: ignore[method-assign]

            # Finally clean verified recovery works!
            done = host.recover_from_safety_quarantine(operator_confirmed=True)
            assert done["recovered"] is True and done["host_state"] == HOST_STATE_IDLE
        finally:
            host.shutdown()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)


def test_stage_b_control_server_cli_controller_and_qt_recovery_dialog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app = QApplication.instance() or QApplication([])
    journal = tmp_path / "control_journal.json"
    _seed_crashed_real_input_run(journal, run_id="run-cli-01", old_epoch="ep-cli-01", old_pid=999997)
    host = ResidentApplicationHost(journal_path=journal)
    inbox = ResidentRequestInbox(host)
    state_dir = tmp_path / "state"
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=state_dir,
        request_process_stop=lambda _r: None,
        started_at_ms=int(time.time() * 1000),
    )
    server.start()
    try:
        client = ResidentLocalControlClient(state_dir, timeout_s=2.0)

        # Health summary exposes canonical quarantine state cleanly
        summary_resp = client.request(CONTROL_HEALTH_SUMMARY)
        assert summary_resp["ok"] is True
        assert summary_resp["result"]["canonical_safety"]["quarantined"] is True
        assert summary_resp["result"]["canonical_safety"]["reason"] == HOST_RESTART_INPUT_SAFETY_UNCERTAIN

        # CLI safety-status inspects exact recovery details
        assert control_cli_main(["--state-dir", str(state_dir), "safety-status"]) == 0
        out = capsys.readouterr().out
        assert "run-cli-01" in out and HOST_RESTART_INPUT_SAFETY_UNCERTAIN in out

        # CLI recover-safety WITHOUT --confirm-operator-recovery fails cleanly
        rc_denied = control_cli_main(["--state-dir", str(state_dir), "recover-safety"])
        capsys.readouterr()
        assert rc_denied != 0
        assert client.request(CONTROL_SAFETY_STATUS)["result"]["quarantined"] is True

        # Qt RuntimeDebugPanel reflects quarantine state
        panel = RuntimeDebugPanel()
        panel.set_safety_quarantine_state(host._canonical_safety())
        assert panel.safety_recovery_button.isEnabled() is True

        # Desktop shell controller + OperatorSafetyRecoveryDialog flow (require checkbox!)
        shell_ctrl = KoyoriDesktopShellController(state_dir=state_dir)
        dialog = OperatorSafetyRecoveryDialog(
            status_loader=shell_ctrl.safety_recovery_status,
            recover_submitter=lambda p: shell_ctrl.recover_safety_quarantine(
                operator_confirmed=bool(p.get("operator_confirmed", False)),
                expected_blocked_run_id=str(p.get("expected_blocked_run_id", "") or ""),
                expected_host_epoch=str(p.get("expected_host_epoch", "") or ""),
                operator_note=str(p.get("operator_note", "") or ""),
            ),
        )
        summary_text = dialog.summary_edit.toPlainText()
        assert "run-cli-01" in summary_text
        assert "ep-cli-01" in summary_text
        assert HOST_RESTART_INPUT_SAFETY_UNCERTAIN in summary_text
        assert dialog.confirm_button.isEnabled() is False

        # Ticking operator checkbox enables confirmation, and _submit_recovery completes recovery
        monkeypatch.setattr("automation_studio.ui_qt.widgets.safety_recovery_dialog.QMessageBox.information", lambda *a, **kw: None)
        dialog.confirm_checkbox.setChecked(True)
        dialog.note_edit.setText("Operator checked inputs clean")
        assert dialog.confirm_button.isEnabled() is True
        dialog._submit_recovery()
        assert dialog.recovery_result is not None
        assert dialog.recovery_result["recovered"] is True
        assert host.health().state == HOST_STATE_IDLE

        panel.set_safety_quarantine_state(host._canonical_safety())
        assert panel.safety_recovery_button.isEnabled() is False
        app.processEvents()
    finally:
        server.close()
        host.shutdown()


def test_stage_b_missing_pid_fails_closed_and_physical_release_not_overclaimed(
    tmp_path: Path,
) -> None:
    app = QApplication.instance() or QApplication([])
    # 1. Cross-epoch safety quarantine with missing previous_host_pid (=0) MUST fail closed
    journal = tmp_path / "missing_pid_journal.json"
    _seed_crashed_real_input_run(
        journal,
        run_id="run-missing-pid",
        old_epoch="ep-missing-pid",
        old_pid=0,
    )
    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service, journal_path=journal)
    try:
        snap = host.safety_recovery_status()
        assert snap["quarantined"] is True
        assert snap["previous_host_pid"] == 0
        assert snap["old_host_stopped_verified"] is None
        assert "OLD_HOST_PID_MISSING_UNVERIFIED" in snap["recovery_blockers"]
        assert snap["physical_ownership_clean"] is True
        assert snap["physical_release_verified"] is False
        assert snap["recovery_allowed"] is False

        from automation_studio.ui_qt.widgets.safety_recovery_dialog import format_safety_recovery_summary

        rendered = format_safety_recovery_summary(snap)
        assert "未核验（旧宿主 PID 缺失" in rendered
        assert "外部物理键鼠释放核验: False" in rendered

        with pytest.raises(CanonicalApplicationAdmissionError, match="OLD_HOST_PID_MISSING_UNVERIFIED"):
            host.recover_from_safety_quarantine(operator_confirmed=True)

        # Providing an explicit external liveness probe + external physical release verifier verifies cleanly
        probed = host.safety_recovery_status(
            old_host_liveness_probe=lambda _p, _t: False,
            physical_release_verifier=lambda: {"ok": True, "input_clean": True, "detail": "hid_probe_clean"},
        )
        assert probed["old_host_stopped_verified"] is True
        assert probed["physical_release_verified"] is True
        assert probed["recovery_allowed"] is True
        done = host.recover_from_safety_quarantine(
            operator_confirmed=True,
            old_host_liveness_probe=lambda _p, _t: False,
            physical_release_verifier=lambda: {"ok": True, "input_clean": True},
        )
        assert done["recovered"] is True
    finally:
        host.shutdown()

    # 2. Live dead PID without external physical_release_verifier keeps physical_release_verified=False truthfully
    journal2 = tmp_path / "no_ext_verifier.json"
    _seed_crashed_real_input_run(journal2, run_id="run-no-ext", old_epoch="ep-no-ext", old_pid=999996)
    host2 = ResidentApplicationHost(journal_path=journal2)
    try:
        st2 = host2.safety_recovery_status()
        assert st2["old_host_stopped_verified"] is True
        assert st2["physical_ownership_clean"] is True
        assert st2["physical_release_verified"] is False
        assert st2["recovery_allowed"] is True
    finally:
        host2.shutdown()

    # 3. Same-process mark_run_terminal 4-key safety resolves previous_host_pid from runs header
    journal3 = tmp_path / "same_proc_terminal.json"
    repo3 = ResidentRunJournalRepository(journal3)
    cur_pid = os.getpid()
    repo3.begin_host_epoch(host_epoch="ep-cur", host_id="h-cur", process_id=cur_pid, started_at_ms=1000)
    repo3.mark_run_admitted(
        host_epoch="ep-cur",
        run_id="run-term-unconf",
        execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        source_blueprint_path=str(PROJECT),
        admitted_at_ms=1050,
        may_have_real_input=True,
    )
    repo3.mark_run_terminal(
        host_epoch="ep-cur",
        run_id="run-term-unconf",
        terminal_reason="COMPLETED",
        terminal_at_ms=1100,
        cleanup_complete=True,
        terminal_input_release_confirmed=False,
        include_snapshot=False,
    )
    safety_snap = repo3.safety_snapshot()
    assert safety_snap["safety"]["previous_host_pid"] == cur_pid
    app.processEvents()
