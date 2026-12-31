"""Synthetic RGB worlds for the Saved Blueprint dynamic grounding exams.

The capture boundary exports pixels and frame lineage. World state is private
to the renderer and the receiver that scores issued actions.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np
from PIL import Image

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
from automation_studio.blueprint_v2.models import Position
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.input_service import DryRunInputBackend, InputService
from automation_studio.unified_perception import UnifiedPerceptionProfile, UnifiedPerceptionSceneSource

CHASE_PERIOD_MS = 100
CHASE_BUDGET_MS = 8000
CHASE_FRAME_LIMIT = CHASE_BUDGET_MS // CHASE_PERIOD_MS


@dataclass
class NumberedCamera:
    """Independent render and delivery counters, including drivers that restamp old pixels."""

    clock: float = 1000.0
    number: int = 1
    sequence: int | None = None
    window_generation: int = 1

    def capture(self, *, frame_id, region=None):
        image = np.zeros((32, 64, 3), dtype=np.uint8)
        code = np.frombuffer(self.number.to_bytes(4, "little"), dtype=np.uint8)
        image[0, :4, 0] = image[-1, -4:, 0] = code
        metadata = {"window_generation": self.window_generation}
        if self.sequence is not None:
            metadata["source_sequence"] = self.sequence
        return FrameSnapshot(
            frame_id=frame_id, width=64, height=32, bytes_per_line=192,
            pixel_format="RGB", data=image.tobytes(), coordinate_space="screen",
            region=(0, 0, 64, 32), captured_at_monotonic=self.clock - 0.003,
            source="numbered_rgb", provider_id="synthetic_camera", metadata=metadata,
        )

    @staticmethod
    def decoded(payload):
        image = np.frombuffer(payload, dtype=np.uint8).reshape(32, 64, 3)
        assert np.array_equal(image[0, :4, 0], image[-1, -4:, 0])
        return int.from_bytes(image[0, :4, 0].tobytes(), "little")


def _node(name, spec, x, y=0, **params):
    return BlueprintV2Node(id=name, spec=spec, title=name, position=Position(x, y), params=params)


def _flow(src, dst, port="success"):
    return BlueprintV2Edge(f"flow_{src}_{port}", "exec", src, port, dst, "exec_in")


def _data(src, dst, port, input_port=None):
    return BlueprintV2Edge(f"bind_{src}_{port}_{dst}", "data", src, port, dst, input_port or port)


class _Receiver(DryRunInputBackend):
    """Only the simulated display receives actions accepted by the product input service."""

    def __init__(self, display):
        self.display = display
        self.latencies = []

    def execute(self, request):
        result = super().execute(request)
        if result.ok:
            self.latencies.append((time.perf_counter_ns() - self.display.published_ns) / 1e6)
            result.metadata["input_dispatch_issued_at_monotonic"] = self.display.now()
            self.display.receive(request)
        return result


class _Display:
    width, height = 224, 128

    def __init__(self, seed, roles):
        self.rng = np.random.default_rng(seed)
        self.roles = roles
        self.icons = {name: self.rng.integers(10, 245, (14, 14, 3), dtype=np.uint8) for name in roles}
        self.generation = 1
        self.tick = 0
        self.ms = 0
        self.held = set()
        self.capture_to_scene_ms = []

    def now(self):
        return 1000 + self.ms / 1000

    def _blit(self, image, name, x, y):
        image[y-7:y+7, x-7:x+7] = self.icons[name]

    def capture(self, *, frame_id, region=None):
        self.tick += 1
        image = np.full((self.height, self.width, 3), 27, np.uint8)
        captured = self.render(image)
        self.rendered_ns = time.perf_counter_ns()
        return FrameSnapshot(
            frame_id=frame_id, width=self.width, height=self.height, bytes_per_line=self.width * 3,
            pixel_format="RGB", data=image.tobytes(), coordinate_space="window_client",
            region=(0, 0, self.width, self.height), captured_at_monotonic=captured,
            source="pixel_display", provider_id="rgb_exam",
            metadata={"source_sequence": self.tick, "window_generation": self.generation,
                      "materialization_id": "rgb_exam", "source_generation": 1,
                      "backend_generation": 1, "device_generation": 1},
        )

    def observers(self, root):
        observers = []
        for name, role in self.roles.items():
            path = root / f"{name}.png"
            Image.fromarray(self.icons[name]).save(path)
            observers.append({
                "observer_id": name, "observer_type": "rgb_patch_template",
                "params": {"template_path": str(path), "minimum_similarity": .96},
                "output": {"kind": "entity_position", "entity_role": role, "entity_id": name},
            })
        return observers

    def observe(self, **kw):
        scene = self.source.provider(**kw)
        self.published_ns = time.perf_counter_ns()
        self.capture_to_scene_ms.append((self.published_ns - self.rendered_ns) / 1e6)
        return scene

    def peek_latest_scene_state(self):
        return self.source.peek_latest_scene_state()

    def run(self, root, project, *, stall_ms=0):
        self.source = UnifiedPerceptionSceneSource(
            profile=UnifiedPerceptionProfile.from_dict({
                "source_id": "display", "coordinate_space": "window_client",
                "frame_max_age_ms": 500, "event_ttl_ms": 500, "state_ttl_ms": 500,
                "observers": self.observers(root), "diagnostics": {"max_source_stall_ms": stall_ms},
            }),
            capture_provider=self.capture, run_id=project.name, backend_id="display",
            temporal_scene_profile={"enabled": True, "loss_tolerance_frames": 2,
                                    "identity_reacquisition": {"enabled": True}},
            product_clock=self.now,
        )

        receiver = _Receiver(self)
        service = InputService()
        service.register_backend(receiver)
        try:
            path = root / f"{project.name}.blueprint_v2.json"
            save_blueprint_v2(project, path)
            product = run_saved_blueprint_product(
                path, max_steps=400, skip_wait=True, runtime_event_callback=self.elapse,
                services=RuntimeServiceBundle(scene_state_provider=self.observe,
                                              observation_barrier_awaiter=self.source.await_fresh_observation, dry_run_input_requested=True,
                                              replay_monotonic_fn=self.now, input_service=service),
            )
            assert product.compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
            cleanup = product.service_diagnostics["canonical_terminal_cleanup"]
            self.cleanup = cleanup
            self.released = cleanup["cleanup_complete"] and cleanup["terminal_input_release_confirmed"] and not self.held
            self.latencies = receiver.latencies
            self.metrics = self.source.capture_session.frame_delivery_metrics()
            return product.result
        finally:
            self.source.capture_session.stop()


class _Panel(_Display):
    def __init__(self, seed, case):
        super().__init__(seed, {"ticket": "target", "other": "target"})
        self.case = case
        x = int(self.rng.integers(20, self.width - 20))
        self.old = (x, int(self.rng.integers(16, 48)))
        self.new = (x, int(self.rng.integers(80, 112)))
        self.clicks = []
        self.hits = 0

    def elapse(self, event):
        if event["event"] == "node_exit":
            self.ms += 6

    def _position(self):
        # The list reflows at 20 ms. A subsequent update can move the
        # interaction point between selection and the issue boundary.
        if self.ms < 20 or self.case == "stalled":
            return self.old
        if self.case == "gone":
            return None
        if self.ms >= 60 and self.case == "drift":
            return self.width - self.new[0], self.old[1] + 15
        return self.new

    def render(self, image):
        period = 150 if self.case == "stalled" else 40
        self.ms = math.ceil(self.ms / period) * period
        captured = self.now()
        if self.case == "rebound" and self.ms >= 20:
            self.generation = 2
        position = self._position()
        if position:
            self._blit(image, "ticket", *position)
        if position != self.old:
            self._blit(image, "other", *self.old)
        self.ms += 2
        return captured

    def receive(self, request):
        assert request.action == "mouse_click"
        self.ms += 6
        self.clicks.append((request.x, request.y))
        self.hits += int(self.clicks[-1] == self._position())


def _panel_project(case):
    nodes = [
        _node("history", "orchestrator.scene_state_source", 0),
        _node("current", "orchestrator.scene_state_source", 250),
        _node("locate", "target.from_scene_state", 500, require_exact_entity_evidence=True),
        _node("click", "input.click_target", 1000),
    ]
    # Deliberately bind the historical selection. Only identity may cross this data edge.
    edges = [_flow("history", "current"), _flow("current", "locate"),
             _data("history", "locate", "scene_state"), _data("locate", "click", "target")]
    if case in {"drift", "stationary"}:
        nodes.append(_node("late", "orchestrator.scene_state_source", 750))
        edges.extend([_flow("locate", "late"), _flow("late", "click")])
    else:
        edges.append(_flow("locate", "click"))
    return BlueprintV2Project(
        name="moving_panel", entry_node="history", nodes=nodes, edges=edges,
        settings={"real_input": False, "dry_run": True})


def run_panel(root: Path, case: str, seed: int = 29):
    display = _Panel(seed, case)
    result = display.run(root, _panel_project(case), stall_ms=100 if case == "stalled" else 0)
    target = result.action_targets.get("locate", {})
    verdict = result.input_results.get("click", {}).get("metadata", {}).get("output_dispatch_final_admission")
    return dict(case=case, ok=result.ok, error=result.trace[-1].detail if not result.ok else "",
                old=display.old, new=display.new,
                clicks=display.clicks, hits=display.hits, old_position_clicks=display.clicks.count(display.old),
                located=(target.get("x"), target.get("y")),
                admissions=[(verdict["outcome"], verdict["reason"])] if verdict else [],
                proof=result.data_outputs.get("locate", {}).get("entity_evidence_admission", {}).get("reason"),
                frames=display.tick, released=display.released, stalls=display.metrics["source_stall_rejections"])


class _Panorama(_Display):
    """A wrapping panorama. The beacon moves and goes dark on its own timeline.

    The replay clock skips between observation, dispatch and effect instants.
    The analytic trajectory and shutters keep moving even on no-input ticks.
    Only rendering and scoring have access to this state.
    """

    def __init__(self, seed):
        super().__init__(seed, {"pilot": "player", "beacon": "target"})
        self.colors = {"pilot": (70, 241, 158), "beacon": (243, 121, 55)}
        self.span = int(self.rng.integers(860, 1281))
        self.start = int(self.rng.integers(160, self.span - 160))
        self.speed = float(self.rng.choice((-1, 1)) * self.rng.uniform(38, 82))
        self.phase = int(self.rng.integers(0, 6)) * 100
        self.elevation = int(self.rng.integers(-24, 25))
        self.pan = self.tilt = 0
        self.radius = int(self.rng.integers(4, 8))
        self.shots = self.hits = self.walks = self.turns = 0
        self.visible = []
        self.traveled_at_issue = []

    def elapse(self, event):
        # Fixed replay costs, independent of the scene contents and chosen route.
        if event["event"] == "node_exit":
            if event["node_op"] == "camera_navigation_step":
                self.ms += 22
            elif event["node_op"] == "wait":
                self.ms += 40

    def observers(self, root):
        return [{
            "observer_id": name, "observer_type": "rgb_color_region",
            "params": {"target_rgb": list(self.colors[name]), "tolerance": 3, "min_pixels": 12},
            "output": {"kind": "entity_position", "entity_role": role, "entity_id": name},
        } for name, role in self.roles.items()]

    def _offset(self):
        angle = (self.start + self.speed * self.ms / 1000 - self.pan) % self.span
        dx = angle if angle < self.span / 2 else angle - self.span
        dy = self.elevation + 8 * math.sin(self.ms / 460) - self.tilt
        return dx, dy

    def _occluded(self):
        return (self.ms + self.phase) % 600 >= 400

    def render(self, image):
        # 10 Hz sensor, independent of issuing a turn, walking, firing or holding.
        self.ms = math.ceil(self.ms / CHASE_PERIOD_MS) * CHASE_PERIOD_MS
        captured = self.now()
        dx, dy = self._offset()
        self.snapshot_x = dx
        r = self.radius
        x, y = round(self.width / 2 + dx), round(self.height / 2 + dy)
        image[:, (np.arange(self.width) + self.pan) % 33 < 2] = (46, 59, 78)
        image[-17:-8, self.width//2-4:self.width//2+5] = self.colors["pilot"]
        exposed = r <= x < self.width - r and r <= y < self.height - r and not self._occluded()
        self.visible.append(exposed)
        if exposed:
            image[y-r:y+r+1, x-r:x+r+1] = self.colors["beacon"]
        self.ms += 8  # readout cost
        return captured

    def receive(self, request):
        dispatch_x, _ = self._offset()
        self.ms += 20  # actuation delay; score against the world here, never the sampled image
        dx, dy = self._offset()
        self.traveled_at_issue.append((abs(self.snapshot_x - dispatch_x), abs(dispatch_x - dx)))
        if request.action == "mouse_move_relative":
            self.turns += 1
            self.pan += request.metadata["dx"]
            self.tilt += request.metadata["dy"]
            self.ms += (request.metadata["steps"] - 1) * request.metadata["step_interval_ms"]
            return
        assert request.action == "key_press"
        self.held.add(request.key)
        try:
            if request.key == "w":
                self.walks += 1
                self.radius += 2
            else:
                assert request.key == "j"
                self.shots += 1
                self.hits += int(not self._occluded() and max(abs(dx), abs(dy)) <= self.radius and self.radius >= 16)
            self.ms += round(1000 * request.duration)
        finally:
            self.held.remove(request.key)


def _chase_project():
    nodes = [
        _node("cycle", "orchestrator.bounded_cycle_gate", 0, max_cycles=CHASE_FRAME_LIMIT,
              max_dispatches=CHASE_FRAME_LIMIT, max_elapsed_ms=CHASE_BUDGET_MS),
        _node("sample", "orchestrator.scene_state_source", 240, required_fresh=True,
              require_strictly_newer_on_reentry=True),
        # The receiver maps one unit of relative motion to one viewport pixel.
        _node("steer", "control.camera_navigation_step", 500, target_role="target", search_on_loss=True,
              prediction_ms=50, max_step_px=72, gain_x=1., gain_y=1., far_area=.036, near_area=.09),
        _node("turn", "input.mouse_move_relative", 800, steps=3, step_interval_ms=8),
        _node("advance", "input.key_press", 800, 220, key="w", duration=.04),
        _node("hold", "core.wait", 800, 440, seconds=.04),
        _node("shoot", "input.key_press", 800, 660, key="j", duration=.04),
        _node("missed", "core.fail", 240, 660, reason="SEARCH_BUDGET_EXHAUSTED"),
    ]
    edges = [_flow("cycle", "sample", "continue"), _flow("cycle", "missed", "completed"),
             _flow("sample", "steer"), _data("sample", "steer", "scene_state"),
             _data("steer", "turn", "dx"), _data("steer", "turn", "dy"), _flow("steer", "shoot", "engage")]
    for op in ("turn", "advance", "hold"):
        edges.extend([_flow("steer", op, op), _flow(op, "cycle")])
    return BlueprintV2Project(name="panorama", entry_node="cycle", nodes=nodes, edges=edges,
                              settings={"real_input": False, "dry_run": True})


def run_chase(root: Path, seed: int):
    display = _Panorama(seed)
    result = display.run(root, _chase_project())
    reasons = [e.detail.split()[0] for e in result.trace if e.node_id == "steer"]
    seen = [i for i, visible in enumerate(display.visible) if visible]
    return dict(seed=seed, ok=result.ok, error="" if result.ok else result.trace[-1].detail,
                frames=display.tick, elapsed_replay_ms=display.ms, initially_unseen=not display.visible[0],
                reacquired=sum(b > a + 1 for a, b in zip(seen, seen[1:])),
                searches=reasons.count("SEARCH_SECTOR"), holds=reasons.count("REOBSERVE_IN_PLACE"),
                turns=display.turns, advances=display.walks, shots=display.shots, hits=display.hits,
                motion_during_decision_and_execution=bool(display.traveled_at_issue)
                and all(a > 0 and b > 0 for a, b in display.traveled_at_issue),
                released=display.released, frame_age_p95_ms=display.metrics["frame_age_p95_ms"],
                dispatch_ms=display.latencies, capture_to_scene_ms=display.capture_to_scene_ms)


def chase_summary(scores):
    """Pool action samples. FrameBus uses replay time, handler latency uses the host clock."""
    def p95(field):
        samples = [value for row in scores for value in row[field]]
        return round(float(np.percentile(samples, 95)), 3) if samples else None

    hits = sum(s["hits"] for s in scores)
    shots = sum(s["shots"] for s in scores)
    passed = sum(s["ok"] and s["hits"] == s["shots"] == 1 and s["released"]
                 and s["initially_unseen"] and s["reacquired"] > 0 and s["holds"] > 0
                 and s["searches"] > 0 and s["motion_during_decision_and_execution"] for s in scores)
    return dict(episodes=len(scores), passed=passed, shots=shots, hits=hits,
                hit_rate=hits / shots if shots else None,
                released=sum(s["released"] for s in scores), max_frames=max(s["frames"] for s in scores),
                max_elapsed_replay_ms=max(s["elapsed_replay_ms"] for s in scores),
                reacquisitions=sum(s["reacquired"] for s in scores),
                framebus_worst_p95_replay_ms=max(s["frame_age_p95_ms"] for s in scores),
                capture_to_scene_p95_host_ms=p95("capture_to_scene_ms"),
                scene_to_dispatch_p95_host_ms=p95("dispatch_ms"),
                dispatch_samples=sum(len(s["dispatch_ms"]) for s in scores))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", nargs="+", type=int, default=[*range(8), 17, 27, 43, 47, 265, 1009])
    args = parser.parse_args()
    with TemporaryDirectory(prefix="koyori-pixels-") as temp:
        root = Path(temp)
        panels = [run_panel(root, case) for case in ("reorder", "gone", "rebound", "drift", "stalled")]
        scores = [run_chase(root, seed) for seed in args.seeds]
    summary = chase_summary(scores)
    print(json.dumps(dict(panel=panels, chase=summary, seeds=args.seeds,
                          old_position_clicks=sum(r["old_position_clicks"] for r in panels)), indent=2))
    return 0 if (summary["passed"] == len(scores)
                 and all(r["released"] and r["ok"] == (r["case"] == "reorder")
                         and r["hits"] == len(r["clicks"])
                         and r["clicks"] == ([r["new"]] if r["case"] == "reorder" else [])
                         for r in panels)) else 1


if __name__ == "__main__":
    raise SystemExit(main())

class FeedbackPanorama(_Panorama):
    """Independent delayed collision judge. Only the RGB HUD reaches perception."""

    def __init__(self, seed, *, sensitivity=1., delay=0, blind=False):
        super().__init__(seed)
        self.sensitivity = sensitivity
        self.delay = delay
        self.blind = blind
        self.impact = None
        self.post_frames = 0
        self.probing = False
        self.probes = []

    def observers(self, root):
        return super().observers(root) + [
            dict(observer_id=name, observer_type="rgb_color_region",
                 params=dict(target_rgb=color, tolerance=2, min_pixels=8),
                 output=dict(kind="presence_flag", scene_path="facts." + name))
            for name, color in (("hit", [240, 231, 60]), ("pulse", [157, 60, 194]),
                                ("readable", [100, 200, 30]))
        ] + [dict(observer_id="marker", observer_type="rgb_color_region",
                  params=dict(target_rgb=[13, 201, 225], tolerance=2, min_pixels=8),
                  output=dict(kind="entity_position", entity_role="entity", entity_id="marker"))]

    def render(self, image):
        if self.impact is not None and self.blind == "disconnect":
            raise RuntimeError("DISPLAY_DISCONNECTED")
        captured = super().render(image)
        if self.impact is None or not self.blind:
            image[2:8, 18:24] = (100, 200, 30)
        if self.probing and self.impact is None:
            image[40-self.tilt:46-self.tilt, 90-self.pan:96-self.pan] = (13, 201, 225)
        if self.impact is not None:
            if not self.probing:
                self.post_frames += 1
            if not self.blind and captured >= self.impact:
                image[2:8, 2:8] = (157, 60, 194)
                if self.hits:
                    image[2:8, 10:16] = (240, 231, 60)
        return captured

    def receive(self, request):
        if request.action == "mouse_move_relative":
            before = self.pan
            super().receive(request)
            self.pan = before + round((self.pan - before) * self.sensitivity)
            if self.probing and self.impact is None:
                self.probes.append((self.pan, self.tilt))
        elif request.key == "j":
            self.impact = self.now() + (20 + self.delay) / 1000
            # Judge the collision at the future impact, not at key-down.
            self.ms += self.delay
            super().receive(request)
            self.ms -= self.delay
        else:
            super().receive(request)

    def elapse(self, event):
        super().elapse(event)
        if event["event"] == "node_exit" and event["node_op"] == "verify_action_effect" and self.probing:
            self.probing = False
            self.impact = None


def feedback_project():
    project = _chase_project()
    project.nodes.append(_node("check", "perception.verify_action_effect", 1060,
                               effect_kind="scene_path_equals", scene_path="facts.hit", visibility_path="facts.readable",
                               expected_value=True, timeout_ms=700))
    project.nodes.append(_node("negative", "core.fail", 1280, reason="EFFECT_NOT_OBSERVED"))
    project.edges.extend([_flow("check", "negative", "timeout"), _flow("shoot", "check"), _data("shoot", "check", "action_receipt"),
                          _data("sample", "check", "scene_state")])
    return project


def probe_project():
    sequence = [
        _node("initial", "orchestrator.scene_state_source", 0, required_fresh=True),
        _node("outward", "input.mouse_move_relative", 220, dx=12, dy=12),
        _node("shifted", "orchestrator.scene_state_source", 440, required_fresh=True),
        _node("reverse", "input.mouse_move_relative", 660, dx=-12, dy=-12),
        _node("returned", "orchestrator.scene_state_source", 880, required_fresh=True),
        _node("test", "input.key_press", 1100, key="j", duration=.04),
        _node("pulse", "perception.verify_action_effect", 1320, effect_kind="scene_path_equals",
              scene_path="facts.pulse", visibility_path="facts.readable", expected_value=True, timeout_ms=700),
    ]
    edges = [_flow(a.id, b.id) for a, b in zip(sequence, sequence[1:])]
    edges.extend([_data("test", "pulse", "action_receipt"), _data("returned", "pulse", "scene_state")])
    return BlueprintV2Project(name="calibration", entry_node="initial", nodes=sequence, edges=edges,
                              settings={"real_input": False, "dry_run": True})


def calibrated_project():
    project = feedback_project()
    probes = probe_project()
    project.nodes.extend(probes.nodes)
    project.edges.extend(probes.edges)
    project.entry_node = probes.entry_node
    project.edges.extend([_flow("pulse", "cycle"),
                          _data("outward", "steer", "action_receipt", "probe_out"),
                          _data("reverse", "steer", "action_receipt", "probe_back"),
                          _data("returned", "steer", "scene_state", "probe_scene"),
                          _data("pulse", "steer", "verification_result", "probe_effect")])
    next(n for n in project.nodes if n.id == "steer").params["calibration_landmark"] = "marker"
    return project
