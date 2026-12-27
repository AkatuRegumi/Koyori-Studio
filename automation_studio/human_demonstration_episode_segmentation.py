from __future__ import annotations

"""HD3 deterministic read-only projection over immutable HD1 episode evidence.

HD3 does not decide what a demonstrated capability *means*.  It derives bounded,
low-level activity candidates from one already-valid HD1 HumanDemonstrationEpisode
while preserving exact references to the raw input observations and fresh
SceneState anchors that support each candidate.

The projection intentionally allows overlapping candidates.  A keyboard press,
mouse click or mouse-motion stroke can coexist with a wider activity-window
candidate.  This prevents the foundation from pretending that one episode has
one uniquely correct semantic partition before capability induction exists.

Episode is evidence. SegmentCandidate is derived evidence. Neither is capability
truth.
"""

from copy import deepcopy
from hashlib import sha256
import json
import math
from statistics import median
from typing import Any, Iterable, Mapping

from automation_studio.human_demonstration_episode_evidence import (
    validate_human_demonstration_episode,
)


HUMAN_DEMONSTRATION_SEGMENTATION_SCHEMA = "human_demonstration_episode_segmentation_projection_v0_3"
HUMAN_DEMONSTRATION_SEGMENTATION_CONTRACT = (
    "deterministic_readonly_projection_over_exact_hd1_episode_with_overlapping_low_level_segment_candidates_"
    "density_normalized_motion_evidence_keyboard_interleaving_preserved_empirical_noise_and_wheel_gesture_normalization_"
    "residual_lifecycle_integrity_and_exact_raw_event_scene_anchor_provenance_"
    "no_capability_semantics_no_induction_no_registry_or_runtime_authority_v0_3"
)
HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_SCHEMA = "human_demonstration_segment_candidate_v0_3"
HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_CONTRACT = (
    "derived_low_level_activity_candidate_with_density_normalized_motion_wheel_gesture_and_exact_episode_event_anchor_provenance_"
    "excluding_empirical_residual_noise_or_incomplete_lifecycle_from_normal_interaction_candidates_not_capability_truth_v0_3"
)
HUMAN_DEMONSTRATION_EMPIRICAL_PROFILE_SCHEMA = "human_demonstration_episode_empirical_profile_v0_3"

DEFAULT_MOUSE_STROKE_MIN_GAP_MS = 48
DEFAULT_MOUSE_STROKE_MAX_GAP_MS = 320
DEFAULT_ACTIVITY_IDLE_MIN_GAP_MS = 250
DEFAULT_ACTIVITY_IDLE_MAX_GAP_MS = 2_000
MAX_SCENE_DELTA_PATHS = 128
MAX_IDLE_GAP_MARKERS = 256
MAX_CANONICAL_MOTION_POINTS = 16
MOTION_SIMPLIFICATION_MIN_TOLERANCE_PX = 0.75
MOTION_SIMPLIFICATION_SPAN_RATIO = 0.005
MOTION_MICRO_REFERENCE_PERCENTILE = 75.0
MOTION_MICRO_REFERENCE_RATIO = 0.01
DEFAULT_WHEEL_BURST_MIN_GAP_MS = 40
DEFAULT_WHEEL_BURST_MAX_GAP_MS = 500


class HumanDemonstrationSegmentationError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _percentile_nearest(values: list[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(int(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = int(math.ceil((percentile / 100.0) * len(ordered))) - 1
    return ordered[min(max(rank, 0), len(ordered) - 1)]


def _gap_stats(values: Iterable[int]) -> dict[str, int]:
    items = [int(v) for v in values if int(v) >= 0]
    if not items:
        return {"count": 0, "min_ms": 0, "median_ms": 0, "p90_ms": 0, "max_ms": 0}
    return {
        "count": len(items),
        "min_ms": min(items),
        "median_ms": int(round(float(median(items)))),
        "p90_ms": _percentile_nearest(items, 90.0),
        "max_ms": max(items),
    }


def _adaptive_mouse_stroke_gap_ms(events: list[Mapping[str, Any]]) -> int:
    move_offsets = [int(x["offset_ms"]) for x in events if x.get("device") == "mouse" and x.get("action") == "mouse_move"]
    gaps = [move_offsets[i + 1] - move_offsets[i] for i in range(len(move_offsets) - 1) if move_offsets[i + 1] >= move_offsets[i]]
    positive = [gap for gap in gaps if gap > 0]
    if not positive:
        return DEFAULT_MOUSE_STROKE_MIN_GAP_MS
    base = max(1, int(round(float(median(positive)))))
    return min(DEFAULT_MOUSE_STROKE_MAX_GAP_MS, max(DEFAULT_MOUSE_STROKE_MIN_GAP_MS, base * 4))


def _adaptive_wheel_burst_gap_ms(events: list[Mapping[str, Any]]) -> int:
    wheel_offsets = [
        int(x["offset_ms"])
        for x in events
        if x.get("device") == "mouse" and x.get("action") == "mouse_wheel"
    ]
    gaps = [
        wheel_offsets[i + 1] - wheel_offsets[i]
        for i in range(len(wheel_offsets) - 1)
        if wheel_offsets[i + 1] >= wheel_offsets[i]
    ]
    positive = sorted(gap for gap in gaps if gap > 0)
    if not positive:
        return DEFAULT_WHEEL_BURST_MIN_GAP_MS
    # Use the lower half so a genuine pause between two scroll bursts does not
    # inflate the threshold and collapse those bursts back together.
    lower_half = positive[: max(1, (len(positive) + 1) // 2)]
    base = max(1, int(round(float(median(lower_half)))))
    return min(
        DEFAULT_WHEEL_BURST_MAX_GAP_MS,
        max(DEFAULT_WHEEL_BURST_MIN_GAP_MS, base * 4),
    )


def _wheel_direction(delta: Any) -> int:
    if isinstance(delta, (int, float)) and not isinstance(delta, bool):
        value = float(delta)
        if value > 0:
            return 1
        if value < 0:
            return -1
    return 0


def _mouse_wheel_gestures(events: list[Mapping[str, Any]], *, max_gap_ms: int) -> list[dict[str, Any]]:
    wheel_events = [
        event for event in events
        if event.get("device") == "mouse" and event.get("action") == "mouse_wheel"
    ]
    gestures: list[dict[str, Any]] = []
    current: list[Mapping[str, Any]] = []
    current_space = ""
    current_direction = 0
    start_reason = "first_mouse_wheel"

    def flush(end_reason: str) -> None:
        nonlocal current, current_space, current_direction, start_reason
        if not current:
            return
        deltas = [
            int(event.get("delta", 0))
            for event in current
            if isinstance(event.get("delta", 0), (int, float))
            and not isinstance(event.get("delta", 0), bool)
        ]
        gestures.append({
            "event_sequences": [int(event["sequence"]) for event in current],
            "start_sequence": int(current[0]["sequence"]),
            "end_sequence": int(current[-1]["sequence"]),
            "start_offset_ms": int(current[0]["offset_ms"]),
            "end_offset_ms": int(current[-1]["offset_ms"]),
            "duration_ms": max(0, int(current[-1]["offset_ms"]) - int(current[0]["offset_ms"])),
            "event_count": len(current),
            "total_delta": int(sum(deltas)),
            "delta_values": deltas,
            "direction": current_direction,
            "coordinate_space": current_space,
            "start_boundary_reason": start_reason,
            "end_boundary_reason": end_reason,
            "raw_wheel_evidence_preserved": True,
            "wheel_semantics_inferred": False,
        })
        current = []
        current_space = ""
        current_direction = 0

    pending_start = "first_mouse_wheel"
    previous: Mapping[str, Any] | None = None
    for event in wheel_events:
        space = str(event.get("coordinate_space", ""))
        direction = _wheel_direction(event.get("delta"))
        boundary = ""
        if current and previous is not None:
            gap = int(event["offset_ms"]) - int(previous["offset_ms"])
            if gap > int(max_gap_ms):
                boundary = f"idle_gap_gt_{int(max_gap_ms)}ms"
            elif space != current_space:
                boundary = "coordinate_space_changed"
            elif current_direction != 0 and direction != 0 and direction != current_direction:
                boundary = "wheel_direction_changed"
        if boundary:
            flush(boundary)
            pending_start = boundary
        if not current:
            start_reason = pending_start
            current_space = space
            current_direction = direction
        current.append(event)
        if current_direction == 0 and direction != 0:
            current_direction = direction
        previous = event
        pending_start = "continued"
    flush("last_mouse_wheel")
    return gestures


def _motion_reference_scale_px(strokes: list[Mapping[str, Any]]) -> float:
    positive = sorted(
        float(stroke.get("motion_trace", {}).get("path_distance_px", 0.0))
        for stroke in strokes
        if float(stroke.get("motion_trace", {}).get("path_distance_px", 0.0)) > 0.0
    )
    if not positive:
        return 0.0
    rank = int(math.ceil((MOTION_MICRO_REFERENCE_PERCENTILE / 100.0) * len(positive))) - 1
    return positive[min(max(rank, 0), len(positive) - 1)]


def _classify_motion_strokes(strokes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], float, float]:
    reference = _motion_reference_scale_px(strokes)
    threshold = reference * MOTION_MICRO_REFERENCE_RATIO if reference > 0.0 else 0.0
    classified: list[dict[str, Any]] = []
    for original in strokes:
        stroke = deepcopy(original)
        trace = stroke.get("motion_trace", {})
        path_distance = float(trace.get("path_distance_px", 0.0))
        net_distance = float(trace.get("net_distance_px", 0.0))
        distinct_points = int(trace.get("deduplicated_coordinate_sample_count", 0))
        if distinct_points <= 1 or path_distance <= 0.0:
            evidence_class = "stationary_motion_observation"
            candidate_eligible = False
            residual_reason = "no_distinguishable_motion_geometry"
        elif threshold > 0.0 and path_distance < threshold and net_distance < threshold:
            evidence_class = "micro_motion_fragment"
            candidate_eligible = False
            residual_reason = "low_geometry_relative_to_episode_motion_scale"
        else:
            evidence_class = "informative_motion_fragment"
            candidate_eligible = True
            residual_reason = ""
        stroke["motion_evidence_class"] = evidence_class
        stroke["interaction_candidate_eligible"] = candidate_eligible
        stroke["residual_reason"] = residual_reason
        stroke["episode_motion_reference_scale_px"] = round(reference, 3)
        stroke["episode_micro_motion_threshold_px"] = round(threshold, 3)
        stroke["micro_motion_threshold_is_episode_relative"] = True
        classified.append(stroke)
    return classified, reference, threshold


def _adaptive_activity_idle_gap_ms(atoms: list[Mapping[str, Any]]) -> int:
    if len(atoms) < 2:
        return DEFAULT_ACTIVITY_IDLE_MIN_GAP_MS
    gaps: list[int] = []
    previous_end = int(atoms[0]["end_offset_ms"])
    for atom in atoms[1:]:
        start = int(atom["start_offset_ms"])
        gaps.append(max(0, start - previous_end))
        previous_end = max(previous_end, int(atom["end_offset_ms"]))
    positive = [gap for gap in gaps if gap > 0]
    if not positive:
        return DEFAULT_ACTIVITY_IDLE_MIN_GAP_MS
    med = int(round(float(median(positive))))
    deviations = [abs(gap - med) for gap in positive]
    mad = int(round(float(median(deviations)))) if deviations else 0
    robust = med + max(100, 3 * mad)
    return min(DEFAULT_ACTIVITY_IDLE_MAX_GAP_MS, max(DEFAULT_ACTIVITY_IDLE_MIN_GAP_MS, robust))


def _pair_lifecycles(
    events: list[Mapping[str, Any]],
    *,
    device: str,
    down_action: str,
    up_action: str,
) -> tuple[list[dict[str, Any]], list[int]]:
    pending: dict[str, list[Mapping[str, Any]]] = {}
    pairs: list[dict[str, Any]] = []
    unmatched: list[int] = []
    for event in events:
        if event.get("device") != device:
            continue
        action = str(event.get("action", ""))
        control = str(event.get("control", ""))
        if action == down_action:
            pending.setdefault(control, []).append(event)
        elif action == up_action:
            queue = pending.get(control) or []
            if not queue:
                unmatched.append(int(event["sequence"]))
                continue
            down = queue.pop(0)
            pairs.append({
                "control": control,
                "down_sequence": int(down["sequence"]),
                "up_sequence": int(event["sequence"]),
                "start_offset_ms": int(down["offset_ms"]),
                "end_offset_ms": int(event["offset_ms"]),
                "duration_ms": max(0, int(event["offset_ms"]) - int(down["offset_ms"])),
            })
    for queue in pending.values():
        unmatched.extend(int(event["sequence"]) for event in queue)
    pairs.sort(key=lambda x: (x["down_sequence"], x["up_sequence"], x["control"]))
    return pairs, sorted(unmatched)


def _point_xy(event: Mapping[str, Any]) -> tuple[float, float] | None:
    x = event.get("x")
    y = event.get("y")
    if (
        isinstance(x, (int, float)) and not isinstance(x, bool)
        and isinstance(y, (int, float)) and not isinstance(y, bool)
    ):
        return float(x), float(y)
    return None


def _dedupe_consecutive_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    result: list[tuple[float, float]] = []
    for point in points:
        if not result or point != result[-1]:
            result.append(point)
    return result


def _point_to_segment_distance(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> float:
    if start == end:
        return math.hypot(point[0] - start[0], point[1] - start[1])
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length_sq = dx * dx + dy * dy
    t = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length_sq
    t = min(1.0, max(0.0, t))
    projected = (start[0] + t * dx, start[1] + t * dy)
    return math.hypot(point[0] - projected[0], point[1] - projected[1])


def _rdp(points: list[tuple[float, float]], tolerance_px: float) -> list[tuple[float, float]]:
    if len(points) <= 2:
        return list(points)
    first = points[0]
    last = points[-1]
    max_distance = -1.0
    max_index = 0
    for index in range(1, len(points) - 1):
        distance = _point_to_segment_distance(points[index], first, last)
        if distance > max_distance:
            max_distance = distance
            max_index = index
    if max_distance <= tolerance_px:
        return [first, last]
    left = _rdp(points[: max_index + 1], tolerance_px)
    right = _rdp(points[max_index:], tolerance_px)
    return left[:-1] + right


def _resample_polyline(points: list[tuple[float, float]], count: int) -> list[tuple[float, float]]:
    if not points:
        return []
    if len(points) == 1 or count <= 1:
        return [points[0]]
    distances = [0.0]
    for index in range(len(points) - 1):
        distances.append(distances[-1] + math.hypot(
            points[index + 1][0] - points[index][0],
            points[index + 1][1] - points[index][1],
        ))
    total = distances[-1]
    if total <= 0.0:
        return [points[0]]
    targets = [total * index / (count - 1) for index in range(count)]
    result: list[tuple[float, float]] = []
    segment = 0
    for target in targets:
        while segment < len(distances) - 2 and distances[segment + 1] < target:
            segment += 1
        left_distance = distances[segment]
        right_distance = distances[segment + 1]
        if right_distance <= left_distance:
            result.append(points[segment])
            continue
        ratio = (target - left_distance) / (right_distance - left_distance)
        left = points[segment]
        right = points[segment + 1]
        result.append((
            left[0] + ratio * (right[0] - left[0]),
            left[1] + ratio * (right[1] - left[1]),
        ))
    return result


def _motion_trace(coordinates: list[tuple[float, float]], *, duration_ms: int) -> dict[str, Any]:
    raw = _dedupe_consecutive_points(coordinates)
    if not raw:
        return {
            "raw_coordinate_sample_count": 0,
            "deduplicated_coordinate_sample_count": 0,
            "canonical_point_count": 0,
            "canonical_points": [],
            "motion_semantics_inferred": False,
            "raw_motion_evidence_preserved": True,
        }

    path_distance = sum(
        math.hypot(raw[index + 1][0] - raw[index][0], raw[index + 1][1] - raw[index][1])
        for index in range(len(raw) - 1)
    )
    start = raw[0]
    end = raw[-1]
    net_dx = end[0] - start[0]
    net_dy = end[1] - start[1]
    net_distance = math.hypot(net_dx, net_dy)
    min_x = min(point[0] for point in raw)
    max_x = max(point[0] for point in raw)
    min_y = min(point[1] for point in raw)
    max_y = max(point[1] for point in raw)
    span = math.hypot(max_x - min_x, max_y - min_y)
    tolerance = max(MOTION_SIMPLIFICATION_MIN_TOLERANCE_PX, span * MOTION_SIMPLIFICATION_SPAN_RATIO)
    simplified = _rdp(raw, tolerance)
    canonical_count = min(MAX_CANONICAL_MOTION_POINTS, max(2, len(simplified))) if len(raw) > 1 else 1
    canonical = _resample_polyline(simplified, canonical_count)
    straightness = 1.0 if path_distance <= 0.0 else min(1.0, net_distance / path_distance)
    average_speed = 0.0 if duration_ms <= 0 else path_distance * 1_000.0 / duration_ms

    return {
        "raw_coordinate_sample_count": len(coordinates),
        "deduplicated_coordinate_sample_count": len(raw),
        "start_point": {"x": round(start[0], 3), "y": round(start[1], 3)},
        "end_point": {"x": round(end[0], 3), "y": round(end[1], 3)},
        "net_delta": {"dx": round(net_dx, 3), "dy": round(net_dy, 3)},
        "net_distance_px": round(net_distance, 3),
        "path_distance_px": round(path_distance, 3),
        "straightness_ratio": round(straightness, 6),
        "average_speed_px_s": round(average_speed, 3),
        "simplification_tolerance_px": round(tolerance, 3),
        "simplified_point_count": len(simplified),
        "canonical_point_count": len(canonical),
        "canonical_points": [
            {"x": round(point[0], 3), "y": round(point[1], 3)} for point in canonical
        ],
        "canonicalization_method": "bounded_rdp_then_arc_length_resample_v0_1",
        "motion_semantics_inferred": False,
        "raw_motion_evidence_preserved": True,
    }


def _mouse_move_strokes(events: list[Mapping[str, Any]], *, max_gap_ms: int) -> list[dict[str, Any]]:
    """Project mouse-motion strokes without treating keyboard interleaving as a boundary.

    A stroke is split only when the temporal gap exceeds the episode-derived bound,
    the coordinate space changes, or the held mouse-button state changes.  Keyboard
    events remain concurrent evidence and never force a mouse-stroke boundary.
    """

    strokes: list[dict[str, Any]] = []
    current: list[Mapping[str, Any]] = []
    current_signature: tuple[str, tuple[str, ...]] | None = None
    current_start_reason = "first_mouse_move"
    previous_move: Mapping[str, Any] | None = None
    held_buttons: set[str] = set()
    held_keys: set[str] = set()
    keyboard_state_by_move_sequence: dict[int, tuple[str, ...]] = {}

    def flush(end_reason: str) -> None:
        nonlocal current, current_signature, current_start_reason, previous_move
        if not current:
            return
        coordinates = [point for event in current if (point := _point_xy(event)) is not None]
        start_offset = int(current[0]["offset_ms"])
        end_offset = int(current[-1]["offset_ms"])
        concurrent_keyboard = [
            int(event["sequence"])
            for event in events
            if event.get("device") == "keyboard" and start_offset <= int(event["offset_ms"]) <= end_offset
        ]
        concurrent_keyboard_controls = list(dict.fromkeys(
            str(event.get("control", ""))
            for event in events
            if event.get("device") == "keyboard"
            and start_offset <= int(event["offset_ms"]) <= end_offset
            and str(event.get("control", ""))
        ))
        concurrent_keyboard_held_controls = sorted({
            control
            for event in current
            for control in keyboard_state_by_move_sequence.get(int(event["sequence"]), ())
        })
        coordinate_spaces = list(dict.fromkeys(
            str(event.get("coordinate_space", "")) for event in current if str(event.get("coordinate_space", ""))
        ))
        trace = _motion_trace(coordinates, duration_ms=max(0, end_offset - start_offset))
        strokes.append({
            "event_sequences": [int(event["sequence"]) for event in current],
            "start_sequence": int(current[0]["sequence"]),
            "end_sequence": int(current[-1]["sequence"]),
            "start_offset_ms": start_offset,
            "end_offset_ms": end_offset,
            "duration_ms": max(0, end_offset - start_offset),
            "event_count": len(current),
            "coordinate_spaces": coordinate_spaces,
            "held_mouse_buttons": list(current_signature[1]) if current_signature is not None else [],
            "concurrent_keyboard_event_sequences": concurrent_keyboard,
            "concurrent_keyboard_controls": concurrent_keyboard_controls,
            "concurrent_keyboard_held_controls": concurrent_keyboard_held_controls,
            "start_boundary_reason": current_start_reason,
            "end_boundary_reason": end_reason,
            "path_distance_px": trace.get("path_distance_px", 0.0),
            "motion_trace": trace,
        })
        current = []
        current_signature = None
        previous_move = None

    pending_start_reason = "first_mouse_move"
    for event in events:
        device = event.get("device")
        action = event.get("action")
        if device == "keyboard" and action == "key_down":
            held_keys.add(str(event.get("control", "")))
            continue
        if device == "keyboard" and action == "key_up":
            held_keys.discard(str(event.get("control", "")))
            continue
        if device == "mouse" and action == "mouse_down":
            held_buttons.add(str(event.get("control", "")))
            continue
        if device == "mouse" and action == "mouse_up":
            held_buttons.discard(str(event.get("control", "")))
            continue
        if device != "mouse" or action != "mouse_move":
            # Keyboard/wheel events are independent concurrent evidence.  They do
            # not tear an otherwise continuous pointer trajectory into fragments.
            continue

        signature = (
            str(event.get("coordinate_space", "")),
            tuple(sorted(button for button in held_buttons if button)),
        )
        boundary_reason = ""
        if current and previous_move is not None:
            gap = int(event["offset_ms"]) - int(previous_move["offset_ms"])
            if gap > int(max_gap_ms):
                boundary_reason = f"idle_gap_gt_{int(max_gap_ms)}ms"
            elif current_signature is not None and signature[0] != current_signature[0]:
                boundary_reason = "coordinate_space_changed"
            elif current_signature is not None and signature[1] != current_signature[1]:
                boundary_reason = "held_mouse_button_state_changed"
        if boundary_reason:
            flush(boundary_reason)
            pending_start_reason = boundary_reason
        if not current:
            current_start_reason = pending_start_reason
            current_signature = signature
        keyboard_state_by_move_sequence[int(event["sequence"])] = tuple(sorted(key for key in held_keys if key))
        current.append(event)
        previous_move = event
        pending_start_reason = "continued"

    flush("last_mouse_move")
    return strokes


def _leaf_delta_paths(left: Any, right: Any, *, prefix: str = "", limit: int = MAX_SCENE_DELTA_PATHS) -> list[str]:
    result: list[str] = []

    def visit(a: Any, b: Any, path: str) -> None:
        if len(result) >= limit:
            return
        if isinstance(a, Mapping) and isinstance(b, Mapping):
            keys = sorted(set(a) | set(b), key=str)
            for key in keys:
                child = f"{path}.{key}" if path else str(key)
                if key not in a or key not in b:
                    result.append(child)
                    if len(result) >= limit:
                        return
                else:
                    visit(a[key], b[key], child)
            return
        if isinstance(a, list) and isinstance(b, list):
            if a != b:
                result.append(path or "$")
            return
        if a != b:
            result.append(path or "$")

    visit(left, right, prefix)
    return result[:limit]


def _scene_delta_markers(anchors: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    for i in range(len(anchors) - 1):
        before = anchors[i]
        after = anchors[i + 1]
        changed_paths = _leaf_delta_paths(before.get("scene_state", {}), after.get("scene_state", {}))
        markers.append({
            "from_anchor_sequence": int(before["sequence"]),
            "to_anchor_sequence": int(after["sequence"]),
            "from_offset_ms": int(before["offset_ms"]),
            "to_offset_ms": int(after["offset_ms"]),
            "exact_hash_changed": str(before.get("scene_state_hash", "")) != str(after.get("scene_state_hash", "")),
            "changed_leaf_paths": changed_paths,
            "changed_leaf_path_count_capped": len(changed_paths),
            "delta_semantics_inferred": False,
        })
    return markers


def _build_atoms(events: list[Mapping[str, Any]], *, mouse_stroke_gap_ms: int) -> list[dict[str, Any]]:
    keyboard_pairs, keyboard_unmatched = _pair_lifecycles(
        events, device="keyboard", down_action="key_down", up_action="key_up"
    )
    mouse_pairs, mouse_unmatched = _pair_lifecycles(
        events, device="mouse", down_action="mouse_down", up_action="mouse_up"
    )
    raw_strokes = _mouse_move_strokes(events, max_gap_ms=mouse_stroke_gap_ms)
    strokes, _reference_scale, _micro_threshold = _classify_motion_strokes(raw_strokes)
    wheel_gap = _adaptive_wheel_burst_gap_ms(events)
    wheel_gestures = _mouse_wheel_gestures(events, max_gap_ms=wheel_gap)
    atoms: list[dict[str, Any]] = []
    covered: set[int] = set()

    for pair in keyboard_pairs:
        seqs = [pair["down_sequence"], pair["up_sequence"]]
        covered.update(seqs)
        atoms.append({
            "atom_kind": "keyboard_press",
            "control": pair["control"],
            "event_sequences": seqs,
            "start_sequence": min(seqs),
            "end_sequence": max(seqs),
            "start_offset_ms": pair["start_offset_ms"],
            "end_offset_ms": pair["end_offset_ms"],
            "boundary_integrity": "paired",
            "interaction_candidate_eligible": True,
            "residual_reason": "",
        })

    for pair in mouse_pairs:
        seqs = [pair["down_sequence"], pair["up_sequence"]]
        covered.update(seqs)
        atoms.append({
            "atom_kind": "mouse_button_click",
            "control": pair["control"],
            "event_sequences": seqs,
            "start_sequence": min(seqs),
            "end_sequence": max(seqs),
            "start_offset_ms": pair["start_offset_ms"],
            "end_offset_ms": pair["end_offset_ms"],
            "boundary_integrity": "paired",
            "interaction_candidate_eligible": True,
            "residual_reason": "",
        })

    for stroke in strokes:
        seqs = list(stroke["event_sequences"])
        covered.update(seqs)
        atoms.append({
            "atom_kind": "mouse_motion_stroke",
            "control": "",
            "event_sequences": seqs,
            "start_sequence": stroke["start_sequence"],
            "end_sequence": stroke["end_sequence"],
            "start_offset_ms": stroke["start_offset_ms"],
            "end_offset_ms": stroke["end_offset_ms"],
            "boundary_integrity": "derived_motion_stroke",
            "interaction_candidate_eligible": bool(stroke["interaction_candidate_eligible"]),
            "residual_reason": str(stroke["residual_reason"]),
            "motion_evidence_class": str(stroke["motion_evidence_class"]),
            "episode_motion_reference_scale_px": stroke["episode_motion_reference_scale_px"],
            "episode_micro_motion_threshold_px": stroke["episode_micro_motion_threshold_px"],
            "micro_motion_threshold_is_episode_relative": True,
            "mouse_move_event_count": stroke["event_count"],
            "path_distance_px": stroke["path_distance_px"],
            "coordinate_spaces": list(stroke["coordinate_spaces"]),
            "held_mouse_buttons": list(stroke["held_mouse_buttons"]),
            "concurrent_keyboard_event_sequences": list(stroke["concurrent_keyboard_event_sequences"]),
            "concurrent_keyboard_controls": list(stroke["concurrent_keyboard_controls"]),
            "concurrent_keyboard_held_controls": list(stroke["concurrent_keyboard_held_controls"]),
            "start_boundary_reason": str(stroke["start_boundary_reason"]),
            "end_boundary_reason": str(stroke["end_boundary_reason"]),
            "motion_trace": deepcopy(stroke["motion_trace"]),
        })

    for gesture in wheel_gestures:
        seqs = list(gesture["event_sequences"])
        covered.update(seqs)
        atoms.append({
            "atom_kind": "mouse_wheel_gesture",
            "control": "wheel",
            "event_sequences": seqs,
            "start_sequence": gesture["start_sequence"],
            "end_sequence": gesture["end_sequence"],
            "start_offset_ms": gesture["start_offset_ms"],
            "end_offset_ms": gesture["end_offset_ms"],
            "boundary_integrity": "derived_wheel_burst",
            "interaction_candidate_eligible": True,
            "residual_reason": "",
            "wheel_event_count": gesture["event_count"],
            "wheel_total_delta": gesture["total_delta"],
            "wheel_delta_values": list(gesture["delta_values"]),
            "wheel_direction": gesture["direction"],
            "coordinate_space": gesture["coordinate_space"],
            "start_boundary_reason": gesture["start_boundary_reason"],
            "end_boundary_reason": gesture["end_boundary_reason"],
            "raw_wheel_evidence_preserved": True,
            "wheel_semantics_inferred": False,
        })

    unmatched = set(keyboard_unmatched + mouse_unmatched)
    for event in events:
        sequence = int(event["sequence"])
        if sequence in covered:
            continue
        integrity = "unpaired" if sequence in unmatched else "single_event"
        atoms.append({
            "atom_kind": "unpaired_input_event" if integrity == "unpaired" else "residual_input_event",
            "control": str(event.get("control", "")),
            "event_sequences": [sequence],
            "start_sequence": sequence,
            "end_sequence": sequence,
            "start_offset_ms": int(event["offset_ms"]),
            "end_offset_ms": int(event["offset_ms"]),
            "boundary_integrity": integrity,
            "interaction_candidate_eligible": False,
            "residual_reason": "incomplete_input_lifecycle" if integrity == "unpaired" else "unsupported_single_event_evidence",
        })

    atoms.sort(key=lambda x: (int(x["start_offset_ms"]), int(x["start_sequence"]), str(x["atom_kind"])))
    return atoms


def _activity_atom_diagnostics(
    events: list[Mapping[str, Any]], atoms: list[Mapping[str, Any]]
) -> dict[str, Any]:
    kind_counts: dict[str, int] = {}
    integrity_counts: dict[str, int] = {}
    eligibility_counts = {"eligible": 0, "residual": 0}
    residual_reason_counts: dict[str, int] = {}
    motion_class_counts: dict[str, int] = {}
    for atom in atoms:
        kind = str(atom.get("atom_kind", ""))
        integrity = str(atom.get("boundary_integrity", ""))
        kind_counts[kind] = kind_counts.get(kind, 0) + 1
        integrity_counts[integrity] = integrity_counts.get(integrity, 0) + 1
        if atom.get("interaction_candidate_eligible") is True:
            eligibility_counts["eligible"] += 1
        else:
            eligibility_counts["residual"] += 1
            reason = str(atom.get("residual_reason", "") or "unspecified_residual")
            residual_reason_counts[reason] = residual_reason_counts.get(reason, 0) + 1
        if kind == "mouse_motion_stroke":
            motion_class = str(atom.get("motion_evidence_class", ""))
            if motion_class:
                motion_class_counts[motion_class] = motion_class_counts.get(motion_class, 0) + 1

    event_by_sequence = {int(event["sequence"]): event for event in events}
    residual: list[dict[str, Any]] = []
    residual_atom_records: list[dict[str, Any]] = []
    for atom in atoms:
        if atom.get("interaction_candidate_eligible") is True:
            continue
        sequences = [int(x) for x in atom.get("event_sequences", [])]
        residual_atom_records.append({
            "atom_kind": str(atom.get("atom_kind", "")),
            "event_sequences": sequences,
            "start_offset_ms": int(atom.get("start_offset_ms", 0)),
            "end_offset_ms": int(atom.get("end_offset_ms", 0)),
            "boundary_integrity": str(atom.get("boundary_integrity", "")),
            "residual_reason": str(atom.get("residual_reason", "")),
            "motion_evidence_class": str(atom.get("motion_evidence_class", "")),
            "raw_evidence_preserved": True,
            "interaction_candidate_eligible": False,
        })
        for sequence in sequences:
            event = event_by_sequence.get(sequence)
            if event is None:
                continue
            residual.append({
                "sequence": sequence,
                "offset_ms": int(event["offset_ms"]),
                "device": str(event.get("device", "")),
                "action": str(event.get("action", "")),
                "control": str(event.get("control", "")),
                "boundary_integrity": str(atom.get("boundary_integrity", "")),
                "residual_reason": str(atom.get("residual_reason", "")),
                "motion_evidence_class": str(atom.get("motion_evidence_class", "")),
            })
    residual.sort(key=lambda item: item["sequence"])

    stroke_boundary_reason_counts: dict[str, int] = {}
    for atom in atoms:
        if atom.get("atom_kind") != "mouse_motion_stroke":
            continue
        for key in ("start_boundary_reason", "end_boundary_reason"):
            reason = str(atom.get(key, ""))
            if reason:
                stroke_boundary_reason_counts[reason] = stroke_boundary_reason_counts.get(reason, 0) + 1

    wheel_boundary_reason_counts: dict[str, int] = {}
    for atom in atoms:
        if atom.get("atom_kind") != "mouse_wheel_gesture":
            continue
        for key in ("start_boundary_reason", "end_boundary_reason"):
            reason = str(atom.get(key, ""))
            if reason:
                wheel_boundary_reason_counts[reason] = wheel_boundary_reason_counts.get(reason, 0) + 1

    return {
        "atom_kind_counts": kind_counts,
        "boundary_integrity_counts": integrity_counts,
        "candidate_eligibility_counts": eligibility_counts,
        "motion_evidence_class_counts": motion_class_counts,
        "residual_reason_counts": residual_reason_counts,
        "residual_atom_count": len(residual_atom_records),
        "residual_atoms": residual_atom_records,
        "residual_event_count": len(residual),
        "residual_events": residual,
        "mouse_stroke_boundary_reason_counts": stroke_boundary_reason_counts,
        "wheel_gesture_boundary_reason_counts": wheel_boundary_reason_counts,
        "diagnostics_are_evidence_only": True,
        "residual_evidence_is_not_interaction_candidate": True,
        "capability_semantics_inferred": False,
    }


def _scene_context_for_range(
    anchors: list[Mapping[str, Any]], *, start_offset_ms: int, end_offset_ms: int
) -> dict[str, Any]:
    inside = [int(x["sequence"]) for x in anchors if start_offset_ms <= int(x["offset_ms"]) <= end_offset_ms]
    preceding = [x for x in anchors if int(x["offset_ms"]) <= start_offset_ms]
    following = [x for x in anchors if int(x["offset_ms"]) >= end_offset_ms]
    preceding_seq = int(preceding[-1]["sequence"]) if preceding else int(anchors[0]["sequence"])
    following_seq = int(following[0]["sequence"]) if following else int(anchors[-1]["sequence"])
    refs = list(dict.fromkeys([preceding_seq, *inside, following_seq]))
    before_anchor = anchors[preceding_seq]
    after_anchor = anchors[following_seq]
    changed_paths = _leaf_delta_paths(before_anchor.get("scene_state", {}), after_anchor.get("scene_state", {}))
    return {
        "anchor_sequences": refs,
        "preceding_anchor_sequence": preceding_seq,
        "following_anchor_sequence": following_seq,
        "exact_hash_changed_across_bracket": str(before_anchor.get("scene_state_hash", "")) != str(after_anchor.get("scene_state_hash", "")),
        "changed_leaf_paths_across_bracket": changed_paths,
        "scene_delta_semantics_inferred": False,
    }


def _candidate(
    *,
    episode: Mapping[str, Any],
    candidate_kind: str,
    atom_kinds: list[str],
    event_sequences: list[int],
    start_offset_ms: int,
    end_offset_ms: int,
    boundary_reasons: list[str],
    anchors: list[Mapping[str, Any]],
    low_level_summary: Mapping[str, Any],
) -> dict[str, Any]:
    if not event_sequences:
        raise HumanDemonstrationSegmentationError("HD3_SEGMENT_EVENT_PROVENANCE_REQUIRED")
    sequences = sorted(set(int(x) for x in event_sequences))
    scene_context = _scene_context_for_range(anchors, start_offset_ms=start_offset_ms, end_offset_ms=end_offset_ms)
    identity_payload = {
        "source_episode_content_hash": str(episode["content_hash"]),
        "candidate_kind": candidate_kind,
        "event_sequences": sequences,
        "start_offset_ms": int(start_offset_ms),
        "end_offset_ms": int(end_offset_ms),
        "boundary_reasons": list(boundary_reasons),
        "anchor_sequences": list(scene_context["anchor_sequences"]),
        "contract": HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_CONTRACT,
    }
    digest = _sha256(identity_payload)[7:]
    return {
        "schema": HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_CONTRACT,
        "segment_candidate_id": f"hd3.segment.{digest[:24]}",
        "source_episode_id": str(episode["episode_id"]),
        "source_episode_content_hash": str(episode["content_hash"]),
        "candidate_kind": candidate_kind,
        "atom_kinds": list(dict.fromkeys(atom_kinds)),
        "start_offset_ms": int(start_offset_ms),
        "end_offset_ms": int(end_offset_ms),
        "duration_ms": max(0, int(end_offset_ms) - int(start_offset_ms)),
        "raw_event_sequence_start": min(sequences),
        "raw_event_sequence_end": max(sequences),
        "raw_event_sequences": sequences,
        "raw_event_count": len(sequences),
        "scene_context": scene_context,
        "boundary_reasons": list(boundary_reasons),
        "low_level_input_summary": deepcopy(dict(low_level_summary)),
        "derived_projection_only": True,
        "overlap_with_other_candidates_allowed": True,
        "segment_is_capability_truth": False,
        "capability_semantics_inferred": False,
        "capability_induction_performed": False,
        "promotion_performed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_dispatched": False,
    }


def build_human_demonstration_empirical_profile(episode: Mapping[str, Any]) -> dict[str, Any]:
    data = validate_human_demonstration_episode(episode)
    events = data["input_events"]
    anchors = data["scene_anchors"]
    input_gaps = [int(events[i + 1]["offset_ms"]) - int(events[i]["offset_ms"]) for i in range(len(events) - 1)]
    anchor_gaps = [int(anchors[i + 1]["offset_ms"]) - int(anchors[i]["offset_ms"]) for i in range(len(anchors) - 1)]
    keyboard_pairs, keyboard_unmatched = _pair_lifecycles(events, device="keyboard", down_action="key_down", up_action="key_up")
    mouse_pairs, mouse_unmatched = _pair_lifecycles(events, device="mouse", down_action="mouse_down", up_action="mouse_up")
    stroke_gap = _adaptive_mouse_stroke_gap_ms(events)
    raw_strokes = _mouse_move_strokes(events, max_gap_ms=stroke_gap)
    strokes, motion_reference_scale, micro_motion_threshold = _classify_motion_strokes(raw_strokes)
    wheel_gap = _adaptive_wheel_burst_gap_ms(events)
    wheel_gestures = _mouse_wheel_gestures(events, max_gap_ms=wheel_gap)
    atoms = _build_atoms(events, mouse_stroke_gap_ms=stroke_gap)
    atom_diagnostics = _activity_atom_diagnostics(events, atoms)
    eligible_atoms = [atom for atom in atoms if atom.get("interaction_candidate_eligible") is True]
    idle_gap = _adaptive_activity_idle_gap_ms(eligible_atoms)
    atom_gaps: list[dict[str, int]] = []
    previous = eligible_atoms[0] if eligible_atoms else None
    for atom in eligible_atoms[1:]:
        if previous is not None:
            gap = max(0, int(atom["start_offset_ms"]) - int(previous["end_offset_ms"]))
            if gap >= idle_gap:
                atom_gaps.append({
                    "after_sequence": int(previous["end_sequence"]),
                    "before_sequence": int(atom["start_sequence"]),
                    "gap_ms": gap,
                })
        previous = atom

    action_counts: dict[str, int] = {}
    device_counts: dict[str, int] = {}
    for event in events:
        action = str(event["action"])
        device = str(event["device"])
        action_counts[action] = action_counts.get(action, 0) + 1
        device_counts[device] = device_counts.get(device, 0) + 1

    return {
        "schema": HUMAN_DEMONSTRATION_EMPIRICAL_PROFILE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SEGMENTATION_CONTRACT,
        "episode_id": str(data["episode_id"]),
        "episode_content_hash": str(data["content_hash"]),
        "duration_ms": int(data["duration_ms"]),
        "input_event_count": len(events),
        "device_counts": device_counts,
        "action_counts": action_counts,
        "input_gap_stats": _gap_stats(input_gaps),
        "keyboard_lifecycles": keyboard_pairs,
        "keyboard_unmatched_sequences": keyboard_unmatched,
        "mouse_button_lifecycles": mouse_pairs,
        "mouse_button_unmatched_sequences": mouse_unmatched,
        "mouse_move": {
            "event_count": sum(1 for x in events if x.get("device") == "mouse" and x.get("action") == "mouse_move"),
            "adaptive_stroke_gap_ms": stroke_gap,
            "stroke_count": len(strokes),
            "candidate_eligible_stroke_count": sum(1 for stroke in strokes if stroke.get("interaction_candidate_eligible") is True),
            "residual_stroke_count": sum(1 for stroke in strokes if stroke.get("interaction_candidate_eligible") is not True),
            "episode_motion_reference_scale_px": round(motion_reference_scale, 3),
            "episode_micro_motion_threshold_px": round(micro_motion_threshold, 3),
            "micro_motion_threshold_is_episode_relative": True,
            "strokes": strokes,
        },
        "mouse_wheel": {
            "event_count": sum(1 for x in events if x.get("device") == "mouse" and x.get("action") == "mouse_wheel"),
            "adaptive_burst_gap_ms": wheel_gap,
            "gesture_count": len(wheel_gestures),
            "gestures": wheel_gestures,
            "raw_wheel_evidence_preserved": True,
            "wheel_semantics_inferred": False,
        },
        "scene_anchor_count": len(anchors),
        "scene_anchor_gap_stats": _gap_stats(anchor_gaps),
        "scene_delta_markers": _scene_delta_markers(anchors),
        "activity_atom_count": len(atoms),
        "interaction_candidate_eligible_atom_count": len(eligible_atoms),
        "residual_atom_count": len(atoms) - len(eligible_atoms),
        "activity_atom_diagnostics": atom_diagnostics,
        "adaptive_activity_idle_gap_ms": idle_gap,
        "natural_idle_gap_markers": atom_gaps[:MAX_IDLE_GAP_MARKERS],
        "raw_input_is_capability_truth": False,
        "scene_delta_semantics_inferred": False,
        "segmentation_is_derived_projection": True,
        "capability_induction_performed": False,
    }


def project_human_demonstration_segments(episode: Mapping[str, Any]) -> dict[str, Any]:
    """Return deterministic overlapping SegmentCandidates over one immutable HD1 episode."""

    data = validate_human_demonstration_episode(episode)
    events = data["input_events"]
    anchors = data["scene_anchors"]
    profile = build_human_demonstration_empirical_profile(data)
    mouse_gap = int(profile["mouse_move"]["adaptive_stroke_gap_ms"])
    atoms = _build_atoms(events, mouse_stroke_gap_ms=mouse_gap)
    eligible_atoms = [atom for atom in atoms if atom.get("interaction_candidate_eligible") is True]
    residual_atoms = [atom for atom in atoms if atom.get("interaction_candidate_eligible") is not True]
    idle_gap = int(profile["adaptive_activity_idle_gap_ms"])

    candidates: list[dict[str, Any]] = []
    for atom in eligible_atoms:
        summary = {
            "atom_kind": atom["atom_kind"],
            "control": atom.get("control", ""),
            "boundary_integrity": atom.get("boundary_integrity", ""),
        }
        for key in (
            "mouse_move_event_count", "path_distance_px", "coordinate_spaces",
            "held_mouse_buttons", "concurrent_keyboard_event_sequences",
            "concurrent_keyboard_controls", "concurrent_keyboard_held_controls", "start_boundary_reason",
            "end_boundary_reason", "motion_trace", "motion_evidence_class",
            "episode_motion_reference_scale_px", "episode_micro_motion_threshold_px",
            "micro_motion_threshold_is_episode_relative", "wheel_event_count", "wheel_total_delta",
            "wheel_delta_values", "wheel_direction", "coordinate_space",
            "raw_wheel_evidence_preserved", "wheel_semantics_inferred",
        ):
            if key in atom:
                summary[key] = deepcopy(atom[key])
        candidates.append(_candidate(
            episode=data,
            candidate_kind="interaction_atom",
            atom_kinds=[str(atom["atom_kind"])],
            event_sequences=list(atom["event_sequences"]),
            start_offset_ms=int(atom["start_offset_ms"]),
            end_offset_ms=int(atom["end_offset_ms"]),
            boundary_reasons=[str(atom.get("boundary_integrity", "derived"))],
            anchors=anchors,
            low_level_summary=summary,
        ))

    # A second, wider candidate layer uses empirically derived idle gaps between
    # low-level atoms.  It intentionally coexists with atomic candidates rather
    # than declaring a unique semantic partition.
    windows: list[list[Mapping[str, Any]]] = []
    current: list[Mapping[str, Any]] = []
    previous_end = 0
    for atom in eligible_atoms:
        start = int(atom["start_offset_ms"])
        if current and start - previous_end >= idle_gap:
            windows.append(current)
            current = []
        current.append(atom)
        previous_end = max(previous_end, int(atom["end_offset_ms"]))
    if current:
        windows.append(current)

    if len(eligible_atoms) > 1:
        for window in windows:
            member_sequences = sorted({int(seq) for atom in window for seq in atom["event_sequences"]})
            candidates.append(_candidate(
                episode=data,
                candidate_kind="activity_window",
                atom_kinds=[str(atom["atom_kind"]) for atom in window],
                event_sequences=member_sequences,
                start_offset_ms=min(int(atom["start_offset_ms"]) for atom in window),
                end_offset_ms=max(int(atom["end_offset_ms"]) for atom in window),
                boundary_reasons=[f"empirical_idle_gap_threshold_ms={idle_gap}", "overlapping_projection_not_partition_truth"],
                anchors=anchors,
                low_level_summary={
                    "atom_count": len(window),
                    "member_atom_kinds": [str(atom["atom_kind"]) for atom in window],
                },
            ))

    residual_evidence = []
    for atom in residual_atoms:
        start_offset = int(atom.get("start_offset_ms", 0))
        end_offset = int(atom.get("end_offset_ms", 0))
        residual_evidence.append({
            "source_episode_id": str(data["episode_id"]),
            "source_episode_content_hash": str(data["content_hash"]),
            "atom_kind": str(atom.get("atom_kind", "")),
            "raw_event_sequences": [int(x) for x in atom.get("event_sequences", [])],
            "start_offset_ms": start_offset,
            "end_offset_ms": end_offset,
            "scene_context": _scene_context_for_range(
                anchors, start_offset_ms=start_offset, end_offset_ms=end_offset
            ),
            "boundary_integrity": str(atom.get("boundary_integrity", "")),
            "residual_reason": str(atom.get("residual_reason", "")),
            "motion_evidence_class": str(atom.get("motion_evidence_class", "")),
            "derived_projection_only": True,
            "raw_evidence_preserved": True,
            "interaction_candidate_eligible": False,
            "segment_is_capability_truth": False,
            "capability_semantics_inferred": False,
        })
    residual_evidence.sort(key=lambda x: (
        int(x["start_offset_ms"]),
        int(x["raw_event_sequences"][0]) if x["raw_event_sequences"] else -1,
        str(x["atom_kind"]),
    ))

    # Determinism is made explicit and independent of dictionary insertion order.
    candidates.sort(key=lambda x: (
        int(x["start_offset_ms"]),
        int(x["end_offset_ms"]),
        str(x["candidate_kind"]),
        str(x["segment_candidate_id"]),
    ))
    projection_semantics = {
        "source_episode_id": str(data["episode_id"]),
        "source_episode_content_hash": str(data["content_hash"]),
        "empirical_profile": profile,
        "segment_candidates": candidates,
        "candidate_count": len(candidates),
        "residual_evidence": residual_evidence,
        "residual_evidence_count": len(residual_evidence),
        "residual_evidence_preserved": True,
        "raw_event_provenance_coverage_complete": True,
        "candidate_kinds": sorted(set(str(x["candidate_kind"]) for x in candidates)),
        "overlapping_candidates_allowed": True,
        "unique_partition_claimed": False,
        "one_episode_one_capability_assumed": False,
        "raw_input_is_capability_truth": False,
        "segment_is_capability_truth": False,
        "capability_semantics_inferred": False,
        "capability_induction_performed": False,
        "promotion_performed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_dispatched": False,
    }
    projection_hash = _sha256({
        "schema": HUMAN_DEMONSTRATION_SEGMENTATION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SEGMENTATION_CONTRACT,
        **projection_semantics,
    })
    return {
        "schema": HUMAN_DEMONSTRATION_SEGMENTATION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SEGMENTATION_CONTRACT,
        **projection_semantics,
        "projection_hash": projection_hash,
    }


def validate_human_demonstration_segmentation_projection(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationSegmentationError("HD3_SEGMENTATION_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_SEGMENTATION_SCHEMA:
        raise HumanDemonstrationSegmentationError("HD3_SEGMENTATION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_SEGMENTATION_CONTRACT:
        raise HumanDemonstrationSegmentationError("HD3_SEGMENTATION_CONTRACT_UNSUPPORTED")
    if data.get("overlapping_candidates_allowed") is not True or data.get("unique_partition_claimed") is not False:
        raise HumanDemonstrationSegmentationError("HD3_SEGMENTATION_PARTITION_AUTHORITY_INVALID")
    if data.get("residual_evidence_preserved") is not True or data.get("raw_event_provenance_coverage_complete") is not True:
        raise HumanDemonstrationSegmentationError("HD3_SEGMENTATION_EVIDENCE_COVERAGE_FENCE_INVALID")
    false_fields = (
        "one_episode_one_capability_assumed",
        "raw_input_is_capability_truth",
        "segment_is_capability_truth",
        "capability_semantics_inferred",
        "capability_induction_performed",
        "promotion_performed",
        "registry_mutated",
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_owned",
        "input_dispatched",
    )
    if any(data.get(key) is not False for key in false_fields):
        raise HumanDemonstrationSegmentationError("HD3_SEGMENTATION_AUTHORITY_FENCE_VIOLATION")
    candidates = data.get("segment_candidates")
    if not isinstance(candidates, list) or not candidates:
        raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATES_REQUIRED")
    residual_evidence = data.get("residual_evidence")
    if not isinstance(residual_evidence, list):
        raise HumanDemonstrationSegmentationError("HD3_RESIDUAL_EVIDENCE_LIST_REQUIRED")
    if int(data.get("residual_evidence_count", -1)) != len(residual_evidence):
        raise HumanDemonstrationSegmentationError("HD3_RESIDUAL_EVIDENCE_COUNT_MISMATCH")
    for residual in residual_evidence:
        if not isinstance(residual, Mapping):
            raise HumanDemonstrationSegmentationError("HD3_RESIDUAL_EVIDENCE_OBJECT_REQUIRED")
        sequences = residual.get("raw_event_sequences")
        if not isinstance(sequences, list) or not sequences or sequences != sorted(set(int(x) for x in sequences)):
            raise HumanDemonstrationSegmentationError("HD3_RESIDUAL_EVENT_PROVENANCE_INVALID")
        if residual.get("raw_evidence_preserved") is not True or residual.get("interaction_candidate_eligible") is not False:
            raise HumanDemonstrationSegmentationError("HD3_RESIDUAL_EVIDENCE_AUTHORITY_INVALID")
        if residual.get("segment_is_capability_truth") is not False or residual.get("capability_semantics_inferred") is not False:
            raise HumanDemonstrationSegmentationError("HD3_RESIDUAL_CAPABILITY_AUTHORITY_VIOLATION")
        scene_context = residual.get("scene_context")
        if not isinstance(scene_context, Mapping) or not isinstance(scene_context.get("anchor_sequences"), list):
            raise HumanDemonstrationSegmentationError("HD3_RESIDUAL_SCENE_PROVENANCE_REQUIRED")
    episode_hash = str(data.get("source_episode_content_hash", ""))
    episode_id = str(data.get("source_episode_id", ""))
    for residual in residual_evidence:
        if str(residual.get("source_episode_id", "")) != episode_id or str(residual.get("source_episode_content_hash", "")) != episode_hash:
            raise HumanDemonstrationSegmentationError("HD3_RESIDUAL_EPISODE_PROVENANCE_MISMATCH")
    ids: set[str] = set()
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_OBJECT_REQUIRED")
        if candidate.get("schema") != HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_SCHEMA:
            raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_SCHEMA_UNSUPPORTED")
        if candidate.get("contract") != HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_CONTRACT:
            raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_CONTRACT_UNSUPPORTED")
        candidate_id = str(candidate.get("segment_candidate_id", ""))
        if not candidate_id or candidate_id in ids:
            raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_ID_INVALID")
        ids.add(candidate_id)
        if str(candidate.get("source_episode_id", "")) != episode_id or str(candidate.get("source_episode_content_hash", "")) != episode_hash:
            raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_EPISODE_PROVENANCE_MISMATCH")
        sequences = candidate.get("raw_event_sequences")
        if not isinstance(sequences, list) or not sequences or sequences != sorted(set(int(x) for x in sequences)):
            raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_EVENT_PROVENANCE_INVALID")
        scene_context = candidate.get("scene_context")
        if not isinstance(scene_context, Mapping) or not isinstance(scene_context.get("anchor_sequences"), list):
            raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_SCENE_PROVENANCE_REQUIRED")
        if candidate.get("segment_is_capability_truth") is not False or candidate.get("capability_semantics_inferred") is not False:
            raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_CAPABILITY_AUTHORITY_VIOLATION")

    if int(data.get("candidate_count", -1)) != len(candidates):
        raise HumanDemonstrationSegmentationError("HD3_SEGMENT_CANDIDATE_COUNT_MISMATCH")
    profile = data.get("empirical_profile")
    if not isinstance(profile, Mapping):
        raise HumanDemonstrationSegmentationError("HD3_EMPIRICAL_PROFILE_REQUIRED")
    input_event_count = int(profile.get("input_event_count", -1))
    if input_event_count < 1:
        raise HumanDemonstrationSegmentationError("HD3_EMPIRICAL_INPUT_EVENT_COUNT_INVALID")
    interaction_sequences = {
        int(sequence)
        for candidate in candidates
        if candidate.get("candidate_kind") == "interaction_atom"
        for sequence in candidate.get("raw_event_sequences", [])
    }
    residual_sequences = {
        int(sequence)
        for residual in residual_evidence
        for sequence in residual.get("raw_event_sequences", [])
    }
    if interaction_sequences & residual_sequences:
        raise HumanDemonstrationSegmentationError("HD3_ELIGIBLE_RESIDUAL_EVENT_OVERLAP")
    if interaction_sequences | residual_sequences != set(range(input_event_count)):
        raise HumanDemonstrationSegmentationError("HD3_RAW_EVENT_PROVENANCE_COVERAGE_INCOMPLETE")

    observed_hash = str(data.get("projection_hash", ""))
    semantic = deepcopy(data)
    semantic.pop("projection_hash", None)
    if observed_hash != _sha256(semantic):
        raise HumanDemonstrationSegmentationError("HD3_SEGMENTATION_PROJECTION_HASH_MISMATCH")
    return data


__all__ = [
    "DEFAULT_ACTIVITY_IDLE_MAX_GAP_MS",
    "DEFAULT_ACTIVITY_IDLE_MIN_GAP_MS",
    "DEFAULT_MOUSE_STROKE_MAX_GAP_MS",
    "DEFAULT_MOUSE_STROKE_MIN_GAP_MS",
    "DEFAULT_WHEEL_BURST_MAX_GAP_MS",
    "DEFAULT_WHEEL_BURST_MIN_GAP_MS",
    "MOTION_MICRO_REFERENCE_PERCENTILE",
    "MOTION_MICRO_REFERENCE_RATIO",
    "HUMAN_DEMONSTRATION_EMPIRICAL_PROFILE_SCHEMA",
    "HUMAN_DEMONSTRATION_SEGMENTATION_CONTRACT",
    "HUMAN_DEMONSTRATION_SEGMENTATION_SCHEMA",
    "HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_CONTRACT",
    "HUMAN_DEMONSTRATION_SEGMENT_CANDIDATE_SCHEMA",
    "HumanDemonstrationSegmentationError",
    "build_human_demonstration_empirical_profile",
    "project_human_demonstration_segments",
    "validate_human_demonstration_segmentation_projection",
]
