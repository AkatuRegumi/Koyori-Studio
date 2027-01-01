"""Z trials. The examiner alone sees the switches, impact counters and notification clocks."""

import numpy as np

from automation_studio.action_effect_verification import canonical_result_verification
from tools.unfamiliar_world_discovery_exam import (
    Console,
    UnknownPanorama,
    discovery_project,
)


class Lens(UnknownPanorama):
    def __init__(self, seed, gain, delay, mode, at=None):
        super().__init__(
            seed,
            sensitivity=gain,
            delay=delay,
            cue="any" if mode in ("one", "two", "unshaped", "mark") else "right",
        )
        self.mode = mode
        self.schedule = at
        self.timeline = []
        self.inputs = []

    def _occluded(self):
        # Independent judge vetoes the collision. No impact flash from this shot.
        return self.mode in ("immune", "receipt", "flash", "clock")

    def observers(self, root):
        profiles = super().observers(root)
        if self.mode in ("unshaped", "one", "two", "mark"):
            profiles[1]["params"] = {}
        return profiles

    def receive(self, request):
        self.inputs.append([self.ms, request.key or request.action])
        super().receive(request)

    def render(self, image):
        stamp = super().render(image)
        ms = round((stamp - 1000) * 1000)
        if self.mode == "one":
            x, y = round(self.width / 2 + 69 - self.pan - ms * 0.023), round(self.height / 2 - 54 - self.tilt)
            r = self.radius
            if r <= x < self.width - r and r <= y < self.height - r:
                sl = np.s_[y - r : y + r + 1, x - r : x + r + 1]
                image[sl] = np.roll(self.wall, (-self.tilt, -self.pan), (0, 1))[sl][:, :, None]
        if self.mode in ("mark", "recolor"):
            x, y = (
                round(self.width / 2 + self.start + self.speed * ms / 1000 - self.pan),
                round(self.height / 2 + self.elevation - self.tilt),
            )
            if self.radius <= x < self.width - self.radius and self.radius <= y < self.height - self.radius:
                if self.mode == "mark":
                    image[y - 4 : y + 5, x - 4 : x + 5] = (255, 255, 255)
                elif (ms // 200) % 2:
                    image[y - 17 : y + 18, x - 17 : x + 18] = (245, 25, 40)
        popup = (
            (self.mode == "clock" and ms >= self.schedule)
            or (self.mode == "receipt" and self.shots > 0)
            or (self.mode == "flash" and self.shots > 0 and not any(r[1] for r in self.timeline))
        )
        if popup:
            image[156:167, 17:36] = (40, 226, 210)
        self.timeline.append([ms, bool(popup)])

        return stamp


def score(root, seed, gain, delay, mode, at=None):
    w = Lens(seed, gain, delay, mode, at)
    p = discovery_project()
    r = w.run(root, p)
    status = canonical_result_verification(r, run_id=r.run_id, project=p)[0]
    check = r.data_outputs.get("check", {}).get("result", {})
    row = dict(
        mode=mode,
        seed=seed,
        gain=gain,
        delay=delay,
        schedule=at,
        run_id=r.run_id,
        hits=w.hits,
        wrong=w.wrong,
        shots=w.shots,
        verdict=status,
        success=r.ok,
        released=w.released,
        inputs=w.inputs,
        issue=next((stamp for stamp, key in w.inputs if key == "j"), None),
        timeline=w.timeline,
        ambiguous="TARGET_AMBIGUOUS" in str(r),
        region=check.get("effect_region"),
        latency=check.get("observed_effect_latency_ms"),
        causal=check.get("causal_verification", {}).get("outcome"),
        last=list(r.visited)[-4:],
    )
    assert w.released
    if mode in ("immune", "receipt", "flash", "clock"):
        assert w.hits == 0
    return row


class Device(Console):
    def __init__(self, seed, mode):
        super().__init__(seed, "k", 1)
        self.mode = mode
        self.receipt = False
        self.runs = []

    def observers(self, root):
        if self.mode in ("no_prompt_sensor", "changed_prompt"):
            return super().observers(root)[:-1]
        return super().observers(root)

    def render(self, image):
        stamp = super().render(image)
        if self.distance <= 0 and self.mode == "changed_prompt":
            image[9:21, 18:38] = self.ink
        if self.mode == "no_prompt_sensor":
            image[9:21, 18:38] = 0
        if self.receipt:
            image[140:146, 19:35] = (10, 235, 180)
        return stamp

    def receive(self, request):
        if self.mode in ("decoy", "single_decoy") and request.key == "h" and self.distance <= 0:
            self.receipt = True
        if self.mode == "reverse" and request.key in ("w", "s"):
            self.actions.append(request.key)
            self.distance += 1 if request.key == "w" else -1
            self.ms += 25
            return
        super().receive(request)

    def run(self, root, p, **kwargs):
        r = super().run(root, p, **kwargs)
        self.runs.append(
            dict(
                id=r.run_id,
                release=self.released,
                action_count=len(self.actions),
                region=r.data_outputs.get("effect", {}).get("result", {}).get("effect_region"),
            )
        )
        return r
