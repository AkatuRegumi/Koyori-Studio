"""G0.2 storage boundaries; S2 suites separately exercise the Canonical chain."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading

import pytest

from automation_studio.resident_run_journal import (
    ABORTED_HOST_RESTART, HOST_RESTART_INPUT_SAFETY_UNCERTAIN,
    ResidentRunJournalError, ResidentRunJournalRepository,
)

REGRESSION_META = {"tiers": ("focused",), "area": "b4_g02_journal_transactions", "serial": True,
                   "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}
ROOT = Path(__file__).resolve().parents[1]


def admitted(path, real=True):
    repository = ResidentRunJournalRepository(path)
    repository.begin_host_epoch(host_epoch="old", host_id="fixture", process_id=os.getpid(), started_at_ms=1)
    repository.mark_run_admitted(host_epoch="old", run_id="run", execution_mode="dry_run",
        source_blueprint_path="storage-fixture", admitted_at_ms=2, may_have_real_input=real)
    repository.record_execution_evidence(host_epoch="old", evidence={"event": "node_enter",
        "run_id": "run", "node_id": "first", "tick_index": 1})
    return repository


def legacy_file(tmp_path):
    source = admitted(tmp_path / "source.db")
    payload = source.read()
    payload["history"] = [{"migration_fixture": {"unicode": "保留", "unknown_field": [None, 1, False]}}]
    payload["safety"] = {"blocked": True, "reason": "EXISTING_BLOCK", "run_id": "earlier", "input_safety_uncertain": True}
    file = tmp_path / "legacy.json"
    file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return file, payload


def test_legacy_read_does_not_upgrade_and_first_write_preserves_original(tmp_path):
    file, before = legacy_file(tmp_path)
    raw = file.read_bytes()
    repository = ResidentRunJournalRepository(file)
    assert repository.read() == before
    assert file.read_bytes() == raw and not list(tmp_path.glob("*.legacy-*"))
    result = repository.begin_host_epoch(host_epoch="new", host_id="new", process_id=os.getpid(), started_at_ms=3)
    assert result.recovered_terminal_reason == ABORTED_HOST_RESTART
    assert result.safety_blocked and result.input_safety_uncertain
    assert file.read_bytes().startswith(b"SQLite format 3\x00")
    assert [p.read_bytes() for p in tmp_path.glob("legacy.json.legacy-*.json")] == [raw]
    snapshot = ResidentRunJournalRepository(file).read()
    assert snapshot["revision"] == before["revision"] + 1
    assert snapshot["history"][0] == before["history"][0]
    assert snapshot["history"][-1]["run_id"] == "run"
    assert snapshot["history"][-1]["terminal_reason"] == ABORTED_HOST_RESTART
    assert snapshot["safety"]["reason"] == HOST_RESTART_INPUT_SAFETY_UNCERTAIN
    assert result.to_dict()["authorization_restored"] is False
    assert result.to_dict()["input_ownership_restored"] is False


def test_hot_update_never_reads_or_rewrites_snapshot_and_uses_extra_sync(tmp_path, monkeypatch):
    repository = admitted(tmp_path / "journal.json", real=False)
    before = repository.read()
    original_database = repository._database
    sql = []
    @contextmanager
    def database(*args, **kwargs):
        with original_database(*args, **kwargs) as connection:
            assert connection.execute("PRAGMA synchronous").fetchone()[0] == 3
            assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
            connection.set_trace_callback(sql.append)
            yield connection
    monkeypatch.setattr(repository, "_database", database)
    def forbidden(*args, **kwargs):
        pytest.fail("hot event attempted whole-snapshot work")
    monkeypatch.setattr(repository, "read", forbidden)
    monkeypatch.setattr(repository, "_write_locked", forbidden)
    repository.record_execution_evidence(host_epoch="old", evidence={"event": "node_exit",
        "run_id": "run", "node_id": "first", "tick_index": 1, "outcome": "success"})
    assert not any("DELETE FROM" in statement or "ORDER BY position" in statement for statement in sql)
    fresh = ResidentRunJournalRepository(repository.path).read()
    assert fresh["revision"] == before["revision"] + 1
    assert fresh["active_run"]["steps"][0]["execution_returned"]
    assert fresh["active_run"]["steps"][0]["outcome"] == "success"


def test_event_connection_reused_across_worker_and_terminal_closes_it(tmp_path):
    repository = admitted(tmp_path / "journal.json", real=False)
    connection = repository._event_connection
    revision = repository.read()["revision"]
    errors = []
    def worker():
        try:
            repository.record_execution_evidence(host_epoch="old", evidence={"event":"node_exit",
                "run_id":"run", "node_id":"first", "tick_index":1, "outcome":"success"})
        except Exception as exc:
            errors.append(exc)
    thread = threading.Thread(target=worker)
    thread.start(); thread.join(5)
    assert not thread.is_alive() and not errors
    assert repository._event_connection is connection
    assert not connection.in_transaction
    assert connection.execute("PRAGMA synchronous").fetchone()[0] == 3
    fresh = ResidentRunJournalRepository(repository.path).read()
    assert fresh["revision"] == revision + 1 and fresh["active_run"]["steps"][0]["execution_returned"]
    repository.mark_run_terminal(host_epoch="old", run_id="run", terminal_reason="fixture_completed",
        terminal_at_ms=5, cleanup_complete=True, terminal_input_release_confirmed=True)
    assert repository._event_connection is None
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
    assert ResidentRunJournalRepository(repository.path).read()["history"][-1]["terminal_input_release_confirmed"]


@pytest.mark.parametrize("boundary", ["epoch", "shutdown"])
def test_event_connection_closes_at_host_boundary_without_restoring_input(tmp_path, boundary):
    repository = admitted(tmp_path / "journal.json")
    connection = repository._event_connection
    if boundary == "epoch":
        result = repository.begin_host_epoch(host_epoch="new", host_id="new", process_id=os.getpid(), started_at_ms=8)
        assert result.recovered_terminal_reason == ABORTED_HOST_RESTART
        assert result.input_safety_uncertain and result.safety_blocked
        assert not result.to_dict()["authorization_restored"]
    else:
        repository.mark_host_state(host_epoch="old", state="STOPPED", updated_at_ms=8, shutdown_confirmed=True)
    assert repository._event_connection is None
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_sqlite_rejected_write_is_atomic_and_propagates(tmp_path, monkeypatch):
    repository = admitted(tmp_path / "journal.json")
    before = repository.read()
    original = repository._database
    @contextmanager
    def reject(*args, **kwargs):
        with original(*args, **kwargs) as connection:
            connection.set_authorizer(lambda action, table, *_:
                sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_INSERT and table == "steps" else sqlite3.SQLITE_OK)
            yield connection
    monkeypatch.setattr(repository, "_database", reject)
    with pytest.raises(ResidentRunJournalError, match="WRITE_FAILED"):
        repository.record_execution_evidence(host_epoch="old", evidence={"event": "node_exit",
            "run_id": "run", "node_id": "first", "tick_index": 1})
    assert ResidentRunJournalRepository(repository.path).read() == before


def test_sqlite_write_refusal_stops_canonical_runner_before_input(tmp_path, monkeypatch):
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunService, CanonicalApplicationRunRequest,
    )
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from tests.test_b4_g0_control_baseline import ASSETS, MeasuredInput, Window
    original = ResidentRunJournalRepository._database
    refused = []
    def authorize(action, table, *_):
        if action == sqlite3.SQLITE_INSERT and table == "steps" and not refused:
            refused.append(True)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    @contextmanager
    def reject(self, *args, **kwargs):
        with original(self, *args, **kwargs) as connection:
            connection.set_authorizer(authorize)
            yield connection
    measured = MeasuredInput()
    service = CanonicalApplicationRunService(journal_path=tmp_path / "journal.json")
    try:
        ticket = service.reserve(CanonicalApplicationRunRequest(
            project_path=ASSETS / "tap_10hz.blueprint_v2.json", strategy_memory_commit_authorized=False))
        monkeypatch.setattr(ResidentRunJournalRepository, "_database", reject)
        outcome = service.execute(ticket,
            services=RuntimeServiceBundle(input_service=measured, input_window_service=Window()))
        receipt = outcome.receipt.to_dict()
        assert not receipt["ok"] and "RESIDENT_RUN_JOURNAL_WRITE_FAILED" in receipt["error"]
        assert receipt["runner_started"] and receipt["unique_runner"] and not receipt["second_runner"]
        assert not measured.events and not measured.held
        assert refused == [True]
        assert receipt["terminal_cleanup_receipt"]["cleanup_complete"]
        assert receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
        snapshot = ResidentRunJournalRepository(tmp_path / "journal.json").read()
        assert not snapshot["active_run"]
        assert snapshot["history"][-1]["run_id"] == receipt["run_id"]
        assert not snapshot["history"][-1]["steps"]
    finally:
        service.close_task_journal()


@pytest.mark.parametrize("mode", ["during_insert", "before_commit", "after_commit"])
def test_real_writer_exit_recovers_atomic_event_and_blocks_uncertain_input(tmp_path, mode):
    file = tmp_path / "journal.json"
    repository = admitted(file)
    before = repository.read()
    child = subprocess.run([sys.executable, "-B", "-m", "tests.test_b4_g02_journal_transactions", "transaction", str(file), mode], cwd=ROOT)
    assert child.returncode == 72
    snapshot = ResidentRunJournalRepository(file).read()
    committed = mode == "after_commit"
    assert snapshot["revision"] == before["revision"] + int(committed)
    assert len(snapshot["active_run"]["steps"]) == 1 + int(committed)
    with sqlite3.connect(file) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    result = repository.begin_host_epoch(host_epoch="restarted", host_id="new", process_id=os.getpid(), started_at_ms=4)
    recovered = repository.read()
    assert result.recovered_terminal_reason == ABORTED_HOST_RESTART
    assert result.safety_reason == HOST_RESTART_INPUT_SAFETY_UNCERTAIN
    assert recovered["history"][-1]["terminal_reason"] == ABORTED_HOST_RESTART
    assert not recovered["active_run"]
    assert result.to_dict()["runtime_resume_attempted"] is False
    assert result.to_dict()["authorization_restored"] is False


@pytest.mark.parametrize("mode", ["during_import", "before_publish", "after_publish"])
def test_migration_process_exit_keeps_one_authority_and_exact_original(tmp_path, mode):
    file, before = legacy_file(tmp_path)
    raw = file.read_bytes()
    child = subprocess.run([sys.executable, "-B", "-m", "tests.test_b4_g02_journal_transactions", "migration", str(file), mode], cwd=ROOT)
    assert child.returncode == 72
    if mode in {"before_publish", "during_import"}:
        assert file.read_bytes() == raw
        assert ResidentRunJournalRepository(file).read() == before
    else:
        assert file.read_bytes().startswith(b"SQLite format 3\x00")
        assert ResidentRunJournalRepository(file).read()["history"][-1]["terminal_reason"] == ABORTED_HOST_RESTART
    assert raw in [p.read_bytes() for p in tmp_path.glob("legacy.json.legacy-*.json")]
    result = ResidentRunJournalRepository(file).begin_host_epoch(host_epoch="final", host_id="final", process_id=os.getpid(), started_at_ms=5)
    assert result.safety_blocked
    snapshot = ResidentRunJournalRepository(file).read()
    assert sum(run.get("run_id") == "run" for run in snapshot["history"]) == 1


def test_failed_migration_keeps_original_and_does_not_select_temp(tmp_path, monkeypatch):
    file, before = legacy_file(tmp_path)
    raw = file.read_bytes()
    repository = ResidentRunJournalRepository(file)
    original = os.replace
    def failure(source, target):
        if Path(target) == file:
            raise OSError("migration publication refused")
        return original(source, target)
    monkeypatch.setattr(os, "replace", failure)
    with pytest.raises(ResidentRunJournalError, match="WRITE_FAILED"):
        repository.mark_host_state(host_epoch="old", state="IDLE", updated_at_ms=8)
    assert file.read_bytes() == raw
    assert repository.read() == before
    assert list(tmp_path.glob(".legacy.json.migration-*.sqlite"))


def crash_worker(operation, file, mode):
    if operation == "migration":
        if mode == "during_import":
            connect = sqlite3.connect
            class ImportConnection(sqlite3.Connection):
                def execute(self, sql, parameters=()):
                    result = super().execute(sql, parameters)
                    if sql.startswith("INSERT OR REPLACE INTO state"):
                        os._exit(72)
                    return result
            sqlite3.connect = lambda *args, **kwargs: connect(*args, **kwargs, factory=ImportConnection)
        original = os.replace
        def publication(source, target):
            if Path(target) == file and mode == "before_publish":
                os._exit(72)
            result = original(source, target)
            if Path(target) == file and mode == "after_publish":
                os._exit(72)
            return result
        os.replace = publication
        ResidentRunJournalRepository(file).begin_host_epoch(host_epoch="child", host_id="child", process_id=os.getpid(), started_at_ms=3)
    else:
        original = sqlite3.connect
        class Connection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                result = super().execute(sql, parameters)
                if sql.startswith("INSERT OR REPLACE INTO steps") and mode == "during_insert":
                    os._exit(72)
                return result
            def __exit__(self, *args):
                if mode == "before_commit":
                    os._exit(72)
                result = super().__exit__(*args)
                if mode == "after_commit":
                    os._exit(72)
                return result
        def connection(*args, **kwargs):
            c = original(*args, **kwargs, factory=Connection)
            c.execute("PRAGMA cache_size=4")  # Force a real rollback/spill boundary.
            return c
        sqlite3.connect = connection
        ResidentRunJournalRepository(file).record_execution_evidence(host_epoch="old", evidence={
            "event": "node_exit", "run_id": "run", "node_id": "second", "tick_index": 2,
            "dispatch_receipt": {"storage_load_fixture": "x" * 100_000}})
    raise AssertionError("crash boundary not reached")


if __name__ == "__main__":
    crash_worker(sys.argv[1], Path(sys.argv[2]), sys.argv[3])
