from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

import automation_studio.interaction_episode_evidence as episode_module
from automation_studio.interaction_episode_evidence import InteractionEpisodeEvidenceStore


def _hash(text: str) -> str:
    return "sha256:" + sha256(text.encode("utf-8")).hexdigest()


def test_pm1_interaction_episode_is_bounded_immutable_evidence_and_never_auto_promotes(tmp_path: Path) -> None:
    store = InteractionEpisodeEvidenceStore(tmp_path, max_records=2)
    store.record(
        episode_id="episode.1", user_scope_id="local_owner", source_kind="user_interaction",
        correlation_refs=["request:1"], evidence_hashes=[_hash("one")], expected_repository_revision=0,
        retention_ms=100, occurred_at_ms=1000,
    )
    store.record(
        episode_id="episode.2", user_scope_id="local_owner", source_kind="clarification",
        correlation_refs=["request:2"], evidence_hashes=[_hash("two")], expected_repository_revision=1,
        retention_ms=1000, occurred_at_ms=1050,
    )
    store.record(
        episode_id="episode.3", user_scope_id="local_owner", source_kind="consultation",
        correlation_refs=["request:3"], evidence_hashes=[_hash("three")], expected_repository_revision=2,
        retention_ms=1000, occurred_at_ms=1100,
    )
    snap = store.snapshot(now_ms=1100)
    assert [x["episode_id"] for x in snap.records] == ["episode.2", "episode.3"]
    with pytest.raises(TypeError):
        snap.records[0]["source_kind"] = "mutated"  # type: ignore[index]

    source = Path(episode_module.__file__).read_text(encoding="utf-8")
    assert "from automation_studio.user_memory" not in source
    assert "import automation_studio.user_memory" not in source
    assert "promote" not in {name.lower() for name in dir(InteractionEpisodeEvidenceStore)}


def test_pm1_interaction_episode_stores_hashes_not_raw_conversation_payload(tmp_path: Path) -> None:
    store = InteractionEpisodeEvidenceStore(tmp_path)
    secret = "RAW_CONVERSATION_SHOULD_NOT_BE_PERSISTED"
    store.record(
        episode_id="episode.safe", user_scope_id="local_owner", source_kind="request_submission",
        correlation_refs=["request:safe"], evidence_hashes=[_hash(secret)], expected_repository_revision=0,
        retention_ms=1000, occurred_at_ms=1000,
    )
    raw = store.repository.path.read_text(encoding="utf-8")
    assert secret not in raw
    assert _hash(secret) in raw
