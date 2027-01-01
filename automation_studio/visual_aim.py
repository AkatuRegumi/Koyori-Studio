"""Compute one bounded relative correction from a captured viewport."""
from __future__ import annotations

from collections.abc import Mapping
from math import hypot, isfinite

VISUAL_AIM_STEP_OP = "visual_aim_step"
CAMERA_NAVIGATION_OP = "camera_navigation_step"
MAX_VISUAL_AIM_MOVES = 20
VISUAL_AIM_NUMERIC_PARAMS = (
    ("anchor_x", "参考点 X", "float", .5, 0., 1.),
    ("anchor_y", "参考点 Y", "float", .5, 0., 1.),
    ("deadzone_px", "死区像素", "int", 12, 12, 200),
    ("gain_x", "水平比例系数", "float", .5, .01, 3.),
    ("gain_y", "垂直比例系数", "float", .5, .01, 3.),
    ("max_step_px", "最大位移像素", "int", 120, 1, 300),
)


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def visual_aim_step(recognition, *, anchor_x=.5, anchor_y=.5, deadzone_px=12,
                    gain_x=.5, gain_y=.5, max_step_px=120, invert_x=False, invert_y=False):
    absent = {"has_target": False, "aligned": False, "dx": 0, "dy": 0, "error_x": 0., "error_y": 0.}
    if not isinstance(recognition, Mapping) or recognition.get("matched") is not True:
        return dict(absent, reason="VISUAL_AIM_TARGET_LOST")
    if recognition.get("ok") is False:
        return dict(absent, reason="VISUAL_AIM_TARGET_LOST")
    meta = recognition.get("metadata")
    manifest = recognition.get("frame_manifest") or (meta.get("frame_manifest") if isinstance(meta, Mapping) else None)
    box = recognition.get("box")
    if not isinstance(manifest, Mapping) or not isinstance(box, Mapping):
        return dict(absent, reason="VISUAL_AIM_INVALID_FRAME_BOX")
    width, height = manifest.get("width"), manifest.get("height")
    x, y, bw, bh = (box.get(key) for key in ("x", "y", "width", "height"))
    region = manifest.get("region")
    if region is not None and (not isinstance(region, (list, tuple)) or len(region) != 4):
        return dict(absent, reason="VISUAL_AIM_INVALID_FRAME_BOX")
    left, top = region[:2] if region is not None else (0, 0)
    space = manifest.get("coordinate_space")
    if (space not in {"screen", "window_client"} or recognition.get("coordinate_space") != space
            or not all(_number(value) for value in (width, height, x, y, bw, bh, left, top))
            or min(width, height, bw, bh) <= 0
            or not (left <= x and x + bw <= left + width and top <= y and y + bh <= top + height)):
        return dict(absent, reason="VISUAL_AIM_INVALID_FRAME_BOX")

    error_x = float(x - left + bw / 2 - width * anchor_x)
    error_y = float(y - top + bh / 2 - height * anchor_y)
    return bounded_aim_delta(error_x, error_y, deadzone_px=deadzone_px, gain_x=gain_x, gain_y=gain_y,
                             max_step_px=max_step_px, invert_x=invert_x, invert_y=invert_y)


def bounded_aim_delta(error_x, error_y, *, deadzone_px, gain_x, gain_y, max_step_px, invert_x, invert_y,
                      lead_x=0., lead_y=0., tracked_intercept=False):
    """A motion estimate can steer a turn, but cannot establish alignment on its own."""
    def correction(error, lead):
        if abs(error + lead) > deadzone_px:
            return error + lead
        return error if not tracked_intercept and abs(error) > deadzone_px else 0.

    x, y = correction(error_x, lead_x), correction(error_y, lead_y)
    aligned = x == y == 0
    dx = dy = 0
    if not aligned:
        sx = x * gain_x * (-1 if invert_x else 1)
        sy = y * gain_y * (-1 if invert_y else 1)
        scale = min(1., max_step_px / hypot(sx, sy))
        dx, dy = int(sx * scale), int(sy * scale)
        if dx == dy == 0:
            if abs(sx) >= abs(sy):
                dx = 1 if sx > 0 else -1
            else:
                dy = 1 if sy > 0 else -1
    return {
        "has_target": True, "aligned": aligned, "dx": dx, "dy": dy,
        "error_x": error_x, "error_y": error_y,
        "reason": "VISUAL_AIM_ALIGNED" if aligned else "VISUAL_AIM_CORRECTION",
    }


def visual_aim_summary(data_outputs):
    return {node_id: outputs["visual_aim"] for node_id, outputs in data_outputs.items() if "visual_aim" in outputs}


def visual_aim_lines(summary):
    if not summary:
        return []
    labels = {"VISUAL_AIM_ALIGNED": "已对准", "VISUAL_AIM_CORRECTION": "仍有偏移",
              "VISUAL_AIM_TARGET_LOST": "目标丢失", "VISUAL_AIM_INVALID_FRAME_BOX": "识别框不在有效帧内"}
    lines = ["视觉对准"]
    for node_id, row in summary.items():
        samples = row["samples"]
        lines.append(f"{node_id} · {row['observations']} 次观测 · {labels[samples[-1]['reason']]}")
        lines.extend(
            f"  第 {sample['index']} 次 · 误差 ({sample['error_x']:.1f}, {sample['error_y']:.1f}) px"
            f" · 建议位移 ({sample['dx']}, {sample['dy']})" if sample["has_target"]
            else f"  第 {sample['index']} 次 · {labels[sample['reason']]}"
            for sample in samples
        )
    return lines


def build_visual_aim_blueprint(*, template_path="target.png", max_steps=12):
    """Compose a bounded example from the ordinary Saved Blueprint primitives."""
    from automation_studio.blueprint_v2 import (
        BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource,
    )
    from automation_studio.blueprint_v2.models import Position

    if type(max_steps) is not int or not 1 <= max_steps <= MAX_VISUAL_AIM_MOVES:
        raise ValueError("VISUAL_AIM_STEP_LIMIT_INVALID")

    def node(node_id, spec, x, y, **params):
        return BlueprintV2Node(node_id, spec, params=params, position=Position(x, y))

    nodes = [
        node("start", "core.start", 0, 0),
        node("observe", "vision.template_match", 280, 0, require_unique=True, require_fresh_frame=True),
        node("aim", "control.visual_aim_step", 560, 0),
        node("aligned", "logic.branch", 840, 0),
        node("budget", "orchestrator.bounded_cycle_gate", 1120, 0, max_cycles=max_steps, max_dispatches=max_steps),
        node("move", "input.mouse_move_relative", 1400, 0),
        node("done", "core.log", 1120, -240, message="VISUAL_AIM_ALIGNED"),
        node("lost", "core.fail", 840, 300, reason="VISUAL_AIM_TARGET_LOST"),
        node("exhausted", "core.fail", 1400, 300, reason="VISUAL_AIM_STEP_LIMIT_REACHED"),
        node("capture", "resource.capture_source", 0, -400, resource_id="capture"),
        node("template", "resource.template_image", 280, -400, path=template_path),
        node("output", "resource.output_transport", 1400, -400, resource_id="output"),
    ]
    flow = (
        ("start", "success", "observe"), ("observe", "success", "aim"), ("observe", "failure", "aim"),
        ("aim", "success", "aligned"), ("aim", "failure", "lost"),
        ("aligned", "true", "done"), ("aligned", "false", "budget"),
        ("budget", "continue", "move"), ("budget", "completed", "exhausted"), ("budget", "failure", "exhausted"),
        ("move", "success", "observe"),
    )
    edges = [BlueprintV2Edge(f"{source}_{port}", "exec", source, port, target, "exec_in")
             for source, port, target in flow]
    edges += [
        BlueprintV2Edge("capture_observe", "resource", "capture", "capture_source", "observe", "capture_source"),
        BlueprintV2Edge("template_observe", "resource", "template", "template", "observe", "template"),
        BlueprintV2Edge("transport_move", "resource", "output", "output_transport", "move", "output_transport"),
        BlueprintV2Edge("recognition_aim", "data", "observe", "result", "aim", "recognition"),
        BlueprintV2Edge("aim_aligned", "data", "aim", "aligned", "aligned", "condition"),
        BlueprintV2Edge("aim_dx", "data", "aim", "dx", "move", "dx"),
        BlueprintV2Edge("aim_dy", "data", "aim", "dy", "move", "dy"),
    ]
    return BlueprintV2Project(name="Bounded visual aim", entry_node="start", nodes=nodes, edges=edges, settings={
        "execution_scope": "WINDOW", "real_perception": True, "dry_run": True, "real_input": False,
        "max_steps": 5 * max_steps + 7,
    }, resources=[
        BlueprintV2Resource("capture", "capture_source", "窗口客户区", {
            "schema": "capture_source_resource_v0_1", "source_id": "capture",
            "source_kind": "window_client", "coordinate_space": "window_client", "target_role": "primary",
            "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1},
        }),
        BlueprintV2Resource("output", "output_transport", "Dry Run", {
            "schema": "output_transport_resource_v0_1", "transport_id": "visual_aim.output",
            "backend_id": "dry_run", "enabled": True, "fallback_policy": "none", "settings": {},
        }),
    ])

def identify_camera_response(scenes, motions, landmark):
    """Measure signed pixels per unit against a landmark or coherent background motion.

    Coordinates come from the two Runner-owned action baselines and the
    returned view. No fit is retained outside this observation generation.
    """
    from automation_studio.observation_barrier import frame_identity_from_scene_state, identity_is_complete

    identity = frame_identity_from_scene_state(scenes[0])
    region = scenes[0].get("perception", {}).get("frame_manifest", {}).get("capture_region")
    if not identity_is_complete(identity) or not region:
        return None
    positions = []
    stamp = 0.0
    prev_frame_id = None
    for scene in scenes:
        manifest = scene.get("perception", {}).get("frame_manifest", {})
        captured = manifest.get("captured_at_monotonic", 0)
        frame_id = str(scene.get("frame_id", ""))
        if (
            not scene.get("fresh")
            or not frame_id
            or captured <= 0.0
            or captured < stamp
            or (captured == stamp and frame_id == prev_frame_id)
            or frame_identity_from_scene_state(scene) != identity
            or manifest.get("capture_region") != region
        ):
            return None
        stamp, prev_frame_id = captured, frame_id
        matches = [
            e
            for e in scene.get("entities", ())
            if e.get("entity_id") == landmark
            and e.get("visible")
            and not e.get("missing_frames")
            and str(e.get("last_seen_frame_id")) == str(scene["frame_id"])
        ]
        if len(matches) > 1:
            return None
        positions.append(matches[0]["position"] if matches else None)
    if None in positions:
        if any(p is not None for p in positions):
            return None
        positions = [dict(x=0.0, y=0.0)]
        for before, after in zip(scenes, scenes[1:]):
            flow = after["perception"].get("background_flow")
            if not flow or flow["from"] != str(before["frame_id"]):
                return None
            positions.append({k: positions[-1][k] + flow[k] for k in ("x", "y")})
    params = {}
    for axis in ("x", "y"):
        d, back = (m.get("d" + axis) for m in motions)
        if not d or abs(d) > 24 or back != -d:
            return None
        start, middle, end = (p[axis] for p in positions)
        outward, inward = start - middle, end - middle
        if min(abs(outward), abs(inward)) < 4 or abs(end - start) > 1:
            return None
        sensitivity = (outward + inward) / (2 * d)
        gain = .85 / abs(sensitivity)
        if not .01 <= gain <= 3.:
            return None
        params["gain_" + axis] = gain
        params["invert_" + axis] = sensitivity < 0
    return params


def intercept_window(history, dt, prediction_ms):
    """Only defer a visible shot on evidence of repeated periodic occlusion."""
    samples = [visible for _, visible in history]
    for period in range(2, len(samples)//2 + 1):
        cycle = samples[-period:]
        if all(cycle) or cycle != samples[-2*period:-period]:
            continue
        if any(abs(t - s - dt) > .15 * dt for (s, _), (t, _) in zip(history[-2*period:], history[-2*period+1:])):
            continue
        horizon = max(1, int(prediction_ms / (dt * 1000)))

        def visible(offset):
            return cycle[(offset - 1) % period]

        pair = next((offset for offset in range(2, period + 2)
                     if visible(offset - 1) and visible(offset) and visible(offset + horizon)), 2)
        return visible(horizon), pair
    return True, 2


def background_translation(before, after):
    """Consensus of independent, textured patches. Ignore HUD and ambiguous repeats."""
    import cv2
    import numpy as np

    h, w = before.shape
    radius = min(240, max(87, max(w, h) * 3 // 4))
    votes = []
    for y in np.unique(np.linspace(8, h - 8, 4, dtype=int)):
        for x in np.unique(np.linspace(8, w - 8, 6, dtype=int)):
            patch = before[y - 7 : y + 7, x - 7 : x + 7]
            if patch.std() < 6:
                continue
            left, top = max(0, x - radius), max(0, y - radius)
            scores = cv2.matchTemplate(after[top : y + radius, left : x + radius], patch, cv2.TM_CCOEFF_NORMED)
            _, peak, _, (i, j) = cv2.minMaxLoc(scores)
            if peak < 0.88:
                continue
            scores[max(0, j - 2) : j + 3, max(0, i - 2) : i + 3] = -1
            if scores.max() > peak - 0.1:
                continue
            votes.append((left + i + 7 - x, top + j + 7 - y))
    moving = [v for v in votes if max(map(abs, v)) > 1]
    pool = moving if len(moving) >= 5 else votes
    if len(pool) < 5:
        return None
    center = np.median(pool, axis=0)
    if np.mean(np.max(abs(np.asarray(pool) - center), axis=1) <= 1) < 0.7:
        return None
    return tuple(map(float, center))
