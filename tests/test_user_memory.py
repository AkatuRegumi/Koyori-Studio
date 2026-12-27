from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.user_memory import UserMemoryError, UserMemoryStore


def _prov(source: str = "explicit_user") -> dict:
    return {"source_kind": source, "source_id": "request:user", "evidence_refs": ["interaction:7"], "note": ""}


def test_pm1_user_memory_scope_correction_and_forget_erases_payload(tmp_path: Path) -> None:
    store = UserMemoryStore(tmp_path)
    first = store.admit_fact(
        user_scope_id="local_owner", fact_id="pref.output", category="preference", predicate="output_style",
        value={"style": "compact", "secret_marker": "VERY_PRIVATE_PAYLOAD_123"}, provenance=_prov(),
        expected_repository_revision=0, now_ms=1000,
    )
    other = store.admit_fact(
        user_scope_id="guest", fact_id="pref.output", category="preference", predicate="output_style",
        value={"style": "verbose"}, provenance=_prov(), expected_repository_revision=1, now_ms=1100,
    )
    assert first["revision"] == 1 and other["revision"] == 1
    assert len(store.snapshot(user_scope_id="local_owner").facts) == 1
    assert len(store.snapshot(user_scope_id="guest").facts) == 1

    corrected = store.correct_fact(
        user_scope_id="local_owner", fact_id="pref.output", category="preference", predicate="output_style",
        value={"style": "balanced", "secret_marker": "VERY_PRIVATE_PAYLOAD_123"}, provenance=_prov(),
        expected_repository_revision=2, expected_fact_revision=1, now_ms=2000,
    )
    assert corrected["revision"] == 2 and corrected["supersedes_revision"] == 1
    assert len(store.history(user_scope_id="local_owner", fact_id="pref.output")) == 2

    receipt = store.forget_fact(
        user_scope_id="local_owner", fact_id="pref.output", expected_repository_revision=3,
        reason_code="explicit_user_forget", now_ms=3000,
    )
    assert receipt["removed_revision_count"] == 2
    assert receipt["last_fact_revision"] == 2
    assert store.snapshot(user_scope_id="local_owner").facts == ()
    assert len(store.snapshot(user_scope_id="guest").facts) == 1
    serialized = store.repository.path.read_text(encoding="utf-8")
    assert "VERY_PRIVATE_PAYLOAD_123" not in serialized
    assert "balanced" not in serialized and "compact" not in serialized

    readded = store.admit_fact(
        user_scope_id="local_owner", fact_id="pref.output", category="preference", predicate="output_style",
        value={"style": "minimal"}, provenance=_prov(), expected_repository_revision=4,
        expected_fact_revision=2, now_ms=4000,
    )
    assert readded["revision"] == 3


def test_pm1_user_memory_rejects_episode_or_model_as_direct_admission_source(tmp_path: Path) -> None:
    store = UserMemoryStore(tmp_path)
    with pytest.raises(UserMemoryError, match="PROVENANCE_SOURCE_UNSUPPORTED"):
        store.admit_fact(
            user_scope_id="local_owner", fact_id="inferred", category="preference", predicate="likes_x",
            value=True,
            provenance={"source_kind": "interaction_episode", "source_id": "episode:1", "evidence_refs": [], "note": ""},
            expected_repository_revision=0, now_ms=1000,
        )
