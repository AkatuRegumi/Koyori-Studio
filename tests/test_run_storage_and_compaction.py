"""Run archives, S2 storage and Workbench settings against isolated data."""
from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog, QMessageBox

from automation_studio import canonical_application_run_service, run_reports
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.resident_run_journal import ResidentRunJournalRepository
from automation_studio.run_reports import (
    CANONICAL_RUN_EVIDENCE_JSON, CANONICAL_RUN_EVIDENCE_JSON_GZ, compress_existing_canonical_evidence,
    read_canonical_run_evidence, read_run_battle_detail, read_run_battle_report,
    resolve_canonical_run_evidence_path, write_run_reports,
)
from automation_studio.run_storage_settings import (
    RUN_OUTPUT_DIR_ENV, RUNS_ROOT_ENV, SETTINGS_PATH_ENV, RunStorageSettings,
    load_run_storage_settings, resolve_canonical_run_output_dir, resolve_runs_root,
    run_storage_settings_path, save_run_storage_settings,
)
from automation_studio.ui_qt.dialogs import run_storage_dialog
from automation_studio.ui_qt.dialogs.computer_use_dialog import ComputerUseDialog
from tests.test_b2_computer_use_workbench_ui import provider, wait_until
from tests.test_blueprint_debug_navigation import app, isolated, parse_source, shell
from tests.test_canonical_run_evidence_reports import _run, _task
from tests.test_l2_replay_workbench_and_variants import _recorded_case


@pytest.fixture(autouse=True)
def storage_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(SETTINGS_PATH_ENV, str(tmp_path / "settings.json"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv(RUNS_ROOT_ENV, raising=False)
    monkeypatch.delenv(RUN_OUTPUT_DIR_ENV, raising=False)


def test_settings_persistence_priority_and_validation(tmp_path, monkeypatch):
    fallback = tmp_path / "project" / "runs"
    configured = tmp_path / "other storage" / "runs"
    override = tmp_path / "override"
    assert not run_storage_settings_path().exists()
    assert load_run_storage_settings() == RunStorageSettings()
    assert resolve_runs_root(fallback) == fallback
    assert resolve_canonical_run_output_dir(fallback) == fallback / "latest"
    settings = RunStorageSettings(str(configured), False)
    save_run_storage_settings(settings)
    assert load_run_storage_settings() == settings
    assert resolve_runs_root(fallback) == configured
    gateway = KoyoriMcpGateway(project_root=tmp_path)
    assert gateway.runs_root == configured
    assert KoyoriMcpGateway(project_root=tmp_path, runs_root=fallback).runs_root == fallback
    monkeypatch.setenv(RUNS_ROOT_ENV, str(override))
    assert resolve_runs_root(fallback) == gateway.runs_root == override
    monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, "custom/latest")
    assert resolve_canonical_run_output_dir(fallback) == Path("custom/latest")
    file_path = tmp_path / "occupied"
    file_path.write_text("file", encoding="utf-8")
    for value in ("relative/runs", " ", str(file_path)):
        with pytest.raises(ValueError, match="绝对目录"):
            RunStorageSettings(value)
    assert load_run_storage_settings() == settings
    monkeypatch.delenv(SETTINGS_PATH_ENV)
    assert run_storage_settings_path() == tmp_path / "appdata" / "AutomationStudio" / "run_storage_settings.json"


def test_gzip_writer_readers_and_mcp_match_plain_json(tmp_path):
    source, application = _task(tmp_path)
    outcome = _run(source, application)
    roots = [tmp_path / "plain", tmp_path / "compressed"]
    archives = []
    for root, compress in zip(roots, (False, True)):
        preloaded = {}
        written = write_run_reports(outcome.result, project_path=str(source), output_dir=root / "latest",
            canonical_outcome=outcome, preloaded_into=preloaded, compress_evidence=compress)
        path = written[CANONICAL_RUN_EVIDENCE_JSON]
        assert path.name == (CANONICAL_RUN_EVIDENCE_JSON_GZ if compress else CANONICAL_RUN_EVIDENCE_JSON)
        assert preloaded[run_reports.BATTLE_REPORT_VIEW]["evidence_path"] == str(path)
        assert preloaded["run_summary.json"]["evidence_ref"] == f"canonical_runs/{outcome.run_id}/{path.name}"
        archives.append(path)
    legacy, compressed = archives
    expanded = read_canonical_run_evidence(legacy)
    assert read_canonical_run_evidence(compressed.parent) == expanded
    assert read_canonical_run_evidence(compressed.with_suffix("")) == expanded
    assert compressed.stat().st_size < legacy.stat().st_size
    magic_only = tmp_path / "evidence.bin"
    magic_only.write_bytes(compressed.read_bytes())
    assert read_canonical_run_evidence(magic_only) == expanded
    with pytest.raises(ValueError, match="READ_BOUND"):
        read_canonical_run_evidence(compressed, max_bytes=compressed.stat().st_size)

    plain_battle, gzip_battle = [read_run_battle_report(path) for path in archives]
    assert {**plain_battle, "evidence_path": str(compressed)} == gzip_battle
    detail = [read_run_battle_detail(path, outcome.run_id, "#/receipt").split("\n\n", 1)[1] for path in archives]
    assert detail[0] == detail[1]
    summaries = [KoyoriMcpGateway(project_root=tmp_path, runs_root=root).koyori_inspect_recent_runs()
                 for root in roots]
    assert summaries[0] == summaries[1] and summaries[0]["runs"][0]["run_id"] == outcome.run_id


def _sample_archive(output, run_id, *, text="运行证据" * 4_000):
    root = output / run_id
    root.mkdir(parents=True)
    source = root / CANONICAL_RUN_EVIDENCE_JSON
    source.write_text(json.dumps({"run_id": run_id, "note": text}, ensure_ascii=False), encoding="utf-8")
    return source


def test_historical_transcode_is_verified_and_preserves_failures(tmp_path, monkeypatch):
    root = tmp_path / "canonical_runs"
    original = _sample_archive(root, "convert")
    corrupt = _sample_archive(root, "corrupt")
    corrupt.write_bytes(b"{")
    occupied = _sample_archive(root, "occupied")
    with gzip.open(occupied.with_suffix(".json.gz"), "wb") as stream:
        stream.write(b'{"untouched":true}')
    outside = _sample_archive(tmp_path / "other", "untouched")
    original_bytes = original.read_bytes()
    result = compress_existing_canonical_evidence(root)
    assert (result["converted_count"], result["failed_count"], result["skipped_count"]) == (1, 1, 1)
    assert result["bytes_before"] == len(original_bytes) and result["bytes_after"] < result["bytes_before"]
    assert not original.exists() and gzip.decompress(original.with_suffix(".json.gz").read_bytes()) == original_bytes
    assert read_canonical_run_evidence(original) == json.loads(original_bytes)
    assert corrupt.read_bytes() == b"{" and occupied.exists() and outside.exists()
    assert json.loads(gzip.decompress(occupied.with_suffix(".json.gz").read_bytes())) == {"untouched": True}
    assert not list(corrupt.parent.glob("*.gz"))

    mismatch = _sample_archive(root, "mismatch")
    read = read_canonical_run_evidence
    monkeypatch.setattr(run_reports, "read_canonical_run_evidence",
                        lambda path: {} if Path(path).suffix == ".gz" else read(path))
    retry = compress_existing_canonical_evidence(root)
    assert retry["failed_count"] == 2 and mismatch.exists() and not list(mismatch.parent.glob("*.gz"))


def _begin_run(repository, index, *, host_epoch="test"):
    run_id = f"run_{index}"
    repository.mark_run_admitted(host_epoch=host_epoch, run_id=run_id, execution_mode="dry_run",
        source_blueprint_path="fixture.blueprint_v2.json", admitted_at_ms=index + 2, may_have_real_input=False)
    repository.record_execution_evidence(host_epoch=host_epoch, evidence={
        "event": "node_enter", "run_id": run_id, "node_id": "log", "tick_index": 1,
    })
    return run_id


def _finish_run(repository, run_id, *, payload=None, host_epoch="test"):
    repository.mark_run_terminal(host_epoch=host_epoch, run_id=run_id, terminal_reason="COMPLETED",
        terminal_at_ms=100, cleanup_complete=True, terminal_input_release_confirmed=True,
        canonical_receipt=payload, include_snapshot=False)


def _legacy_page_hole(repository):
    """Build an old 0-mode SQLite journal with retained history and a deleted large row."""
    with closing(sqlite3.connect(repository.path)) as connection:
        connection.execute("PRAGMA auto_vacuum=NONE")
        connection.execute("VACUUM")
        assert connection.execute("PRAGMA auto_vacuum").fetchone()[0] == 0
        with connection:
            connection.execute("INSERT INTO runs(position,has_steps,identity,payload) VALUES (99,0,'{}',?)",
                               ("x" * (3 * 1024**2),))
            connection.execute("DELETE FROM runs WHERE position=99")
        assert connection.execute("PRAGMA freelist_count").fetchone()[0] > 256


@pytest.mark.parametrize("reconciliation", [False, True])
def test_new_journal_recovers_at_most_256_pages_after_retention(tmp_path, reconciliation):
    journal = ResidentRunJournalRepository(tmp_path / "journal.json", history_retention=8)
    journal.begin_host_epoch(host_id="test", host_epoch="test", process_id=1, started_at_ms=1)
    with journal._database() as connection:
        assert connection.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 3
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
    for index in range(8):
        _finish_run(journal, _begin_run(journal, index), payload={"blob": "x" * (2 * 1024**2)} if not index else None)
    run_id = _begin_run(journal, 8)
    before = journal.path.stat().st_size
    if reconciliation:
        journal.begin_host_epoch(host_id="restart", host_epoch="next", process_id=2, started_at_ms=99)
    else:
        _finish_run(journal, run_id)
    size_reduction = before - journal.path.stat().st_size
    with journal._database() as connection:
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        assert connection.execute("PRAGMA freelist_count").fetchone()[0] > 0
    assert 256 <= size_reduction // page_size <= 257
    retained = journal.read()
    assert [record["run_id"] for record in retained["history"]] == [f"run_{index}" for index in range(1, 9)]
    compacted = journal.compact_database()
    assert compacted["ok"] and compacted["freelist_after"] == 0
    assert compacted["bytes_after"] < compacted["bytes_before"] and journal.read() == retained


def test_compact_old_journal_preserves_history_and_rejects_active(tmp_path):
    journal = ResidentRunJournalRepository(tmp_path / "old.json")
    journal.begin_host_epoch(host_id="test", host_epoch="test", process_id=1, started_at_ms=1)
    run = _begin_run(journal, 1)
    active = journal.read()
    assert journal.compact_database() == {"ok": False, "error_code": "RESIDENT_RUN_JOURNAL_ACTIVE_RUN_PRESENT"}
    assert journal.read() == active
    _finish_run(journal, run)
    _legacy_page_hole(journal)
    retained = journal.read()
    compacted = journal.compact_database()
    assert compacted["ok"] and compacted["bytes_before"] - compacted["bytes_after"] > 2 * 1024**2
    assert compacted["freelist_before"] > 256 and compacted["freelist_after"] == 0
    assert journal.read() == retained
    with journal._database() as connection:
        assert connection.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 3


def test_workbench_moves_output_and_runs_only_confirmed_maintenance(shell, tmp_path, monkeypatch):
    output = tmp_path / "other drive" / "Koyori Runs"
    journal_path = tmp_path / "qt_run_journal.json"
    application = CanonicalApplicationRunService(journal_path=journal_path)
    _legacy_page_hole(application._task_journal)
    monkeypatch.setattr(canonical_application_run_service, "_DEFAULT_APPLICATION_RUN_SERVICE", application)
    monkeypatch.setattr(run_storage_dialog, "get_canonical_application_run_service", lambda: application)
    opened = []
    monkeypatch.setattr(run_storage_dialog.RunStorageDialog, "exec", lambda dialog: opened.append(dialog))
    monkeypatch.setattr(run_storage_dialog.RunStorageDialog, "deleteLater", lambda dialog: None)
    shell.findChild(QAction, "open_run_storage").trigger()
    dialog, = opened
    try:
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(output))
        dialog._browse()
        dialog.apply_button.click()
        assert load_run_storage_settings() == RunStorageSettings(str(output), True)
        assert shell._run_output_dir == output / "latest" and str(output) in dialog.effective.text()
        assert "已保存" in dialog.status.text()

        shell.load_project(parse_source(tmp_path, "handled"))
        shell.run_runtime_plan()
        wait_until(lambda: not shell._runtime_worker_is_running())
        archive = shell.runtime_debug._input_evidence_path
        assert archive.name == CANONICAL_RUN_EVIDENCE_JSON_GZ
        assert archive.is_relative_to(output) and archive.is_file()

        old = _sample_archive(output / "latest" / "canonical_runs", "test_archive")
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
        dialog.compress_history_button.click()
        assert old.exists() and dialog._job is None
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
        dialog.compress_history_button.click()
        wait_until(lambda: dialog._job is None)
        assert "已压缩 1" in dialog.status.text() and not old.exists()
        dialog.compact_button.click()
        wait_until(lambda: dialog._job is None)
        assert "节省" in dialog.status.text() and journal_path.stat().st_size < 1024**2

        source, frames = _recorded_case(tmp_path / "replay", present=True)
        shell.open_l2_replay_dialog()
        replay = shell._l2_replay_dialog
        replay.blueprint.setText(str(Path("examples/dnf_universal_adventure_runner.blueprint_v2.json").resolve()))
        replay.generate_variants_button.click()
        assert Path(replay.variants.text()).is_file() and Path(replay.variants.text()).parents[1] == output
        replay.variants.clear()
        replay.blueprint.setText(str(source))
        replay.frames.setText(str(frames))
        replay.start_button.click()
        wait_until(lambda: replay.worker is None)
        assert replay.output.parent == output and (replay.output / "replay_report.json").is_file()
        replay.close()

        spec, host = provider("http://127.0.0.1:12345")
        monkeypatch.setattr(ComputerUseDialog, "refresh_targets", lambda self: None)
        computer = ComputerUseDialog(shell, application=application, provider_host=host)
        monkeypatch.setattr(computer, "advance", lambda: None)
        assert computer.providers.currentData() == (spec.provider_id, spec.model_id)
        computer.goal.setText("验证输出目录")
        computer.inputs.setChecked(True)
        computer.any_window.setChecked(True)
        computer.start_session()
        assert computer.loop.output_dir.parent == output and computer.loop.output_dir.is_dir()
        computer.close()

        dialog.compress.setChecked(False)
        dialog.apply_button.click()
        shell.run_runtime_plan()
        wait_until(lambda: not shell._runtime_worker_is_running())
        assert shell.runtime_debug._input_evidence_path.name == CANONICAL_RUN_EVIDENCE_JSON
        assert shell.runtime_debug._input_evidence_path.is_file()
    finally:
        application.close_task_journal()
        dialog.close()
