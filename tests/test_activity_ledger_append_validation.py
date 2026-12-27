"""Append keeps the persisted integrity contract without validating twice."""
from concurrent.futures import ThreadPoolExecutor
import json
import time

import pytest

from automation_studio import activity_ledger as ledger
from tests.support.l09_fixtures import seed_ledger

REGRESSION_META = {"tiers": ("focused",), "area": "activity_ledger",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",)}


def append(repo, key):
    return repo.append(event_key=key, event_type=ledger.EVENT_OBSERVATION_COMMITTED,
        committed_at_ms=10, subject_ref="observation:test", outcome="FRESH",
        authority_class=ledger.AUTHORITY_READONLY_OBSERVATION)


def test_large_chain_incremental_commit_reopen_and_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "_ROW_STORAGE_THRESHOLD", 4)
    repo = ledger.ActivityLedgerRepository(tmp_path)
    for key in ("a", "b", "c"):
        append(repo, key)
    original = repo.path.read_bytes()
    with monkeypatch.context() as mp:
        def fail(*args):
            raise OSError("replace failed")
        mp.setattr(ledger.os, "replace", fail)
        with pytest.raises(OSError):
            append(repo, "d")
    assert repo.path.read_bytes() == original
    append(repo, "d")
    assert repo.path.read_bytes().startswith(b"SQLite format 3")
    append(repo, "e")
    assert append(repo, "e")[1]
    other = ledger.ActivityLedgerRepository(tmp_path)
    append(other, "f")
    assert repo.counts() == (6, 6)
    append(repo, "g")
    before = other.load()
    assert [r["event_key"] for r in before["records"]] == list("abcdefg")
    with monkeypatch.context() as mp:
        write = repo._write_rows
        def interrupted(*args):
            write(*args)
            raise OSError("interrupted")
        mp.setattr(repo, "_write_rows", interrupted)
        with pytest.raises(OSError):
            append(repo, "h")
    assert other.load() == before
    append(repo, "h")
    assert other.load()["revision"] == 8
    with ledger.closing(ledger.sqlite3.connect(repo.path)) as db, db:
        db.execute("DELETE FROM events WHERE seq=2")
    with pytest.raises(ledger.ActivityLedgerError):
        append(repo, "i")
    with pytest.raises(ledger.ActivityLedgerError):
        repo.counts()


@pytest.mark.parametrize("scenario", ["workspace", "household"])
def test_incremental_append_matches_full_validation_bytes(tmp_path, monkeypatch, record_property, scenario):
    fast = ledger.ActivityLedgerService(tmp_path / scenario / "fast")
    checked = ledger.ActivityLedgerService(tmp_path / scenario / "checked")
    seed_ledger(fast); seed_ledger(checked)
    persist = checked.repository._persist_validated_state_unlocked
    monkeypatch.setattr(checked.repository, "_persist_validated_state_unlocked",
        lambda state: persist(ledger._validate_state(state)))
    times = {"append_ms": [], "previous_full_validation_ms": []}
    for index in range(3):
        for service, label in ((fast, "append_ms"), (checked, "previous_full_validation_ms")):
            start = time.perf_counter()
            append(service.repository, f"new:{index}")
            times[label].append(1000 * (time.perf_counter() - start))
        assert fast.repository.path.read_bytes() == checked.repository.path.read_bytes()
        assert ledger._validate_state(json.loads(fast.repository.path.read_text()))["revision"] == 640 + index
    record_property("measured_ms", json.dumps(times))
    original = fast.repository.path.read_bytes()
    assert append(fast.repository, "new:0")[1] is True
    assert fast.repository.path.read_bytes() == original
    with pytest.raises(ledger.ActivityLedgerError):
        fast.repository._atomic_write_unlocked({"revision": 0})
    assert fast.repository.path.read_bytes() == original


@pytest.mark.parametrize("fault", ["corruption", "invalid_record", "write_failure"])
def test_failure_cannot_publish_a_partial_append(tmp_path, monkeypatch, fault):
    service = ledger.ActivityLedgerService(tmp_path)
    seed_ledger(service, count=2)
    repo = service.repository
    if fault == "corruption":
        state = json.loads(repo.path.read_text())
        state["records"][0]["outcome"] = "TAMPERED"
        repo.path.write_text(json.dumps(state))
    original = repo.path.read_bytes()
    if fault == "write_failure":
        def fail(*_): raise OSError("simulated replace failure")
        monkeypatch.setattr(ledger.os, "replace", fail)
    with pytest.raises((ledger.ActivityLedgerError, OSError)):
        append(repo, "bad\nkey" if fault == "invalid_record" else "new")
    assert repo.path.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))


def test_separate_repository_writers_keep_one_hash_chain(tmp_path):
    # Separate instances exercise the file lock, not a shared instance mutex.
    repos = [ledger.ActivityLedgerRepository(tmp_path) for _ in range(2)]
    def write(index):
        for n in range(3): append(repos[index], f"thread:{index}:{n}")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(write, range(2)))
    state = repos[0].load()
    assert state["revision"] == 6
    assert len({row["record_id"] for row in state["records"]}) == 6


def test_exact_bytes_required_for_incremental_append(tmp_path, monkeypatch):
    repo = ledger.ActivityLedgerRepository(tmp_path)
    append(repo, "原始记录")
    repo.path.write_text(json.dumps(repo.load(), ensure_ascii=False, indent=2), encoding="utf-8")
    append(repo, "second")
    repo.load()["records"][0]["outcome"] = "DIRTY"
    with monkeypatch.context() as mp:
        mp.setattr(ledger, "_validate_state", lambda _: pytest.fail("unchanged chain revalidated"))
        append(repo, "third")
    reopened = ledger.ActivityLedgerRepository(tmp_path).load()
    assert reopened["revision"] == 3 and reopened["records"][0]["outcome"] == "FRESH"
    assert reopened["state_hash"] == ledger._state_hash(reopened)
    stamp = repo.path.stat()
    changed = repo.path.read_bytes().replace(b"FRESH", b"STALE", 1)
    repo.path.write_bytes(changed)
    ledger.os.utime(repo.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(ledger.ActivityLedgerError, match="RECORD_HASH_MISMATCH"):
        append(repo, "fourth")
    assert repo.path.read_bytes() == changed
