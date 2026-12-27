from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import (
    AUTHORED_FIXTURE_DECISION_CLOCK_FORBIDDEN,
    CompiledBlueprintProduct,
    run_compiled_blueprint_product,
)
from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.reactive_intent_arbiter_v4212 import build_v4212_arbiter_plan


REGRESSION_META = {
    "tiers": ("focused",),
    "area": "source_hygiene_player1_preflight",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _candidate(*, expires_at_ms: int) -> dict[str, object]:
    return {
        "candidate_id": "candidate:source_hygiene",
        "intent_kind": "semantic.source_hygiene",
        "priority": 10,
        "utility": 0,
        "created_at_ms": 100,
        "expires_at_ms": expires_at_ms,
        "dedupe_key": "source_hygiene",
        "payload": {},
    }


def _compiled(plan) -> CompiledBlueprintProduct:
    return CompiledBlueprintProduct(
        source_path=Path("source_hygiene_fixture.blueprint_v2.json"),
        project=BlueprintV2Project(
            name="Source Hygiene Fixture",
            entry_node="",
        ),
        plan=plan,
    )


def test_canonical_product_rejects_positive_authored_fixture_decision_clock() -> None:
    plan = build_v4212_arbiter_plan(
        candidates=[_candidate(expires_at_ms=1000)],
        now_ms=200,
    )

    with pytest.raises(ValueError, match=AUTHORED_FIXTURE_DECISION_CLOCK_FORBIDDEN):
        run_compiled_blueprint_product(
            _compiled(plan),
            max_steps=8,
            execution_settings={"real_input": False, "dry_run": True},
        )


def test_canonical_product_accepts_runner_owned_clock_contract() -> None:
    plan = build_v4212_arbiter_plan(
        candidates=[_candidate(expires_at_ms=10**12)],
        now_ms=0,
    )

    run = run_compiled_blueprint_product(
        _compiled(plan),
        max_steps=8,
        execution_settings={"real_input": False, "dry_run": True},
    )

    assert run.result.ok is True
    output = run.result.data_outputs["arbiter"]
    assert output["decision_clock_source"] == "runner_owned_monotonic_clock"


def test_services_package_docstring_describes_current_authority_boundary() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "services"
        / "__init__.py"
    ).read_text(encoding="utf-8")
    docstring = ast.get_docstring(ast.parse(source)) or ""
    normalized = " ".join(docstring.split())

    assert "without wiring them" not in normalized
    assert "unique Runner" in normalized
    assert "do not own Blueprint" in normalized
    assert "second runtime authority" in normalized
