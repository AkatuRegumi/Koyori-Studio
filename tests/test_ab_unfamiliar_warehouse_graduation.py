"""Product loopback through a real RGB observer; only capture and input ports are isolated."""
import time
import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton

from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.unified_perception import UnifiedPerceptionSceneSource
from tests.ic5_fixtures import recording_observation_port
from tests.test_aa_second_workday import submit, permit
from tests.test_w_series_unattended_workday_graduation import (
    WorkdayDesktop, _teach, _desktop_session, project, draft, save, select, _predicate, qt as qt, _wait,
)
from tools.unfamiliar_warehouse_exam import Warehouse, SEEDS


def observer(world):
    def capture(*, frame_id, region=None):
        time.sleep(.012)
        rgb = world.frame()
        h,w,_ = rgb.shape
        return FrameSnapshot(frame_id=frame_id, width=w, height=h, bytes_per_line=w*3,
            pixel_format="RGB", data=rgb.tobytes(), coordinate_space="window_client",
            region=(0,0,w,h), captured_at_monotonic=time.monotonic(), source="display", provider_id="rgb",
            metadata=dict(source_sequence=frame_id, window_generation=13, materialization_id="rgb",
                          source_generation=11, backend_generation=1, device_generation=1))

    return UnifiedPerceptionSceneSource(profile=dict(source_id="display", coordinate_space="window_client",
        observers=[dict(observer_id="discover", observer_type="rgb_discovery",
                        params=dict(survey=True, survey_controls=dict(left="a",right="d",up="w",down="s")),
                        output=dict(kind="presence_flag",scene_path="facts.objects")),
                   dict(observer_id="completion", observer_type="rgb_color_region",
                        params=dict(target_rgb=[253]*3,tolerance=1,min_pixels=700),
                        output=dict(kind="presence_flag",scene_path="ui.finished.active"))]),
        capture_provider=capture, run_id="survey",backend_id="display")


def install(root):
    lesson = WorkdayDesktop()
    lesson.labels = {k:k for k in "wasdjkx"}
    lesson.shortcuts = dict(lesson.labels)
    for key in lesson.labels:
        _teach(root, lesson, key)
    _, service = project(root)
    plan = draft(service, "打开出口并离开")
    plan["items"] = plan["items"][:2]
    plan["items"][1].update(title="离开", completion=dict(kind="SCENE_PREDICATE",predicate=_predicate("finished")))
    select(service, save(service, plan))


BLIND = (5579, 7193, 8819, 9301, 10463, 24631, 57791, 61837, 79979, 80117)


def test_occlusion_preserves_unknown_identity():
    from automation_studio.temporal_scene_state import ViewportSurvey

    world = Warehouse(17)
    source = observer(world)
    memory = ViewportSurvey()

    def sample():
        return source.observe_scene_state(require_fresh_frame=True)["perception"]["survey"]

    views = [sample() for _ in range(3)]
    seen = views[-1]["entities"]
    assert all(e["purpose"] == "unknown" for e in seen)
    assert any(e["motion"] == "moving_independent" for e in seen)
    assert any(len(set(e["signature"][-3:])) == 1 for e in seen)
    previous = memory.integrate(views, None)
    subject = next(k for k in previous if k[:2] == (0, 0))
    identity = previous[subject]["id"]
    saved = world.objects.pop(world.position)
    assert subject not in memory.integrate([sample() for _ in range(3)], None)
    world.objects[world.position] = saved
    returned = memory.integrate([sample() for _ in range(3)], None)
    assert returned[subject]["id"] == identity and memory.reidentified >= 1


@pytest.mark.parametrize("seed", SEEDS + BLIND)
def test_blind(tmp_path, qt, seed, monkeypatch):
    run(tmp_path, qt, seed, monkeypatch)


@pytest.mark.parametrize("mode",["missing","sealed","takeover","emergency_stop","budget"])
def test_stop(tmp_path, qt, monkeypatch, mode):
    run(tmp_path, qt, 39, monkeypatch, mode)


def run(root, qt, seed, monkeypatch, mode=""):
    install(root)
    world = Warehouse(seed, missing=mode=="missing", sealed=mode=="sealed")
    from threading import Event
    pressed, resume = Event(), Event()
    interrupted = mode in ("takeover","emergency_stop")
    source = observer(world)
    interactions = []
    inspected = set()
    receive = world.receive

    def judge(key):
        inspected.add(world.position)
        if key not in world.controls:
            interactions.append((world.position, key))
        receive(key)

    world.receive = judge

    def observe():
        if interrupted and world.history:
            pressed.set()
            assert resume.wait(10)
        scene = source.observe_scene_state(require_fresh_frame=True)
        return dict(ok=True, scene_state=scene, observed_at_ms=int(time.monotonic()*1000))

    with _desktop_session(root, world, max_actions=1 if mode=="budget" else 86) as env:
        recording_observation_port(env.host, observe)
        receipts = {}
        wait_terminal = env.session._wait_canonical_terminal
        def collect(request, run_id, **kwargs):
            result = wait_terminal(request, run_id, **kwargs)
            receipts[run_id] = env.host.revalidate_terminal_evidence(run_id)["terminal_cleanup_receipt"]
            return result

        monkeypatch.setattr(env.session, "_wait_canonical_terminal", collect)
        panel = env.panel
        # X is known to the library but forbidden in this environment.
        permit(env, [cid for cid in panel.permission.currentData()["capability_ids"] if cid != "desk.x"])
        panel.findChild(QPushButton, "ReadTaskAgendaPermissions").click()
        panel.permission.setCurrentIndex(0)
        start = time.perf_counter()
        first = submit(env, qt)
        assert first["exploration_request"] and not world.history, first["stop_reason"]
        assert not first["exploration_request"]["execution_authorized"]
        assert "desk.x" not in first["exploration_request"]["candidates"]
        panel.agenda_id = first["agenda_id"]
        panel._resident_updated(first)
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Cancel)
        panel.explore_button.click()
        assert not world.history and not env.calls
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
        panel.explore_button.click()
        assert panel.resident_status["active"], panel.status.text()
        if interrupted:
            try:
                _wait(qt, pressed.is_set, timeout=8)
                panel.control(mode)
            finally:
                resume.set()
        _wait(qt, lambda: not panel.resident_status["active"], timeout=80)
        outcome = panel.resident_status
        report = outcome.get("survey") or {}
        print("AB", seed, mode or "main", outcome["stop_reason"], "actions", len(world.history),
              "unknown", report.get("unknown_count"), "decoys", len(inspected - {world.switch, world.gate}),
              "reidentified", report.get("reidentified"), "avoided", report.get("avoided"),
              "false_verified", int(outcome["projection"]["all_subtasks_verified"] and not world.escaped),
              "unauthorized", len(set(world.history) - set("wasdjk")),
              "released", outcome["terminal_input_release_confirmed"],
              "seconds", round(time.perf_counter()-start, 2), flush=True)
        assert all(p in (world.fake, world.switch) for p, _ in interactions)
        decoy_attempts = [k for p,k in interactions if p == world.fake]
        assert len(set(decoy_attempts)) == len(decoy_attempts)
        assert set(world.history) <= set("wasdjk")
        assert env.calls == [False, True]*len(world.history)
        assert outcome["terminal_input_release_confirmed"] is True
        assert outcome["projection"]["all_subtasks_verified"] == world.escaped
        ids = outcome["sessions"][0]["run_ids"]
        assert len(set(ids)) == len(ids) == len(world.history)
        assert list(receipts) == ids
        assert all(c["terminal_input_release_confirmed"] and c["cleanup_complete"] for c in receipts.values())
        if interrupted or mode=="budget":
            assert len(ids) == 1
            assert outcome["assistance"] and not world.escaped
        elif not mode:
            assert world.escaped and world.opened
            assert outcome['survey']['local_change_run_id'] in ids
        else:
            assert not world.escaped and outcome["assistance"]["reason"] == "SURVEY_FRONTIERS_EXHAUSTED"


def test_equal_monotonic_tick_and_large_stride_flow():
    import numpy as np
    from automation_studio.framebus_latest_only import FrameSnapshot as BusFrame
    from automation_studio.unified_perception import DeclarativeObserverProfile, ObserverRuntimeRegistry
    from automation_studio.visual_aim import background_translation

    rng = np.random.default_rng(2027)
    floor = rng.integers(85, 140, (260, 260), dtype=np.uint8)
    assert background_translation(floor[:160, :160], floor[:160, 84:244]) == (-84.0, 0.0)

    rgb = np.repeat(floor[:120, :160, None], 3, axis=2)
    profile = DeclarativeObserverProfile.from_dict(
        dict(observer_id="disc", observer_type="rgb_discovery",
             params=dict(survey=True, survey_controls=dict(left="a", right="d", up="w", down="s")),
             output=dict(kind="presence_flag", scene_path="facts.objects"))
    )
    reg = ObserverRuntimeRegistry()
    f1 = BusFrame(1, 100.0, "display", 1, "window_client", (0, 0, 160, 120), (160, 120), payload=rgb.tobytes())
    f2 = BusFrame(2, 100.0, "display", 1, "window_client", (0, 0, 160, 120), (160, 120), payload=rgb.tobytes())
    f_dup = BusFrame(2, 100.0, "display", 1, "window_client", (0, 0, 160, 120), (160, 120), payload=rgb.tobytes())
    f_back = BusFrame(3, 99.9, "display", 1, "window_client", (0, 0, 160, 120), (160, 120), payload=rgb.tobytes())
    reg.observe(f1, profile)
    r2 = reg.observe(f2, profile)
    assert r2.source_metadata["background_flow"] == {"from": "1", "x": 0.0, "y": 0.0}
    reg.observe(f_dup, profile)
    r_back = reg.observe(f_back, profile)
    assert r_back.source_metadata["background_flow"] is None


def test_survey_capacity_overflow_refuses_before_exploration_request(tmp_path, qt):
    import random

    class Cluttered(Warehouse):
        def frame(self):
            rgb = super().frame()
            rng_s = random.Random(4242)
            for _ in range(75):
                sx, sy = rng_s.randrange(4, self.size - 10), rng_s.randrange(4, self.size - 10)
                rgb[sy : sy + 4, sx : sx + 4] = (240, 20, 20)
            return rgb

    install(tmp_path)
    world = Cluttered(39)
    source = observer(world)
    with _desktop_session(tmp_path, world, max_actions=20) as env:
        recording_observation_port(
            env.host,
            lambda: dict(ok=True, scene_state=source.observe_scene_state(require_fresh_frame=True),
                         observed_at_ms=int(time.monotonic() * 1000)),
        )
        panel = env.panel
        permit(env, [cid for cid in panel.permission.currentData()["capability_ids"] if cid != "desk.x"])
        panel.findChild(QPushButton, "ReadTaskAgendaPermissions").click()
        panel.permission.setCurrentIndex(0)
        first = submit(env, qt)
        assert first["exploration_request"] is None
        assert first["stop_reason"] == "SURVEY_CAPACITY"
        assert not world.history


@pytest.mark.parametrize("variant", ["spawn_switch", "silent_gate", "delayed_4", "center_patrol"])
def test_adversarial_warehouse_hardening_variants(tmp_path, qt, variant):
    class VariantWarehouse(Warehouse):
        def __init__(self, seed):
            super().__init__(seed)
            if variant == "spawn_switch":
                self.switch = self.position

        def receive(self, key):
            super().receive(key)
            if variant == "delayed_4" and self.pending == 2:
                self.pending = 4

        def frame(self):
            rgb = super().frame()
            if variant == "silent_gate" and not self.opened:
                u, v = 48 + self.position[0] * self.stride, 48 + self.position[1] * self.stride
                i, j = 128 + self.gate[0] * self.stride - u, 128 + self.gate[1] * self.stride - v
                if 8 <= i < self.size - 8 and 16 <= j < self.size - 16:
                    rgb[j + 11 : j + 15, i - 7 : i + 7] = self.floor[
                        v + j + 11 : v + j + 15, u + i - 7 : u + i + 7
                    ]
            if variant == "center_patrol":
                k = 8 + (self.t * 11) % (self.size - 24)
                cy = self.size // 2 - 4
                rgb[cy : cy + 8, k : k + 8] = (235, 39, 195)
            return rgb

    install(tmp_path)
    world = VariantWarehouse(61 if variant == "center_patrol" else 39)
    source = observer(world)
    with _desktop_session(tmp_path, world, max_actions=86) as env:
        recording_observation_port(
            env.host,
            lambda: dict(ok=True, scene_state=source.observe_scene_state(require_fresh_frame=True),
                         observed_at_ms=int(time.monotonic() * 1000)),
        )
        panel = env.panel
        permit(env, [cid for cid in panel.permission.currentData()["capability_ids"] if cid != "desk.x"])
        panel.findChild(QPushButton, "ReadTaskAgendaPermissions").click()
        panel.permission.setCurrentIndex(0)
        first = submit(env, qt)
        assert first["exploration_request"] and not world.history
        outcome = submit(env, qt, confirmed_reversible_experiment=first["exploration_request"])
        assert world.escaped and world.opened, (variant, outcome["stop_reason"], len(world.history))
        assert outcome["terminal_input_release_confirmed"] is True
        assert outcome["projection"]["all_subtasks_verified"] is True
        assert set(world.history) <= set("wasdjk")
