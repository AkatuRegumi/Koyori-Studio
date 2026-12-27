from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.observation_barrier import (
    OBSERVATION_BARRIER_CONTRACT,
    ObservationBarrierRequest,
    action_receipt_anchor,
)
from automation_studio.runtime_plan.capture_contract import CaptureProviderTransientIdle, FrameSnapshot
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.services import input_service as input_service_module
from automation_studio.services.input_service import InputRequest, PyAutoGuiInputBackend
from automation_studio.unified_perception import FRAME_PROBE_ONLY_MODE, UnifiedPerceptionSceneSource

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT = ROOT / "examples/control_observatory_spatial_stress_60s_wgc_observation_barrier_v4332_hotfix9.blueprint_v2.json"

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "generic_fresh_observation_barrier",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _identity() -> dict[str, Any]:
    return {
        "materialization_id": "run:test:capture_source:test",
        "source_generation": 1,
        "backend_generation": 1,
        "device_generation": 1,
        "window_generation": 1,
    }


def _receipt(anchor: float | None = None) -> dict[str, Any]:
    identity = _identity()
    issued = float(anchor if anchor is not None else time.monotonic())
    return {
        "ok": True,
        "metadata": {
            "input_dispatch_issued_at_monotonic": issued,
            "input_dispatch_issue_anchor_contract": "output_backend_input_dispatch_issued_monotonic_v0_1",
            # Model a blocking backend that returns after the target has already
            # received and rendered the input.
            "input_applied_at_monotonic": issued + 0.050,
            "input_applied_anchor_contract": "output_backend_atomic_input_applied_monotonic_v0_1",
            "input_dispatch_started_at_monotonic": issued - 0.001,
            "input_dispatch_completed_at_monotonic": issued + 0.051,
            "action_target": {"metadata": identity},
        },
    }


def _barrier_plan() -> RuntimePlan:
    action_binding = RuntimeInputBinding(
        port="action_receipt",
        source_node="receipt",
        source_port="value",
        source_type="data",
        edge_id="d_receipt_barrier",
    )
    return RuntimePlan(
        project_name="generic observation barrier runner",
        entry_node="receipt",
        nodes=[
            RuntimeNode(id="receipt", op="data_literal", params={"value": _receipt()}),
            RuntimeNode(
                id="barrier",
                op="await_fresh_observation",
                params={
                    "timeout_ms": 250,
                    "minimum_delta_ms": 0.0,
                    "require_same_generation": True,
                    "prefetch_for_next_scene_source": True,
                },
                input_bindings={"action_receipt": action_binding},
            ),
            RuntimeNode(id="fresh", op="log", params={"message": "fresh"}),
            RuntimeNode(id="timeout", op="log", params={"message": "timeout"}),
            RuntimeNode(id="failed", op="log", params={"message": "failed"}),
        ],
        edges=[
            RuntimeEdge("e_receipt_barrier", "exec", "receipt", "success", "barrier", "exec_in"),
            RuntimeEdge("e_barrier_fresh", "exec", "barrier", "success", "fresh", "exec_in"),
            RuntimeEdge("e_barrier_timeout", "exec", "barrier", "timeout", "timeout", "exec_in"),
            RuntimeEdge("e_barrier_failed", "exec", "barrier", "failure", "failed", "exec_in"),
            RuntimeEdge("d_receipt_barrier", "data", "receipt", "value", "barrier", "action_receipt"),
        ],
    )


def _frame(frame_id: int, *, captured_at: float, window_generation: int = 1) -> FrameSnapshot:
    return FrameSnapshot(
        width=8,
        height=6,
        pixel_format="bgra8",
        data=bytes(8 * 6 * 4),
        bytes_per_line=8 * 4,
        frame_id=frame_id,
        captured_at_monotonic=captured_at,
        timestamp="2026-08-03T00:00:00Z",
        source="generic_test",
        provider_id="generic_test",
        coordinate_space="window_client",
        region=(0, 0, 8, 6),
        metadata={
            "captured_at_monotonic": float(captured_at),
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": int(window_generation),
        },
    )


def _source(provider: Any, *, product_clock=None) -> UnifiedPerceptionSceneSource:
    return UnifiedPerceptionSceneSource(
        profile={
            "schema_version": "unified_perception_profile_v0_2",
            "source_id": "generic-observation-barrier-test",
            "observation_mode": FRAME_PROBE_ONLY_MODE,
            "coordinate_space": "window_client",
            "frame_max_age_ms": 1800,
            "event_ttl_ms": 1800,
            "state_ttl_ms": 1800,
            "observers": [],
        },
        capture_provider=provider,
        run_id="generic-observation-barrier-test-run",
        backend_id="generic_test",
        product_clock=product_clock,
    )


def test_input_nodes_expose_connectable_action_receipt_and_barrier_node() -> None:
    registry = default_registry()
    input_specs = [
        "input.click_target", "input.move_to_target", "input.click_target_adv",
        "input.double_click_target", "input.press_target", "input.drag_target",
        "input.scroll_target", "input.hotkey", "input.key_sequence", "input.type_text",
        "input.key_press", "input.key_down", "input.key_up", "input.mouse_move",
        "input.mouse_click", "input.mouse_down", "input.mouse_up",
    ]
    for spec_id in input_specs:
        port = next(port for port in registry.get(spec_id).outputs if port.name == "action_receipt")
        assert port.port_type == "action_receipt"
        assert port.authoring_role == "connectable"
    barrier = registry.get("perception.await_fresh_observation")
    assert barrier.runtime.op == "await_fresh_observation"
    action_input = next(port for port in barrier.inputs if port.name == "action_receipt")
    assert action_input.port_type == "action_receipt"
    assert action_input.required is True


def test_runner_routes_fresh_barrier_result_without_second_runner() -> None:
    captured: list[ObservationBarrierRequest] = []

    def awaiter(*, request: ObservationBarrierRequest, cancel_requested) -> dict[str, Any]:
        captured.append(request)
        assert cancel_requested() is False
        assert request.expected_identity == _identity()
        return {
            "contract": OBSERVATION_BARRIER_CONTRACT,
            "ok": True,
            "status": "fresh",
            "reason": "TEST_FRESH",
            "waited_ms": 3.0,
            "attempts": 1,
            "scene_state": {"fresh": True, "frame_id": "2"},
            "frame_manifest": {"frame_id": 2, "captured_at_monotonic": request.anchor_monotonic + 0.001},
            "prefetched_for_next_scene_source": True,
        }

    result = run_minimal_runtime_plan(_barrier_plan(), observation_barrier_awaiter=awaiter)
    assert result.ok is True
    assert result.visited == ["receipt", "barrier", "fresh"]
    assert len(captured) == 1
    assert result.data_outputs["barrier"]["fresh"] is True
    assert result.data_outputs["barrier"]["timed_out"] is False


def test_runner_routes_timeout_and_service_unavailable_fail_closed() -> None:
    def timeout_awaiter(*, request: ObservationBarrierRequest, cancel_requested) -> dict[str, Any]:
        del request, cancel_requested
        return {
            "contract": OBSERVATION_BARRIER_CONTRACT,
            "ok": False,
            "status": "timeout",
            "reason": "TEST_TIMEOUT",
            "waited_ms": 250.0,
            "attempts": 1,
        }

    timed_out = run_minimal_runtime_plan(_barrier_plan(), observation_barrier_awaiter=timeout_awaiter)
    assert timed_out.ok is True
    assert timed_out.visited == ["receipt", "barrier", "timeout"]
    assert timed_out.data_outputs["barrier"]["timed_out"] is True

    unavailable = run_minimal_runtime_plan(_barrier_plan())
    assert unavailable.ok is True
    assert unavailable.visited == ["receipt", "barrier", "failed"]
    assert unavailable.data_outputs["barrier"]["barrier_result"]["reason"] == "OBSERVATION_BARRIER_SERVICE_UNAVAILABLE"


def test_unified_barrier_accepts_only_post_anchor_frame_and_prefetches_once() -> None:
    calls = {"count": 0}
    anchor = time.monotonic()

    def provider(*, frame_id: int, region: Any = None) -> FrameSnapshot:
        del region
        calls["count"] += 1
        captured_at = anchor - 0.010 if calls["count"] == 1 else time.monotonic()
        return _frame(frame_id, captured_at=captured_at)

    source = _source(provider)
    try:
        result = source.await_fresh_observation(
            request=ObservationBarrierRequest(
                anchor_monotonic=anchor,
                timeout_ms=500,
                expected_identity={},
                require_same_generation=True,
                prefetch_for_next_scene_source=True,
            )
        )
        assert result["ok"] is True
        assert result["status"] == "fresh"
        assert result["stale_observation_count"] == 1
        assert result["attempts"] == 2
        assert result["frame_manifest"]["captured_at_monotonic"] > anchor
        assert calls["count"] == 2

        payload = source.provider()
        assert payload["ok"] is True
        assert payload["diagnostics"]["observation_barrier_prefetched_scene_state"] is True
        assert calls["count"] == 2
        diagnostics = source.diagnostics()["observation_barrier"]
        assert diagnostics["prefetch_count"] == 1
        assert diagnostics["prefetch_consumed_count"] == 1
        assert diagnostics["second_runner"] is False
        assert diagnostics["verification_authority"] is False
    finally:
        source.close()


def test_unified_barrier_times_out_on_stale_observations_and_rejects_generation_change() -> None:
    anchor = time.monotonic()
    clock_value = {"value": anchor}

    def clock() -> float:
        clock_value["value"] += 0.003
        return clock_value["value"]

    stale_calls = {"count": 0}

    def stale_provider(*, frame_id: int, region: Any = None) -> FrameSnapshot:
        del region
        stale_calls["count"] += 1
        return _frame(frame_id, captured_at=anchor - 0.001)

    stale_source = _source(stale_provider, product_clock=clock)
    try:
        result = stale_source.await_fresh_observation(
            request=ObservationBarrierRequest(anchor_monotonic=anchor, timeout_ms=5)
        )
        assert result["ok"] is False
        assert result["status"] == "timeout"
        assert result["stale_observation_count"] >= 1
        assert stale_source.diagnostics()["observation_barrier"]["prefetch_pending"] is False
    finally:
        stale_source.close()

    generation_calls = {"count": 0}

    def generation_provider(*, frame_id: int, region: Any = None) -> FrameSnapshot:
        del region
        generation_calls["count"] += 1
        return _frame(frame_id, captured_at=time.monotonic(), window_generation=2)

    changed_source = _source(generation_provider)
    try:
        expected = changed_source._current_capture_identity()
        expected["window_generation"] = 1
        result = changed_source.await_fresh_observation(
            request=ObservationBarrierRequest(
                anchor_monotonic=anchor - 1.0,
                timeout_ms=100,
                expected_identity=expected,
                require_same_generation=True,
            )
        )
        assert result["ok"] is False
        assert result["status"] == "generation_changed"
        assert "window_generation" in result["mismatched_identity_fields"]
    finally:
        changed_source.close()



def test_event_driven_idle_then_fresh_resume_and_identical_pixels_are_not_verification() -> None:
    anchor = time.monotonic()
    calls = {"count": 0}

    def provider(*, frame_id: int, region: Any = None) -> FrameSnapshot:
        del region
        calls["count"] += 1
        if calls["count"] == 1:
            raise CaptureProviderTransientIdle(
                "capture_provider_no_new_frame",
                "bounded event-driven idle",
                provider_id="generic_event_driven_test",
                wait_timeout_ms=25.0,
            )
        # Pixel bytes are intentionally identical to any prior frame. Freshness is
        # temporal/causal only and must not be misrepresented as action verification.
        return _frame(frame_id, captured_at=time.monotonic())

    source = _source(provider)
    try:
        result = source.await_fresh_observation(
            request=ObservationBarrierRequest(
                anchor_monotonic=anchor,
                timeout_ms=250,
                prefetch_for_next_scene_source=False,
            )
        )
        assert result["ok"] is True
        assert result["status"] == "fresh"
        assert result["idle_count"] == 1
        assert result["attempts"] == 2
        assert result["prefetched_for_next_scene_source"] is False
        diagnostics = source.diagnostics()["observation_barrier"]
        assert diagnostics["verification_authority"] is False
        assert diagnostics["behavior_authority"] is False
    finally:
        source.close()

def test_pyautogui_backend_records_dispatch_issue_boundary_before_blocking_call(monkeypatch) -> None:
    fake = SimpleNamespace(PAUSE=0.1, FAILSAFE=False, clicks=[])
    call_times: dict[str, float] = {}
    call_order: list[str] = []

    real_transition = input_service_module.transition_output_dispatch_lifecycle

    def tracking_transition(metadata: dict[str, Any], phase: str, **kwargs: Any) -> dict[str, Any]:
        if phase == input_service_module.DISPATCH_PHASE_ISSUED:
            call_order.append("issued")
        return real_transition(metadata, phase, **kwargs)

    def click(x: int, y: int, **kwargs: Any) -> None:
        call_order.append("entered")
        call_times["entered"] = time.monotonic()
        fake.clicks.append((x, y, dict(kwargs)))
        time.sleep(0.010)
        call_times["returned"] = time.monotonic()
        call_order.append("returned")

    fake.click = click
    fake.moveTo = lambda *_args, **_kwargs: None
    monkeypatch.setattr(input_service_module, "transition_output_dispatch_lifecycle", tracking_transition)
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    before = time.monotonic()
    result = PyAutoGuiInputBackend().execute(
        InputRequest(
            action="mouse_click",
            x=12,
            y=34,
            button="left",
            metadata={"post_action_pause_ms": 0},
        )
    )
    after = time.monotonic()
    assert result.ok is True
    issued = float(result.metadata["input_dispatch_issued_at_monotonic"])
    returned_boundary = float(result.metadata["input_applied_at_monotonic"])
    assert before <= issued <= call_times["entered"]
    assert call_times["returned"] <= returned_boundary <= after
    # Windows may expose a 15.625 ms monotonic clock tick, so the issue and
    # return boundaries can legitimately share the same timestamp even though
    # the backend call order is correct.  Verify order structurally and keep
    # timestamps non-decreasing instead of assuming strict clock advancement.
    assert call_order == ["issued", "entered", "returned"]
    assert issued <= returned_boundary
    assert result.metadata["input_dispatch_issue_anchor_contract"] == (
        "output_backend_input_dispatch_issued_monotonic_v0_1"
    )
    assert result.metadata["input_applied_anchor_precision"] == "backend_call_return_boundary"
    resolved, kind = action_receipt_anchor({"ok": True, "metadata": result.metadata})
    assert resolved == issued
    assert kind == "input_dispatch_issued_at_monotonic"
    assert fake.PAUSE == 0.1
    assert fake.FAILSAFE is True
    assert fake.clicks


def test_barrier_accepts_frame_rendered_during_blocking_input_call() -> None:
    issued = time.monotonic()
    backend_returned = issued + 0.050
    receipt = _receipt(issued)
    anchor, kind = action_receipt_anchor(receipt)
    assert anchor == issued
    assert kind == "input_dispatch_issued_at_monotonic"

    # This frame is later than command issuance but earlier than the Python
    # backend return boundary.  It represents the real Windows/WGC ordering
    # where the target application can render while pyautogui is still blocked.
    rendered_during_call = issued + 0.020
    assert rendered_during_call < backend_returned

    source = _source(lambda *, frame_id, region=None: _frame(frame_id, captured_at=rendered_during_call))
    try:
        result = source.await_fresh_observation(
            request=ObservationBarrierRequest(
                anchor_monotonic=float(anchor),
                anchor_kind=kind,
                timeout_ms=100,
                prefetch_for_next_scene_source=False,
            )
        )
        assert result["ok"] is True
        assert result["status"] == "fresh"
        assert result["anchor_kind"] == "input_dispatch_issued_at_monotonic"
        assert issued < float(result["observed_at_monotonic"]) < backend_returned
    finally:
        source.close()



def test_same_barrier_contract_compiles_for_mss_without_provider_specific_runner_branch(tmp_path: Path) -> None:
    project = json.loads(BLUEPRINT.read_text(encoding="utf-8"))
    mss_source = json.loads(
        (ROOT / "examples/control_observatory_mouse_reaction_v4332_hotfix9.blueprint_v2.json").read_text(encoding="utf-8")
    )
    mss_resources = {
        item["id"]: item
        for item in mss_source["resources"]
        if item["id"] in {"benchmark_policy", "capture_source", "capture_transport_benchmark", "output_transport_benchmark"}
    }
    project["resources"] = [mss_resources[item_id] for item_id in (
        "benchmark_policy", "capture_source", "capture_transport_benchmark", "output_transport_benchmark"
    )]
    project["nodes"] = [item for item in project["nodes"] if item["id"] != "window_binding"]
    scene = next(item for item in project["nodes"] if item["id"] == "scene")
    scene["params"]["capture_source_id"] = mss_resources["capture_source"]["value"]["source_id"]
    scene["params"]["perception_profile"]["coordinate_space"] = "screen"
    scene["params"]["evidence_resolution_profile"]["required_coordinate_space"] = "screen"
    project["name"] = "Generic Fresh Observation Barrier MSS Compile Proof"
    target = tmp_path / "generic_fresh_observation_barrier_mss.blueprint_v2.json"
    target.write_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(target), default_registry(), source_path=target
    )
    nodes = {node.id: node for node in plan.nodes}
    assert nodes["fresh_observation"].op == "await_fresh_observation"
    capture_resources = [resource for resource in plan.resources if resource.resource_type == "capture_transport"]
    assert capture_resources
    assert {item.value["provider_id"] for item in capture_resources} == {"mss_virtual_desktop"}
    assert not any(resource.resource_type == "window_binding" for resource in plan.resources)

def test_saved_blueprint_compiles_through_standard_chain_with_explicit_barrier() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(BLUEPRINT),
        default_registry(),
        source_path=BLUEPRINT,
    )
    nodes = {node.id: node for node in plan.nodes}
    assert nodes["fresh_observation"].op == "await_fresh_observation"
    assert nodes["failed"].op == "terminal_fail"
    assert nodes["mouse_click"].op == "mouse_click"
    assert "action_receipt" in nodes["fresh_observation"].input_bindings
    assert "reference_scene_state" in nodes["fresh_observation"].input_bindings
    assert any(resource.resource_type == "window_binding" for resource in plan.resources)
    assert not any(
        edge.src_node == "mouse_click" and edge.dst_node == "wait"
        for edge in plan.edges
    )
    assert any(
        edge.src_node == "mouse_click" and edge.dst_node == "fresh_observation"
        for edge in plan.edges
    )
