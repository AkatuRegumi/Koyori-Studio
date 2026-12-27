from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path
import time

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_application_host import HOST_STATE_IDLE, ResidentApplicationHost
from automation_studio.resident_request_inbox import (
    AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
    REQUEST_AUTHORING_FAILED,
    REQUEST_RUN_ACCEPTED,
    ResidentNaturalLanguageGoalRequest,
    ResidentRequestInbox,
    ResidentRunOptions,
)

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "examples" / "phase13d_learned_behavior_reuse_product_gate" / "environment_seed.blueprint_v2.json"
PROVIDER_ID = "phase16e.test.provider"
MODEL_ID = "phase16e.test.model"


def _wait_for_idle(host: ResidentApplicationHost, timeout: float = 4.0):
    deadline = time.monotonic() + timeout
    last = host.health()
    while time.monotonic() < deadline:
        last = host.health()
        if last.state == HOST_STATE_IDLE and not last.run_thread_alive:
            return last
        time.sleep(0.005)
    raise AssertionError(f"resident host did not return to IDLE: {last.to_dict()}")


def _candidate(request: dict, *, middle: str = "core.log") -> dict:
    # Seeded Phase16 materialization already owns the one normal core.start
    # entry anchor.  The generated multi-stage entry therefore uses a normal
    # exec-input capability and receives the seed entry handoff.
    return {
        "schema": "constrained_multi_stage_decomposition_candidate_v0_1",
        "catalog_revision": request["catalog"]["catalog_revision"],
        "entry_stage_id": "first",
        "stages": [
            {"stage_id": "first", "object_id": "first_node", "capability_id": "core.log"},
            {"stage_id": "middle", "object_id": "middle_node", "capability_id": middle},
            {"stage_id": "finish", "object_id": "finish_node", "capability_id": "core.log"},
        ],
        "connections": [
            {
                "connection_id": "edge_first_middle",
                "kind": "exec",
                "src_stage_id": "first",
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


def _provider(factory):
    def invoke(request: dict) -> ConstrainedGoalModelProviderResult:
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=request["provider_id"],
            model_id=request["model_id"],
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


class _ProviderHost:
    def __init__(self, provider):
        self._provider = provider

    def diagnostics(self):
        return {"registry_blocked": False}

    def resolve(self, provider_id: str, model_id: str):
        if (provider_id, model_id) == (PROVIDER_ID, MODEL_ID):
            return self._provider
        return None


def _request(tmp_path: Path, **kwargs) -> ResidentNaturalLanguageGoalRequest:
    payload = {
        "seed_blueprint_path": SEED,
        "target_blueprint_path": tmp_path / "phase16e_resident_multi_stage.blueprint_v2.json",
        "raw_goal_text": "依次执行三个现有诊断阶段，然后完成。",
        "locale": "zh-CN",
        "authoring_mode": AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
        "provider_id": PROVIDER_ID,
        "model_id": MODEL_ID,
        "capability_blueprint_paths": (),
        "request_id": "request.phase16e.multi",
        "run": ResidentRunOptions(
            execution_mode="dry_run",
            skip_wait=True,
            max_steps=64,
            requested_run_id="run.phase16e.multi",
            source_surface="phase16e_resident_multi_stage_test",
        ),
    }
    payload.update(kwargs)
    return ResidentNaturalLanguageGoalRequest(**payload)


def test_phase16e_resident_complex_goal_prepares_normal_saved_blueprint_then_submits_existing_host(tmp_path: Path) -> None:
    provider = _provider(lambda req: _candidate(req))
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(
        host,
        registry=default_registry(),
        provider_host=_ProviderHost(provider),  # type: ignore[arg-type]
    )

    result = inbox.submit(_request(tmp_path))

    assert result.accepted is True, result.to_dict()
    assert result.reason == REQUEST_RUN_ACCEPTED
    assert result.authoring_mode == AUTHORING_MODE_GENERALIZED_MULTI_STAGE
    assert result.authoring_completed is True
    assert result.decomposition_performed is True
    assert result.bounded_replanning_performed is False
    assert result.replanning_revisions_used == 0
    assert result.run_id == "run.phase16e.multi"
    target = Path(result.authored_blueprint_path)
    assert target.is_file()

    saved = load_blueprint_v2(target)
    assert saved.entry_node == "seed_start"
    generated = {node.id: node.spec for node in saved.nodes if node.id in {"first_node", "middle_node", "finish_node"}}
    assert generated == {
        "first_node": "core.log",
        "middle_node": "core.log",
        "finish_node": "core.log",
    }
    meta = saved.meta["generalized_multi_stage_self_authoring_product"]
    assert meta["raw_goal_text_persisted"] is False
    assert meta["provider_direct_execution"] is False
    assert meta["planner_runtime_plan_generation"] is False
    assert meta["canonical_application_execution_required"] is True

    _wait_for_idle(host)
    snapshot = host.snapshot("run.phase16e.multi")
    assert snapshot is not None and snapshot.terminal is True
    assert snapshot.compile_status.status == "completed"
    assert snapshot.materialization_status.status == "completed"
    assert snapshot.runner_status.status == "completed"
    receipt_summary = dict(snapshot.receipt_summary)
    assert receipt_summary.get("ok") is True
    assert receipt_summary.get("standard_compiler") is True
    assert receipt_summary.get("unique_runner") is True
    assert receipt_summary.get("second_runner") is False
    host.shutdown()


def test_phase16e_resident_capability_gap_replans_boundedly_before_host_submission(tmp_path: Path) -> None:
    calls = {"decomposition": 0, "replanning": 0}

    def factory(req: dict) -> dict:
        if "current" in req:
            calls["replanning"] += 1
            candidate = deepcopy(req["current"]["candidate"])
            candidate["stages"][1]["capability_id"] = "core.log"
            return candidate
        calls["decomposition"] += 1
        return _candidate(req, middle="capability.not_present")

    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(
        host,
        registry=default_registry(),
        provider_host=_ProviderHost(_provider(factory)),  # type: ignore[arg-type]
    )
    result = inbox.submit(
        _request(
            tmp_path,
            target_blueprint_path=tmp_path / "phase16e_replanned.blueprint_v2.json",
            request_id="request.phase16e.replanned",
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=True,
                max_steps=64,
                requested_run_id="run.phase16e.replanned",
            ),
        )
    )

    assert result.accepted is True, result.to_dict()
    assert result.decomposition_performed is True
    assert result.bounded_replanning_performed is True
    assert result.replanning_revisions_used == 1
    assert calls == {"decomposition": 1, "replanning": 1}
    _wait_for_idle(host)
    host.shutdown()


def test_phase16e_unresolved_gap_fails_before_resident_host_run(tmp_path: Path) -> None:
    def factory(req: dict) -> dict:
        if "current" in req:
            return deepcopy(req["current"]["candidate"])
        return _candidate(req, middle="capability.not_present")

    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(
        host,
        registry=default_registry(),
        provider_host=_ProviderHost(_provider(factory)),  # type: ignore[arg-type]
    )
    result = inbox.submit(
        _request(
            tmp_path,
            target_blueprint_path=tmp_path / "must_not_materialize.blueprint_v2.json",
            request_id="request.phase16e.unresolved",
            max_revisions=2,
            run=ResidentRunOptions(requested_run_id="run.phase16e.must_not_start"),
        )
    )

    assert result.accepted is False
    assert result.reason == REQUEST_AUTHORING_FAILED
    assert result.decomposition_performed is True
    assert result.authoring_completed is False
    assert Path(tmp_path / "must_not_materialize.blueprint_v2.json").exists() is False
    assert host.health().active_run_id == ""
    assert host.snapshot("run.phase16e.must_not_start") is None
    host.shutdown()


def test_phase16e_multi_stage_mode_is_explicit_and_missing_provider_fails_closed(tmp_path: Path) -> None:
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(host, registry=default_registry())
    result = inbox.submit(
        _request(
            tmp_path,
            provider_id="",
            model_id="",
            request_id="request.phase16e.provider.missing",
        )
    )
    assert result.accepted is False
    assert result.reason == REQUEST_AUTHORING_FAILED
    assert "PROVIDER_ID_MODEL_ID_REQUIRED" in result.detail
    assert host.health().active_run_id == ""
    host.shutdown()


def test_phase16e_resident_inbox_does_not_call_phase16d_execution_helper_or_create_runner() -> None:
    source_path = ROOT / "automation_studio" / "resident_request_inbox.py"
    text = source_path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
    assert "run_generalized_multi_stage_self_authoring_product" not in text
    assert "prepare_generalized_multi_stage_self_authoring_blueprint" in text
    assert not any(name.startswith("automation_studio.runtime_plan.runner") for name in imports)
    assert "Runner(" not in text
    assert '"direct_input_authority": False' in text


def test_phase16e_loopback_control_can_submit_explicit_multi_stage_goal_without_new_execution_surface(tmp_path: Path) -> None:
    from automation_studio.resident_local_control import (
        CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
        ResidentLocalControlServer,
    )

    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(
        host,
        registry=default_registry(),
        provider_host=_ProviderHost(_provider(lambda req: _candidate(req))),  # type: ignore[arg-type]
    )
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path / "state",
        request_process_stop=lambda reason: None,
        started_at_ms=1,
    )
    payload = server._dispatch(  # type: ignore[attr-defined]
        CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
        {
            "seed_blueprint_path": str(SEED),
            "target_blueprint_path": str(tmp_path / "via_control.blueprint_v2.json"),
            "raw_goal_text": "依次执行三个现有诊断阶段，然后完成。",
            "locale": "zh-CN",
            "authoring_mode": AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
            "provider_id": PROVIDER_ID,
            "model_id": MODEL_ID,
            "capability_blueprint_paths": [],
            "request_id": "request.phase16e.control",
            "run": {
                "execution_mode": "dry_run",
                "skip_wait": True,
                "max_steps": 64,
                "requested_run_id": "run.phase16e.control",
            },
        },
    )
    assert payload["accepted"] is True, payload
    assert payload["authoring_mode"] == AUTHORING_MODE_GENERALIZED_MULTI_STAGE
    assert payload["decomposition_performed"] is True
    assert payload["run_id"] == "run.phase16e.control"
    _wait_for_idle(host)
    host.shutdown()


def test_phase16e_cli_exposes_explicit_authoring_mode_and_bounded_multi_stage_inputs() -> None:
    from automation_studio.resident_local_control_cli import _parser

    args = _parser().parse_args(
        [
            "submit-goal",
            "seed.blueprint_v2.json",
            "target.blueprint_v2.json",
            "complex goal",
            "--authoring-mode",
            "GENERALIZED_MULTI_STAGE",
            "--provider-id",
            PROVIDER_ID,
            "--model-id",
            MODEL_ID,
            "--max-revisions",
            "2",
            "--capability-blueprint-path",
            "capability-a.blueprint_v2.json",
        ]
    )
    assert args.authoring_mode == AUTHORING_MODE_GENERALIZED_MULTI_STAGE
    assert args.provider_id == PROVIDER_ID
    assert args.model_id == MODEL_ID
    assert args.max_revisions == 2
    assert args.capability_blueprint_path == ["capability-a.blueprint_v2.json"]


def test_phase16e_real_gate_uses_resident_inbox_and_existing_host_not_phase16d_execution_helper() -> None:
    source_path = ROOT / "automation_studio" / "phase16e_resident_generalized_multi_stage_goal_gate.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert "automation_studio.runtime_plan.runner" not in imports
    assert "from automation_studio.runtime_plan.runner" not in source
    assert "import Runner" not in source
    assert "run_generalized_multi_stage_self_authoring_product" not in source
    assert "ResidentRequestInbox" in source
    assert "ResidentApplicationHost" in source
    assert "AUTHORING_MODE_GENERALIZED_MULTI_STAGE" in source
    assert "CanonicalApplicationRunService(" not in source


def test_phase16e_windows_launcher_runs_focused_proof_readiness_and_real_gate() -> None:
    launcher = (ROOT / "scripts" / "run_phase16e_resident_generalized_multi_stage_goal_keep_open.bat").read_text(
        encoding="utf-8"
    )
    assert "test_phase16e_resident_generalized_multi_stage_goal_product_closure.py" in launcher
    assert "test_phase16e_local_qwen_multistage_provider_worker.py" in launcher
    assert "--check --print" in launcher
    assert "--real-live --print" in launcher
    assert "phase11c_live_local_qwen_goal_model_provider_registry.json" in launcher
    assert "run_generalized_multi_stage_self_authoring_product" not in launcher
