from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import time

from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_application_host import HOST_STATE_IDLE, ResidentApplicationHost
from automation_studio.resident_request_inbox import (
    ADVISOR_ACTIVATION_NONE,
    ADVISOR_ACTIVATION_RESIDENT_POLICY,
    AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
    REQUEST_AUTHORING_FAILED,
    REQUEST_RUN_ACCEPTED,
    ResidentAdvisorPolicy,
    ResidentNaturalLanguageGoalRequest,
    ResidentRequestInbox,
    ResidentRunOptions,
)
from automation_studio.typed_advisor_escalation import TYPED_ADVISOR_RESPONSE_SCHEMA

ROOT = Path(__file__).resolve().parents[1]
PLANNER_PROVIDER_ID = "phase18c.test.planner"
PLANNER_MODEL_ID = "phase18c.test.planner.model"
ADVISOR_PROVIDER_ID = "phase18c.test.advisor"
ADVISOR_MODEL_ID = "phase18c.test.advisor.model"


def _write_seed(path: Path) -> Path:
    path.write_text(
        '''{
  "schema": "blueprint_v2",
  "schema_version": 1,
  "name": "Phase18C Seed",
  "entry_node": "seed_start",
  "settings": {"real_input": false, "dry_run": true},
  "nodes": [{"id": "seed_start", "spec": "core.start", "title": "Start", "position": {"x": 0, "y": 0}, "params": {}, "enabled": true, "note": "", "ui": {}}],
  "edges": [],
  "resources": [],
  "meta": {}
}\n''',
        encoding="utf-8",
    )
    return path


def _candidate(request: dict, *, middle: str) -> dict:
    return {
        "schema": "constrained_multi_stage_decomposition_candidate_v0_1",
        "catalog_revision": request["catalog"]["catalog_revision"],
        "entry_stage_id": "start",
        "stages": [
            {"stage_id": "start", "object_id": "start_node", "capability_id": "core.log"},
            {"stage_id": "middle", "object_id": "middle_node", "capability_id": middle},
            {"stage_id": "finish", "object_id": "finish_node", "capability_id": "core.log"},
        ],
        "connections": [
            {
                "connection_id": "edge_start_middle",
                "kind": "exec",
                "src_stage_id": "start",
                "src_port": "success",
                "dst_stage_id": "middle",
                "dst_port": "exec_in",
            },
            {
                "connection_id": "edge_middle_finish",
                "kind": "exec",
                "src_stage_id": "middle",
                "src_port": "success",
                "dst_stage_id": "finish",
                "dst_port": "exec_in",
            },
        ],
    }


def _provider(provider_id: str, model_id: str, factory):
    def invoke(request: dict) -> ConstrainedGoalModelProviderResult:
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=provider_id,
            model_id=model_id,
            request_id=request["request_id"],
            candidate=deepcopy(factory(request)),
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
            tool_call_count=0,
            direct_execution=False,
            side_effect_performed=False,
        )

    return invoke


def _advisor_response() -> dict:
    return {
        "schema": TYPED_ADVISOR_RESPONSE_SCHEMA,
        "summary": "Use an already registered capability for the unresolved stage.",
        "recommendations": ["Replan only the missing stage, then revalidate normally."],
        "suggested_capability_ids": ["core.log"],
        "risks": ["Advice remains non-authoritative until capability validation succeeds."],
        "confidence": 0.94,
        "needs_clarification": False,
    }


class _Providers:
    def __init__(self, planner, advisor) -> None:
        self._planner = planner
        self._advisor = advisor

    def diagnostics(self):
        return {"registry_blocked": False}

    def resolve(self, provider_id: str, model_id: str):
        if (provider_id, model_id) == (PLANNER_PROVIDER_ID, PLANNER_MODEL_ID):
            return self._planner
        if (provider_id, model_id) == (ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID):
            return self._advisor
        return None


def _wait_idle(host: ResidentApplicationHost) -> None:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        health = host.health()
        if health.state == HOST_STATE_IDLE and not health.run_thread_alive:
            return
        time.sleep(0.005)
    raise AssertionError(host.health().to_dict())


def _request(tmp_path: Path, *, request_id: str, disable_policy: bool = False) -> ResidentNaturalLanguageGoalRequest:
    return ResidentNaturalLanguageGoalRequest(
        seed_blueprint_path=_write_seed(tmp_path / f"{request_id}.seed.blueprint_v2.json"),
        target_blueprint_path=tmp_path / f"{request_id}.blueprint_v2.json",
        raw_goal_text="依次执行三个已有诊断阶段；如果自己解决不了能力缺口，再咨询顾问并重新规划。",
        locale="zh-CN",
        authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
        provider_id=PLANNER_PROVIDER_ID,
        model_id=PLANNER_MODEL_ID,
        provider_timeout_ms=5000,
        max_revisions=2,
        # No per-request Advisor opt-in or Advisor identity. Phase18C must inherit
        # only from the Resident process policy after formal unresolved replanning.
        enable_advisor_escalation=False,
        disable_resident_advisor_policy=disable_policy,
        request_id=request_id,
        run=ResidentRunOptions(
            execution_mode="dry_run",
            skip_wait=True,
            max_steps=64,
            requested_run_id=f"run.{request_id}",
            source_surface="phase18c_test",
        ),
    )


def test_phase18c_resident_policy_autonomously_escalates_only_after_no_progress_then_canonical_runs(tmp_path: Path) -> None:
    calls = {"decomposition": 0, "pre": 0, "post": 0, "advisor": 0}

    def planner_factory(request: dict):
        if "current" not in request:
            calls["decomposition"] += 1
            return _candidate(request, middle="capability.not_present")
        if request.get("advisory") is None:
            calls["pre"] += 1
            return deepcopy(request["current"]["candidate"])
        calls["post"] += 1
        candidate = deepcopy(request["current"]["candidate"])
        candidate["stages"][1]["capability_id"] = request["advisory"]["suggested_capability_ids"][0]
        return candidate

    def advisor_factory(_request: dict):
        calls["advisor"] += 1
        return _advisor_response()

    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(
        host,
        registry=default_registry(),
        provider_host=_Providers(
            _provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner_factory),
            _provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, advisor_factory),
        ),  # type: ignore[arg-type]
        advisor_policy=ResidentAdvisorPolicy(
            enabled=True,
            provider_id=ADVISOR_PROVIDER_ID,
            model_id=ADVISOR_MODEL_ID,
            timeout_ms=5000,
            max_consultations=1,
        ),
    )
    result = inbox.submit(_request(tmp_path, request_id="phase18c.policy"))
    assert result.accepted is True, result.to_dict()
    assert result.reason == REQUEST_RUN_ACCEPTED
    assert result.advisor_escalation_performed is True
    assert result.advisor_consultations_used == 1
    assert result.advisor_trigger == "REPLANNING_NO_PROGRESS"
    assert result.advisor_activation_source == ADVISOR_ACTIVATION_RESIDENT_POLICY
    assert calls == {"decomposition": 1, "pre": 1, "post": 1, "advisor": 1}

    _wait_idle(host)
    snapshot = host.snapshot("run.phase18c.policy")
    assert snapshot is not None and snapshot.terminal is True
    receipt = dict(snapshot.receipt_summary)
    assert receipt.get("ok") is True
    assert receipt.get("standard_compiler") is True
    assert receipt.get("unique_runner") is True
    assert receipt.get("second_runner") is False
    health = inbox.health().to_dict()
    assert health["advisor_policy"]["enabled"] is True
    assert health["advisor_policy"]["trigger_owned_by_formal_replanning_state"] is True
    host.shutdown()


def test_phase18c_resolvable_goal_never_consults_policy_advisor(tmp_path: Path) -> None:
    calls = {"advisor": 0}

    def planner_factory(request: dict):
        return _candidate(request, middle="core.log")

    def advisor_factory(_request: dict):
        calls["advisor"] += 1
        return _advisor_response()

    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(
        host,
        registry=default_registry(),
        provider_host=_Providers(
            _provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner_factory),
            _provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, advisor_factory),
        ),  # type: ignore[arg-type]
        advisor_policy=ResidentAdvisorPolicy(
            enabled=True,
            provider_id=ADVISOR_PROVIDER_ID,
            model_id=ADVISOR_MODEL_ID,
        ),
    )
    result = inbox.submit(_request(tmp_path, request_id="phase18c.no_need"))
    assert result.accepted is True, result.to_dict()
    assert result.advisor_escalation_performed is False
    assert result.advisor_consultations_used == 0
    assert result.advisor_activation_source == ADVISOR_ACTIVATION_NONE
    assert calls["advisor"] == 0
    _wait_idle(host)
    host.shutdown()


def test_phase18c_request_can_explicitly_suppress_resident_policy_and_fail_closed(tmp_path: Path) -> None:
    def planner_factory(request: dict):
        if "current" not in request:
            return _candidate(request, middle="capability.not_present")
        return deepcopy(request["current"]["candidate"])

    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(
        host,
        registry=default_registry(),
        provider_host=_Providers(
            _provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner_factory),
            _provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, lambda _: _advisor_response()),
        ),  # type: ignore[arg-type]
        advisor_policy=ResidentAdvisorPolicy(
            enabled=True,
            provider_id=ADVISOR_PROVIDER_ID,
            model_id=ADVISOR_MODEL_ID,
        ),
    )
    result = inbox.submit(_request(tmp_path, request_id="phase18c.suppress", disable_policy=True))
    assert result.accepted is False
    assert result.reason == REQUEST_AUTHORING_FAILED
    assert result.advisor_escalation_performed is False
    assert result.advisor_activation_source == ADVISOR_ACTIVATION_NONE
    assert host.health().active_run_id == ""
    assert host.snapshot("run.phase18c.suppress") is None
    host.shutdown()


def test_phase18c_resident_product_process_cli_exposes_bounded_policy_and_request_cli_exposes_suppress_flag() -> None:
    from automation_studio.resident_product_process import _build_parser
    from automation_studio.resident_local_control_cli import _parser as control_parser

    args = _build_parser().parse_args([
        "--advisor-policy-enabled",
        "--advisor-provider-id", ADVISOR_PROVIDER_ID,
        "--advisor-model-id", ADVISOR_MODEL_ID,
        "--advisor-timeout-ms", "90000",
        "--advisor-max-consultations", "1",
    ])
    assert args.advisor_policy_enabled is True
    assert args.advisor_provider_id == ADVISOR_PROVIDER_ID
    assert args.advisor_model_id == ADVISOR_MODEL_ID
    assert args.advisor_timeout_ms == 90000
    assert args.advisor_max_consultations == 1

    control = control_parser().parse_args([
        "submit-goal", "seed.json", "target.json", "goal",
        "--disable-resident-advisor-policy",
    ])
    assert control.disable_resident_advisor_policy is True


def test_phase18c_policy_rejects_unbounded_or_identity_less_configuration() -> None:
    for kwargs, code in (
        ({"enabled": True, "provider_id": "", "model_id": "m"}, "RESIDENT_ADVISOR_POLICY_PROVIDER_ID_REQUIRED"),
        ({"enabled": True, "provider_id": "p", "model_id": ""}, "RESIDENT_ADVISOR_POLICY_MODEL_ID_REQUIRED"),
        ({"enabled": False, "timeout_ms": 0}, "RESIDENT_ADVISOR_POLICY_TIMEOUT_INVALID"),
        ({"enabled": False, "max_consultations": 4}, "RESIDENT_ADVISOR_POLICY_BUDGET_INVALID"),
    ):
        try:
            ResidentAdvisorPolicy(**kwargs)
        except ValueError as exc:
            assert str(exc) == code
        else:
            raise AssertionError(code)
