from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json

import pytest

from automation_studio import strategy_memory_repository
from automation_studio.strategy_memory import STRATEGY_EPISODE_SCHEMA, VerifiedStrategyMemoryStore
from automation_studio.strategy_memory_repository import (
    DurableStrategyRepository,
    build_durable_strategy_state,
    migrate_durable_strategy_state,
    validate_durable_strategy_state,
)


def _episode(episode_id, strategy_id="baseline"):
    return {
        "schema": STRATEGY_EPISODE_SCHEMA,
        "episode_id": episode_id,
        "memory_scope_id": "cas-test",
        "strategy_set_revision": "strategies-v1",
        "strategy_id": strategy_id,
        "duration_ms": 125,
        "verified": True,
        "success": True,
        "evidence": {"observations": ["已到达", "λ"]},
    }


def _initialized_store(repository=None):
    store = VerifiedStrategyMemoryStore(durable_repository=repository)
    receipt = store.compare_and_swap_commit(
        _episode("first"), expected_revision=0, max_history_per_signature=1,
    )
    assert receipt["committed"]
    return store


def _legacy_hash(state):
    payload = {key: deepcopy(value) for key, value in state.items() if key != "state_hash"}
    encoded = json.dumps(
        payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def test_legacy_hash_and_pretty_file_survive_cas_with_compact_output(tmp_path):
    snapshot = _initialized_store().snapshot()
    state = build_durable_strategy_state(
        revision=1, episodes=snapshot["episodes"],
        performance=snapshot["performance"], commit_receipts=snapshot["commit_receipts"],
    )
    assert state["state_hash"] == _legacy_hash(state)
    legacy = json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    path = tmp_path / "verified_strategy_memory_v1.json"
    path.write_bytes(legacy.encode("utf-8"))
    repository = DurableStrategyRepository(path)
    loaded = repository.load()
    assert loaded.ok and loaded.found
    assert loaded.state == state
    assert path.read_bytes() == legacy.encode("utf-8")

    store = VerifiedStrategyMemoryStore(durable_repository=repository)
    receipt = store.compare_and_swap_commit(
        _episode("second"), expected_revision=1, max_history_per_signature=2,
    )
    assert receipt["committed_revision"] == 2
    assert receipt["durable_persisted"] is True
    saved = repository.load().state
    assert saved["episodes"][0] == state["episodes"][0]
    assert saved["state_hash"] == _legacy_hash(saved)
    encoded = json.dumps(
        saved, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ) + "\n"
    assert path.read_bytes() == encoded.encode("utf-8")


def test_durable_state_apis_detach_and_cas_writes_the_validated_state(tmp_path, monkeypatch):
    snapshot = _initialized_store().snapshot()
    state = build_durable_strategy_state(
        revision=1, episodes=snapshot["episodes"],
        performance=snapshot["performance"], commit_receipts=snapshot["commit_receipts"],
    )
    original = deepcopy(state)
    snapshot["episodes"][0]["evidence"]["observations"].clear()
    for project in (migrate_durable_strategy_state, validate_durable_strategy_state):
        projected = project(state)
        projected["episodes"][0]["evidence"]["observations"].clear()
    assert state == original

    repository = DurableStrategyRepository(tmp_path / "strategy.json")
    file_lock = repository._exclusive_file_lock

    @contextmanager
    def mutate_caller_state_at_lock():
        state["episodes"][0]["evidence"]["observations"].clear()
        with file_lock():
            yield

    with monkeypatch.context() as patch:
        patch.setattr(repository, "_exclusive_file_lock", mutate_caller_state_at_lock)
        result = repository.compare_and_swap_write(state, expected_revision=0)
    assert result.ok and result.committed
    assert repository.load().state == original


def test_snapshots_and_loaded_state_cannot_mutate_memory(tmp_path):
    repository = DurableStrategyRepository(tmp_path / "strategy.json")
    store = _initialized_store(repository)
    before = store.snapshot()
    snapshot = store.snapshot()
    loaded = repository.load().state
    for view in (snapshot, loaded):
        view["episodes"][0]["evidence"]["observations"].clear()
        view["performance"][0]["verified_durations_ms"].append(999)
        view["commit_receipts"][0]["episode_id"] = "mutated"
    selection = store.immutable_snapshot()
    selection["performance"][0]["successful_durations_ms"].clear()

    assert store.snapshot() == before
    assert store.immutable_snapshot()["performance"] == before["performance"]
    assert VerifiedStrategyMemoryStore(durable_repository=repository).snapshot() == before


@pytest.mark.parametrize("strategy_id", ("baseline", "new"))
def test_atomic_replace_failure_restores_history_and_performance(tmp_path, monkeypatch, strategy_id):
    repository = DurableStrategyRepository(tmp_path / "strategy.json")
    store = _initialized_store(repository)
    before = store.snapshot()
    saved_bytes = repository.path.read_bytes()

    def fail_replace(source, destination):
        assert source.stat().st_size > 0
        assert destination == repository.path
        raise OSError("injected replace failure")

    with monkeypatch.context() as patch:
        patch.setattr(strategy_memory_repository.os, "replace", fail_replace)
        result = store.compare_and_swap_commit(
            _episode("second", strategy_id), expected_revision=1, max_history_per_signature=1,
        )
    assert result["error_code"] == "DURABLE_STRATEGY_REPOSITORY_ATOMIC_WRITE_FAILED"
    assert result["durable_repository"]["detail"] == "injected replace failure"
    assert result["committed"] is False
    after = store.snapshot()
    assert after.pop("durable_repository")["blocked"] is True
    assert before.pop("durable_repository")["blocked"] is False
    assert after == before
    assert repository.path.read_bytes() == saved_bytes
    assert not list(tmp_path.glob("*.tmp"))


def test_cas_rejects_corrupted_old_state_without_overwriting(tmp_path):
    repository = DurableStrategyRepository(tmp_path / "strategy.json")
    _initialized_store(repository)
    current = repository.load().state
    proposed = build_durable_strategy_state(
        revision=2, episodes=current["episodes"],
        performance=current["performance"], commit_receipts=current["commit_receipts"],
    )
    current["episodes"][0]["evidence"]["observations"].clear()
    corrupted = json.dumps(current, indent=2).encode("utf-8")
    repository.path.write_bytes(corrupted)

    loaded = repository.load()
    assert not loaded.ok and loaded.blocked
    assert loaded.error_code == "DURABLE_STRATEGY_STATE_HASH_MISMATCH"
    result = repository.compare_and_swap_write(proposed, expected_revision=1)
    assert not result.ok and not result.committed
    assert result.error_code == loaded.error_code
    assert repository.path.read_bytes() == corrupted
