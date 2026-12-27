from __future__ import annotations

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.services.input_service import InputService
from test_b07_c05_canonical_input_execution_context import _c05_project


@pytest.fixture
def dry_requests(monkeypatch):
    requests = []
    execute = InputService.execute

    def checked_execute(service, request):
        assert request.backend == "dry_run"
        assert request.real_input_enabled is False
        assert request.safety_confirmed is False
        assert request.requires_foreground is False
        requests.append(request)
        return execute(service, request)

    monkeypatch.setattr(InputService, "execute", checked_execute)
    return requests


@pytest.mark.parametrize("mode", [APPLICATION_MODE_DRY_RUN, APPLICATION_MODE_READONLY_LIVE_PERCEPTION])
def test_application_materializes_real_dry_backend_for_saved_input_graph(tmp_path, dry_requests, mode):
    path = tmp_path / "input.blueprint_v2.json"
    save_blueprint_v2(_c05_project(), path)
    saved_bytes = path.read_bytes()
    outcome = CanonicalApplicationRunService().run(
        CanonicalApplicationRunRequest(project_path=path, execution_mode=mode, max_steps=16, skip_wait=True)
    )

    assert outcome.receipt.ok is True, outcome.receipt.error
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.identity_match is True
    assert outcome.result is not None and outcome.result.ok is True
    assert outcome.result.run_id == outcome.run_id
    assert outcome.unique_runner is True and outcome.second_runner is False
    assert [request.action for request in dry_requests] == ["mouse_click", "key_press", "type_text", "hotkey"]
    assert dry_requests[0].x == 320 and dry_requests[0].y == 240
    assert dry_requests[0].metadata["action_target"]["schema_version"] == "action_target_v1"
    for result in outcome.result.input_results.values():
        assert result["backend"] == "dry_run"
        assert result["dry_run"] is True
        assert result["real_input_enabled"] is False
        assert result["metadata"]["physical_input_issued"] is False
        assert result["metadata"]["run_id"] == outcome.run_id
    assert path.read_bytes() == saved_bytes
    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert admission["issue_count"] == 0
    assert "input_executor" in admission["available_host_capabilities"]
    assert "dry_run_input_requested" not in admission["available_host_capabilities"]
    assert outcome.service_diagnostics["desktop_actuation_product"]["dry_run_input_bound"] is True
    assert outcome.service_diagnostics["canonical_terminal_cleanup"]["cleanup_complete"] is True


def test_invalid_key_is_rejected_by_actual_dry_backend_not_marked_success(tmp_path, dry_requests):
    path = tmp_path / "invalid_key.blueprint_v2.json"
    save_blueprint_v2(
        BlueprintV2Project(name="invalid key", entry_node="key", nodes=[
            BlueprintV2Node(id="key", spec="input.key_press", params={"key": "not_a_supported_key"}),
        ]), path,
    )
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(project_path=path))
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.ok is False
    assert outcome.result is not None and outcome.result.ok is False
    assert len(dry_requests) == 1
    result = outcome.result.input_results["key"]
    assert result["ok"] is False and result["dry_run"] is True
    assert result["error"]
    assert "keyboard_validation" in result["metadata"]


def test_sequential_dry_runs_use_run_scoped_input_identity(tmp_path, dry_requests):
    path = tmp_path / "key.blueprint_v2.json"
    save_blueprint_v2(BlueprintV2Project(name="key", entry_node="key", nodes=[
        BlueprintV2Node(id="key", spec="input.key_press", params={"key": "x"}),
    ]), path)
    app = CanonicalApplicationRunService()
    outcomes = [app.run(CanonicalApplicationRunRequest(project_path=path)) for _ in range(2)]
    assert all(outcome.receipt.ok for outcome in outcomes)
    assert len(dry_requests) == 2
    assert len({request.metadata["dispatch_id"] for request in dry_requests}) == 2
    assert [request.metadata["run_id"] for request in dry_requests] == [outcome.run_id for outcome in outcomes]
    assert app.active_run_ids() == ()
    assert all(outcome.service_diagnostics["canonical_terminal_cleanup"]["cleanup_complete"] for outcome in outcomes)


def test_dry_materialization_cannot_be_requested_for_real_input(tmp_path, dry_requests):
    from automation_studio.desktop_actuation_product import (
        DesktopActuationProductError,
        materialize_desktop_actuation_product,
    )
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product

    path = tmp_path / "input.blueprint_v2.json"
    save_blueprint_v2(_c05_project(), path)
    compiled = compile_saved_blueprint_product(path)
    compiled.plan.settings.update(real_input=True, dry_run=False)
    with pytest.raises(DesktopActuationProductError, match="DRY_RUN_INPUT_EXECUTION_MODE_MISMATCH"):
        materialize_desktop_actuation_product(
            compiled.plan, run_id="run_mismatch", scene_state_provider=None, dry_run_input_requested=True,
        )
    assert dry_requests == []


def _key_plan(tmp_path):
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product

    path = tmp_path / "key.blueprint_v2.json"
    save_blueprint_v2(BlueprintV2Project(name="key", entry_node="key", nodes=[
        BlueprintV2Node(id="key", spec="input.key_press", params={"key": "x"}),
    ]), path)
    compiled = compile_saved_blueprint_product(path)
    compiled.plan.settings.update(real_input=False, dry_run=True)
    return compiled.plan


def test_simulation_request_is_not_itself_a_host_capability():
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, runtime_service_host_capabilities

    assert runtime_service_host_capabilities(RuntimeServiceBundle(dry_run_input_requested=True)) == frozenset()


@pytest.mark.parametrize("authorization", ["external_input_authorization", "atomic_input_authorization", "supervised_desktop_authorization"])
def test_simulation_rejects_conflicting_real_authorization(tmp_path, dry_requests, authorization):
    from automation_studio.desktop_actuation_product import DesktopActuationProductError, materialize_desktop_actuation_product

    with pytest.raises(DesktopActuationProductError, match="DRY_RUN_INPUT_AUTHORIZATION_CONFLICT"):
        materialize_desktop_actuation_product(
            _key_plan(tmp_path), run_id="run_conflict", scene_state_provider=None,
            dry_run_input_requested=True, **{authorization: object()},
        )
    assert dry_requests == []


@pytest.mark.parametrize("failure", ["cancel", "cancel_probe", "live_settings", "service_exception", "bad_result", "non_dry_result"])
def test_adapter_rejections_are_failed_receipts_and_never_fake_success(tmp_path, dry_requests, failure):
    from automation_studio.desktop_actuation_product import DryRunInputExecutor
    from automation_studio.services.input_service import InputResult

    class BrokenService:
        def execute(self, request):
            assert request.backend == "dry_run"
            if failure == "service_exception":
                raise RuntimeError("service unavailable")
            if failure == "bad_result":
                return {"ok": True}
            return InputResult(ok=True, dry_run=False, real_input_enabled=True)

    def cancel_probe():
        if failure == "cancel_probe":
            raise RuntimeError("cancel state unavailable")
        return failure == "cancel"

    plan = _key_plan(tmp_path)
    if failure == "live_settings":
        plan.settings.update(real_input=True, dry_run=False)
    service = BrokenService() if failure in {"service_exception", "bad_result", "non_dry_result"} else InputService()
    executor = DryRunInputExecutor(service, "run_rejection", cancel_probe)
    result = executor.execute(plan.nodes[0], plan)
    assert result.ok is False
    assert result.input_result["ok"] is False
    assert result.input_result["error"].startswith("DRY_RUN_INPUT_")
    assert result.input_result["metadata"]["physical_input_issued"] is False
    assert dry_requests == []


def test_explicit_supervised_dry_resources_keep_existing_executor(tmp_path, dry_requests):
    from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Resource
    from automation_studio.io_transport_resources import OutputTransportResource
    from automation_studio.supervised_desktop_io import SupervisedDesktopIOPolicy, SUPERVISED_DESKTOP_REAL_MODE

    policy = SupervisedDesktopIOPolicy(
        policy_id="policy.saved", mode=SUPERVISED_DESKTOP_REAL_MODE, capture_scope="virtual_desktop",
        allowed_actions=("key_press",), allowed_coordinate_spaces=("screen",),
        require_fresh_action_target=False,
    )
    transport = OutputTransportResource(transport_id="transport.saved", backend_id="dry_run", settings={})
    project = BlueprintV2Project(
        name="saved supervised dry input", entry_node="key",
        nodes=[
            BlueprintV2Node(id="key", spec="input.key_press", params={"key": "x"}),
            BlueprintV2Node(id="policy_node", spec="resource.supervised_desktop_io_policy", params={"resource_id": "policy"}),
            BlueprintV2Node(id="transport_node", spec="resource.output_transport", params={"resource_id": "transport"}),
        ],
        resources=[
            BlueprintV2Resource(id="policy", resource_type="supervised_desktop_io_policy", value=policy.to_dict()),
            BlueprintV2Resource(id="transport", resource_type="output_transport", value=transport.to_compiled_dict()),
        ],
        edges=[
            BlueprintV2Edge("policy_binding", "resource", "policy_node", "supervised_desktop_io_policy", "key", "supervised_desktop_io_policy"),
            BlueprintV2Edge("transport_binding", "resource", "transport_node", "output_transport", "key", "output_transport"),
        ],
    )
    path = tmp_path / "supervised.blueprint_v2.json"
    save_blueprint_v2(project, path)
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(project_path=path))
    assert outcome.receipt.ok is True, outcome.receipt.error
    topology = outcome.service_diagnostics["desktop_actuation_product"]
    assert topology["supervised_present"] is True
    assert topology["dry_run_input_bound"] is False
    assert len(dry_requests) == 1
    assert dry_requests[0].metadata["supervised_desktop_io"] is True
