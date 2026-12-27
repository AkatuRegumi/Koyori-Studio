"""Boss Trial through isolated native input and screen pixels, without Windows input."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import time

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QImage, QKeyEvent

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.window_service import RectInfo
from tests.test_b4_g0_control_baseline import Window
from tests.test_b4_g05_key_press import isolated_inputs
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_task_flow_timed_directional_action import execute, owner
from tools.boss_trial_host import (
    BOSS, DEFAULT_SKILLS, DEFAULT_SPEED, TITLE, BossTrial, BossTrialWindow,
)


REGRESSION_META = {"tiers": ("focused",), "area": "boss_trial", "serial": True,
                   "parallel_safe": False, "source_chain": True, "writes": ("tmp_path",)}
BLUEPRINT = Path("examples/boss_trial/boss_trial_basic.blueprint_v2.json")


def trial(seed=2831, hp=550, now=0):
    return BossTrial(seed=seed, boss_hp=hp, speed=DEFAULT_SPEED, skills=DEFAULT_SKILLS, now=now)


def test_geometry_and_seed():
    assert trial(42).spawn == trial(42).spawn != trial(43).spawn
    # The coordinate-wise clamp and the worst allowed starting coordinates
    # bound every legal spawn on each axis, including normalized diagonals.
    worst_case = trial()
    assert DEFAULT_SPEED * 3 / 2**.5 >= max(worst_case.width - 60, worst_case.height - 60)
    for x in (30, worst_case.width - 30):
        for y in (30, worst_case.height - 30):
            world = trial()
            world.player_x, world.player_y = x, y
            world.key("a", True, 0)
            world.key("w", True, 0)
            world.key("w", False, 3)
            world.key("a", False, 3)
            assert world.at_corner and (world.player_x, world.player_y) == (30, 30)
            world.key("d", True, 3)
            world.key("d", False, 4.38)
            world.key("s", True, 4.38)
            world.key("s", False, 5)
            assert world.in_range and world.cue == "IN RANGE"
            position = (world.player_x, world.player_y)
            world.advance(6)
            assert position == (world.player_x, world.player_y) and not world.held
    initially_in_range = trial(0)
    assert initially_in_range.zone_at == 0 and initially_in_range.zone_after_reset_at is None
    initially_in_range.key("a", True, 0)
    initially_in_range.key("w", True, 0)
    initially_in_range.key("w", False, 3)
    initially_in_range.key("a", False, 3)
    initially_in_range.key("d", True, 3)
    initially_in_range.key("d", False, 4.38)
    initially_in_range.key("s", True, 4.38)
    initially_in_range.key("s", False, 5)
    assert initially_in_range.report()["boss_zone_after_reset_at_ms"] == 5000


def test_six_cooldowns_delayed_overlapping_effects_and_focus():
    world = trial(hp=352)
    world.player_x, world.player_y = 30, 30
    world.key("6", True, 0)
    world.key("6", False, .01)
    world.advance(2)
    assert world.boss_hp == 352 and world.skill_events[-1]["reason"] == "out_of_range"
    world.player_x, world.player_y = BOSS
    for key in DEFAULT_SKILLS:
        world.key(key, True, 2)
        world.key(key, False, 2.01 if key == "6" else 2)
    starts = [row for row in world.skill_events if row["event"] == "cast"]
    assert len(starts) == 6 and world.boss_hp == 352 and len(world.overlaps) == 15
    for row in starts:
        skill = DEFAULT_SKILLS[row["key"]]
        assert row["effect_due_ms"] - row["at_ms"] == skill.effect_ms
        assert row["cooldown_until_ms"] - row["at_ms"] == skill.cooldown_ms
        world.key(row["key"], True, 2.1)
        world.key(row["key"], False, 2.1)
    assert len(world.cooldown_violations) == 6
    world.advance(2.15)
    assert world.boss_hp == 347
    world.advance(4)
    assert world.cue == "CLEAR" and world.report()["boss_hp_final"] == 0
    assert [row["damage"] for row in world.damage_events] == [5, 12, 25, 50, 90, 170]
    world.key("d", True, 5)
    world.focus_lost(5.1)
    assert world.report()["input_release_state"] == {"held": [], "unconfirmed": ["d"]}
    world.key("d", False, 5.2)
    assert world.report()["input_release_state"] == {"held": [], "unconfirmed": []}
    assert world.key_events[-1]["matched_down"]


class ScreenPixels:
    def __init__(self, widget):
        self.widget = widget

    def is_available(self):
        return True

    def capture_frame(self, *, region, frame_id):
        self.widget.tick()
        assert region == (0, 0, self.widget.width(), self.widget.height())
        image = QImage(self.widget.size(), QImage.Format.Format_RGB32)
        self.widget.render(image)
        frame = FrameSnapshot(image.width(), image.height(), data=bytes(image.constBits()),
                              bytes_per_line=image.bytesPerLine(), region=region, frame_id=frame_id,
                              captured_at_monotonic=time.monotonic())
        return SimpleNamespace(ok=True, captured=True, frame=frame)


@pytest.mark.parametrize("mode", ["clear", "budget", "stop", "cancel", "wrong_window"])
def test_saved_boss_trial_uses_canonical_runner_and_rendered_cues(app, owner, tmp_path, monkeypatch, mode):
    world = trial(seed=41 if mode == "clear" else 90, hp=280 if mode == "clear" else 5000,
                  now=time.monotonic())
    widget = BossTrialWindow(world, None)
    widget.timer.stop()
    widget.show()
    app.processEvents()
    input_service, ports = isolated_inputs(monkeypatch)
    window = Window()
    window.info = replace(Window.info, title=TITLE if mode != "wrong_window" else "Another title",
                          process_executable="python.exe", process_id=9001,
                          client_rect=RectInfo(0, 0, widget.width(), widget.height()))
    settings = RuntimeServiceBundle(input_service=input_service, input_window_service=window,
                                    capture_window_service=window, mss_capture_provider=ScreenPixels(widget))
    path = BLUEPRINT
    if mode == "budget":
        project = load_blueprint_v2(path)
        next(n for n in project.nodes if n.id == "gate").params["max_elapsed_ms"] = 1400
        path = tmp_path / BLUEPRINT.name
        save_blueprint_v2(project, path)
    ticket = execute(owner, path, settings, reserved=True)

    def send_key(key, event_type):
        QCoreApplication.sendEvent(widget, QKeyEvent(event_type, ord(key.upper()),
                                                      Qt.KeyboardModifier.NoModifier, key))

    down, up = ports.keyDown, ports.keyUp

    def press(key):
        down(key)
        send_key(key, QEvent.Type.KeyPress)
        if mode in {"stop", "cancel"} and len(ports.events) == 2:
            assert owner.command(ticket.run_id, mode, reason="explicit isolated test control").accepted

    def release(key):
        up(key)
        send_key(key, QEvent.Type.KeyRelease)

    ports.keyDown, ports.keyUp = press, release
    try:
        outcome = owner.execute(ticket, services=settings)
        receipt, result = outcome.receipt, outcome.result
        if mode == "wrong_window":
            assert not receipt.ok and not ports.events
            return
        assert receipt.standard_compiler and receipt.unique_runner and not receipt.second_runner
        assert receipt.runner_started and result is not None, (receipt.error, outcome.service_diagnostics)
        assert receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert not ports.held and world.report()["input_release_state"] == {"held": [], "unconfirmed": []}
        if mode in {"stop", "cancel"}:
            assert receipt.run_state == {"stop": "stopped", "cancel": "cancelled"}[mode], (
                receipt.error, result.log_lines, ports.events)
            assert [event["action"] for event in ports.events] == ["key_down", "key_down", "key_up", "key_up"]
            assert {event["key"] for event in ports.events[2:]} == {"a", "w"}
            assert "travel_goal" not in result.visited
            return
        assert world.reset_at is not None and world.zone_after_reset_at is not None, (
            receipt.error, result.log_lines, ports.events)
        assert world.zone_after_reset_at > world.reset_at
        assert result.recognition_results["see_reset"]["matched"]
        assert result.recognition_results["see_range"]["matched"]
        assert not world.cooldown_violations and world.overlaps, (
            receipt.error, result.visited[-20:], result.log_lines[-25:], world.skill_events)
        goals = [result.goal_dispatch_results[node]["dispatch_receipt"] for node in
                 ("reset_invoke", "right_invoke", "down_invoke")]
        assert all(row["status"] == "SUCCEEDED" for row in goals)
        assert all(row["payload"]["controller_result"]["effect_truth"] == "EFFECT_UNKNOWN" for row in goals)
        assert goals[0]["goal_id"] != goals[1]["goal_id"] == goals[2]["goal_id"]
        assert result.visited.count("cast") > 1 and "cooldown_wait" in result.visited
        if mode == "clear":
            assert receipt.ok, receipt.to_dict()
            assert world.boss_hp == 0 and result.recognition_results["see_clear"]["matched"]
            assert result.visited[-1] == "clear"
        else:
            assert not receipt.ok and "BOSS_TRIAL_BUDGET_EXHAUSTED_WITHOUT_CLEAR" in receipt.error
            assert world.boss_hp > 0 and not result.recognition_results["see_clear"]["matched"]
    finally:
        widget.close()


def test_workbench_opens_and_resaves_stock_blueprint(shell, tmp_path):
    path = tmp_path / BLUEPRINT.name
    path.write_bytes(BLUEPRINT.read_bytes())
    document = shell.load_project(path)
    shell.save_project()
    assert shell.close_document(document.document_id)
    shell.load_project(path)
    compiled = compile_saved_blueprint_product(path)
    nodes = compiled.plan.node_map()
    assert nodes["cast"].spec == "input.weighted_action_pool"
    transport = nodes["cast"].params["compiled_output_transport"]
    assert transport["source_resource_id"] == "output"
    for node_id in ("reset_invoke", "right_invoke", "down_invoke"):
        assert nodes[node_id].params["compiled_output_transport"] == transport
