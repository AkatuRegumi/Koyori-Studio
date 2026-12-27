from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.phase18g_higher_model_resolution_gate import (
    FIXTURE_PROVIDER_TIMEOUT_MS,
    _clarification_for_chain,
    _wait_host_submission_ready,
    run_gate,
)
from automation_studio.resident_local_control import CONTROL_HEALTH
from automation_studio.resident_higher_model_resolution import (
    HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA,
    ResidentHigherModelResolutionError,
    ResidentHigherModelResolutionPolicy,
    strict_higher_model_response,
)


REGRESSION_META = {
    "tiers": ["full"],
    "area": "resident_external_provider_gate",
    "serial": True,
    "parallel_safe": False,
    "writes": [],
    "source_chain": False,
    "materializes_shared_artifact": False,
}


def _valid_response(**overrides):
    payload = {
        "schema": HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA,
        "summary": "A bounded higher-model advisory result.",
        "recommendations": ["Use one already-registered harmless capability."],
        "suggested_capability_ids": ["core.log"],
        "confidence": 0.98,
        "resolution_possible": True,
        "requires_human": False,
    }
    payload.update(overrides)
    return payload


def test_phase18g_policy_is_hard_capped_to_one_attempt_and_has_zero_execution_authority():
    policy = ResidentHigherModelResolutionPolicy(
        enabled=True,
        provider_id="provider.test.higher",
        model_id="model.test.higher",
        timeout_ms=5000,
        max_attempts=1,
    )
    view = policy.to_dict()
    assert view["max_attempts"] == 1
    assert view["recursive_higher_model_allowed"] is False
    assert view["desktop_browser_authority"] is False
    assert view["desktop_authority"] is False
    assert view["tool_authority"] is False
    assert view["blueprint_mutation"] is False
    assert view["runtime_plan_generation"] is False
    assert view["runner_creation"] is False
    assert view["input_authority"] is False
    assert view["shell_authority"] is False
    assert view["memory_write"] is False
    assert view["human_intervention_is_terminal_fallback"] is True

    with pytest.raises(ValueError, match="RESIDENT_HIGHER_MODEL_POLICY_ATTEMPTS_INVALID"):
        ResidentHigherModelResolutionPolicy(
            enabled=True,
            provider_id="provider.test.higher",
            model_id="model.test.higher",
            max_attempts=2,
        )


def test_phase18g_strict_response_accepts_exact_terminal_resolution_contract():
    result = strict_higher_model_response(_valid_response())
    assert result["suggested_capability_ids"] == ["core.log"]
    assert result["confidence"] == pytest.approx(0.98)
    assert result["resolution_possible"] is True
    assert result["requires_human"] is False


def test_phase18g_strict_response_rejects_ambiguous_or_recursive_terminal_state():
    for resolution_possible, requires_human in ((True, True), (False, False)):
        with pytest.raises(ResidentHigherModelResolutionError) as exc:
            strict_higher_model_response(
                _valid_response(
                    resolution_possible=resolution_possible,
                    requires_human=requires_human,
                )
            )
        assert exc.value.code == "HIGHER_MODEL_RESPONSE_TERMINAL_FLAGS_CONFLICT"


def test_phase18g_strict_response_rejects_non_json_number_or_out_of_range_confidence():
    for value in ("0.9", True, -0.1, 1.1, float("nan"), float("inf")):
        with pytest.raises(ResidentHigherModelResolutionError) as exc:
            strict_higher_model_response(_valid_response(confidence=value))
        assert exc.value.code == "HIGHER_MODEL_RESPONSE_CONFIDENCE_INVALID"


def test_phase18g_strict_response_rejects_extra_fields_and_bad_capability_ids():
    with pytest.raises(ResidentHigherModelResolutionError) as exc:
        strict_higher_model_response(_valid_response(unexpected="nope"))
    assert exc.value.code == "HIGHER_MODEL_RESPONSE_ADDITIONAL_FIELD"

    with pytest.raises(ResidentHigherModelResolutionError) as exc:
        strict_higher_model_response(_valid_response(suggested_capability_ids=["core.log;rm"]))
    assert exc.value.code == "HIGHER_MODEL_RESPONSE_CAPABILITY_ID_INVALID"


def test_phase18g_ollama_worker_supports_terminal_schema_without_desktop_or_recursive_authority():
    from provider_workers import ollama_goal_model_worker as worker

    contract = {
        "schema_id": HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA,
        "max_recommendations": 12,
        "max_suggested_capabilities": 16,
        "confidence_minimum": 0.0,
        "confidence_maximum": 1.0,
    }
    schema = worker._candidate_json_schema(contract)
    assert isinstance(schema, dict)
    assert schema["properties"]["resolution_possible"]["type"] == "boolean"
    assert schema["properties"]["requires_human"]["type"] == "boolean"
    instructions = worker._system_instructions(contract, schema)
    assert "may not ask another clarification question" in instructions
    assert "may not delegate recursively" in instructions
    assert "browser, desktop, tool, Blueprint, RuntimePlan, Runner, input, shell, code execution" in instructions



def test_phase18g_gate_correlates_pending_clarification_by_root_parent_and_depth():
    class FakeClient:
        def request(self, operation, payload):
            assert payload == {"limit": 20}
            return {
                "ok": True,
                "result": {
                    "count": 2,
                    "clarifications": [
                        {
                            "clarification_id": "wanted",
                            "root_request_id": "root.a.0",
                            "parent_request_id": "root.a.1",
                            "chain_depth": 2,
                            "status": "PENDING_USER_REPLY",
                        },
                        {
                            "clarification_id": "foreign-last",
                            "root_request_id": "root.b.0",
                            "parent_request_id": "root.b.1",
                            "chain_depth": 2,
                            "status": "PENDING_USER_REPLY",
                        },
                    ],
                },
            }

    match, diagnostic = _clarification_for_chain(
        FakeClient(),
        root_request_id="root.a.0",
        expected_parent_request_id="root.a.1",
        expected_chain_depth=2,
    )
    assert match["clarification_id"] == "wanted"
    assert diagnostic["match_count"] == 1
    assert diagnostic["candidate_identities"][-1]["clarification_id"] == "foreign-last"


def test_phase18g_waits_for_resident_host_submission_ready_after_run_terminal():
    class FakeClient:
        def __init__(self):
            self.calls = 0

        def request(self, operation, payload):
            assert operation == CONTROL_HEALTH
            assert payload == {}
            self.calls += 1
            if self.calls == 1:
                return {
                    "ok": True,
                    "result": {
                        "host": {
                            "state": "RUNNING",
                            "accepting_submissions": True,
                            "active_run_id": "run.finished.but.handoff.active",
                            "run_thread_alive": True,
                            "canonical_safety": {"quarantined": False},
                        }
                    },
                }
            return {
                "ok": True,
                "result": {
                    "host": {
                        "state": "IDLE",
                        "accepting_submissions": True,
                        "active_run_id": "",
                        "run_thread_alive": False,
                        "canonical_safety": {"quarantined": False},
                    }
                },
            }

    ready = _wait_host_submission_ready(FakeClient(), timeout_s=0.5)
    assert ready["state"] == "IDLE"
    assert ready["active_run_id"] == ""
    assert ready["run_thread_alive"] is False


def test_phase18g_actual_resident_gate_closes_to_one_higher_model_attempt_or_human(tmp_path):
    report = run_gate(output_dir=tmp_path / "phase18g")
    assert report["ok"] is True
    checks = report["checks"]
    assert checks["resolved_chain_gate_steps_complete"] is True
    assert checks["resolved_escalation_one_higher_model_attempt"] is True
    assert checks["distinct_new_request_created"] is True
    assert checks["new_request_normal_product_path"] is True
    assert checks["canonical_receipt_ok"] is True
    assert checks["resolved_run_succeeded"] is True
    assert checks["resolved_post_terminal_host_ready"] is True
    assert checks["human_chain_gate_steps_complete"] is True
    assert checks["human_path_terminal"] is True
    assert checks["human_path_created_no_blueprint_or_runner"] is True
    assert checks["human_path_no_recursive_loop"] is True
    assert checks["human_intervention_remains_actionable"] is True
    assert report["human_chain"]["stage_ok"] is True
    assert report["fixture_timeouts"]["provider_timeout_ms"] == FIXTURE_PROVIDER_TIMEOUT_MS
    assert FIXTURE_PROVIDER_TIMEOUT_MS >= 15000
    assert report["desktop_browser_execution_in_scope"] is False
    assert report["next_desktop_lane"] == "SEPARATE_SUPERVISED_GENERIC_EXTERNAL_ADVISOR_HANDOFF"
