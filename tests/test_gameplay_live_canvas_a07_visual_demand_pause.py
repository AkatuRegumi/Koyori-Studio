from __future__ import annotations

import ast
import threading
from pathlib import Path

from automation_studio.authoritative_visual_demand import (
    DEMAND_ACTIVE_RUN_REQUIRES_PERCEPTION,
    DEMAND_ALREADY_ON_DEMAND,
    DEMAND_OK,
    OVERLAY_HIDE,
    OVERLAY_HOLD,
    OVERLAY_LIVE,
    VIEW_FROZEN,
    VIEW_LIVE,
    authoritative_visual_demand_authority_facts,
    evaluate_resident_perception_pause,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import (
    CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT,
    CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE,
    CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)


ROOT = Path(__file__).resolve().parents[1]


def _environment(
    *,
    configured_mode: str = "LOW_FREQUENCY",
    effective_mode: str | None = None,
    active_task: bool = False,
    source: str = "C:/Koyori/project/observe.blueprint_v2.json",
    interval_ms: int = 1000,
    closed: bool = False,
) -> dict:
    return {
        "configured_mode": configured_mode,
        "effective_mode": effective_mode or configured_mode,
        "source_blueprint_path": source,
        "low_frequency_interval_ms": interval_ms,
        "active_task": active_task,
        "closed": closed,
    }


def test_a07_contract_separates_view_freeze_from_perception_pause() -> None:
    facts = authoritative_visual_demand_authority_facts()

    assert facts["presentation_freeze_stops_pixel_demand_only"] is True
    assert facts["overlay_hold_is_presentation_only"] is True
    assert facts["overlay_hide_is_presentation_only"] is True
    assert facts["resident_perception_pause_target"] == "ON_DEMAND"
    assert facts["active_run_perception_pause_admitted"] is False
    assert facts["canonical_run_mutation_authority"] is False
    assert facts["capture_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["scheduler_authority"] is False

    assert {VIEW_LIVE, VIEW_FROZEN} <= {"LIVE", "FROZEN", "STOPPED"}
    assert {OVERLAY_LIVE, OVERLAY_HOLD, OVERLAY_HIDE} == {
        "LIVE", "HOLD", "HIDE"
    }


def test_a07_idle_low_frequency_pause_downshifts_to_on_demand_with_restore() -> None:
    decision = evaluate_resident_perception_pause(
        _environment(),
        active_run_id="",
        already_paused=False,
    )

    assert decision.accepted is True
    assert decision.reason == DEMAND_OK
    assert decision.requested_mode == "ON_DEMAND"
    assert decision.previous_configured_mode == "LOW_FREQUENCY"
    assert decision.mutation_required is True
    assert decision.restore_required is True
    assert decision.low_frequency_interval_ms == 1000


def test_a07_existing_on_demand_mode_needs_no_mutation() -> None:
    decision = evaluate_resident_perception_pause(
        _environment(configured_mode="ON_DEMAND"),
        active_run_id="",
        already_paused=False,
    )

    assert decision.accepted is True
    assert decision.reason == DEMAND_ALREADY_ON_DEMAND
    assert decision.mutation_required is False
    assert decision.restore_required is False


def test_a07_active_run_pause_fails_closed_without_mode_mutation() -> None:
    decision = evaluate_resident_perception_pause(
        _environment(),
        active_run_id="run-live-1",
        already_paused=False,
    )

    assert decision.accepted is False
    assert decision.reason == DEMAND_ACTIVE_RUN_REQUIRES_PERCEPTION
    assert decision.mutation_required is False


class _Snapshot:
    def __init__(self, payload: dict) -> None:
        self.payload = dict(payload)

    def to_dict(self) -> dict:
        return dict(self.payload)


class _FakeEnvironmentContext:
    def __init__(self, payload: dict) -> None:
        self.payload = dict(payload)
        self.configure_calls: list[dict] = []

    def snapshot(self) -> _Snapshot:
        return _Snapshot(self.payload)

    def continuous_visual_snapshot(self) -> dict:
        return {"active": False, "reason": "NO_RESIDENT_CAPTURE_SESSION"}

    def configure(
        self,
        *,
        mode: str,
        source_blueprint_path=None,
        low_frequency_interval_ms=None,
        observation_layer_paths=None,
    ) -> _Snapshot:
        call = {
            "mode": str(mode),
            "source_blueprint_path": (
                str(source_blueprint_path) if source_blueprint_path else ""
            ),
            "low_frequency_interval_ms": (
                int(low_frequency_interval_ms)
                if low_frequency_interval_ms is not None
                else None
            ),
            "observation_layer_paths": list(observation_layer_paths or []),
        }
        self.configure_calls.append(call)
        self.payload["configured_mode"] = str(mode)
        self.payload["effective_mode"] = str(mode)
        if source_blueprint_path:
            self.payload["source_blueprint_path"] = str(source_blueprint_path)
        if low_frequency_interval_ms is not None:
            self.payload["low_frequency_interval_ms"] = int(
                low_frequency_interval_ms
            )
        return self.snapshot()


class _FakeVisualHandoff:
    def __init__(self) -> None:
        self.releases = 0
        self.resumes = 0

    def release_resident(self, **_kwargs):
        self.releases += 1
        return {}

    def resume_resident_projection(self):
        self.resumes += 1
        return {}


def _host_for_demand(
    *,
    active_run_id: str = "",
    environment: dict | None = None,
) -> tuple[ResidentApplicationHost, _FakeEnvironmentContext, _FakeVisualHandoff]:
    host = object.__new__(ResidentApplicationHost)
    host._lock = threading.RLock()
    host._active_run_id = str(active_run_id)
    host._visual_perception_pause_restore = {}
    host._visual_perception_pause_started_at_ms = 0
    host._now_ms = lambda: 123456
    fake_environment = _FakeEnvironmentContext(environment or _environment())
    fake_handoff = _FakeVisualHandoff()
    host._environment_context = fake_environment
    host._authoritative_visual_handoff = fake_handoff
    return host, fake_environment, fake_handoff


def test_a07_host_pause_and_resume_restore_exact_idle_resident_configuration() -> None:
    host, environment, handoff = _host_for_demand()

    paused = host.pause_resident_perception_for_visual_demand()

    assert paused["accepted"] is True
    assert paused["reason"] == DEMAND_OK
    assert environment.configure_calls == [
        {
            "mode": "ON_DEMAND",
            "source_blueprint_path": "C:/Koyori/project/observe.blueprint_v2.json",
            "low_frequency_interval_ms": 1000,
            "observation_layer_paths": [],
        }
    ]
    assert paused["demand"]["perception_pause_active"] is True
    assert paused["demand"]["restore"]["configured_mode"] == "LOW_FREQUENCY"
    assert handoff.releases == 1
    assert handoff.resumes == 1

    resumed = host.resume_resident_perception_for_visual_demand()

    assert resumed["accepted"] is True
    assert resumed["reason"] == DEMAND_OK
    assert environment.configure_calls[-1]["mode"] == "LOW_FREQUENCY"
    assert resumed["demand"]["perception_pause_active"] is False
    assert handoff.releases == 2
    assert handoff.resumes == 2


def test_a07_host_rejects_pause_while_canonical_run_is_active() -> None:
    host, environment, handoff = _host_for_demand(active_run_id="run-active")

    result = host.pause_resident_perception_for_visual_demand()

    assert result["accepted"] is False
    assert result["reason"] == DEMAND_ACTIVE_RUN_REQUIRES_PERCEPTION
    assert environment.configure_calls == []
    assert handoff.releases == 0
    assert handoff.resumes == 0


class _ControlHost:
    def authoritative_visual_demand_snapshot(self):
        return {"perception_state": "NORMAL"}

    def pause_resident_perception_for_visual_demand(self):
        return {"accepted": True, "reason": "DEMAND_OK"}

    def resume_resident_perception_for_visual_demand(self):
        return {"accepted": True, "reason": "DEMAND_OK"}


def test_a07_local_control_marks_demand_snapshot_readonly_but_pause_resume_mutating(
    tmp_path,
) -> None:
    host = _ControlHost()
    server = ResidentLocalControlServer(
        host,  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
    )

    assert (
        server._dispatch(CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT, {})[
            "perception_state"
        ]
        == "NORMAL"
    )
    assert server._dispatch(
        CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE, {}
    )["accepted"] is True
    assert server._dispatch(
        CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME, {}
    )["accepted"] is True

    for operation in (
        CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT,
        CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE,
        CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME,
    ):
        assert operation in RESIDENT_LOCAL_CONTROL_OPERATIONS

    assert (
        CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT
        in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    )
    assert (
        CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE
        not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    )
    assert (
        CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME
        not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    )


def _find_function(tree: ast.AST, name: str) -> ast.FunctionDef:
    matches = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    assert len(matches) == 1, f"expected one function named {name}, got {len(matches)}"
    return matches[0]


def _call_names(node: ast.AST) -> list[str]:
    names: list[str] = []
    for item in ast.walk(node):
        if not isinstance(item, ast.Call):
            continue
        if isinstance(item.func, ast.Name):
            names.append(item.func.id)
        elif isinstance(item.func, ast.Attribute):
            names.append(item.func.attr)
    return names


def test_a07_freeze_view_unsubscribes_only_and_does_not_pause_perception() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    freeze = _find_function(tree, "freeze_live_canvas")
    calls = _call_names(freeze)

    assert "stop" in calls  # live timer + live client
    assert "authoritative_visual_perception_pause" not in calls
    assert "configure_observation" not in calls
    assert "observe_once" not in calls
    assert "observe_once_with_visual" not in calls


def test_a07_visibility_auto_freeze_never_requests_perception_pause() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    monitor = _find_function(tree, "monitor_visual_visibility_demand")
    calls = _call_names(monitor)

    assert "freeze_live_canvas" in calls
    assert "start_live_canvas" in calls
    assert "authoritative_visual_perception_pause" not in calls
    assert "configure_observation" not in calls
    assert "observe_once" not in calls


def test_a07_overlay_hold_hide_stop_overlay_poll_without_stopping_pixels() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    poll = _find_function(tree, "poll_live_canvas")
    calls = _call_names(poll)

    compared_modes: set[str] = set()
    for node in ast.walk(poll):
        if not isinstance(node, ast.Compare):
            continue
        if not isinstance(node.left, ast.Name) or node.left.id != "overlay_demand":
            continue
        if len(node.ops) != 1 or not isinstance(node.ops[0], ast.Eq):
            continue
        if len(node.comparators) != 1:
            continue
        comparator = node.comparators[0]
        if isinstance(comparator, ast.Constant) and isinstance(
            comparator.value, str
        ):
            compared_modes.add(comparator.value)

    assert "LIVE" in compared_modes
    assert "HIDE" in compared_modes
    assert "authoritative_visual_overlay_snapshot" in calls
    assert "clear_scene_overlays" in calls
    assert 'overlay_demand_select.addItem("叠加层保持当前 (Hold)", "HOLD")' in source
    assert "live_client.poll_latest(window_target=target)" in source


def test_a07_gameplay_exposes_explicit_freeze_overlay_and_product_pause_controls() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert 'QPushButton("冻结画面"' in source
    assert 'overlay_demand_select.addItem("叠加层实时刷新 (Live)", "LIVE")' in source
    assert 'overlay_demand_select.addItem("叠加层保持当前 (Hold)", "HOLD")' in source
    assert 'overlay_demand_select.addItem("隐藏叠加层 (Hide)", "HIDE")' in source
    assert 'QPushButton("暂停后台感知"' in source
    assert 'QPushButton("恢复后台感知"' in source
    assert "visibility_timer.setInterval(500)" in source
    assert "不会暂停 Resident 后台感知" in source


def test_a07_shell_controller_uses_typed_demand_controls_only() -> None:
    source = (
        ROOT / "automation_studio" / "koyori_desktop_shell_controller.py"
    ).read_text(encoding="utf-8")

    assert "def authoritative_visual_demand_snapshot(" in source
    assert "CONTROL_AUTHORITATIVE_VISUAL_DEMAND_SNAPSHOT" in source
    assert "def authoritative_visual_perception_pause(" in source
    assert "CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_PAUSE" in source
    assert "def authoritative_visual_perception_resume(" in source
    assert "CONTROL_AUTHORITATIVE_VISUAL_PERCEPTION_RESUME" in source
