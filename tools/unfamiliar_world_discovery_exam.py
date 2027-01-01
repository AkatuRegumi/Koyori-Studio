"""Blind RGB transfer fixtures. Only the display receives the physical parameters."""

from __future__ import annotations

import numpy as np

from tools.dynamic_unfamiliar_arena_exam import FeedbackPanorama, calibrated_project, _node, _flow, _data


def discovery_profile(motion):
    return [
        dict(
            observer_id="origin",
            observer_type="rgb_discovery",
            params=dict(motion="salient", shape="wide"),
            output=dict(kind="entity_position", entity_role="player", entity_id="origin"),
        ),
        dict(
            observer_id="subject",
            observer_type="rgb_discovery",
            params=dict(motion=motion, shape="square"),
            output=dict(kind="entity_position", entity_role="target", entity_id="subject"),
        ),
        dict(
            observer_id="change",
            observer_type="rgb_discovery",
            output=dict(kind="presence_flag", scene_path="facts.changed"),
        ),
    ]


class UnknownPanorama(FeedbackPanorama):
    height = 192

    def __init__(self, seed, *, sensitivity, delay, cue="right", textured=True):
        super().__init__(seed, sensitivity=sensitivity, delay=delay)
        self.probing = True
        self.cue = cue
        self.radius = 17
        self.speed = float(self.rng.integers(22, 45))
        self.start = int(self.rng.integers(-54, -32))
        self.elevation = int(self.rng.integers(-6, 7))
        self.wall = (
            self.rng.integers(15, 140, (self.height, self.width), np.uint8)
            if textured
            else np.zeros((self.height, self.width), np.uint8)
        )
        self.ink = (int(self.rng.integers(5, 100)), int(self.rng.integers(50, 165)), 255)
        self.badge = int(self.rng.integers(5, 190))
        self.wrong = 0

    def _occluded(self):
        return False

    def _offset(self):
        return self.start + self.speed * self.ms / 1000 - self.pan, self.elevation - self.tilt

    def observers(self, root):
        return discovery_profile(self.cue)

    def render(self, image):
        self.ms = ((self.ms + 99) // 100) * 100
        stamp = self.now()
        image[:] = np.roll(self.wall, (-self.tilt, -self.pan), (0, 1))[:, :, None]
        image[-14:-10, self.width // 2 - 12 : self.width // 2 + 12] = self.colors["pilot"]
        dx, dy = self._offset()
        self.snapshot_x = dx
        for x, y in ((dx, dy), (69 - self.pan - self.ms * 0.023, -54 - self.tilt)):
            i, j = round(self.width / 2 + x), round(self.height / 2 + y)
            r = self.radius
            if r <= i < self.width - r and r <= j < self.height - r:
                image[j - r : j + r + 1, i - r : i + r + 1] = self.ink
        if self.impact and stamp >= self.impact and (self.probing or self.hits):
            image[3:9, self.badge : self.badge + 12] = (245, 145, 10)
        self.ms += 8
        return stamp

    def receive(self, request):
        if request.key == "p":
            self.impact = self.now() + (20 + self.delay) / 1000
            self.ms += 60
            return
        if request.key == "j":
            self.wrong += int(
                abs(69 - self.pan - (self.ms + self.delay + 20) * 0.023) <= self.radius
                and abs(-54 - self.tilt) <= self.radius
            )
        super().receive(request)


def discovery_project():
    project = calibrated_project()
    project.node_map()["steer"].params.update(calibration_landmark="", far_area=0.02)
    for name in ("pulse", "check"):
        project.node_map()[name].params.update(scene_path="facts.changed", visibility_path="")
    project.node_map()["test"].params["key"] = "p"
    project.node_map()["pulse"].params.update(prefetch_for_next_scene_source=False, calibration_only=True)
    project.node_map()["check"].params["calibration_source"] = "pulse"
    project.nodes.append(_node("quiet", "orchestrator.scene_state_source", 960, required_fresh=True))
    project.edges = [
        e for e in project.edges if e.dst_node != "test" and e.id != "bind_returned_scene_state_pulse"
    ]
    project.edges.extend(
        [_flow("returned", "quiet"), _flow("quiet", "test"), _data("quiet", "pulse", "scene_state")]
    )
    return project


class Console(UnknownPanorama):
    """A reversible control with a proximity affordance and a persistent indicator."""

    def __init__(self, seed, interaction, gain, *, require_alignment=False):
        self.require_alignment = require_alignment
        super().__init__(seed, sensitivity=gain, delay=0)
        self.interaction = interaction
        self.distance = int(self.rng.integers(2, 5))
        self.start = int(self.rng.choice([-1, 1]) * self.rng.integers(30, 66))
        self.active = False
        self.actions = []

    def observers(self, root):
        return discovery_profile("salient") + [
            dict(
                observer_id="prompt",
                observer_type="rgb_discovery",
                params={"shape": "ring"},
                output=dict(kind="presence_flag", scene_path="facts.ready"),
            )
        ]

    def render(self, image):
        self.ms += 40
        image[:] = np.roll(self.wall, (-self.tilt, -self.pan), (0, 1))[:, :, None]
        image[-14:-10, self.width // 2 - 12 : self.width // 2 + 12] = (160, 235, 30)
        x = self.width // 2 + self.start - self.pan
        y = self.height // 2 + self.elevation - self.tilt
        radius = max(4, 10 - max(0, self.distance))
        image[y-radius:y+radius, x-radius:x+radius] = self.ink
        if self.distance <= 0:
            image[9:21, 18:38] = self.ink
            image[12:18, 21:35] = 0
        if self.active:
            image[32:39, self.badge : self.badge + 13] = (235, 75, 35)
        return self.now()

    def receive(self, request):
        self.actions.append(request.key or request.action)
        if request.action == "mouse_move_relative":
            self.pan += round(request.metadata["dx"] * self.sensitivity)
            self.tilt += request.metadata["dy"]
        elif request.key == "w" and (not self.require_alignment or abs(self.pan - self.start) <= 12):
            self.distance -= 1
        elif request.key == "s":
            self.distance += 1
        elif request.key == self.interaction and self.distance <= 0:
            self.active = not self.active
        self.ms += 25


def interaction_seed(title):
    from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Resource
    from automation_studio.supervised_desktop_io import (
        SupervisedDesktopIOPolicy,
        SUPERVISED_DESKTOP_REAL_MODE,
    )

    p = discovery_project()
    p.nodes = [n for n in p.nodes if n.id not in {"quiet", "test", "pulse"}]
    p.edges = [
        e
        for e in p.edges
        if not {e.src_node, e.dst_node} & {"quiet", "test", "pulse"}
        and not (e.src_node == "steer" and e.src_port in {"engage", "advance"})
    ]
    p.nodes.extend(
        [
            _node(
                "near",
                "logic.scene_state_path_condition",
                740,
                path="facts.ready",
                operator="==",
                expected=True,
            ),
            _node("done", "core.log", 1500, message="effect confirmed"),
        ]
    )
    p.edges.extend(
        [
            _flow("returned", "cycle"),
            _flow("steer", "near", "engage"),
            _flow("near", "shoot", "true"),
            _flow("near", "advance", "false"),
            _data("sample", "near", "scene_state"),
            _flow("check", "done"),
        ]
    )
    p.node_map()["steer"].params.update(far_area=0.001, near_area=0.25, prediction_ms=0, search_on_loss=False)
    p.node_map()["cycle"].params.update(max_cycles=16, max_dispatches=16, max_elapsed_ms=7000)
    for n in p.nodes:
        if n.spec == "orchestrator.scene_state_source":
            n.params.update(
                perception_profile=dict(
                    source_id="display",
                    coordinate_space="window_client",
                    observers=Console.observers(None, None),
                )
            )
    p.node_map()["shoot"].params["key"] = ""
    policy = SupervisedDesktopIOPolicy(
        "trial.policy",
        SUPERVISED_DESKTOP_REAL_MODE,
        "window",
        ("key_press", "mouse_move_relative"),
        ("window_client",),
        window_binding_id="window",
        max_actions=20,
        max_action_burst=10,
        max_actions_per_second=20,
    )
    for rid, kind, value in [
        (
            "window",
            "window_binding",
            dict(
                schema="window_binding_resource_v0_1",
                binding_id="window",
                title_match=dict(mode="exact", value=title),
            ),
        ),
        (
            "capture",
            "capture_source",
            dict(
                schema="capture_source_resource_v0_1",
                source_id="capture",
                source_kind="window_client",
                coordinate_space="window_client",
                target_role="primary",
                roi=dict(unit="normalized", x=0, y=0, width=1, height=1),
            ),
        ),
        (
            "camera",
            "capture_transport",
            dict(
                schema="capture_transport_resource_v0_1",
                transport_id="trial.camera",
                provider_id="wgc_window",
                enabled=True,
                allow_real_capture=True,
                fallback_policy="none",
                settings={},
            ),
        ),
        ("policy", "supervised_desktop_io_policy", policy.to_dict()),
        (
            "output",
            "output_transport",
            dict(
                schema="output_transport_resource_v0_1",
                transport_id="trial.output",
                backend_id="bound_foreground_sendinput_scancode",
                enabled=True,
                fallback_policy="none",
                settings={
                    "foreground_activation_mode": "if_needed",
                    "foreground_settle_ms": 0,
                    "post_action_pause_ms": 0,
                },
            ),
        ),
    ]:
        p.resources.append(BlueprintV2Resource(rid, kind, rid, value))
        p.nodes.append(_node(rid, "resource." + kind, len(p.nodes) * 220, -250, resource_id=rid))
        for n in p.nodes:
            if (rid in ("capture", "camera") and n.spec == "orchestrator.scene_state_source") or (
                rid in ("policy", "output") and n.spec.startswith("input.")
            ):
                p.edges.append(BlueprintV2Edge(rid + n.id, "resource", rid, kind, n.id, kind))
    return p


def explore(root, devices, candidates=("h", "j", "k"), *, limit=24):
    from automation_studio.self_authoring_behavior import discover_interaction

    trials = discover_interaction(
        candidates=candidates,
        reversible_keys=("h", "j", "k", "w", "s"),
        approach_key="w",
        leave_key="s",
        instance_ids=tuple(devices),
        movement_keys=("w", "s"),
        effect_path="facts.changed",
        max_actions=limit,
        timeout_s=45,
        authorized=True,
    )
    name, project = next(trials)
    while True:
        world = devices[name]
        result = world.run(root, project)
        try:
            name, project = trials.send((result, world.cleanup))
        except StopIteration as done:
            return done.value
