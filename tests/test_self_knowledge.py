from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.self_knowledge import DEFAULT_SELF_ID, SelfKnowledgeError, SelfKnowledgeStore


def _prov(kind: str = "product_seed") -> dict:
    return {"source_kind": kind, "source_id": "pm1-test", "evidence_refs": [], "note": ""}


def test_pm1_self_identity_survives_reopen_and_is_not_process_project_or_release_identity(tmp_path: Path) -> None:
    store = SelfKnowledgeStore(tmp_path)
    fact = store.put_fact(
        self_id=DEFAULT_SELF_ID, fact_id="identity.product_name", category="identity", predicate="product_name",
        value="Koyori", provenance=_prov(), expected_repository_revision=0, expected_fact_revision=0,
        core_identity=True, now_ms=1000,
    )
    assert fact["self_id"] == "koyori.local"
    assert all(token not in fact["self_id"] for token in ("host", "process", "project", "V4."))
    reopened = SelfKnowledgeStore(tmp_path)
    snap = reopened.snapshot(self_id=DEFAULT_SELF_ID)
    assert snap.facts[0]["value"] == "Koyori"

    with pytest.raises(SelfKnowledgeError, match="CORE_IDENTITY_REVOKE_REQUIRES_EXPLICIT_OVERRIDE"):
        reopened.revoke_fact(
            self_id=DEFAULT_SELF_ID, fact_id="identity.product_name", provenance=_prov("manual_confirmed"),
            expected_repository_revision=1, expected_fact_revision=1, now_ms=2000,
        )

    updated = reopened.put_fact(
        self_id=DEFAULT_SELF_ID, fact_id="identity.product_name", category="identity", predicate="product_name",
        value="Koyori", provenance=_prov("manual_confirmed"), expected_repository_revision=1,
        expected_fact_revision=1, core_identity=True, now_ms=3000,
    )
    assert updated["revision"] == 2 and updated["supersedes_revision"] == 1
