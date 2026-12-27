from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.intent_freshness_composition import validate_intent_freshness_composition
from automation_studio.nodes.builtin import default_registry

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6m_external_reactive_latency_benchmark",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
TIER_A = ROOT / "examples" / "layer6m_tier_a_reflex_skeleton_wgc.blueprint_v2.json"
TIER_C = ROOT / "examples" / "layer6m_tier_c_full_6l_preemption_wgc.blueprint_v2.json"
HOST_CPP = ROOT / "native" / "reactive_latency_benchmark_host" / "main.cpp"
TOOL = ROOT / "tools" / "layer6m_external_reactive_latency_benchmark.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("layer6m_external_reactive_latency_benchmark_tool", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _raw(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _node_map(payload: dict) -> dict[str, dict]:
    return {item["id"]: item for item in payload["nodes"]}


def _resource_map(payload: dict) -> dict[str, dict]:
    return {item["id"]: item for item in payload["resources"]}


def test_layer6m_tier_a_is_normal_saved_blueprint_reflex_skeleton_on_unique_runner() -> None:
    compiled = compile_saved_blueprint_product(TIER_A)
    plan = compiled.plan
    raw = _raw(TIER_A)
    nodes = _node_map(raw)
    resources = _resource_map(raw)

    assert plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert plan.meta.get("runtime_plan_handbuilt") is False
    assert nodes["scene_source"]["spec"] == "orchestrator.scene_state_source"
    assert nodes["decision_stack"]["spec"] == "orchestrator.contextual_decision_profile_stack"
    assert nodes["arbiter"]["spec"] == "orchestrator.intent_arbiter"
    assert nodes["admission"]["spec"] == "orchestrator.intent_dispatch_admission"
    assert nodes["evade"]["spec"] == "controller.bounded_verified_action_task"
    assert "continuous" not in nodes
    assert "route_resource" not in nodes
    assert "route_layer6l" not in resources
    assert resources["capture_transport_p2"]["value"]["provider_id"] == "native_wgc_gpu_surface"
    assert resources["output_transport_p2"]["value"]["backend_id"] == "bound_foreground_pyautogui"
    assert resources["output_transport_p2"]["value"]["settings"]["post_action_pause_ms"] == 0
    assert resources["window_binding"]["value"]["title_match"]["value"] == (
        "Automation Studio Layer 6M External Reactive Latency Benchmark"
    )
    assert nodes["scene_source"]["params"]["perception_profile"]["diagnostics"]["telemetry"]["enabled"] is False
    assert raw["meta"]["benchmark_host_dependency_in_runtime"] is False
    assert validate_intent_freshness_composition(load_blueprint_v2(TIER_A), default_registry()) == ()


def test_layer6m_tier_c_preserves_full_6l_route_preemption_and_current_pulse_cost() -> None:
    compiled = compile_saved_blueprint_product(TIER_C)
    plan = compiled.plan
    raw = _raw(TIER_C)
    nodes = _node_map(raw)
    resources = _resource_map(raw)

    assert plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert nodes["continuous"]["spec"] == "controller.continuous_move_to_task"
    assert nodes["continuous"]["params"]["pulse_ms"] == 160
    assert nodes["evade"]["spec"] == "controller.bounded_verified_action_task"
    assert nodes["evade"]["params"]["semantic_action_mode"] == "admitted_request"
    assert nodes["admission"]["params"]["require_latest_priority_revalidation"] is True
    assert resources["capture_transport_p2"]["value"]["provider_id"] == "native_wgc_gpu_surface"
    assert resources["output_transport_p2"]["value"]["backend_id"] == "bound_foreground_pyautogui"
    assert resources["output_transport_p2"]["value"]["settings"]["post_action_pause_ms"] == 0
    assert resources["decision_stack_layer6l"]["value"]["profile_bindings"][0]["profile_kind"] == "behavior_profile"
    assert resources["decision_stack_layer6l"]["value"]["profile_bindings"][1]["profile_kind"] == "route_profile"
    assert resources["behavior_layer6l"]["value"]["candidate_rules"][0]["candidate"]["intent_kind"] == "semantic.evade"
    assert resources["route_layer6l"]["value"]["routes"][0]["waypoints"][0]["x"] == 800.0
    edges = {item["id"]: item for item in raw["edges"]}
    assert edges["e_continuous_cancelled_reobserve"]["dst_node"] == "scene_source"
    assert edges["e_admission_semantic_evade"]["dst_node"] == "evade"
    assert edges["e_evade_success_reobserve"]["dst_node"] == "scene_source"
    assert validate_intent_freshness_composition(load_blueprint_v2(TIER_C), default_registry()) == ()


def test_layer6m_latency_tiers_use_authored_generic_low_latency_output_transport_without_runtime_special_case() -> None:
    for path in (TIER_A, TIER_C):
        raw = _raw(path)
        resources = _resource_map(raw)
        transport = resources["output_transport_p2"]["value"]
        assert transport["schema"] == "output_transport_resource_v0_1"
        assert transport["backend_id"] == "bound_foreground_pyautogui"
        assert transport["settings"]["post_action_pause_ms"] == 0
        assert raw["meta"]["benchmark_host_dependency_in_runtime"] is False


def test_layer6m_external_host_owns_only_visible_stimulus_qpc_and_normal_win32_input_receipt() -> None:
    source = HOST_CPP.read_text(encoding="utf-8")
    lowered = source.lower()

    assert "QueryPerformanceCounter" in source
    assert "QueryPerformanceFrequency" in source
    assert "DwmFlush" in source
    assert "WM_KEYDOWN" in source
    assert "SendInput" in source  # calibration floor only
    assert "hot_path_disk_writes" in source
    assert "write_report();" in source
    assert "automation_studio" not in lowered
    assert "runtimeplan" not in lowered
    assert "runner" not in lowered
    assert "controller" not in lowered
    assert "scenestate" not in lowered
    assert "actiontarget" not in lowered
    assert "socket" not in lowered
    assert "http" not in lowered
    assert "namedpipe" not in lowered
    assert "wm_copydata" not in lowered
    # Samples are kept in memory and report writing is terminal/lifecycle work,
    # never part of record_response/present_stimulus.
    response_body = source.split("void record_response", 1)[1].split("void present_stimulus", 1)[0]
    present_body = source.split("void present_stimulus", 1)[1].split("void draw_filled", 1)[0]
    assert "write_report" not in response_body
    assert "write_report" not in present_body


def test_layer6m_external_host_presents_coherent_backbuffered_frames_to_wgc() -> None:
    source = HOST_CPP.read_text(encoding="utf-8")

    # The examiner must not expose partially painted GDI states to the product
    # capture path. Compose the whole visible frame off-screen, then publish with
    # one final blit. This changes only the external benchmark host presentation;
    # Koyori perception/controller contracts remain untouched.
    assert "CreateCompatibleDC" in source
    assert "CreateCompatibleBitmap" in source
    assert "ensure_backbuffer" in source
    assert "BitBlt(dc, 0, 0, width, height, draw_dc, 0, 0, SRCCOPY)" in source
    assert "release_backbuffer();" in source


def test_layer6m_benchmark_tool_uses_canonical_application_service_not_runner_or_controller() -> None:
    source = TOOL.read_text(encoding="utf-8")
    assert "CanonicalApplicationRunService" in source
    assert "CanonicalApplicationRunRequest" in source
    assert "APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP" in source
    assert "runtime_plan.runner" not in source
    assert "run_plan(" not in source
    assert "BoundedVerifiedActionController" not in source
    assert "provider=" not in source
    assert "benchmark_specific_runtime_instrumentation\": False" in source

    runtime_sources = [
        ROOT / "automation_studio" / "runtime_plan" / "runner.py",
        ROOT / "automation_studio" / "controller_product.py",
        ROOT / "automation_studio" / "supervised_desktop_io.py",
        ROOT / "automation_studio" / "canonical_application_run_service.py",
    ]
    for path in runtime_sources:
        assert "layer6m_external_reactive_latency" not in path.read_text(encoding="utf-8").lower()


def test_layer6m_report_percentiles_exclude_warmup_and_keep_external_truth_authoritative() -> None:
    tool = _load_tool()
    payload = {
        "sample_count": 5,
        "warmup_count": 2,
        "qpc_frequency": 10_000_000,
        "present_boundary": "present",
        "input_boundary": "input",
        "timeout_count": 1,
        "samples": [
            {"warmup": True, "responded": True, "latency_ms": 99.0},
            {"warmup": True, "responded": True, "latency_ms": 88.0},
            {"warmup": False, "responded": True, "latency_ms": 10.0},
            {"warmup": False, "responded": True, "latency_ms": 20.0},
            {"warmup": False, "responded": True, "latency_ms": 30.0},
            {"warmup": False, "responded": True, "latency_ms": 40.0},
            {"warmup": False, "responded": True, "latency_ms": 50.0},
        ],
    }
    summary = tool._external_summary(payload)
    stats = summary["external_end_to_end_ms"]
    assert summary["authoritative"] is True
    assert stats["count"] == 5
    assert stats["p50"] == 30.0
    assert stats["p90"] == 50.0
    assert stats["p95"] == 50.0
    assert stats["p99"] == 50.0
    assert stats["max"] == 50.0
    assert summary["warmup_external_end_to_end_ms"]["p50"] == 88.0


def test_layer6m_tier_b_requires_user_approved_existing_model_project_instead_of_retraining() -> None:
    tool = _load_tool()
    try:
        tool._project_for_tier("b", "")
    except ValueError as exc:
        assert "approved persistent model path" in str(exc)
    else:
        raise AssertionError("Tier B must not fabricate or retrain a benchmark-only model")


def test_layer6m_native_host_normalizes_win32_long_geometry_before_std_algorithms() -> None:
    source = HOST_CPP.read_text(encoding="utf-8")

    # The direct MSVC build defines these macros on the command line as well.
    # Keep the source definitions guarded so /W4 does not emit C4005 redefinition noise.
    assert "#ifndef WIN32_LEAN_AND_MEAN" in source
    assert "#ifndef NOMINMAX" in source

    # RECT fields are Win32 LONG while the benchmark's local geometry/state is int.
    # Normalize the Win32 values first so std::max/std::clamp never see mixed LONG/int
    # template arguments (MSVC C2672/C2737 on the first RC1 build).
    assert "static_cast<int>(client.bottom - client.top)" in source
    assert "static_cast<int>(client.right - client.left)" in source
    assert "std::max(1, client.bottom - client.top)" not in source
    assert "std::max(1, client.right - client.left)" not in source
    assert "std::max(220, client.right - 360)" not in source


def test_layer6m_tier_c_external_host_arms_only_after_normal_route_input_without_product_ipc() -> None:
    host_source = HOST_CPP.read_text(encoding="utf-8")
    tool_source = TOOL.read_text(encoding="utf-8")

    assert "--arm-on-movement-input" in host_source
    assert "first_normal_movement_input_then_delay" in host_source
    assert "if (effective_vk == 'A' || effective_vk == 'D')" in host_source
    assert "g_state.measurement_armed = true" in host_source
    assert "movement_qpc + ms_to_qpc(g_state.config.initial_delay_ms)" in host_source
    assert "if (!g_state.measurement_armed)" in host_source

    # Tier C synchronization observes only ordinary input already reaching the
    # external window.  It must not create an IPC/benchmark callback into Koyori.
    lowered = host_source.lower()
    assert "wm_copydata" not in lowered
    assert "namedpipe" not in lowered
    assert "socket" not in lowered
    assert "automation_studio" not in lowered

    assert 'tier_c_route_arm = args.tier == "c"' in tool_source
    assert "arm_on_movement_input=tier_c_route_arm" in tool_source
    assert "tier_c_post_arm_delay_ms" in tool_source
    assert "benchmark_specific_runtime_instrumentation\": False" in tool_source


def test_layer6m_external_summary_surfaces_route_arm_diagnostics_for_empty_sample_root_cause() -> None:
    tool = _load_tool()
    payload = {
        "sample_count": 50,
        "warmup_count": 5,
        "timeout_count": 0,
        "measurement_start_policy": "first_normal_movement_input_then_delay",
        "arm_on_movement_input": True,
        "measurement_armed": True,
        "measurement_armed_qpc": 12345,
        "first_movement_input_qpc": 12345,
        "movement_input_count": 3,
        "wm_keydown_count": 4,
        "wm_keyup_count": 3,
        "wm_setfocus_count": 2,
        "wm_killfocus_count": 1,
        "wm_activate_count": 2,
        "last_keydown_vk": 229,
        "last_keyup_vk": 68,
        "last_keydown_scan_code": 32,
        "last_effective_keydown_vk": 68,
        "process_keydown_count": 1,
        "samples": [],
    }
    summary = tool._external_summary(payload)
    assert summary["measurement_start_policy"] == "first_normal_movement_input_then_delay"
    assert summary["arm_on_movement_input"] is True
    assert summary["measurement_armed"] is True
    assert summary["measurement_armed_qpc"] == 12345
    assert summary["first_movement_input_qpc"] == 12345
    assert summary["movement_input_count"] == 3
    assert summary["wm_keydown_count"] == 4
    assert summary["wm_keyup_count"] == 3
    assert summary["wm_setfocus_count"] == 2
    assert summary["wm_killfocus_count"] == 1
    assert summary["wm_activate_count"] == 2
    assert summary["last_keydown_vk"] == 229
    assert summary["last_keyup_vk"] == 68
    assert summary["last_keydown_scan_code"] == 32
    assert summary["last_effective_keydown_vk"] == 68
    assert summary["process_keydown_count"] == 1
    assert summary["measured_response_count"] == 0



def test_layer6m_host_normalizes_ime_vk_processkey_from_scan_code_for_movement() -> None:
    source = HOST_CPP.read_text(encoding="utf-8")

    # Japanese/IME-enabled Windows may surface character-key SendInput as
    # VK_PROCESSKEY (0xE5) on WM_KEYDOWN while preserving the physical scan code.
    # The independent host must recover the effective A/D key from that ordinary
    # Win32 message rather than requiring any benchmark IPC or product-side branch.
    assert "VK_PROCESSKEY" in source
    assert "MapVirtualKeyW" in source
    assert "MAPVK_VSC_TO_VK_EX" in source
    assert "effective_keydown_vk" in source
    assert "if (effective_vk == 'A' || effective_vk == 'D')" in source
    assert "const int delta = (effective_vk == 'A') ? -12 : 12;" in source
    assert "last_keydown_scan_code" in source
    assert "last_effective_keydown_vk" in source
    assert "process_keydown_count" in source


def test_layer6m_runtime_explanation_surfaces_existing_result_and_controller_terminal_facts_offline() -> None:
    from types import SimpleNamespace

    tool = _load_tool()
    controller_payload = {
        "controller_result": {
            "ok": False,
            "outcome": "cancelled",
            "reason": "CONTINUOUS_MOVE_TO_ACTION_TARGET_FINAL_ADMISSION:higher_priority_candidate_available_at_issue",
            "atomic_action_count": 1,
            "last_final_admission": {
                "admitted": False,
                "reason": "higher_priority_candidate_available_at_issue",
            },
        }
    }
    run_result = SimpleNamespace(
        ok=True,
        visited=["start", "continuous", "scene_source", "evade"],
        error="",
        run_elapsed_ms=321.5,
        controller_task_results={"continuous": controller_payload},
    )
    outcome = SimpleNamespace(run_trace=None, service_diagnostics={}, result=run_result)
    summary = tool._trace_explanatory_metrics(outcome)

    assert summary["authority"] == "explanatory_only_not_benchmark_truth"
    assert summary["run_result"]["ok"] is True
    assert summary["run_result"]["visited_node_ids"][-1] == "evade"
    controller = summary["controller_terminal_summaries"][0]
    assert controller["node_id"] == "continuous"
    assert controller["outcome"] == "cancelled"
    assert controller["final_admission_admitted"] is False
    assert controller["final_admission_reason"] == "higher_priority_candidate_available_at_issue"


def test_layer6m_host_surfaces_generic_keyboard_and_focus_diagnostics_without_hotpath_disk_writes() -> None:
    source = HOST_CPP.read_text(encoding="utf-8")
    assert "wm_keydown_count" in source
    assert "wm_keyup_count" in source
    assert "wm_setfocus_count" in source
    assert "wm_killfocus_count" in source
    assert "wm_activate_count" in source
    assert "last_keydown_vk" in source
    assert "case WM_SETFOCUS" in source
    assert "case WM_KILLFOCUS" in source
    assert "case WM_KEYUP" in source
    response_body = source.split("void record_response", 1)[1].split("void present_stimulus", 1)[0]
    assert "write_report" not in response_body


def test_layer6m_runtime_explanation_surfaces_existing_supervised_input_receipts_offline() -> None:
    from types import SimpleNamespace

    tool = _load_tool()
    diagnostics = {
        "supervised_desktop_io": {
            "action_count": 2,
            "receipt_count": 2,
            "input_clean": True,
            "closed": True,
            "terminal_reason": "TERMINAL_RELEASED",
            "resolved_window": {"hwnd": 123, "title": "bench"},
            "receipts": [
                {
                    "action": "key_down",
                    "reason": "supervised_desktop_io_dispatch_succeeded",
                    "ok": True,
                    "input_result": {
                        "key": "d",
                        "hwnd": 123,
                        "backend": "bound_foreground_pyautogui",
                        "foreground_activated": True,
                        "error": "",
                        "metadata": {
                            "foreground_activation": {
                                "hwnd": 123,
                                "foreground_hwnd_before": 999,
                                "foreground_hwnd_after": 123,
                                "activation_attempted": True,
                                "activation_skipped_already_foreground": False,
                                "ok": True,
                                "method": "ShowWindow+SetForegroundWindow+GetForegroundWindow",
                            }
                        },
                    },
                }
            ],
        },
        "canonical_event_projection_telemetry": {"internal_stage_telemetry_enabled": False},
    }
    outcome = SimpleNamespace(run_trace=None, service_diagnostics=diagnostics, result=SimpleNamespace(
        ok=True, visited=[], error="", run_elapsed_ms=1.0, controller_task_results={}
    ))
    summary = tool._trace_explanatory_metrics(outcome)
    supervised = summary["supervised_desktop_io"]
    assert supervised["action_count"] == 2
    assert supervised["resolved_window"]["hwnd"] == 123
    receipt = supervised["receipts"][0]
    assert receipt["action"] == "key_down"
    assert receipt["input_key"] == "d"
    assert receipt["input_hwnd"] == 123
    assert receipt["foreground_activated"] is True
    assert receipt["activation"]["foreground_hwnd_after"] == 123


def test_layer6m_product_report_requires_full_clean_sample_window_for_ok_status():
    source = (ROOT / "tools" / "layer6m_external_reactive_latency_benchmark.py").read_text(encoding="utf-8")
    assert 'external["measurement_valid"] = int(external.get("measured_response_count", 0) or 0) > 0' in source
    assert 'external["measurement_complete"]' in source
    assert 'external["measurement_clean"]' in source
    assert 'status = "[DEGRADED]"' in source
    assert 'status = "[INCOMPLETE]"' in source
    assert 'return 3' in source
    assert 'return 4' in source


def test_layer6m_continuous_semantic_hold_is_event_interruptible_and_releases_key() -> None:
    from types import SimpleNamespace

    from automation_studio.controller_product import SupervisedSemanticPulseDriver
    from automation_studio.game_control_profile import SemanticControlAction, default_wasd_game_control_profile

    class _Cancellation:
        def __init__(self) -> None:
            self.requested = False
            self.waits: list[float] = []

        def wait(self, timeout: float | None = None) -> bool:
            self.waits.append(float(timeout or 0.0))
            self.requested = True
            return True

    class _Runtime:
        def __init__(self) -> None:
            self.real_input = True
            self.ownership = SimpleNamespace(clean=True)
            self.actions: list[str] = []

        def execute(self, node, _plan):
            self.actions.append(str(node.op))
            return SimpleNamespace(
                ok=True,
                detail="supervised_desktop_io_dispatch_succeeded",
                input_result={
                    "dry_run": False,
                    "real_input_enabled": True,
                    "key": node.params.get("key"),
                },
            )

        def release_all(self, _reason: str) -> bool:
            return True

    def _must_not_sleep(_seconds: float) -> None:
        raise AssertionError("event-backed cancellation must replace an uninterruptible time.sleep hold")

    runtime = _Runtime()
    cancellation = _Cancellation()
    driver = SupervisedSemanticPulseDriver(
        profile=default_wasd_game_control_profile(),
        supervised_runtime=runtime,
        plan=SimpleNamespace(),
        owner="layer6m-test",
        sleep_fn=_must_not_sleep,
    )
    driver.bind_task_cancellation(cancellation)

    assert driver.pulse(SemanticControlAction.MOVE_RIGHT, 160) is False
    assert runtime.actions == ["key_down", "key_up"]
    assert len(cancellation.waits) == 1
    assert 0 < cancellation.waits[0] <= 0.016
    assert driver.input_clean is True
    assert driver.receipts[-1]["phase"] == "cancelled_during_hold"
    assert "CANCELLED_DURING_PULSE" in driver.receipts[-1]["dispatch_detail"]


def test_layer6m_external_host_resets_visible_route_position_after_each_successful_trial() -> None:
    source = HOST_CPP.read_text(encoding="utf-8")

    # Tier C requests 5 warmups + 50 measured samples.  Trials must not depend
    # on cumulative travel distance, otherwise a long clean run eventually
    # reaches a geometry clamp and the normal MoveTo verification correctly
    # fails.  A successful ordinary SPACE response resets only the visible
    # external marker after authoritative T1 has already been recorded.
    assert "const int delta = (effective_vk == 'A') ? -12 : 12;" in source
    response_body = source.split("void record_response", 1)[1].split("void present_stimulus", 1)[0]
    assert "sample.input_qpc = input_qpc;" in response_body
    assert "g_state.player_x = 180;" in response_body
    assert response_body.index("sample.input_qpc = input_qpc;") < response_body.index("g_state.player_x = 180;")


def test_layer6m_continuous_hold_guard_rechecks_during_authored_160ms_pulse_without_shortening_it() -> None:
    from types import SimpleNamespace

    from automation_studio.controller_product import SupervisedSemanticPulseDriver
    from automation_studio.game_control_profile import SemanticControlAction, default_wasd_game_control_profile

    class _Runtime:
        def __init__(self) -> None:
            self.real_input = True
            self.ownership = SimpleNamespace(clean=True)
            self.actions: list[str] = []

        def execute(self, node, _plan):
            self.actions.append(str(node.op))
            return SimpleNamespace(
                ok=True,
                detail="supervised_desktop_io_dispatch_succeeded",
                input_result={
                    "dry_run": False,
                    "real_input_enabled": True,
                    "key": node.params.get("key"),
                },
            )

        def release_all(self, _reason: str) -> bool:
            return True

    sleeps: list[float] = []
    guard_calls: list[int] = []

    def _sleep(seconds: float) -> None:
        sleeps.append(float(seconds))

    def _guard() -> bool:
        guard_calls.append(len(guard_calls) + 1)
        return False

    runtime = _Runtime()
    driver = SupervisedSemanticPulseDriver(
        profile=default_wasd_game_control_profile(),
        supervised_runtime=runtime,
        plan=SimpleNamespace(),
        owner="layer6m-hold-guard-test",
        sleep_fn=_sleep,
    )
    driver.bind_hold_guard(_guard, interval_ms=16)

    assert driver.pulse(SemanticControlAction.MOVE_RIGHT, 160) is False
    assert runtime.actions == ["key_down", "key_up"]
    assert sleeps == [0.016]
    assert guard_calls == [1]
    assert driver.receipts[-1]["phase"] == "cancelled_during_hold_guard"
    assert driver.receipts[-1]["dispatch_detail"] == "CONTINUOUS_HOLD_GUARD_CANCELLED_BY_FINAL_ADMISSION"


def test_layer6m_continuous_nodespec_exposes_generic_intra_pulse_preemption_probe_budget() -> None:
    spec = default_registry().get("controller.continuous_move_to_task")
    params = {item.name: item for item in spec.params}

    assert "preemption_probe_interval_ms" in params
    assert params["preemption_probe_interval_ms"].default == 16
    assert params["preemption_probe_interval_ms"].min_value == 1
    assert "intra_pulse_exact_preemption_probe" in spec.capabilities


def test_layer6m_scene_handoff_prefetch_retains_only_exact_latest_committed_scene() -> None:
    from types import SimpleNamespace

    from automation_studio.unified_perception import UnifiedPerceptionSceneSource

    source = object.__new__(UnifiedPerceptionSceneSource)
    latest = {
        "frame_id": "frame:42",
        "fresh": True,
        "perception": {
            "frame_manifest": {
                "frame_id": "frame:42",
                "captured_at_monotonic": 123.456,
            }
        },
    }
    source.last_scene_state = dict(latest)
    source.last_snapshot = SimpleNamespace(frame_id=42)
    source._prefetched_snapshot = None
    source._prefetched_scene_state = None
    source._observation_barrier_prefetch_count = 0
    source._scene_handoff_prefetch_count = 0
    source._scene_handoff_prefetch_reject_count = 0

    assert source.retain_latest_scene_state_for_next_provider(latest) is True
    assert source._prefetched_scene_state == latest
    assert source._prefetched_snapshot is source.last_snapshot
    assert source._scene_handoff_prefetch_count == 1
    assert source._observation_barrier_prefetch_count == 1

    mismatched = {
        **latest,
        "frame_id": "frame:41",
        "perception": {
            "frame_manifest": {
                "frame_id": "frame:41",
                "captured_at_monotonic": 122.000,
            }
        },
    }
    assert source.retain_latest_scene_state_for_next_provider(mismatched) is False
    assert source._scene_handoff_prefetch_reject_count == 1


def test_layer6m_admitted_semantic_controller_reuses_latest_scene_peek_without_recapture() -> None:
    import time
    from types import SimpleNamespace

    from automation_studio.controller_product import BoundedVerifiedActionControllerExecutor
    from automation_studio.decision_profile_stack import (
        build_decision_profile_stack_revalidation_context,
        evaluate_contextual_decision_profile_stack,
    )
    from automation_studio.intent_arbiter import arbitrate_intent_candidates
    from automation_studio.intent_dispatch_admission import admit_intent_dispatch

    plan = compile_saved_blueprint_product(TIER_C).plan
    base_node = plan.node_map()["evade"]
    captured = time.monotonic()
    now_ms = int(round(captured * 1000.0))

    def _scene(*, frame_id: str, danger: bool, captured_at: float) -> dict:
        observed_ms = int(round(captured_at * 1000.0))
        return {
            "schema_version": "scene_state_v0_1",
            "fresh": True,
            "frame_id": frame_id,
            "coordinate_space": "window_client",
            "observed_at_ms": observed_ms,
            "expires_at_ms": observed_ms + 2000,
            "facts": {"danger": bool(danger)},
            "route_progress": {
                "route_id": "route_main",
                "completed_waypoint_ids": [],
                "blocked_waypoint_ids": [],
                "recovery_requested": False,
            },
            "player": {"position": {"x": 100.0, "y": 175.5}},
            "entities": [],
            "perception": {
                "frame_manifest": {
                    "frame_id": frame_id,
                    "materialization_id": "materialization:layer6m",
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "window_client",
                    "captured_at_monotonic": float(captured_at),
                }
            },
        }

    before = _scene(frame_id="frame:danger", danger=True, captured_at=captured)
    after = _scene(frame_id="frame:cleared", danger=False, captured_at=captured + 0.020)
    stack_node = plan.node_map()["decision_stack"]
    stack_payload = dict(stack_node.params["decision_profile_stack_payload"])
    evaluation = evaluate_contextual_decision_profile_stack(
        before,
        stack_payload,
        now_ms=now_ms,
        require_strategy_projection=False,
    )
    arbitration = arbitrate_intent_candidates(
        evaluation["candidates"],
        now_ms=now_ms,
        scene_fresh=True,
        current_scene_state=before,
    )
    assert arbitration.active_intent is not None
    context = build_decision_profile_stack_revalidation_context(
        stack_payload,
        stack_id=str(stack_node.params.get("decision_profile_stack_id", "") or ""),
        source_node_id="decision_stack",
    )
    admission = admit_intent_dispatch(
        arbitration.active_intent.to_dict(),
        before,
        now_ms=now_ms,
        expected_arbitration_revision=arbitration.arbitration_revision,
        decision_profile_revalidation_context=context,
        require_latest_priority_revalidation=True,
    )
    assert admission.admitted is True
    request = dict(admission.semantic_action_request or {})
    assert request

    node = SimpleNamespace(
        id=base_node.id,
        spec=base_node.spec,
        params={**dict(base_node.params), "__bound_semantic_action_request": request},
    )
    provider_calls: list[str] = []
    peek_calls: list[int] = []
    atomic_calls: list[dict] = []

    def scene_provider(**kwargs):
        provider_calls.append(str(kwargs.get("phase", "")))
        return before

    def latest_peek():
        peek_calls.append(1)
        return before

    def atomic_executor(*, envelope, **_kwargs):
        atomic_calls.append(dict(envelope))
        return {
            "receipt_id": "receipt:layer6m-peek",
            "dispatch_id": str(envelope["dispatch_id"]),
            "goal_id": str(envelope["goal_id"]),
            "intent_id": str(envelope["intent_id"]),
            "binding_id": str(envelope["binding_id"]),
            "executor_ref": str(envelope["executor_ref"]),
            "status": "SUCCEEDED",
            "detail": "synthetic admitted dodge",
            "real_input": True,
            "payload": {
                "input_clean": True,
                "semantic_action_result": {
                    "before_scene": before,
                    "after_scene": after,
                },
            },
        }

    executor = BoundedVerifiedActionControllerExecutor(
        profile=SimpleNamespace(
            profile_id="authorable_verified_action:evade",
            max_attempts=1,
            max_duration_ms=5000,
            required_newer_scene=True,
            verification={},
        ),
        atomic_executor=atomic_executor,
        scene_state_provider=scene_provider,
        latest_scene_state_peek=latest_peek,
    )
    result = executor(node=node, plan=plan, run_control=None, event_callback=lambda _event: None)
    payload = result.controller_result

    assert result.ok is True
    assert provider_calls == []
    assert peek_calls == [1]
    assert len(atomic_calls) == 1
    assert payload["latest_scene_peek_reuse_count"] == 1
    assert payload["pre_observed_scene_reuse_count"] == 1


def test_layer6m_offline_report_surfaces_scene_reuse_hotpath_facts() -> None:
    from types import SimpleNamespace

    tool = _load_tool()
    run_result = SimpleNamespace(
        ok=True,
        visited=["continuous", "scene_source", "evade"],
        error="",
        run_elapsed_ms=55.0,
        controller_task_results={
            "continuous": {
                "controller_result": {
                    "ok": False,
                    "outcome": "cancelled",
                    "reason": "CONTINUOUS_HOLD_GUARD_CANCELLED_BY_FINAL_ADMISSION",
                    "atomic_action_count": 1,
                    "hold_preemption_probe_count": 4,
                    "hold_preemption_new_scene_count": 2,
                    "hold_preemption_rejection_count": 1,
                    "hold_preemption_prefetch_success_count": 1,
                    "transient_capture_idle_observation_count": 2,
                    "hold_preemption_capture_idle_count": 1,
                    "last_hold_preemption_admission": {
                        "admitted": False,
                        "reason": "higher_priority_candidate_available_at_issue",
                    },
                }
            },
            "evade": {
                "controller_result": {
                    "ok": True,
                    "outcome": "success",
                    "reason": "bounded_verified_action_post_observation_verified",
                    "atomic_action_count": 1,
                    "latest_scene_peek_reuse_count": 1,
                }
            },
        },
    )
    outcome = SimpleNamespace(run_trace=None, service_diagnostics={}, result=run_result)
    summary = tool._trace_explanatory_metrics(outcome)
    by_id = {item["node_id"]: item for item in summary["controller_terminal_summaries"]}

    assert by_id["continuous"]["hold_preemption_probe_count"] == 4
    assert by_id["continuous"]["hold_preemption_prefetch_success_count"] == 1
    assert by_id["continuous"]["transient_capture_idle_observation_count"] == 2
    assert by_id["continuous"]["hold_preemption_capture_idle_count"] == 1
    assert by_id["continuous"]["last_hold_preemption_admitted"] is False
    assert by_id["continuous"]["last_hold_preemption_reason"] == "higher_priority_candidate_available_at_issue"
    assert by_id["evade"]["latest_scene_peek_reuse_count"] == 1


def test_layer6m_native_gpu_color_batch_uses_one_submission_readback_barrier() -> None:
    core = (ROOT / "native/gpu_observer_core/gpu_color_observer_core.cpp").read_text(encoding="utf-8")
    start = core.index("std::vector<ColorObservation> ColorObserverCore::observe_batch(")
    end = core.index("\nColorObservation ColorObserverCore::observe_unlocked(", start)
    body = core[start:end]
    assert "observe_unlocked(" not in body
    assert body.count("m_context->Flush();") == 1
    assert "Queue all reductions and all tiny result copies before synchronizing." in body
    assert body.index("m_context->CopyResource") < body.index("m_context->Flush();") < body.index("m_context->Map")
    assert "source_srv" in body
    assert "single_surface_sync_lease" not in body  # host contract owns this label; core owns only GPU execution.


def test_layer6m_runtime_explanation_surfaces_existing_terminal_native_wgc_contention_accounting() -> None:
    from types import SimpleNamespace

    tool = _load_tool()
    diagnostics = {
        "capture_backend_product": {
            "provider": {
                "native_accounting_snapshot_source": "explicit_status_or_terminal_only",
                "gpu_observer_dispatch_count": 220,
                "native_producer_accounting": {
                    "frame_arrived_count": 777,
                    "frame_publish_count": 776,
                    "frame_callback_lock_wait_ms": 14.25,
                    "frame_callback_lock_wait_max_ms": 173.5,
                    "observer_capture_lock_hold_ms": 11.0,
                    "observer_capture_lock_hold_max_ms": 169.75,
                    "copy_resource_submit_max_ms": 1.5,
                },
            }
        },
        "canonical_event_projection_telemetry": {"internal_stage_telemetry_enabled": False},
    }
    outcome = SimpleNamespace(
        run_trace=None,
        service_diagnostics=diagnostics,
        result=SimpleNamespace(ok=True, visited=[], error="", run_elapsed_ms=1.0, controller_task_results={}),
    )

    summary = tool._trace_explanatory_metrics(outcome)
    contention = summary["native_wgc_contention"]
    assert contention["available"] is True
    assert contention["snapshot_source"] == "explicit_status_or_terminal_only"
    assert contention["gpu_observer_dispatch_count"] == 220
    assert contention["metrics"]["frame_callback_lock_wait_max_ms"] == 173.5
    assert contention["metrics"]["observer_capture_lock_hold_max_ms"] == 169.75
    assert contention["metrics"]["copy_resource_submit_max_ms"] == 1.5
    assert "explanatory" in contention["interpretation"]


def test_layer6m_native_contention_diagnostics_reuse_existing_terminal_accounting_without_hotpath_hooks() -> None:
    source = TOOL.read_text(encoding="utf-8")
    assert 'capture_provider.get("native_producer_accounting", {})' in source
    assert 'capture_provider.get("native_accounting_snapshot_source", "")' in source
    assert '"native_wgc_contention": native_wgc_contention' in source

    runtime_sources = [
        ROOT / "automation_studio" / "runtime_plan" / "runner.py",
        ROOT / "automation_studio" / "controller_product.py",
        ROOT / "automation_studio" / "unified_perception.py",
        ROOT / "automation_studio" / "native_wgc_gpu_surface.py",
    ]
    for path in runtime_sources:
        text = path.read_text(encoding="utf-8")
        assert "native_wgc_contention" not in text



def test_layer6m_runtime_explanation_separates_action_target_age_from_latest_scene_age_and_input_dispatch() -> None:
    from types import SimpleNamespace

    tool = _load_tool()

    class FakeTrace:
        def to_dict(self):
            return {
                "entries": [
                    {
                        "attributes": {
                            "controller_result": {
                                "last_hold_preemption_admission": {
                                    "source_frame_age_ms": 166.0,
                                    "scene_observation_age_ms": 24.0,
                                }
                            }
                        }
                    },
                    {
                        "attributes": {
                            "frame_age_at_decision_ms": 31.0,
                        }
                    },
                ]
            }

    diagnostics = {
        "supervised_desktop_io": {
            "receipts": [
                {
                    "input_result": {
                        "metadata": {
                            "input_dispatch_started_at_monotonic": 10.000,
                            "input_dispatch_completed_at_monotonic": 10.004,
                        }
                    }
                }
            ]
        },
        "capture_backend_product": {
            "perception": {
                "capture": {"bus_stats": {"dropped_frames": 12}}
            }
        },
    }
    outcome = SimpleNamespace(
        run_trace=FakeTrace(),
        service_diagnostics=diagnostics,
        result=SimpleNamespace(ok=True, visited=[], error="", run_elapsed_ms=1.0, controller_task_results={}),
    )

    summary = tool._trace_explanatory_metrics(outcome)
    assert summary["action_target_source_age_ms"]["distribution"]["p50"] == 166.0
    assert summary["latest_revalidation_scene_observation_age_ms"]["distribution"]["p50"] == 24.0
    assert summary["frame_age_at_decision_ms"]["distribution"]["p50"] == 31.0
    assert abs(summary["input_dispatch_duration_ms"]["distribution"]["p50"] - 4.0) < 1e-6
    assert "not the latest revalidation SceneState age" in summary["action_target_source_age_ms"]["interpretation"]
    assert "not synonymous with native producer frame loss" in summary["dropped_frame_count"]["interpretation"]


def test_layer6m_latency_diagnostic_does_not_add_product_hotpath_instrumentation() -> None:
    source = TOOL.read_text(encoding="utf-8")
    assert '"scene_observation_age_ms"' in source
    assert '"input_dispatch_started_at_monotonic"' in source
    assert '"input_dispatch_completed_at_monotonic"' in source
    runtime_sources = [
        ROOT / "automation_studio" / "runtime_plan" / "runner.py",
        ROOT / "automation_studio" / "controller_product.py",
        ROOT / "automation_studio" / "unified_perception.py",
        ROOT / "automation_studio" / "native_wgc_gpu_surface.py",
        ROOT / "automation_studio" / "supervised_desktop_io.py",
    ]
    for path in runtime_sources:
        assert "latest_revalidation_scene_observation_age_ms" not in path.read_text(encoding="utf-8")


def test_layer6m_inflight_hotpath_projection_does_not_replay_terminal_history() -> None:
    from automation_studio.runtime_plan.inflight_task import RunnerInFlightTaskSupervisor

    supervisor = RunnerInFlightTaskSupervisor()
    # Seed diagnostic history directly: this test is about projection shape, not
    # task execution semantics (covered by the dedicated inflight-task suite).
    supervisor._terminal_history.extend(  # type: ignore[attr-defined]
        [
            {"task_identity": {"task_id": "old-1"}, "task_result": {"payload": "x" * 64}},
            {"task_identity": {"task_id": "old-2"}, "task_result": {"payload": "y" * 64}},
        ]
    )
    full = supervisor.snapshot()
    compact = supervisor.hotpath_snapshot()

    assert full["history_projection"] == "full"
    assert len(full["terminal_history"]) == 2
    assert compact["history_projection"] == "hotpath_compact"
    assert compact["terminal_history_count"] == 2
    assert "terminal_history" not in compact
    assert "emergency_release_history" not in compact


def test_layer6m_runner_uses_compact_inflight_projection_only_on_active_dispatch_hotpath() -> None:
    runner_source = (ROOT / "automation_studio" / "runtime_plan" / "runner.py").read_text(encoding="utf-8")
    inflight_source = (ROOT / "automation_studio" / "runtime_plan" / "inflight_task.py").read_text(encoding="utf-8")

    assert "def hotpath_snapshot(self)" in inflight_source
    assert 'payload["terminal_history_count"] = len(self._terminal_history)' in inflight_source
    assert runner_source.count("inflight_task_supervisor.hotpath_snapshot()") >= 8
    # Final RuntimeRunResult keeps the authoritative full history.
    assert "**inflight_task_supervisor.snapshot()," in runner_source



def test_layer6m_semantic_action_receipt_projects_only_current_invocation_input_delta() -> None:
    from types import SimpleNamespace
    from automation_studio.runtime_plan.run_control import create_run_control
    from tests.ic5_fixtures import scene

    from automation_studio.controller_product import SupervisedSemanticPulseDriver
    from automation_studio.game_control_profile import default_wasd_game_control_profile
    from automation_studio.semantic_action_executor import SemanticActionExecutor

    class _Runtime:
        def __init__(self) -> None:
            self.real_input = True
            self.ownership = SimpleNamespace(clean=True)

        def execute(self, node, _plan):
            return SimpleNamespace(
                ok=True,
                detail="supervised_desktop_io_dispatch_succeeded",
                input_result={
                    "dry_run": False,
                    "real_input_enabled": True,
                    "key": node.params.get("key"),
                },
            )

        def release_all(self, _reason: str) -> bool:
            return True

    scene_counter = {"value": 0}

    def _scene(**_kwargs):
        scene_counter["value"] += 1
        return {
            "scene_state": {
                "frame_id": f"frame:{scene_counter['value']}",
                "fresh": True,
                **scene(False, frame=f"frame:{scene_counter['value']}"),
                "ui": {"menu_open": scene_counter["value"] % 2 == 0},
            }
        }

    driver = SupervisedSemanticPulseDriver(
        profile=default_wasd_game_control_profile(),
        supervised_runtime=_Runtime(),
        plan=SimpleNamespace(),
        owner="layer6m-per-invocation-receipt-test",
        sleep_fn=lambda _seconds: None,
    )
    executor = SemanticActionExecutor(
        profile=default_wasd_game_control_profile(),
        input_sink=driver,
        scene_state_provider=_scene,
        sleep_fn=lambda _seconds: None,
    )

    def _envelope(index: int) -> dict:
        return {
            "dispatch_id": f"dispatch:{index}",
            "goal_id": f"goal:{index}",
            "intent_id": f"intent:{index}",
            "binding_id": "binding:open_menu",
            "executor_ref": "executor.semantic_action",
            "executor_kind": "atomic_executor",
            "task_type": "action",
            "intent_kind": "open_menu",
            "payload": {
                "semantic_action": "open_menu",
                "press_ms": 1,
                "verification": {
                    "path": "ui.menu_open",
                    "operator": "eq",
                    "expected": True,
                    "required_fresh": True,
                },
                "max_verify_attempts": 1,
                "verify_interval_ms": 0,
            },
        }

    control = create_run_control(run_id="layer6m-receipt-scope")
    receipts = [
        executor(envelope=_envelope(index), node=None, plan=None, run_control=control)
        for index in range(64)
    ]

    assert driver.receipt_count == 64
    assert all(item.status == "SUCCEEDED" for item in receipts)
    assert all(item.payload["input_receipt_scope"] == "semantic_action_invocation" for item in receipts)
    assert all(item.payload["input_receipt_count"] == 1 for item in receipts)
    assert all(len(item.payload["input_receipts"]) == 1 for item in receipts)
    assert receipts[0].payload["input_receipt_total_count"] == 1
    assert receipts[-1].payload["input_receipt_total_count"] == 64


def test_layer6m_continuous_failure_reads_constant_time_latest_driver_receipt_projection() -> None:
    source = (ROOT / "automation_studio" / "controller_product.py").read_text(encoding="utf-8")
    failure_block = source.split('if receipt.status != "SUCCEEDED" or not clean:', 1)[1].split("recoverable = (", 1)[0]
    assert 'getattr(self.input_driver, "latest_receipt", None)' in failure_block
    assert "self.input_driver.receipts[-1]" not in failure_block


def test_layer6m_semantic_dispatch_receipt_does_not_embed_run_lifetime_input_history() -> None:
    source = (ROOT / "automation_studio" / "semantic_action_executor.py").read_text(encoding="utf-8")
    assert '"input_receipt_scope": "semantic_action_invocation"' in source
    assert '"input_receipts": invocation_input_receipts' in source
    assert '"input_receipts": list(self.input_sink.receipts)' not in source
    assert "receipts_since" in source
