from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from automation_studio.identity_memory_repository import state_hash
from automation_studio.persona_profile import PersonaProfileStore
from automation_studio.user_memory import UserMemoryError, UserMemoryStore


ROOT = Path(__file__).resolve().parents[1]
PM1_MODULES = (
    "identity_memory_repository.py",
    "persona_profile.py",
    "self_knowledge.py",
    "user_memory.py",
    "interaction_episode_evidence.py",
)
FORBIDDEN_IMPORT_PREFIXES = (
    "automation_studio.runtime_plan",
    "automation_studio.canonical_application_run_service",
    "automation_studio.canonical_product_run_service",
    "automation_studio.input_ownership",
    "automation_studio.strategy_memory",
    "automation_studio.learned_capability_registry",
    "automation_studio.learned_capability_package_admission",
    "automation_studio.external_agent",
    "automation_studio.ui_qt",
)


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def test_pm1_new_authority_modules_have_no_execution_strategy_lc_mcp_or_qt_imports() -> None:
    for filename in PM1_MODULES:
        imports = _imports(ROOT / "automation_studio" / filename)
        for module in imports:
            assert not any(module == prefix or module.startswith(prefix + ".") for prefix in FORBIDDEN_IMPORT_PREFIXES), (filename, module)


def test_pm1_authority_store_schema_isolation_rejects_cross_type_state(tmp_path: Path) -> None:
    persona = PersonaProfileStore(tmp_path)
    persona.put_profile(
        persona_id="koyori.default", display_name="Koyori", summary="profile", traits=[], interaction_style={}, values=[],
        provenance={"source_kind": "user_approved", "source_id": "owner", "evidence_refs": [], "note": ""},
        expected_repository_revision=0, expected_profile_revision=0, now_ms=1000,
    )
    user = UserMemoryStore(tmp_path)
    user.repository.path.parent.mkdir(parents=True, exist_ok=True)
    user.repository.path.write_bytes(persona.repository.path.read_bytes())
    with pytest.raises(UserMemoryError, match="STATE_SCHEMA_UNSUPPORTED"):
        user.snapshot(user_scope_id="local_owner")


def test_pm1_unknown_user_memory_schema_fails_closed_even_with_rehashed_payload(tmp_path: Path) -> None:
    store = UserMemoryStore(tmp_path)
    store.admit_fact(
        user_scope_id="local_owner", fact_id="pref.one", category="preference", predicate="mode", value="a",
        provenance={"source_kind": "explicit_user", "source_id": "request:1", "evidence_refs": [], "note": ""},
        expected_repository_revision=0, now_ms=1000,
    )
    raw = json.loads(store.repository.path.read_text(encoding="utf-8"))
    raw["schema"] = "future_user_memory_state_v9"
    raw["state_hash"] = state_hash(raw)
    store.repository.path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(UserMemoryError, match="STATE_SCHEMA_UNSUPPORTED"):
        store.snapshot(user_scope_id="local_owner")
