from __future__ import annotations

import ast
import copy
import inspect
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.game_control_profile import SemanticControlAction, default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver, ToyWindowCaptureSceneSource
from automation_studio.self_owned_toy_supervision_closure_v4232 import run_v4232_toy_host
from automation_studio.unified_perception import (
    UNIFIED_PERCEPTION_CONTRACT,
    UNIFIED_PERCEPTION_PROFILE_SCHEMA,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)

V4233_SCHEMA = "v4233_unified_perception_product_report_v0_1"
V4233_CONTRACT = "saved_blueprint_unified_perception_moveto_vertical_slice_v0_1"
V4233_PRIMARY_STATE_DELTA = (
    "one_saved_blueprint_drives_capture_framebus_framelease_observers_detectionbus_scenestate_"
    "declarative_policy_activegoal_controller_executor_through_the_unique_runner"
)
V4233_SAFETY_DOMAIN = "unified_real_perception_product_chain"
V4233_DEFAULT_PROJECT = "examples/reactive_unified_perception_moveto_v4233.blueprint_v2.json"
V4233_REPORT_JSON = "v4233_unified_perception_product_report.json"
V4233_REPORT_TXT = "v4233_unified_perception_product_report.txt"
V4233_TOY_TITLE = "Automation Studio V4.233 Unified Perception Toy"
PLAYER_RGB = (0, 220, 255)
TARGET_RGB = (255, 210, 0)


def _latest_task(result: Any) -> dict[str, Any]:
    values = list(result.controller_task_results.values())
    if values:
        return dict(values[-1])
    history = list((result.inflight_task or {}).get("terminal_history", []) or [])
    return dict((history[-1].get("task_result") or {})) if history else {}


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(item.get("event", "") or "") for item in events]


def _profile_from_compiled(project_path: str | Path) -> tuple[Any, UnifiedPerceptionProfile]:
    compiled = compile_saved_blueprint_product(project_path)
    scene_node = compiled.plan.node_map()["scene_source"]
    raw_profile = dict(scene_node.params.get("perception_profile", {}) or {})
    return compiled, UnifiedPerceptionProfile.from_dict(raw_profile)


class SyntheticPerceptionWorld:
    """Raw RGB environment fixture; it never emits SceneState or chooses actions."""

    def __init__(self, *, player_x: float = 72.0, target_x: float | None = 520.0, movement_per_pulse: float = 72.0) -> None:
        self.width = 640
        self.height = 300
        self.player_x = float(player_x)
        self.target_x = None if target_x is None else float(target_x)
        self.movement_per_pulse = float(movement_per_pulse)
        self.capture_count = 0
        self.pulse_count = 0

    def on_pulse(self, action: SemanticControlAction, duration_ms: int) -> None:
        scale = max(0.25, float(duration_ms) / 90.0)
        delta = self.movement_per_pulse * scale
        if action == SemanticControlAction.MOVE_LEFT:
            self.player_x -= delta
        elif action == SemanticControlAction.MOVE_RIGHT:
            self.player_x += delta
        self.player_x = max(20.0, min(float(self.width - 20), self.player_x))
        self.pulse_count += 1

    def _render(self) -> bytes:
        data = bytearray(self.width * self.height * 3)

        def rect(cx: float, cy: float, half_w: int, half_h: int, rgb: tuple[int, int, int]) -> None:
            left = max(0, int(round(cx)) - half_w)
            right = min(self.width - 1, int(round(cx)) + half_w)
            top = max(0, int(round(cy)) - half_h)
            bottom = min(self.height - 1, int(round(cy)) + half_h)
            for y in range(top, bottom + 1):
                row = y * self.width * 3
                for x in range(left, right + 1):
                    idx = row + x * 3
                    data[idx:idx + 3] = bytes(rgb)

        rect(self.player_x, 205.0, 15, 15, PLAYER_RGB)
        if self.target_x is not None:
            rect(self.target_x, 204.0, 18, 44, TARGET_RGB)
        return bytes(data)

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        self.capture_count += 1
        return FrameSnapshot(
            width=self.width,
            height=self.height,
            pixel_format="RGB",
            data=self._render(),
            bytes_per_line=self.width * 3,
            frame_id=int(frame_id),
            source="v4233_synthetic_perception_world",
            provider_id="v4233_synthetic_perception_world",
            coordinate_space="toy_window_content",
            region=(0, 0, self.width, self.height),
            metadata={
                "provider_id": "v4233_synthetic_perception_world",
                "environment_only": True,
                "scene_state_emitted": False,
                "business_orchestration": False,
            },
        )


class RawToyCaptureAdapter:
    """Convert the existing self-owned Toy raw frame into the generic headless contract."""

    def __init__(self, title: str) -> None:
        self.source = ToyWindowCaptureSceneSource(window_title=title, max_scene_age_ms=1000)
        self.capture_count = 0

    def resolve_window(self) -> Any:
        return self.source.resolve_window()

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        raw = self.source.capture_frame()
        self.capture_count += 1
        return FrameSnapshot(
            width=raw.width,
            height=raw.height,
            pixel_format="RGB",
            data=raw.rgb_bytes,
            bytes_per_line=raw.width * 3,
            frame_id=int(frame_id),
            source="self_owned_toy_window",
            provider_id="self_owned_toy_window_headless",
            coordinate_space="toy_window_content",
            region=(0, 0, raw.width, raw.height),
            metadata={
                "provider_id": "self_owned_toy_window_headless",
                "capture_backend_id": raw.backend_id,
                "hwnd": raw.hwnd,
                "window_title": raw.window_title,
                "client_rect": list(raw.client_rect),
                "window_generation": raw.window_generation,
                "environment_only": True,
            },
        )


class _SharedV4233SceneStateProjection:
    """Deterministic focused-fixture projection shared by Runner and Controller.

    The underlying UnifiedPerceptionSceneSource remains the only SceneState
    producer.  The Controller advances it; the Runner consumes a deeply copied
    cached projection.  A bounded event handshake prevents the intentionally
    fast ``skip_wait`` Runner loop from exhausting ``max_steps`` before the
    runner-managed ControllerTask gets CPU time and reaches a terminal result.

    This is test-fixture scheduling only: it does not change Runner semantics,
    product Runtime behavior, controller policy, timeouts, or input authority.
    """

    def __init__(self, source: UnifiedPerceptionSceneSource, *, terminal_wait_s: float = 4.0) -> None:
        self._source = source
        self._lock = threading.RLock()
        self._controller_started = threading.Event()
        self._controller_terminal = threading.Event()
        self._terminal_wait_s = max(0.1, float(terminal_wait_s))
        self._latest_snapshot: Any | None = None
        self._latest_payload: dict[str, Any] = {}
        self._provider_calls = 0
        self._refresh_count = 0
        self._terminal_wait_count = 0
        self._terminal_wait_timeout_count = 0
        self._controller_terminal_reason = ""

    def _refresh_locked(self) -> Any:
        snapshot = self._source.observe()
        diagnostics = self._source.diagnostics()
        self._latest_snapshot = snapshot
        self._refresh_count += 1
        self._latest_payload = {
            "ok": True,
            "scene_state": copy.deepcopy(dict(diagnostics.get("last_scene_state", {}) or {})),
            "detail": f"v4233_shared_scene_state:{snapshot.frame_id}",
            "diagnostics": {
                "contract": diagnostics.get("contract", ""),
                "provider_business_orchestration": False,
                "shared_scene_state_projection": True,
                "underlying_source_single_producer": True,
                "runner_reads_cached_snapshot": True,
                "refresh_count": self._refresh_count,
            },
        }
        return snapshot

    def prime(self) -> Any:
        with self._lock:
            return self._refresh_locked()

    def observe(self) -> Any:
        with self._lock:
            return self._refresh_locked()

    def mark_controller_started(self) -> None:
        self._controller_terminal.clear()
        self._controller_started.set()

    def mark_controller_terminal(self, reason: str) -> None:
        self._controller_terminal_reason = str(reason or "")
        self._controller_terminal.set()

    def provider(self, **_kwargs: Any) -> dict[str, Any]:
        self._provider_calls += 1
        if self._provider_calls > 1 and not self._controller_terminal.is_set():
            self._terminal_wait_count += 1
            if not self._controller_started.wait(timeout=self._terminal_wait_s):
                self._terminal_wait_timeout_count += 1
                raise RuntimeError("V4233_CONTROLLER_TASK_DID_NOT_START_BEFORE_NEXT_SCENE_CYCLE")
            if not self._controller_terminal.wait(timeout=self._terminal_wait_s):
                self._terminal_wait_timeout_count += 1
                raise RuntimeError("V4233_CONTROLLER_TASK_DID_NOT_REACH_TERMINAL_BEFORE_NEXT_SCENE_CYCLE")
        with self._lock:
            if self._latest_snapshot is None:
                self._refresh_locked()
            return copy.deepcopy(self._latest_payload)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "provider_calls": self._provider_calls,
            "refresh_count": self._refresh_count,
            "terminal_wait_count": self._terminal_wait_count,
            "terminal_wait_timeout_count": self._terminal_wait_timeout_count,
            "controller_started": self._controller_started.is_set(),
            "controller_terminal": self._controller_terminal.is_set(),
            "controller_terminal_reason": self._controller_terminal_reason,
            "runner_reads_cached_snapshot": True,
            "underlying_source_single_producer": True,
        }


class _DeterministicV4233ControllerTaskExecutor:
    def __init__(self, executor: RunnerManagedMoveToExecutor, projection: _SharedV4233SceneStateProjection) -> None:
        self._executor = executor
        self._projection = projection

    def __call__(self, **kwargs: Any) -> Any:
        self._projection.mark_controller_started()
        result: Any = None
        try:
            result = self._executor(**kwargs)
            return result
        finally:
            detail = getattr(result, "detail", "") if result is not None else "controller_executor_raised"
            self._projection.mark_controller_terminal(str(detail or "controller_terminal"))


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled, profile = _profile_from_compiled(project_path)
    scene = compiled.plan.node_map()["scene_source"]
    return {
        "name": "saved_blueprint_compiles_unified_perception_product_path",
        "ok": bool(
            validation.ok
            and compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
            and compiled.plan.meta.get("runtime_plan_handbuilt") is False
            and scene.params.get("source_id") == "unified_perception_scene"
            and profile.schema_version == UNIFIED_PERCEPTION_PROFILE_SCHEMA
            and len(profile.observers) == 2
            and {item.entity_role for item in profile.observers} == {"player", "target"}
        ),
        "validation_errors": list(validation.errors),
        "runtime_plan_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt"),
        "profile": profile.to_dict(),
    }


def _run_synthetic_product(project_path: str | Path) -> dict[str, Any]:
    _, profile = _profile_from_compiled(project_path)
    world = SyntheticPerceptionWorld()
    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=world.capture_frame,
        run_id="v4233_synthetic_product",
        backend_id="v4233_synthetic_capture_backend",
    )
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner="v4233_synthetic_controller",
        real_input=False,
        sleep_fn=lambda seconds: time.sleep(min(float(seconds), 0.02)),
        after_pulse=world.on_pulse,
    )
    shared_scene = _SharedV4233SceneStateProjection(source)
    shared_scene.prime()
    controller = RunnerManagedMoveToExecutor(scene_source=shared_scene, input_sink=driver)
    deterministic_executor = _DeterministicV4233ControllerTaskExecutor(controller, shared_scene)
    events: list[dict[str, Any]] = []
    try:
        product = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                controller_task_executor=deterministic_executor,
                controller_task_real_input=False,
                scene_state_provider=shared_scene.provider,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=6000,
            run_timeout_ms=16000,
            runtime_event_callback=events.append,
            skip_wait=True,
        )
        result = product.result
        task = _latest_task(result)
        diagnostics = source.diagnostics()
        scheduling = shared_scene.diagnostics()
        bus = dict(diagnostics.get("capture", {}).get("bus_stats", {}) or {})
        dbus = dict(diagnostics.get("detection_bus", {}) or {})
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        distance = scene.get("navigation", {}).get("distance")
        last_cycle = dict(diagnostics.get("last_cycle", {}) or {})
        last_observations = list(last_cycle.get("observations", []) or [])
        last_published = list(last_cycle.get("published", []) or [])
        last_claims = list(last_cycle.get("claims", []) or [])
        last_acks = list(last_cycle.get("acks", []) or [])
        checks = {
            "runner_ok": result.ok,
            "task_success": task.get("outcome") == "success",
            "target_reached": distance is not None and float(distance) <= float(profile.stop_radius) + 8.0,
            "real_formal_product_path": product.compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
            "capture_published": int(bus.get("accepted_count", 0)) >= 1,
            "framelease_zero": diagnostics.get("active_lease_count") == 0,
            "two_observers_in_last_cycle": len(last_observations) == 2 and all(item.get("matched") is True for item in last_observations),
            "last_cycle_published_two": len(last_published) == 2 and all(item.get("ok") is True for item in last_published),
            "last_cycle_claimed_and_acked_two": (
                len(last_claims) == 2
                and len(last_acks) == 2
                and all(item.get("ok") is True for item in last_claims)
                and all(item.get("ok") is True for item in last_acks)
            ),
            "detections_acked": int(dbus.get("acked_event_count", 0)) >= 2,
            "direction_input_seen": any(item.get("phase") == "key_down" for item in driver.receipts),
            "input_clean": driver.input_clean,
            "no_supervision_violation": "controller_task_supervision_violation" not in _event_names(events),
            "provider_not_business_orchestrator": diagnostics.get("provider_business_orchestration") is False,
        }
        return {
            "name": "synthetic_saved_blueprint_runs_full_unified_perception_moveto_chain",
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [key for key, value in checks.items() if not value],
            "task": task,
            "perception": diagnostics,
            "scheduling": scheduling,
            "runtime_event_names": _event_names(events),
            "world": {"capture_count": world.capture_count, "pulse_count": world.pulse_count, "player_x": world.player_x},
        }
    finally:
        driver.release_all("v4233_synthetic_finally")
        source.close()


def _target_missing_case(project_path: str | Path) -> dict[str, Any]:
    _, profile = _profile_from_compiled(project_path)
    world = SyntheticPerceptionWorld(target_x=None)
    source = UnifiedPerceptionSceneSource(profile=profile, capture_provider=world.capture_frame, run_id="v4233_target_missing")
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(), owner="v4233_target_missing", real_input=False,
        sleep_fn=lambda _seconds: None, after_pulse=world.on_pulse,
    )
    controller = RunnerManagedMoveToExecutor(scene_source=source, input_sink=driver)
    events: list[dict[str, Any]] = []
    try:
        product = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                controller_task_executor=controller,
                controller_task_real_input=False,
                scene_state_provider=source.provider,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=80,
            run_timeout_ms=3000,
            runtime_event_callback=events.append,
            skip_wait=True,
        )
        diagnostics = source.diagnostics()
        scene = diagnostics.get("last_scene_state", {})
        checks = {
            "target_not_visible": scene.get("navigation", {}).get("target_visible") is False,
            "move_not_requested": scene.get("policy", {}).get("move_requested") is False,
            "no_controller_task": not product.result.controller_task_results,
            "zero_input": not driver.receipts and driver.input_clean,
            "lease_zero": diagnostics.get("active_lease_count") == 0,
        }
        return {
            "name": "missing_target_fails_closed_before_candidate_or_input",
            "ok": all(checks.values()),
            "checks": checks,
            "scene_state": scene,
            "runtime_event_names": _event_names(events),
        }
    finally:
        driver.release_all("v4233_missing_target_finally")
        source.close()


def _lease_generation_case(project_path: str | Path) -> dict[str, Any]:
    _, profile = _profile_from_compiled(project_path)
    world = SyntheticPerceptionWorld()
    source = UnifiedPerceptionSceneSource(profile=profile, capture_provider=world.capture_frame, run_id="v4233_generation_guard")
    first = source.provider()
    reset = source.capture_session.reset_device_generation("v4233_focused_generation_reset")
    second = source.provider()
    diagnostics = source.diagnostics()
    source.close()
    checks = {
        "first_ok": first.get("ok") is True,
        "generation_reset_ok": reset.ok is True,
        "second_ok": second.get("ok") is True,
        "backend_generation_advanced": diagnostics.get("capture", {}).get("backend_generation", 0) >= 2,
        "lease_zero": diagnostics.get("active_lease_count") == 0,
        "old_frame_not_reused": first.get("scene_state", {}).get("frame_id") != second.get("scene_state", {}).get("frame_id"),
    }
    return {
        "name": "generation_reset_rebuilds_framebus_and_keeps_lease_fail_closed",
        "ok": all(checks.values()),
        "checks": checks,
        "capture": diagnostics.get("capture"),
    }


def _architecture_case() -> dict[str, Any]:
    import automation_studio.runtime_plan.runner as runner_module
    import automation_studio.unified_perception as perception_module

    source = inspect.getsource(perception_module)
    tree = ast.parse(source)
    forbidden_calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"pulse", "key_down", "key_up", "run_minimal_runtime_plan", "run_saved_blueprint_product"}:
                forbidden_calls.append(node.func.attr)
    return {
        "name": "unified_perception_is_capability_only_and_unique_runner_remains_authoritative",
        "ok": bool(
            not forbidden_calls
            and "RuntimeSession" not in source
            and "Qt" not in source
            and "intent_arbiter" not in source
            and "active_goal_dispatch" not in source
            and "def run_minimal_runtime_plan" in inspect.getsource(runner_module)
        ),
        "forbidden_calls": forbidden_calls,
        "runtime_session_created": False,
        "qt_required": False,
        "provider_business_orchestration": False,
        "second_runner_created": False,
    }


def _bounded_failed_scenario_diagnostic(item: dict[str, Any]) -> dict[str, Any]:
    """Return a compact, post-failure snapshot without changing scenario behavior.

    V4.233 predates the later focused-matrix diagnostics conventions.  A failed
    full regression therefore used to collapse to ``scenario_count_mismatch``
    even though each scenario already carried useful predicate data.  Keep the
    runtime semantics untouched and retain only bounded evidence that lets a
    historical pytest log identify the exact scenario/predicate that failed.
    """

    checks = dict(item.get("checks", {}) or {})
    failed_predicates = [str(value) for value in list(item.get("failed_predicates", []) or [])]
    if not failed_predicates:
        failed_predicates = [str(name) for name, value in checks.items() if value is not True]

    diagnostic: dict[str, Any] = {
        "name": str(item.get("name", "<unnamed>")),
        "failed_predicates": failed_predicates,
        "checks": checks,
    }

    task = dict(item.get("task", {}) or {})
    if task:
        diagnostic["task"] = {
            key: task.get(key)
            for key in ("task_id", "outcome", "detail", "terminal_reason", "reason")
            if key in task
        }

    world = dict(item.get("world", {}) or {})
    if world:
        diagnostic["world"] = {
            key: world.get(key)
            for key in ("capture_count", "pulse_count", "player_x")
            if key in world
        }

    perception = dict(item.get("perception", {}) or {})
    if perception:
        capture = dict(perception.get("capture", {}) or {})
        bus_stats = dict(capture.get("bus_stats", {}) or {})
        detection_bus = dict(perception.get("detection_bus", {}) or {})
        scene_state = dict(perception.get("last_scene_state", {}) or {})
        navigation = dict(scene_state.get("navigation", {}) or {})
        last_cycle = dict(perception.get("last_cycle", {}) or {})
        diagnostic["perception"] = {
            "active_lease_count": perception.get("active_lease_count"),
            "capture_accepted_count": bus_stats.get("accepted_count"),
            "detection_acked_event_count": detection_bus.get("acked_event_count"),
            "target_visible": navigation.get("target_visible"),
            "distance": navigation.get("distance"),
            "last_cycle_observation_count": len(list(last_cycle.get("observations", []) or [])),
            "last_cycle_published_count": len(list(last_cycle.get("published", []) or [])),
            "last_cycle_claim_count": len(list(last_cycle.get("claims", []) or [])),
            "last_cycle_ack_count": len(list(last_cycle.get("acks", []) or [])),
        }

    runtime_event_names = [str(value) for value in list(item.get("runtime_event_names", []) or [])]
    if runtime_event_names:
        diagnostic["runtime_event_tail"] = runtime_event_names[-12:]

    if item.get("ok") is not True and not failed_predicates:
        diagnostic["diagnostic_gap"] = "scenario_failed_without_explicit_failed_predicate"
    return diagnostic


def run_v4233_focused_matrix(project_path: str | Path = V4233_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _run_synthetic_product(project_path),
        _target_missing_case(project_path),
        _lease_generation_case(project_path),
        _architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    failed_scenarios = [
        _bounded_failed_scenario_diagnostic(item)
        for item in scenarios
        if item.get("ok") is not True
    ]
    return {
        "schema": V4233_SCHEMA,
        "contract": V4233_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4233_PRIMARY_STATE_DELTA,
        "safety_domain": V4233_SAFETY_DOMAIN,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "failed_scenarios": failed_scenarios,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "capture_backend_v2": True,
        "latest_only_framebus": True,
        "framelease": True,
        "declarative_observer_profile": True,
        "detection_bus": True,
        "scene_state_builder": True,
        "declarative_policy_and_controller_reused": True,
        "supervision_domain_reopened": False,
        "runtime_session_created": False,
        "qt_required": False,
        "real_smoke_attempted": False,
        "real_round_count": 0,
        "real_rounds_passed": 0,
        "real_input": False,
        "terminal_reason": "v4233_unified_perception_focused_passed" if ok else "v4233_unified_perception_focused_failed",
        "next_allowed_step": "run the self-owned Toy real-input vertical slice, then one full local regression",
    }


def wait_for_v4233_toy_ready(source: UnifiedPerceptionSceneSource, adapter: RawToyCaptureAdapter, *, timeout_s: float = 8.0) -> tuple[Any, dict[str, Any]]:
    deadline = time.monotonic() + timeout_s
    last_error = ""
    while time.monotonic() < deadline:
        try:
            info = adapter.resolve_window()
            payload = source.provider()
            scene = payload["scene_state"]
            if scene.get("navigation", {}).get("target_visible") and scene.get("player", {}).get("position"):
                return info, {
                    "ready": True,
                    "real_capture": True,
                    "player_x": scene["player"]["position"]["x"],
                    "target_x": scene["navigation"]["target_position"]["x"],
                }
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.1)
    raise RuntimeError(f"V4.233 Toy readiness timeout: {last_error}")


def run_v4233_real_toy(*, project_path: str | Path = V4233_DEFAULT_PROJECT, real_input: bool, output_dir: str | Path) -> dict[str, Any]:
    focused = run_v4233_focused_matrix(project_path)
    if not sys.platform.startswith("win"):
        payload = dict(focused)
        payload.update({"ok": False, "terminal_reason": "windows_required_for_v4233_real_toy", "real_smoke_attempted": False})
        write_v4233_report(payload, output_dir)
        return payload

    title = f"{V4233_TOY_TITLE} — Real Product Round 1"
    host: subprocess.Popen[Any] | None = None
    source: UnifiedPerceptionSceneSource | None = None
    driver: SemanticInputDriver | None = None
    try:
        host = subprocess.Popen([sys.executable, "main.py", "v4233-unified-perception-toy-host", "--title", title])
        _, profile = _profile_from_compiled(project_path)
        adapter = RawToyCaptureAdapter(title)
        source = UnifiedPerceptionSceneSource(
            profile=profile,
            capture_provider=adapter.capture_frame,
            run_id="v4233_real_product",
            backend_id="v4233_real_toy_capture_backend",
        )
        info, readiness = wait_for_v4233_toy_ready(source, adapter)
        driver = SemanticInputDriver(
            profile=default_wasd_game_control_profile(),
            owner="v4233_real_product_controller",
            real_input=bool(real_input),
            hwnd=info.hwnd,
            window_title=title,
            sleep_fn=time.sleep,
        )
        controller = RunnerManagedMoveToExecutor(scene_source=source, input_sink=driver)
        events: list[dict[str, Any]] = []
        product = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                controller_task_executor=controller,
                controller_task_real_input=bool(real_input),
                scene_state_provider=source.provider,
            ),
            execution_settings={"real_input": bool(real_input), "dry_run": not bool(real_input)},
            max_steps=6000,
            run_timeout_ms=18000,
            runtime_event_callback=events.append,
            skip_wait=True,
        )
        result = product.result
        task = _latest_task(result)
        diagnostics = source.diagnostics()
        capture = dict(diagnostics.get("capture", {}) or {})
        dbus = dict(diagnostics.get("detection_bus", {}) or {})
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        receipts = list(driver.receipts)
        direction_down = [item for item in receipts if item.get("phase") == "key_down"]
        direction_release = [item for item in receipts if item.get("phase") in {"key_up", "terminal_release"}]
        last_cycle = dict(diagnostics.get("last_cycle", {}) or {})
        last_claims = list(last_cycle.get("claims", []) or [])
        last_acks = list(last_cycle.get("acks", []) or [])
        checks = {
            "focused_passed": focused.get("ok") is True,
            "runner_ok": result.ok,
            "controller_succeeded": task.get("outcome") == "success",
            "target_reached": float(scene.get("navigation", {}).get("distance", 99999.0) or 99999.0) <= profile.stop_radius + 8.0,
            "real_capture": capture.get("real_capture_performed") is True and adapter.capture_count >= 1,
            "real_input": bool(real_input and direction_down),
            "input_released": len(direction_release) >= 1 and driver.input_clean,
            "framelease_zero": diagnostics.get("active_lease_count") == 0,
            "detections_acked": int(dbus.get("acked_event_count", 0)) >= 2,
            "last_cycle_claimed_and_acked": (
                len(last_claims) >= 1
                and len(last_claims) == len(last_acks)
                and all(item.get("ok") is True for item in last_acks)
            ),
            "no_supervision_violation": "controller_task_supervision_violation" not in _event_names(events),
            "standard_compiler_unique_runner": product.compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        }
        round_payload = {
            "round": 1,
            "scenario": "healthy_unified_perception_moveto",
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [key for key, value in checks.items() if not value],
            "readiness": readiness,
            "task": task,
            "perception": diagnostics,
            "direction_receipts": receipts,
            "runtime_event_names": _event_names(events),
        }
        payload = dict(focused)
        payload.update({
            "ok": bool(focused.get("ok") and round_payload["ok"]),
            "real_smoke_attempted": True,
            "real_round_count": 1,
            "real_rounds_passed": 1 if round_payload["ok"] else 0,
            "real_rounds": [round_payload],
            "real_input": bool(real_input and round_payload["ok"]),
            "terminal_reason": "v4233_unified_perception_real_smoke_passed" if round_payload["ok"] else "v4233_unified_perception_real_smoke_failed",
            "next_allowed_step": "run one full local regression; after PASS continue generic observer/profile capability expansion",
        })
        write_v4233_report(payload, output_dir)
        return payload
    except Exception as exc:
        payload = dict(focused)
        payload.update({
            "ok": False,
            "real_smoke_attempted": True,
            "real_round_count": 1,
            "real_rounds_passed": 0,
            "real_input": False,
            "real_rounds": [{"round": 1, "scenario": "healthy_unified_perception_moveto", "ok": False, "error_type": type(exc).__name__, "error": str(exc)}],
            "terminal_reason": "v4233_unified_perception_real_smoke_failed",
        })
        write_v4233_report(payload, output_dir)
        return payload
    finally:
        if driver is not None:
            try: driver.release_all("v4233_real_finally")
            except Exception: pass
        if source is not None:
            try: source.close()
            except Exception: pass
        if host is not None:
            try:
                host.terminate(); host.wait(timeout=3)
            except Exception:
                try: host.kill()
                except Exception: pass


def validate_v4233_report(payload: dict[str, Any], *, require_real_input: bool = False) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema") != V4233_SCHEMA: errors.append("schema_mismatch")
    if payload.get("contract") != V4233_CONTRACT: errors.append("contract_mismatch")
    if payload.get("ok") is not True: errors.append("report_not_ok")
    if payload.get("passed_scenario_count") != payload.get("scenario_count"):
        passed = payload.get("passed_scenario_count")
        total = payload.get("scenario_count")
        errors.append(f"scenario_count_mismatch:{passed}/{total}")
        failed = list(payload.get("failed_scenarios", []) or [])
        if not failed:
            failed = [
                _bounded_failed_scenario_diagnostic(dict(item))
                for item in list(payload.get("scenarios", []) or [])
                if item.get("ok") is not True
            ]
        for item in failed:
            predicates = ",".join(str(value) for value in list(item.get("failed_predicates", []) or [])) or "unspecified"
            checks = dict(item.get("checks", {}) or {})
            check_state = ",".join(f"{name}={value!r}" for name, value in checks.items()) or "none"
            errors.append(
                f"scenario_failed:{item.get('name', '<unnamed>')}:predicates={predicates}:checks={check_state}"
            )
    for key in ("saved_blueprint_v2", "standard_compiler", "unique_runner", "capture_backend_v2", "latest_only_framebus", "framelease", "declarative_observer_profile", "detection_bus", "scene_state_builder", "declarative_policy_and_controller_reused"):
        if payload.get(key) is not True: errors.append(f"{key}_must_be_true")
    for key in ("supervision_domain_reopened", "runtime_session_created", "qt_required"):
        if payload.get(key) is not False: errors.append(f"{key}_must_be_false")
    if require_real_input:
        if payload.get("real_smoke_attempted") is not True: errors.append("real_smoke_not_attempted")
        if payload.get("real_input") is not True: errors.append("real_input_not_confirmed")
        if payload.get("real_rounds_passed") != 1: errors.append("real_round_not_1_of_1")
    return not errors, errors


def render_v4233_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.233 Unified Perception Product Vertical Slice",
        "=" * 76,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain: {payload.get('safety_domain')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"CaptureBackendV2 / FrameBus / FrameLease: {payload.get('capture_backend_v2')} / {payload.get('latest_only_framebus')} / {payload.get('framelease')}",
        f"Observer profile / DetectionBus / SceneStateBuilder: {payload.get('declarative_observer_profile')} / {payload.get('detection_bus')} / {payload.get('scene_state_builder')}",
        f"Supervision reopened / RuntimeSession / Qt: {payload.get('supervision_domain_reopened')} / {payload.get('runtime_session_created')} / {payload.get('qt_required')}",
        f"Real smoke attempted: {payload.get('real_smoke_attempted')}",
        f"Real rounds: {payload.get('real_rounds_passed')}/{payload.get('real_round_count')}",
        f"Real input: {payload.get('real_input')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for item in list(payload.get("scenarios", []) or []):
        lines.append(f"  - focused={item.get('name', 'unknown')}; status={'PASS' if item.get('ok') else 'FAIL'}")
    for item in list(payload.get("failed_scenarios", []) or []):
        predicates = ",".join(str(value) for value in list(item.get("failed_predicates", []) or [])) or "unspecified"
        checks = ",".join(f"{name}={value!r}" for name, value in dict(item.get("checks", {}) or {}).items()) or "none"
        lines.append(
            f"Focused failure [{item.get('name', '<unnamed>')}]: predicates={predicates}; checks={checks}"
        )
    for item in list(payload.get("real_rounds", []) or []):
        lines.append(
            "  - round={}; scenario={}; status={}; failed={}; error={}".format(
                item.get("round", "?"), item.get("scenario", "unknown"),
                "PASS" if item.get("ok") else "FAIL",
                ",".join(item.get("failed_predicates", []) or []) or "-",
                item.get("error", "-") or "-",
            )
        )
    lines.append("")
    return "\n".join(lines)


def write_v4233_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    (out / V4233_REPORT_JSON).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / V4233_REPORT_TXT).write_text(render_v4233_report(payload), encoding="utf-8")


def run_v4233_toy_host(*, title: str = V4233_TOY_TITLE) -> int:
    return run_v4232_toy_host(title=title, scenario="healthy")


__all__ = [
    "V4233_DEFAULT_PROJECT", "V4233_TOY_TITLE", "run_v4233_focused_matrix", "run_v4233_real_toy",
    "run_v4233_toy_host", "render_v4233_report", "validate_v4233_report", "write_v4233_report",
]
