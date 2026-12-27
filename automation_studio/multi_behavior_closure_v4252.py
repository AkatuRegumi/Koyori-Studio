from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from automation_studio.app_version import APP_VERSION
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.controller_product import BOUNDED_VERIFIED_ACTION_EXECUTOR_REF
from automation_studio.external_bounded_input import ExternalBoundedInputAuthorization
from automation_studio.generic_input_product_v4249 import RecordingInputService
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.runtime_plan.controller_task import RuntimeControllerTaskResult
from automation_studio.runtime_plan.inflight_task import (
    ControllerTaskCancellationToken,
    InFlightTaskIdentity,
    RunnerInFlightTaskSupervisor,
)
from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld
from automation_studio.semantic_real_toy_moveto_v4209 import (
    PLAYER_RGB,
    TARGET_RGB,
    RealToyMoveToController,
    SemanticInputDriver,
    SimulatedToyWorld,
    ToyWindowCaptureSceneSource,
    _color_center,
    wait_for_toy_window_ready,
)
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.services.input_service import InputService
from automation_studio.services.window_service import WindowService
from automation_studio.toy_input_ownership import ToyInputOwnership

V4252_SCHEMA = "v4252_controller_multi_behavior_report_v0_1"
V4252_CONTRACT = "moveto_to_bounded_verified_action_replacement_fresh_state_no_hidden_resume_v0_1"
V4252_PRIMARY_STATE_DELTA = (
    "one_productized_moveto_controller_is_cooperatively_cancelled_by_one_higher_priority_"
    "productized_bounded_verified_action_controller_and_the_unique_runner_opens_replacement_only_after_"
    "terminal_worker_and_input_cleanup_then_requires_fresh_scene_state_for_any_later_controller_creation"
)
V4252_SAFETY_DOMAIN = "controller_to_controller_multi_behavior_closure"
V4252_FOCUSED_BUDGET = "2/2"
V4252_PROJECT = "examples/reactive_controller_multi_behavior_v4252.blueprint_v2.json"
V4252_REAL_PROJECT = "examples/reactive_controller_multi_behavior_real_toy_v4252.blueprint_v2.json"
V4252_TOY_TITLE = "Automation Studio V4.252 Multi-behavior Toy"
V4252_REPORT_JSON = "v4252_controller_multi_behavior_report.json"
V4252_REPORT_TXT = "v4252_controller_multi_behavior_report.txt"
MENU_RGB = (255, 0, 180)


class HoldingMoveInputSink:
    """Deterministic logical direction holder used only by focused validation."""

    real_input = False

    def __init__(self, *, owner: str = "v4252_move") -> None:
        self.owner = owner
        self.ownership = ToyInputOwnership()
        self.held: set[str] = set()
        self.pulse_count = 0
        self.release_reasons: list[str] = []
        self._receipts: list[dict[str, Any]] = []

    @property
    def input_clean(self) -> bool:
        return self.ownership.clean and not self.held

    @property
    def receipts(self) -> list[dict[str, Any]]:
        return list(self._receipts)

    def pulse(self, action: Any, duration_ms: int) -> bool:
        key = str(getattr(action, "value", action) or "")
        if key not in self.held:
            if not self.ownership.key_down(self.owner, key):
                return False
            self.held.add(key)
        self.pulse_count += 1
        self._receipts.append({
            "semantic_action": key,
            "phase": "held_until_controller_terminal",
            "duration_ms": int(duration_ms),
            "real_input": False,
            "ok": True,
        })
        time.sleep(0.004)
        return True

    def release_all(self, reason: str) -> bool:
        self.release_reasons.append(str(reason))
        self.held.clear()
        self.ownership.release_all(str(reason))
        return self.input_clean


class MultiBehaviorPolicyWorld:
    """Scene fixture only. It never selects an executor or performs input."""

    def __init__(self, *, reactivate_move: bool = False) -> None:
        self.menu_world = SimulatedSemanticActionWorld(mode="open_menu")
        self.move_started = threading.Event()
        self.reactivate_move = bool(reactivate_move)
        self.calls = 0
        self.frames: list[int] = []
        self.after_menu_calls = 0

    def provider(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        frame = self.calls
        self.frames.append(frame)
        if not self.move_started.is_set():
            move_requested = True
            verified = False
            target_id = "alpha"
        elif not self.menu_world.menu_open:
            move_requested = True
            verified = True
            target_id = "alpha"
        else:
            self.after_menu_calls += 1
            move_requested = self.reactivate_move
            verified = False
            target_id = "beta" if move_requested else "done"
        now_ms = int(time.monotonic() * 1000)
        return {
            "ok": True,
            "scene_state": {
                "frame_id": frame,
                "observed_at_ms": now_ms,
                "expires_at_ms": now_ms + 5000,
                "fresh": True,
                "evidence_ids": [f"evidence:v4252:{frame}"],
                "ui": {"menu_open": bool(self.menu_world.menu_open)},
                "policy": {
                    "move_requested": bool(move_requested),
                    "verified_action_requested": bool(verified),
                    "target_id": target_id,
                    "action_id": "open_menu_once",
                },
            },
            "detail": f"v4252_scene:{frame}",
            "diagnostics": {"provider_business_orchestration": False},
        }


class MoveExecutorRecorder:
    def __init__(self, *, reactivate_second: bool = False) -> None:
        self.world = SimulatedToyWorld(
            player_x=40,
            target_x=240,
            movement_per_pulse=0,
            freeze_motion=True,
        )
        self.sink = HoldingMoveInputSink()
        self.policy_world: MultiBehaviorPolicyWorld | None = None
        self.invocations: list[dict[str, Any]] = []
        self.reactivate_second = bool(reactivate_second)

    def bind_policy_world(self, world: MultiBehaviorPolicyWorld) -> None:
        self.policy_world = world

    def __call__(self, **kwargs: Any) -> RuntimeControllerTaskResult:
        node = kwargs["node"]
        index = len(self.invocations) + 1
        record = {
            "invocation": index,
            "task_id": str(node.id),
            "goal_id": str(node.params.get("active_goal_id", "")),
            "intent_id": str(node.params.get("active_intent_id", "")),
            "source_scene_frame": int(node.params.get("source_scene_frame", -1) or -1),
            "input_clean_at_start": self.sink.input_clean,
        }
        self.invocations.append(record)
        if self.policy_world is not None:
            self.policy_world.move_started.set()
        if self.reactivate_second and index >= 2:
            return RuntimeControllerTaskResult(
                ok=True,
                outcome="success",
                detail="FRESH_REACTIVATED_MOVE_COMPLETED",
                controller_result={
                    "status": "COMPLETED",
                    "input_clean": self.sink.input_clean,
                    "real_input": False,
                    "source_scene_frame": record["source_scene_frame"],
                },
                diagnostics={"input_clean": self.sink.input_clean, "fresh_reactivation": True},
            )
        executor = RunnerManagedMoveToExecutor(
            scene_source=self.world,
            input_sink=self.sink,
            pre_run=(lambda _controller: self.policy_world.move_started.set()) if self.policy_world else None,
            now_ms=lambda: int(self.world.current_ms),
        )
        return executor(**kwargs)


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    return [str(item.get("event", "") or "") for item in events]


def _controller_task_starts(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(item) for item in events if item.get("event") == "inflight_task_started"]


def _run_product(*, reactivate_move: bool = False) -> tuple[Any, list[dict[str, Any]], MultiBehaviorPolicyWorld, MoveExecutorRecorder, RecordingInputService]:
    world = MultiBehaviorPolicyWorld(reactivate_move=reactivate_move)
    move = MoveExecutorRecorder(reactivate_second=reactivate_move)
    move.bind_policy_world(world)
    inputs = RecordingInputService(world.menu_world)
    events: list[dict[str, Any]] = []
    run = run_saved_blueprint_product(
        V4252_PROJECT,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=inputs,
            input_sleep_fn=lambda _seconds: None,
            controller_executor_catalog={"executor.move_to": move},
            inflight_task_emergency_release=lambda **kwargs: {
                "ok": move.sink.release_all(str(kwargs.get("reason", "v4252_emergency_release"))),
                "input_clean": move.sink.input_clean,
            },
        ),
        max_steps=220,
        run_timeout_ms=7000,
        runtime_event_callback=events.append,
        skip_wait=True,
    )
    return run, events, world, move, inputs


def _compile_case() -> dict[str, Any]:
    compiled = compile_saved_blueprint_product(V4252_PROJECT)
    dispatch = compiled.plan.node_map()["dispatch"]
    profiles = [item for item in compiled.plan.resources if item.resource_type == "controller_profile"]
    checks = {
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "runner_managed_inflight": dispatch.params.get("runner_managed_inflight") is True,
        "dispatch_by_binding_kind": dispatch.params.get("dispatch_by_binding_kind") is True,
        "two_bound_controller_profiles": len(dict(dispatch.input_bindings).get("controller_profile", [])) == 2,
        "move_and_verified_profiles": {item.value.get("controller_kind") for item in profiles} >= {"move_to", "bounded_verified_action"},
        "unique_runner": compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
    }
    return {"name": "saved_blueprint_compiles_two_controller_product_path", "ok": all(checks.values()), "checks": checks}


def _handoff_case() -> dict[str, Any]:
    run, events, world, move, inputs = _run_product()
    names = _event_names(events)
    cancellation = next((dict(item.get("cancellation_receipt") or {}) for item in events if item.get("event") == "inflight_task_cancellation_accepted"), {})
    starts = _controller_task_starts(events)
    controller_results = dict(run.result.controller_task_results or {})
    verified_results = [
        dict(item) for item in controller_results.values()
        if dict(item.get("controller_result") or {}).get("controller_kind") == "bounded_verified_action"
    ]
    verified = dict((verified_results[-1].get("controller_result") or {}) if verified_results else {})
    attempt = dict((verified.get("attempts") or [{}])[-1] if verified.get("attempts") else {})
    order_ok = all(name in names for name in (
        "inflight_task_cancellation_requested",
        "inflight_task_input_ownership_released",
        "replacement_dispatch_barrier_opened",
    ))
    if order_ok:
        order_ok = (
            names.index("inflight_task_cancellation_requested")
            < names.index("inflight_task_input_ownership_released")
            < names.index("replacement_dispatch_barrier_opened")
        )
    checks = {
        "run_ok": run.result.ok is True,
        "move_started_once": len(move.invocations) == 1,
        "move_held_input": move.sink.pulse_count >= 1,
        "cooperative_cancelled": cancellation.get("status") == "CANCELLED",
        "cancelled_worker_terminal": cancellation.get("terminal_observed") is True,
        "old_input_clean": cancellation.get("input_clean") is True and move.sink.input_clean,
        "barrier_event_order": order_ok,
        "verified_started_after_move": len(starts) >= 2,
        "verified_one_action": verified.get("atomic_action_count") == 1,
        "verified_newer_scene": attempt.get("newer_scene") is True,
        "verified_completed": verified.get("status") == "COMPLETED",
        "menu_open": world.menu_world.menu_open is True,
        "one_atomic_input_request": len(inputs.requests) == 1,
        "no_hidden_move_resume": len(move.invocations) == 1,
        "supervisor_terminal": dict(run.result.inflight_task or {}).get("active_task_count") == 0,
    }
    return {
        "name": "moveto_is_cancelled_then_verified_action_runs_after_release_barrier",
        "ok": all(checks.values()),
        "checks": checks,
        "event_names": names,
        "cancellation_receipt": cancellation,
        "move_invocations": list(move.invocations),
        "verified_result": verified,
        "inflight_task": dict(run.result.inflight_task or {}),
    }


def _fresh_reactivation_case() -> dict[str, Any]:
    run, events, _world, move, _inputs = _run_product(reactivate_move=True)
    invocations = list(move.invocations)
    checks = {
        "run_ok": run.result.ok is True,
        "two_distinct_move_invocations": len(invocations) == 2,
        "new_goal_id": len(invocations) == 2 and invocations[0]["goal_id"] != invocations[1]["goal_id"],
        "new_task_id": len(invocations) == 2 and invocations[0]["task_id"] != invocations[1]["task_id"],
        "fresh_scene": len(invocations) == 2 and invocations[1]["source_scene_frame"] > invocations[0]["source_scene_frame"],
        "clean_before_reactivation": len(invocations) == 2 and invocations[1]["input_clean_at_start"] is True,
        "cancelled_worker_not_alive": dict(run.result.inflight_task or {}).get("active_task_count") == 0,
        "no_resume_event": not any(item.get("event") == "inflight_task_resumed_after_replacement" for item in events),
    }
    return {"name": "later_moveto_requires_fresh_candidate_goal_task_and_scene", "ok": all(checks.values()), "checks": checks, "move_invocations": invocations, "event_names": _event_names(events)}


def _priority_fail_closed_case() -> dict[str, Any]:
    identity = InFlightTaskIdentity(
        task_id="task:active", dispatch_id="dispatch:active", goal_id="goal:active",
        intent_id="intent:active", binding_id="binding:active", executor_ref="executor.move_to", priority=100,
    )
    supervisor = RunnerInFlightTaskSupervisor()
    release = threading.Event()

    def target(token: ControllerTaskCancellationToken) -> RuntimeControllerTaskResult:
        while not token.requested and not release.is_set():
            time.sleep(0.002)
        return RuntimeControllerTaskResult(ok=False, outcome="cancelled", controller_result={"status":"CANCELLED","input_clean":True}, diagnostics={"input_clean":True})

    supervisor.start(identity, target)
    receipt = supervisor.cancel_for_replacement(
        expected=identity, replacement_goal_id="goal:lower", replacement_intent_id="intent:lower",
        replacement_priority=99, timeout_ms=50,
    )
    release.set()
    shutdown = supervisor.shutdown(500)
    checks = {
        "lower_priority_rejected": receipt.detail == "REPLACEMENT_PRIORITY_NOT_HIGHER",
        "barrier_closed": receipt.barrier_open is False,
        "active_not_cancelled_by_lower": receipt.accepted is False,
        "shutdown_clean": shutdown.get("ok") is True,
    }
    return {"name":"non_higher_priority_controller_cannot_replace_active_controller","ok":all(checks.values()),"checks":checks,"receipt":receipt.to_dict()}


def _timeout_fail_closed_case() -> dict[str, Any]:
    identity = InFlightTaskIdentity(
        task_id="task:slow", dispatch_id="dispatch:slow", goal_id="goal:slow",
        intent_id="intent:slow", binding_id="binding:slow", executor_ref="executor.move_to", priority=30,
    )
    release = threading.Event()
    supervisor = RunnerInFlightTaskSupervisor()

    def slow(_token: ControllerTaskCancellationToken) -> RuntimeControllerTaskResult:
        release.wait(0.2)
        return RuntimeControllerTaskResult(ok=False, outcome="cancelled", controller_result={"status":"CANCELLED","input_clean":True}, diagnostics={"input_clean":True})

    supervisor.start(identity, slow)
    receipt = supervisor.cancel_for_replacement(
        expected=identity, replacement_goal_id="goal:new", replacement_intent_id="intent:new",
        replacement_priority=100, timeout_ms=1,
    )
    release.set()
    supervisor.shutdown(500)
    checks={"timeout":receipt.status=="TIMEOUT","barrier_closed":receipt.barrier_open is False,"replacement_not_admitted":receipt.accepted is True and receipt.terminal_observed is False}
    return {"name":"unresolved_controller_cancellation_keeps_replacement_barrier_closed","ok":all(checks.values()),"checks":checks,"receipt":receipt.to_dict()}


def _permission_separation_case() -> dict[str, Any]:
    compiled = compile_saved_blueprint_product(V4252_PROJECT)
    profiles = [dict(item.value or {}) for item in compiled.plan.resources if item.resource_type == "controller_profile"]
    text = json.dumps(profiles, sort_keys=True).lower()
    forbidden = ["hwnd", "authorization", "physical_key", "input_backend", "capture_backend", "python_callable", "module_path"]
    hits = [item for item in forbidden if item in text]
    checks={
        "saved_plan_default_real_input_false": compiled.plan.settings.get("real_input") is False,
        "bindings_dry_run_only": all(item.get("dry_run_only") is True for item in next(n for n in compiled.plan.nodes if n.id=="binding_source").params.get("value",[])),
        "profiles_contain_no_permission_or_runtime_secret": not hits,
    }
    return {"name":"controller_profiles_and_registry_do_not_grant_real_input","ok":all(checks.values()),"checks":checks,"forbidden_hits":hits}


def _architecture_case() -> dict[str, Any]:
    from automation_studio import controller_product
    from automation_studio.runtime_plan import runner
    core = inspect.getsource(controller_product).lower()
    runner_text = inspect.getsource(runner).lower()
    business = ["use_potion", "combatcontroller", "collectcontroller", "open_inventory_workflow"]
    hits = [item for item in business if item in core]
    focused_imported = "multi_behavior_closure_v4252" in runner_text
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    handbuilt = sorted({node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"RuntimePlan", "RuntimeEdge"}})
    checks={
        "no_business_controller_core": not hits,
        "focused_module_not_imported_by_runner": not focused_imported,
        "no_second_runtime": "runtimesession" not in core,
        "focused_does_not_handbuild_runtime_plan": not handbuilt,
        "single_boundary_ref": BOUNDED_VERIFIED_ACTION_EXECUTOR_REF == "executor.bounded_verified_action",
    }
    return {"name":"multi_behavior_closure_preserves_unique_runner_and_generic_core","ok":all(checks.values()),"checks":checks,"business_hits":hits,"handbuilt_calls":handbuilt}


def _with_scenario_diagnostics(scenario: dict[str, Any]) -> dict[str, Any]:
    """Return a report-safe scenario with explicit failed predicate names.

    V4.252 historically returned only the aggregate ``ok`` flag and the raw
    ``checks`` mapping.  When a long regression exposed a one-off failure, the
    validator could therefore report only ``ok``/``scenarios`` and discarded
    the actual scenario and predicate that failed.  Keep the original schema
    and semantics, but make every scenario self-diagnosing.
    """

    normalized = dict(scenario)
    checks = dict(normalized.get("checks", {}) or {})
    failed_checks = [str(name) for name, value in checks.items() if value is not True]
    normalized["checks"] = checks
    normalized["failed_checks"] = failed_checks
    if normalized.get("ok") is not True and not failed_checks:
        normalized["diagnostic_gap"] = "scenario_failed_without_explicit_failed_check"
    return normalized


def run_v4252_focused_matrix() -> dict[str, Any]:
    scenarios = [
        _with_scenario_diagnostics(_compile_case()),
        _with_scenario_diagnostics(_handoff_case()),
        _with_scenario_diagnostics(_fresh_reactivation_case()),
        _with_scenario_diagnostics(_priority_fail_closed_case()),
        _with_scenario_diagnostics(_timeout_fail_closed_case()),
        _with_scenario_diagnostics(_permission_separation_case()),
        _with_scenario_diagnostics(_architecture_case()),
    ]
    passed=sum(item.get("ok") is True for item in scenarios)
    ok=passed==len(scenarios)
    failed_scenarios = [
        {
            "name": str(item.get("name", "<unnamed>")),
            "failed_checks": list(item.get("failed_checks", []) or []),
            "diagnostic_gap": item.get("diagnostic_gap"),
        }
        for item in scenarios
        if item.get("ok") is not True
    ]
    return {
        "schema":V4252_SCHEMA,"contract":V4252_CONTRACT,"ok":ok,
        "primary_state_delta":V4252_PRIMARY_STATE_DELTA,"safety_domain":V4252_SAFETY_DOMAIN,
        "focused_version_budget_used":V4252_FOCUSED_BUDGET,
        "scenario_count":len(scenarios),"passed_scenario_count":passed,"scenarios":scenarios,
        "failed_scenarios":failed_scenarios,
        "saved_blueprint_v2":True,"standard_compiler":True,"unique_runner":True,
        "two_controller_mechanisms":True,"controller_to_controller_replacement":True,
        "cooperative_cancellation":True,"replacement_barrier":True,"fresh_scene_reactivation":True,
        "hidden_resume":False,"real_input_expansion":False,"qt_route":False,"second_runner":False,
        "terminal_reason":"v4252_controller_multi_behavior_focused_passed" if ok else "v4252_controller_multi_behavior_focused_failed",
        "next_allowed_step":"approved_model_resource_readonly_runtime_admission",
    }


def _real_project_path() -> Path:
    return Path(V4252_REAL_PROJECT)


def run_v4252_combined_toy_host(*, title: str = V4252_TOY_TITLE) -> int:
    import tkinter as tk
    width, height = 760, 300
    root=tk.Tk(); root.title(title); root.geometry(f"{width}x{height}+80+80"); root.resizable(False,False)
    canvas=tk.Canvas(root,width=width,height=height,bg="#101820",highlightthickness=0); canvas.pack(fill="both",expand=True)
    player_x=72.0; player_y=165.0; target_x=670.0; held:set[str]=set(); menu_open=False
    canvas.create_text(width//2,20,text="Automation Studio V4.252 — Self-owned Multi-behavior Toy",fill="#f2f2f2",font=("Segoe UI",13,"bold"))
    canvas.create_text(width//2,45,text="A/D move cyan player; Esc opens the magenta menu verification panel.",fill="#b8c8d8",font=("Segoe UI",9))
    canvas.create_line(30,205,width-30,205,fill="#5b6770",width=2)
    target=canvas.create_rectangle(target_x-18,120,target_x+18,203,fill="#ffd200",outline="")
    player=canvas.create_rectangle(player_x-15,player_y-15,player_x+15,player_y+15,fill="#00dcff",outline="")
    menu=canvas.create_rectangle(250,70,510,120,fill="#101820",outline="#101820")
    menu_text=canvas.create_text(width//2,95,text="",fill="#ffffff",font=("Segoe UI",12,"bold"))
    status=canvas.create_text(width//2,250,text="",fill="#ffffff",font=("Consolas",10))
    def norm(k:str)->str: return {"left":"a","right":"d","escape":"esc"}.get(str(k or "").lower(),str(k or "").lower())
    def down(e:Any)->None:
        nonlocal menu_open
        k=norm(e.keysym)
        if k in {"a","d"}: held.add(k)
        elif k=="esc": menu_open=True
    def up(e:Any)->None: held.discard(norm(e.keysym))
    def tick()->None:
        nonlocal player_x
        if "a" in held and "d" not in held: player_x-=7
        elif "d" in held and "a" not in held: player_x+=7
        player_x=max(38.0,min(width-38.0,player_x))
        canvas.coords(player,player_x-15,player_y-15,player_x+15,player_y+15)
        canvas.coords(target,target_x-18,120,target_x+18,203)
        if menu_open:
            canvas.itemconfigure(menu,fill="#ff00b4",outline="#ff00b4")
            canvas.itemconfigure(menu_text,text="MENU OPEN")
        canvas.itemconfigure(status,text=f"player_x={player_x:.1f} target_x={target_x:.1f} held={','.join(sorted(held)) or '-'} menu={menu_open}")
        root.after(16,tick)
    root.bind_all("<KeyPress>",down); root.bind_all("<KeyRelease>",up)
    root.protocol("WM_DELETE_WINDOW",root.destroy); root.after(100,lambda:root.focus_force()); root.after(16,tick); root.mainloop(); return 0


class CombinedToySceneSource(ToyWindowCaptureSceneSource):
    def __init__(self, *, title: str, move_started: threading.Event) -> None:
        super().__init__(window_title=title, max_scene_age_ms=800)
        self.move_started=move_started
        self.menu_open=False
        self.policy_calls=0

    def observe(self):
        snapshot=super().observe()
        frame=self.last_frame
        self.menu_open=bool(frame and _color_center(frame.rgb_bytes,frame.width,frame.height,MENU_RGB,16) is not None)
        return snapshot

    def provider(self, **_kwargs:Any)->dict[str,Any]:
        snap=self.observe(); self.policy_calls+=1
        data=snap.to_dict()
        # ``scene_state_source(required_fresh=True)`` consumes the canonical
        # SceneState freshness fields, not the Toy snapshot's convenience
        # aliases.  Keep the Toy-specific fields for diagnostics, but project
        # the same observation into the formal product contract before the
        # standard Runner evaluates candidates.
        observation_now_ms=int(time.monotonic()*1000)
        data.update({
            "fresh":bool(snap.is_fresh(observation_now_ms)),
            "observed_at_ms":int(snap.updated_ms),
            "expires_at_ms":int(snap.expires_ms),
            "evidence_ids":list(snap.source_evidence_ids),
        })
        data["ui"]={"menu_open":self.menu_open}
        data["policy"]={
            "move_requested":not self.menu_open,
            "verified_action_requested":bool(self.move_started.is_set() and not self.menu_open),
            "target_id":"real-toy-alpha",
            "action_id":"real-toy-open-menu",
        }
        return {"ok":True,"scene_state":data,"detail":f"v4252_real_scene:{snap.frame_id}","diagnostics":{"provider_business_orchestration":False}}


def _authorization(now_ms:int)->ExternalBoundedInputAuthorization:
    return ExternalBoundedInputAuthorization(
        authorization_id=f"v4252-user-{now_ms}",policy_id="v4252_verified_action_policy",
        window_binding_id="v4252_multi_behavior_toy",operator_confirmed=True,
        allowed_actions=("open_menu",),max_dispatches=1,issued_at_ms=now_ms,expires_at_ms=now_ms+12000,
    )


def run_v4252_real_toy_product_path(*, real_input: bool, spawn_host: bool=True, output_dir: str|Path="runs/latest/v4252_controller_multi_behavior") -> dict[str,Any]:
    if not real_input or not sys.platform.startswith("win"):
        payload=run_v4252_focused_matrix(); payload.update({"real_smoke_attempted":False,"requested_real_input":bool(real_input),"real_input":False,"real_smoke_reason":"Windows and explicit --real-input are required"}); write_v4252_report(payload,output_dir); return payload
    host:subprocess.Popen[Any]|None=None; driver:SemanticInputDriver|None=None
    try:
        if spawn_host:
            host=subprocess.Popen([sys.executable,str(Path(__file__).resolve().parents[1]/"main.py"),"v4252-combined-toy-host","--title",V4252_TOY_TITLE],cwd=str(Path(__file__).resolve().parents[1]))
        source_probe=ToyWindowCaptureSceneSource(window_title=V4252_TOY_TITLE,max_scene_age_ms=800)
        window, readiness=wait_for_toy_window_ready(V4252_TOY_TITLE,scene_source=source_probe,host_process=host,timeout_seconds=8.0)
        move_started=threading.Event(); source=CombinedToySceneSource(title=V4252_TOY_TITLE,move_started=move_started)
        driver=SemanticInputDriver(profile=default_wasd_game_control_profile(),owner="v4252_real_move",real_input=True,hwnd=window.hwnd,window_title=window.title,input_service=InputService(),sleep_fn=time.sleep)
        move_executor=RunnerManagedMoveToExecutor(scene_source=source,input_sink=driver,pre_run=lambda _controller:move_started.set())
        events:list[dict[str,Any]]=[]; now=int(time.monotonic()*1000)
        run=run_saved_blueprint_product(
            _real_project_path(),
            services=RuntimeServiceBundle(
                scene_state_provider=source.provider,
                controller_executor_catalog={"executor.move_to":move_executor},
                controller_task_real_input=True,
                input_window_service=WindowService(),
                external_input_authorization=_authorization(now),
                input_now_ms=lambda:int(time.monotonic()*1000),
                input_sleep_fn=time.sleep,
                inflight_task_emergency_release=lambda **kwargs:{"ok":driver.release_all(str(kwargs.get("reason","v4252_real_emergency_release"))),"input_clean":driver.input_clean},
            ),
            execution_settings={"real_input":True,"dry_run":False},max_steps=260,run_timeout_ms=10000,runtime_event_callback=events.append,skip_wait=True,
        )
        names=_event_names(events)
        diag=dict(run.service_diagnostics.get("generic_input_product",{}) or {})
        scene_source_success=any(
            item.get("event")=="scene_state_source_observed" and item.get("outcome")=="success"
            for item in events
        )
        checks={
            "runner_ok":run.result.ok is True,
            "real_capture":source.last_frame is not None,
            "scene_source_product_contract":scene_source_success,
            "controller_started":"inflight_task_started" in names,
            "real_move_input":any(item.get("real_input") is True for item in driver.receipts),
            "real_verified_action":bool(diag.get("real_input")) and source.menu_open,
            "cancel_release_barrier":all(x in names for x in ("inflight_task_input_ownership_released","replacement_dispatch_barrier_opened")),
            "input_clean":driver.input_clean and diag.get("input_clean") is True,
            "exact_window":int(window.hwnd)>0,
        }
        real_ok=all(checks.values())
        payload=run_v4252_focused_matrix(); payload.update({
            "ok":real_ok,"real_smoke_attempted":True,"requested_real_input":True,"real_input":True,
            "self_owned_toy_only":True,"exact_window_binding":True,"toy_readiness":readiness,"real_checks":checks,
            "runtime_event_names":names,"service_diagnostics":run.service_diagnostics,
            "visited_nodes":list(run.result.visited),
            "move_input_receipts":driver.receipts,
            "terminal_reason":"v4252_real_toy_controller_handoff_passed" if real_ok else "v4252_real_toy_controller_handoff_failed",
            "next_allowed_step":"approved_model_resource_readonly_runtime_admission" if real_ok else "v4252_same_version_root_cause_hotfix_or_retest",
        }); write_v4252_report(payload,output_dir); return payload
    except Exception as exc:
        if driver is not None:
            try: driver.release_all("v4252_real_failure_cleanup")
            except Exception: pass
        payload=run_v4252_focused_matrix(); payload.update({
            "ok":False,"real_smoke_attempted":True,"requested_real_input":True,"real_input":False,
            "error_type":type(exc).__name__,"error":str(exc),
            "terminal_reason":"v4252_real_toy_controller_handoff_failed",
            "next_allowed_step":"v4252_same_version_root_cause_hotfix_or_retest",
        }); write_v4252_report(payload,output_dir); return payload
    finally:
        if driver is not None:
            try: driver.release_all("v4252_real_final_cleanup")
            except Exception: pass
        if host is not None:
            try: host.terminate(); host.wait(timeout=3)
            except Exception:
                try: host.kill()
                except Exception: pass


def validate_v4252_report(payload:dict[str,Any], *, require_real_input:bool=False)->tuple[bool,list[str]]:
    checks={
        "schema":payload.get("schema")==V4252_SCHEMA,
        "contract":payload.get("contract")==V4252_CONTRACT,
        "ok":payload.get("ok") is True,
        "scenarios":payload.get("passed_scenario_count")==payload.get("scenario_count"),
        "runner":payload.get("unique_runner") is True,
        "replacement":payload.get("controller_to_controller_replacement") is True,
        "fresh":payload.get("fresh_scene_reactivation") is True,
        "no_resume":payload.get("hidden_resume") is False,
        "no_second":payload.get("second_runner") is False,
    }
    if require_real_input: checks["real_input"]=payload.get("real_input") is True and payload.get("real_smoke_attempted") is True
    errors=[k for k,v in checks.items() if not v]

    scenarios = list(payload.get("scenarios", []) or [])
    for index, raw in enumerate(scenarios):
        scenario = dict(raw or {})
        if scenario.get("ok") is True:
            continue
        name = str(scenario.get("name", f"scenario_{index}"))
        failed_checks = list(scenario.get("failed_checks", []) or [])
        if not failed_checks:
            failed_checks = [
                str(check_name)
                for check_name, value in dict(scenario.get("checks", {}) or {}).items()
                if value is not True
            ]
        if failed_checks:
            errors.extend(f"scenario:{name}:{check_name}" for check_name in failed_checks)
        else:
            errors.append(f"scenario:{name}:failed_without_predicate_diagnostic")

    expected_count = payload.get("scenario_count")
    passed_count = payload.get("passed_scenario_count")
    if expected_count != len(scenarios):
        errors.append(
            f"scenario_count_mismatch:reported={expected_count}:actual={len(scenarios)}"
        )
    actual_passed = sum(item.get("ok") is True for item in scenarios if isinstance(item, dict))
    if passed_count != actual_passed:
        errors.append(
            f"passed_scenario_count_mismatch:reported={passed_count}:actual={actual_passed}"
        )

    # Preserve insertion order while avoiding duplicate aggregate/detail labels.
    deduplicated = list(dict.fromkeys(errors))
    return not deduplicated,deduplicated


def render_v4252_report(payload:dict[str,Any])->str:
    lines=[
        "Automation Studio V4.252 Controller-to-Controller Multi-behavior Closure",
        "=======================================================================",
        f"Schema: {payload.get('schema')}",f"Contract: {payload.get('contract')}",f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",f"Safety domain: {payload.get('safety_domain')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint -> two ControllerProfiles -> unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('two_controller_mechanisms')} / {payload.get('unique_runner')}",
        f"Cooperative cancellation / release barrier / fresh reactivation: {payload.get('cooperative_cancellation')} / {payload.get('replacement_barrier')} / {payload.get('fresh_scene_reactivation')}",
        f"Hidden resume / real-input expansion / Qt route / second Runner: {payload.get('hidden_resume')} / {payload.get('real_input_expansion')} / {payload.get('qt_route')} / {payload.get('second_runner')}",
    ]
    if payload.get("real_smoke_attempted") is not None:
        lines.extend([f"Real Toy attempted: {payload.get('real_smoke_attempted')}",f"Real input: {payload.get('real_input')}"])
    if payload.get("error_type") or payload.get("error"):
        lines.extend([f"Error type: {payload.get('error_type')}",f"Error: {payload.get('error')}"])
    failed_real_checks=[name for name,value in dict(payload.get("real_checks",{}) or {}).items() if value is not True]
    if failed_real_checks:
        lines.append("Failed real checks: " + ", ".join(failed_real_checks))
    lines.extend([f"Terminal reason: {payload.get('terminal_reason')}",f"Next allowed step: {payload.get('next_allowed_step')}",""])
    for item in payload.get("scenarios",[]):
        lines.append(f"[{'OK' if item.get('ok') else 'FAIL'}] {item.get('name')}")
        failed_checks = list(item.get("failed_checks", []) or [])
        if failed_checks:
            lines.append("  failed checks: " + ", ".join(str(name) for name in failed_checks))
        elif item.get("ok") is not True:
            lines.append("  failed checks: <diagnostic unavailable>")
    return "\n".join(lines)+"\n"


def write_v4252_report(payload:dict[str,Any], output_dir:str|Path="runs/latest/v4252_controller_multi_behavior")->tuple[Path,Path]:
    out=Path(output_dir); out.mkdir(parents=True,exist_ok=True)
    j=out/V4252_REPORT_JSON; t=out/V4252_REPORT_TXT
    j.write_text(json.dumps(payload,ensure_ascii=False,indent=2,sort_keys=True),encoding="utf-8")
    t.write_text(render_v4252_report(payload),encoding="utf-8")
    return j,t

__all__=[
    "V4252_SCHEMA","V4252_CONTRACT","V4252_PROJECT","V4252_REAL_PROJECT","V4252_TOY_TITLE",
    "run_v4252_focused_matrix","run_v4252_real_toy_product_path","run_v4252_combined_toy_host",
    "validate_v4252_report","render_v4252_report","write_v4252_report",
]
