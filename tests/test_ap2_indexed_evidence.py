import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from automation_studio import autonomous_practice_episode as ap2
from tests.test_v4345_supervised_autonomous_practice_session import _service
from tests.test_v4347_practice_learning_feedback import _episode_fields


def episode(n, session="exam"):
    fields = _episode_fields(session_id=session, sequence=n, outcome=ap2.OUTCOME_FAILURE, reason="FAILED")
    return ap2.build_autonomous_practice_episode(**fields)


def test_cursor_pages_follow_durable_order_across_sessions(tmp_path):
    service = ap2.AutonomousPracticeEpisodeProjectionService(tmp_path)
    for record in (episode(1), episode(1, "other"), episode(2), episode(3)):
        service.store.append(record)
    page = service.query(after_seq=0, session_id="exam", limit=2, summary_only=True)
    assert [r["attempt_sequence"] for r in page["records"]] == [1, 2]
    assert page["next_seq"] == 3
    page = service.query(after_seq=page["next_seq"], session_id="exam")
    assert [r["attempt_sequence"] for r in page["records"]] == [3]
    assert service.query(after_seq=4)["next_seq"] == 4
    assert service.query(limit=1)["records"][0]["attempt_sequence"] == 3
    with pytest.raises(ap2.AutonomousPracticeEpisodeError, match="CURSOR_INVALID"):
        service.query(after_seq=-1)


def test_session_writer_flushes_on_query_and_exit(tmp_path):
    from threading import Event, get_ident

    service = ap2.AutonomousPracticeEpisodeProjectionService(tmp_path)
    gate = Event()
    entered = Event()
    owner = get_ident()

    def append(*, number):
        assert get_ident() != owner
        entered.set()
        assert gate.wait(5)
        service.store.append(episode(number))

    with service.store.session_writer() as submit:
        submit(append, number=1)
        assert entered.wait(3)
        gate.set()
        assert service.query(session_id="exam")["record_count"] == 1
        submit(append, number=2)
    assert service.recent()["record_count"] == 2


def test_atomic_probe_handoff_is_single_use_and_rejects_source_drift(tmp_path):
    from automation_studio.canonical_product_run_service import (
        _AtomicCompileHandoff, _SessionAtomicSource, probe_exact_atomic_keypress_compatibility_product,
    )
    from tests.test_atomic_input_product_real_dispatch_hotfix import _write_atomic_blueprint

    path = _write_atomic_blueprint(tmp_path / "key.blueprint_v2.json").resolve()
    saved = _SessionAtomicSource(_AtomicCompileHandoff.fingerprint(path))
    token = _AtomicCompileHandoff(saved)
    assert probe_exact_atomic_keypress_compatibility_product(path, _handoff=token)[0]
    assert token.take(path) is not None
    assert token.take(path) is None
    warm = _AtomicCompileHandoff(saved)
    assert warm.take(path) is not None
    assert warm.take(path) is None
    token = _AtomicCompileHandoff(saved)
    assert probe_exact_atomic_keypress_compatibility_product(path, _handoff=token)[0]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="CANONICAL_COMPILE_SOURCE_CHANGED"):
        _AtomicCompileHandoff(saved).probe(path)
    with pytest.raises(ValueError, match="CANONICAL_COMPILE_SOURCE_CHANGED"):
        token.take(path)
    assert token.take(path) is None


def test_scoring_snapshot_reuses_only_intact_rows(tmp_path, monkeypatch):
    store = ap2.AutonomousPracticeEpisodeEvidenceStore(tmp_path)
    first = episode(1)
    target = first["environment"]["target_profile_id"]
    store.append(first)
    seen = []
    decode = store._decode
    monkeypatch.setattr(store, "_decode", lambda row: seen.append(row[2]) or decode(row))
    original, = store.scoring_snapshot(target)
    store.append(episode(2))
    assert store.scoring_snapshot(target)[0] is original
    assert len(seen) == 2
    with sqlite3.connect(store.repository.path.with_suffix(".sqlite3")) as db:
        db.execute("UPDATE episodes SET body=x'00' WHERE rowid=1")
    db.close()
    with pytest.raises(ap2.AutonomousPracticeEpisodeError, match="RECORD_INVALID"):
        store.scoring_snapshot(target)


def test_legacy_read_import_and_conflicts(tmp_path):
    service = ap2.AutonomousPracticeEpisodeProjectionService(tmp_path)
    store = service.store
    old = store.repository.path
    old.parent.mkdir(parents=True)
    state = dict(ap2._empty_state(), revision=1, records=[episode(1)])
    state["state_hash"] = ap2.state_hash(state)
    original = json.dumps(state, indent=2).encode()
    old.write_bytes(original)
    assert store.snapshot().state_hash == state["state_hash"]
    assert not old.with_suffix(".sqlite3").exists()
    assert store.append(episode(2))["repository_revision"] == 2
    assert old.read_bytes() == original
    reopened = ap2.AutonomousPracticeEpisodeEvidenceStore(tmp_path, max_records=2)
    assert reopened.append(episode(1))["idempotent"]
    assert reopened.diagnostics()["full"]
    conflict = episode(1)
    conflict["outcome"]["reason"] = "OTHER"
    conflict["content_hash"] = ap2.compute_autonomous_practice_episode_content_hash(conflict)
    with pytest.raises(ap2.AutonomousPracticeEpisodeError, match="KEY_CONFLICT"):
        reopened.append(conflict)
    with pytest.raises(ap2.AutonomousPracticeEpisodeError, match="REPOSITORY_FULL"):
        reopened.append(episode(3))
    assert reopened.snapshot().repository_revision == 2
    assert service.recent(limit=1)["records"] == [episode(2)]
    old.write_bytes(original + b" ")
    with pytest.raises(ap2.AutonomousPracticeEpisodeError, match="LEGACY_CHANGED"):
        reopened.append(episode(1))


def test_append_and_session_query_do_not_decode_unrelated_history(tmp_path, monkeypatch):
    service = ap2.AutonomousPracticeEpisodeProjectionService(tmp_path)
    store = service.store
    with ThreadPoolExecutor(4) as pool:
        commits = list(pool.map(lambda n: ap2.AutonomousPracticeEpisodeEvidenceStore(tmp_path).append(episode(n)), range(1, 21)))
    assert sorted(r["repository_revision"] for r in commits) == list(range(1, 21))
    seen = []
    decode = store._decode
    monkeypatch.setattr(store, "_decode", lambda row: seen.append(row[2]) or decode(row))
    store.append(episode(21, "new"))
    assert seen == []
    result = service.query(session_id="new")
    assert seen == ["new"]
    result["records"][0]["session_id"] = "changed"
    assert service.query(session_id="new")["records"] == [episode(21, "new")]
    assert not store.experience_records("another.target")
    with sqlite3.connect(store.repository.path.with_suffix(".sqlite3")) as db:
        db.execute("UPDATE episodes SET body = x'00' WHERE session_id='new'")
    db.close()
    with pytest.raises(ap2.AutonomousPracticeEpisodeError, match="RECORD_INVALID"):
        service.query(session_id="new")


@pytest.mark.parametrize("active", ["", "current"])
def test_exhausted_session_still_checks_host_cleanup(tmp_path, monkeypatch, active):
    service, _, host, _, _ = _service(tmp_path)
    host.active_run_id = active
    monkeypatch.setattr(host, "snapshot", lambda run_id: SimpleNamespace(terminal=True))
    monkeypatch.setattr(service, "_remaining_ms", lambda request: 0)
    cancelled = []
    monkeypatch.setattr(service, "_canonical_cancel", lambda run, reason: cancelled.append(reason))
    _, error = service._wait_canonical_terminal(None, "current")
    assert cancelled == ["PRACTICE_SESSION_DURATION_BUDGET_EXHAUSTED"]
    assert error == ("PRACTICE_SESSION_CANONICAL_CLEANUP_UNCONFIRMED" if active else "")
