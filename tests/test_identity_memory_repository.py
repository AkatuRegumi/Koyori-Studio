from __future__ import annotations

import json
from pathlib import Path

import pytest

from automation_studio.identity_memory_repository import (
    IdentityMemoryRepositoryError,
    default_identity_memory_root,
    resolve_identity_memory_repository_location,
)
from automation_studio.persona_profile import PersonaProfileStore
from automation_studio.user_memory import UserMemoryStore


def _prov(kind: str = "user_approved") -> dict:
    return {"source_kind": kind, "source_id": "test-source", "evidence_refs": [], "note": ""}


def test_pm1_relocatable_root_and_separate_authority_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.delenv("AUTOMATION_STUDIO_IDENTITY_MEMORY_ROOT", raising=False)
    location = resolve_identity_memory_repository_location()
    assert location.source == "application_data_root_env"
    assert Path(location.root) == (tmp_path / "data" / "identity_memory").resolve()
    assert default_identity_memory_root() == Path(location.root)

    persona = PersonaProfileStore()
    user = UserMemoryStore()
    assert persona.repository.path != user.repository.path
    assert persona.repository.path.parent.name == "persona"
    assert user.repository.path.parent.name == "user_memory"
    assert persona.repository.diagnostics()["shared_authority_store"] is False


def test_pm1_repository_cas_corruption_fail_closed_and_immutable_snapshot(tmp_path: Path) -> None:
    store = PersonaProfileStore(tmp_path)
    record = store.put_profile(
        persona_id="koyori.default",
        display_name="Koyori",
        summary="Stable profile",
        traits=["careful"],
        interaction_style={"verbosity": "compact"},
        values=["canonical_execution"],
        provenance=_prov(),
        expected_repository_revision=0,
        expected_profile_revision=0,
        now_ms=1000,
    )
    assert record["revision"] == 1
    with pytest.raises(Exception):
        store.put_profile(
            persona_id="koyori.default",
            display_name="Koyori",
            summary="stale",
            traits=["careful"],
            interaction_style={},
            values=[],
            provenance=_prov(),
            expected_repository_revision=0,
            expected_profile_revision=1,
            now_ms=2000,
        )

    snapshot = store.snapshot()
    with pytest.raises(TypeError):
        snapshot.profiles[0]["summary"] = "mutated"  # type: ignore[index]
    assert store.get("koyori.default")["summary"] == "Stable profile"

    raw = json.loads(store.repository.path.read_text(encoding="utf-8"))
    raw["revision"] = 99
    store.repository.path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(IdentityMemoryRepositoryError):
        store.snapshot()
