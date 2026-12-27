from __future__ import annotations

from pathlib import Path

from automation_studio.persona_profile import PersonaProfileStore


def _prov() -> dict:
    return {"source_kind": "user_approved", "source_id": "owner", "evidence_refs": ["approval:1"], "note": ""}


def test_pm1_persona_revision_semantic_hash_and_reset_are_explicit(tmp_path: Path) -> None:
    store = PersonaProfileStore(tmp_path)
    one = store.put_profile(
        persona_id="koyori.default", display_name="Koyori", summary="Warm and precise",
        traits=["warm", "precise"], interaction_style={"tone": "friendly"}, values=["auditability"],
        provenance=_prov(), expected_repository_revision=0, expected_profile_revision=0, now_ms=1000,
    )
    two = store.put_profile(
        persona_id="koyori.default", display_name="Koyori", summary="Warm and precise",
        traits=["warm", "precise"], interaction_style={"tone": "friendly"}, values=["auditability"],
        provenance=_prov(), expected_repository_revision=1, expected_profile_revision=1, now_ms=9000,
    )
    assert one["revision"] == 1 and two["revision"] == 2
    assert one["content_hash"] == two["content_hash"]  # timestamps/revision are not semantic content
    assert two["supersedes_revision"] == 1

    reset = store.reset_to_default(
        persona_id="koyori.default", provenance={"source_kind": "manual_admin", "source_id": "owner", "evidence_refs": [], "note": ""},
        expected_repository_revision=2, expected_profile_revision=2, now_ms=10000,
    )
    assert reset["status"] == "reset_to_default"
    assert reset["summary"] == ""
    assert store.get("koyori.default")["status"] == "reset_to_default"
