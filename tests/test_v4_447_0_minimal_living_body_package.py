from __future__ import annotations

from pathlib import Path
import ast
import time

import pytest

from automation_studio.brain_context_projection import create_brain_context_source_fact, project_brain_context
from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
from automation_studio.brain_intent_admission_routing import BrainIntentAdmissionRouter, BrainIntentAdmissionScope
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.brain_tool_workspace_capability import BrainToolWorkspaceCapabilityBus
from automation_studio.resident_brain_minimal_body import (
    APPLICATION_STATE_CAPABILITY_REF,
    BODY_HEALTH_CAPABILITY_REF,
    CATALOG_EXPAND_CAPABILITY_REF,
    CATALOG_SEARCH_CAPABILITY_REF,
    STARTUP_CONTEXT_CAPABILITY_REF,
    WORKSPACE_READ_CAPABILITY_REF,
    WORKSPACE_SEARCH_CAPABILITY_REF,
    ResidentBrainMinimalBodyService,
    resident_brain_minimal_body_authority_facts,
)


REGRESSION_META = {
    "tiers": ("focused", "resident_brain_productization"),
    "area": "minimal_living_body_package",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]


def _host_health():
    return {
        "schema": "resident_application_host_health_v0_1",
        "process_id": 4470,
        "state": "IDLE",
        "accepting_submissions": True,
        "active_run_id": "",
        "run_thread_alive": False,
        "last_terminal_reason": "OK",
        "last_error": "",
        "resident_observation_enabled": True,
    }


def _foreground():
    return {
        "schema": "resident_foreground_context_v0_1",
        "target_reason": "CURRENT_EXTERNAL_FOREGROUND",
        "target": {
            "hwnd": 1234,
            "process_id": 5678,
            "process_executable": r"C:\\Program Files\\Example\\example.exe",
            "title": "Example Window",
            "generation": 9,
            "fresh": True,
        },
    }


def _visual_health():
    return {"materialization_count": 2, "last_error": ""}


def _context_health():
    return {"sampler_thread_alive": True}


def _unresolved():
    return {
        "available": True,
        "unresolved_count": 1,
        "records": [
            {
                "work_id": "work.v447.1",
                "goal_ref": "goal:v447",
                "current_stage": "inspect",
                "reason": "needs followup",
                "pending_kind": "READ_ONLY_REVIEW",
                "required_next_actor": "brain",
                "allowed_resume_route": "fresh_readonly_continuation",
                "terminal_state": "",
                "record_revision": 3,
            }
        ],
    }


class _Harness:
    def __init__(self) -> None:
        self.kernel = BrainTaskKernel()
        self.body = ResidentBrainMinimalBodyService(
            project_root=ROOT,
            host_health_supplier=_host_health,
            foreground_supplier=_foreground,
            visual_health_supplier=_visual_health,
            context_health_supplier=_context_health,
            unresolved_current_supplier=_unresolved,
            unresolved_startup_supplier=_unresolved,
        )
        self.bindings = self.body.bindings()
        self.bus = BrainToolWorkspaceCapabilityBus(self.kernel, self.bindings, self.body.owners())
        self.body.attach_tool_bus(self.bus)
        now = int(time.time() * 1000)
        self.session = self.kernel.create_session(
            session_id="brain.session.v447.body",
            goal_ref="goal:v447:body",
            goal_summary="Inspect the local body using only read-only product capabilities.",
            now_ms=now,
        )
        self._turn = 0

    def _fresh_fact(self, now: int):
        return create_brain_context_source_fact(
            kind="FRESH_EVIDENCE",
            ref="evidence:v447:body",
            source_schema="v447_body_test_fact_v0_1",
            payload={"ready": True},
            summary="Current Resident body request authority is fresh.",
            observed_at_ms=now,
            expires_at_ms=now + 60_000,
            freshness="FRESH",
            priority=100,
        )

    def run(self, capability_ref: str, *, summary: str, arguments: dict | None = None):
        now = int(time.time() * 1000)
        if arguments is None:
            if capability_ref == CATALOG_SEARCH_CAPABILITY_REF:
                arguments = {"query": summary}
            elif capability_ref == CATALOG_EXPAND_CAPABILITY_REF:
                arguments = {"capability_handle": summary}
            elif capability_ref == WORKSPACE_SEARCH_CAPABILITY_REF:
                arguments = {"query": summary}
            elif capability_ref == WORKSPACE_READ_CAPABILITY_REF:
                arguments = {"resource_ref": summary.split()[0]}
            else:
                arguments = {}
        binding = next(item for item in self.bindings if item.capability_ref == capability_ref)
        source_facts = [self._fresh_fact(now)]
        source_facts.extend(self.bus.available_capability_source_facts(now_ms=now))
        source_facts.extend(self.bus.recent_result_source_facts(self.session.session_id))
        projection = project_brain_context(
            goal_ref=self.session.goal_ref,
            goal_summary=self.session.goal_summary,
            source_facts=tuple(source_facts),
            constraints=("Use only product-owned read-only body capabilities.",),
            now_ms=now,
            projection_id=f"brain.context.projection.v447.{self._turn}",
        )
        self._turn += 1
        request = self.kernel.begin_turn(self.session.session_id, projection, now_ms=now)
        response = validate_brain_provider_candidate(
            request,
            {
                "schema": "brain_provider_candidate_v0_1",
                "request_id": request.request_id,
                "session_id": request.session_id,
                "turn_id": request.turn_id,
                "goal_ref": request.goal_ref,
                "context_digest": request.context_digest,
                "disposition": "CANDIDATE",
                "summary": summary,
                "intent": {
                    "schema": "brain_intent_candidate_v0_1",
                    "intent_kind": "REQUEST_REASONING",
                    "summary": summary,
                    "subject_ref": binding.capability_ref,
                    "candidate_ref": binding.binding_id,
                    "evidence_refs": ["evidence:v447:body"],
                    "constraint_refs": ["brain.constraints.current-turn"],
                    "confidence": 0.99,
                    "arguments": dict(arguments),
                },
                "error_code": "",
            },
            provider_id="brain.fixture.v447",
            model_id="model-v447",
            received_at_ms=now,
        )
        admission = BrainIntentAdmissionRouter().admit(
            request,
            response,
            current_scope=BrainIntentAdmissionScope.from_request(
                request,
                authoritative_subject_refs=self.bus.authoritative_capability_refs(),
            ),
            now_ms=now,
        )
        assert admission.admitted and admission.ticket is not None
        self.kernel.accept_route_ticket(self.session.session_id, request, admission.ticket, now_ms=now)
        work = self.kernel.session(self.session.session_id).pending_work()[0]
        plan = self.bus.create_plan(
            session_id=self.session.session_id,
            work_ref=work.work_ref,
            current_projection=projection,
            now_ms=now,
        )
        assert plan.request_summary == summary
        result = self.bus.perform_plan(plan.plan_id)
        assert result.ok, result.reason
        return result


def test_v447_authoritative_catalog_search_and_exact_expand() -> None:
    harness = _Harness()
    search = harness.run(CATALOG_SEARCH_CAPABILITY_REF, summary="workspace source read")
    assert search.output["authoritative_catalog"] is True
    assert search.output["be1_top_k_is_not_authority"] is True
    assert search.output["match_count"] >= 1
    candidate = search.output["matches"][0]
    assert candidate["capability_handle"].startswith("body.cap.")
    expanded = harness.run(CATALOG_EXPAND_CAPABILITY_REF, summary=str(candidate["capability_handle"]))
    capability = expanded.output["capability"]
    assert capability["capability_handle"] == candidate["capability_handle"]
    assert capability["product_owned"] is True
    assert "owner_id" not in capability
    assert "binding_id" not in capability
    assert "capability_ref" not in capability
    assert all("path" not in key.lower() for key in capability)


def test_v447_workspace_search_then_read_uses_same_session_opaque_resource_ref() -> None:
    harness = _Harness()
    search = harness.run(WORKSPACE_SEARCH_CAPABILITY_REF, summary="resident_brain_lifecycle")
    assert search.output["result_count"] >= 1
    item = next(row for row in search.output["results"] if row["display_name"] == "resident_brain_lifecycle.py")
    resource_ref = item["resource_ref"]
    assert resource_ref.startswith("res.src.")
    assert "automation_studio" not in resource_ref
    assert item["raw_host_location_exposed"] is False

    read = harness.run(WORKSPACE_READ_CAPABILITY_REF, summary=f"{resource_ref} lines 1-24")
    assert read.output["resource_ref"] == resource_ref
    assert read.output["display_name"] == "resident_brain_lifecycle.py"
    assert read.output["start_line"] == 1
    assert read.output["end_line"] <= 24
    assert "Resident-owned replaceable Brain lifecycle integration" in read.output["content"]
    assert read.output["raw_host_location_exposed"] is False
    assert "absolute" not in " ".join(read.output.keys()).lower()


def test_v447_workspace_read_rejects_unissued_resource_ref() -> None:
    harness = _Harness()
    with pytest.raises(Exception, match="RESOURCE_NOT_ISSUED"):
        harness.run(WORKSPACE_READ_CAPABILITY_REF, summary="res.src.000000000000000000000000 lines 1-10")


def test_v447_health_application_and_startup_context_are_bounded_readonly() -> None:
    harness = _Harness()
    health = harness.run(BODY_HEALTH_CAPABILITY_REF, summary="body health")
    assert health.output["host_state"] == "IDLE"
    assert health.output["tool_binding_count"] == 7
    assert health.output["tool_effect_unknown_supported"] is True
    assert health.output["control_authority"] is False

    app = harness.run(APPLICATION_STATE_CAPABILITY_REF, summary="application state")
    assert app.output["host_process_id"] == 4470
    assert app.output["foreground_process_id"] == 5678
    assert app.output["foreground_application"] == "example.exe"
    assert app.output["foreground_title"] == "Example Window"
    assert app.output["raw_host_location_exposed"] is False

    startup = harness.run(STARTUP_CONTEXT_CAPABILITY_REF, summary="unfinished startup context")
    assert startup.output["startup_unresolved_count"] == 1
    assert startup.output["current_unresolved_count"] == 1
    assert startup.output["automatic_resume"] is False
    assert startup.output["runtime_state_restored"] is False
    assert startup.output["input_ownership_restored"] is False
    assert startup.output["framelease_restored"] is False
    assert startup.output["mcp_session_restored"] is False


def test_v447_authority_facts_keep_toolkit_readonly_and_no_second_runtime() -> None:
    facts = resident_brain_minimal_body_authority_facts()
    assert facts["capability_catalog_query_present"] is True
    assert facts["workspace_opaque_resource_read_present"] is True
    assert facts["body_health_query_present"] is True
    assert facts["startup_unfinished_context_query_present"] is True
    assert facts["read_only_package"] is True
    assert facts["generic_shell_present"] is False
    assert facts["generic_subprocess_present"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["input_authority"] is False
    assert facts["memory_write_authority"] is False
    assert facts["network_authority"] is False
    assert facts["second_runtime_present"] is False
    assert facts["second_runner_present"] is False


def test_v447_minimal_body_source_does_not_import_execution_or_shell_substrates() -> None:
    source_path = ROOT / "automation_studio" / "resident_brain_minimal_body.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    forbidden = (
        "automation_studio.runtime_plan.runner",
        "automation_studio.blueprint_runtime_product",
        "automation_studio.services.input_service",
        "automation_studio.desktop_actuation_product",
        "subprocess",
        "socket",
    )
    assert not any(name.startswith(forbidden) for name in imported)
    assert "os.system" not in source
    assert "Popen(" not in source
    assert "shell=True" not in source


def test_v447_resident_lifecycle_consumes_workspace_search_read_health_in_same_be4_session(tmp_path: Path) -> None:
    import json
    from automation_studio.resident_brain_lifecycle import LIFECYCLE_COMPLETED, ResidentBrainLifecycleConfig, ResidentBrainLifecycleService

    fixture = ROOT / "tools" / "be2_brain_provider_worker_fixture.py"
    registry = tmp_path / "brain_provider_registry.json"
    registry.write_text(
        json.dumps(
            {
                "schema": "brain_provider_registry_v0_1",
                "providers": [
                    {
                        "provider_id": "fixture.resident-minimal-body",
                        "model_id": "fixture.v447",
                        "worker_argv": ["{python}", str(fixture)],
                        "settings": {
                            "mode": "resident_minimal_body_search_read_health_then_complete",
                            "summary_prefix": "V4.447 Resident minimal body",
                        },
                        "network_scope": "NONE",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    class Context:
        def __init__(self) -> None:
            self.count = 0

        def current(self, *, refresh_observation: bool = False):
            assert refresh_observation is False
            self.count += 1
            now = int(time.time() * 1000)
            return {
                "schema": "resident_context_ring_v0_1",
                "sample": {
                    "schema": "resident_context_sample_v0_1",
                    "sample_id": f"resident.context.v447.{self.count}",
                    "sampled_at_ms": now,
                    "projection": {
                        "schema": "resident_state_projection_v0_1",
                        "state": "IDLE",
                        "observation_mode": "ON_DEMAND",
                        "observation_count": self.count,
                        "revision_signature": f"v447-context-{self.count}",
                    },
                    "observation": {},
                },
            }

        def health(self):
            return {"sampler_thread_alive": True}

    class Visual:
        def materialize_cognition_evidence(self):
            raise AssertionError("V4.447 fixture should not need EC1 observation")

        def health(self):
            return {"materialization_count": 0, "last_error": ""}

    class Host:
        def health(self):
            return _host_health()

        def unresolved_work_snapshot(self):
            return _unresolved()

        def unresolved_work_startup_snapshot(self):
            return _unresolved()

    class Foreground:
        def snapshot(self, *, refresh: bool = False):
            assert refresh is False
            return _foreground()

    service = ResidentBrainLifecycleService(
        config=ResidentBrainLifecycleConfig(
            enabled=True,
            provider_registry_path=str(registry),
            provider_id="fixture.resident-minimal-body",
            model_id="fixture.v447",
            provider_timeout_ms=8_000,
            max_turns=6,
            max_elapsed_ms=30_000,
            turn_ttl_ms=15_000,
            observation_deadline_ms=5_000,
        ),
        project_root=ROOT,
        context_service=Context(),
        visual_context_service=Visual(),
        resident_host=Host(),
        foreground_context_service=Foreground(),
    )
    service.start()
    assert service.wait(timeout_s=10.0) is True
    health = service.health()
    assert health["state"] == LIFECYCLE_COMPLETED, health.get("last_error")
    assert health["last_error"] == ""
    # RTU1R deliberately uses portable two-stage discovery for non-bootstrap
    # capabilities: catalog search -> opaque handle -> typed invocation.  The
    # latest authoritative catalog result stays projected as a bounded handle
    # shelf, so workspace search/read share the first discovery and health uses
    # one second discovery.  All six turns remain in the same BE4 session; the
    # extra catalog turns are protocol mediation, not retry.
    assert health["turn_count"] == 6
    assert health["same_be4_session_across_turns"] is True
    assert health["session"]["turns_started"] == 6
    assert health["session"]["turns_committed"] == 6
    assert health["tool_capability_bus"]["owner_invocation_count"] == 5
    assert health["tool_capability_bus"]["result_count"] == 5
    assert health["minimal_body_materialized"] is True
    assert health["read_only_tool_capability_count"] == 7
    assert health["read_only_tool_dispatch_present"] is True
    assert health["tool_dispatch_authority"] is False
    assert health["side_effecting_tool_authority"] is False
    assert health["runtime_plan_authority"] is False
    assert health["runner_authority"] is False
    assert health["input_authority"] is False
    assert health["memory_write_authority"] is False
    assert health["network_authority"] is False
    assert service.close(timeout_s=1.0) is True
