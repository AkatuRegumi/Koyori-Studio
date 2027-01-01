from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Iterable, Mapping

TEMPORAL_SCENE_STATE_PROFILE_SCHEMA = "temporal_scene_state_profile_v0_1"
TEMPORAL_SCENE_STATE_SCHEMA = "temporal_scene_state_projection_v0_1"
TEMPORAL_SCENE_STATE_CONTRACT = (
    "accepted_resolved_evidence_temporal_identity_continuity_age_loss_replacement_v0_1"
)

CONTINUITY_NEW = "new"
CONTINUITY_CONTINUED = "continued"
CONTINUITY_TEMPORARILY_LOST = "temporarily_lost"
CONTINUITY_LOST = "lost"
CONTINUITY_REPLACED = "replaced"

CARDINAL_TARGET_DIRECTIONS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


def target_in_direction(position, player_position, direction: str, *, alignment: float = 1.0) -> bool:
    if player_position is None:
        return False
    vx, vy = CARDINAL_TARGET_DIRECTIONS[direction]
    dx = position["x"] - player_position["x"]
    dy = position["y"] - player_position["y"]
    ahead = dx * vx + dy * vy
    return ahead > 0 and ahead >= alignment * abs(dx * vy - dy * vx)


def directional_target_candidates(candidates, player_position, direction: str, *, position_of):
    """Prefer ±45°, then widen to ±63.4° for oblique approaches."""
    primary, oblique = [], []
    for item in candidates:
        position = position_of(item)
        if target_in_direction(position, player_position, direction):
            primary.append(item)
        elif target_in_direction(position, player_position, direction, alignment=0.5):
            oblique.append(item)
    return primary or oblique


NEAREST_TO_PLAYER = "nearest_to_player"


def nearest_target_key(position, player_position, confidence, track_id):
    return (_distance(position, player_position), -float(confidence), position["x"], position["y"], track_id)


def project_selected_role_entity(entities, role, selection=None):
    """Project Temporal's existing choice; never rank or choose another track.

    Without a Temporal selection, only the historical unique-entity case has
    a projection. A retained invisible selection cannot lend its coordinates
    to a different visible entity of the same role.
    """
    candidates = [e for e in entities if isinstance(e, Mapping) and e.get('role') == role]
    if selection is None:
        return candidates[0] if len(candidates) == 1 else None
    if not selection.get('track_id') or selection.get('visible') is not True:
        return None
    matches = [e for e in candidates if e.get('track_id') == selection['track_id']
               and e.get('entity_id') == selection.get('source_entity_id')]
    return matches[0] if len(matches) == 1 else None


def _coerce_position(value: Any) -> dict[str, float] | None:
    if not isinstance(value, Mapping) or "x" not in value or "y" not in value:
        return None
    return {"x": float(value.get("x", 0.0) or 0.0), "y": float(value.get("y", 0.0) or 0.0)}


def _distance(left: Mapping[str, float], right: Mapping[str, float]) -> float:
    return math.hypot(float(left["x"]) - float(right["x"]), float(left["y"]) - float(right["y"]))


def _source_identity_tuple(value: Mapping[str, Any] | None) -> tuple[Any, ...]:
    source = dict(value or {})
    return (
        str(source.get("materialization_id", "") or ""),
        int(source.get("source_generation", 0) or 0),
        int(source.get("backend_generation", 0) or 0),
        int(source.get("device_generation", 0) or 0),
        int(source.get("window_generation", 0) or 0),
        str(source.get("coordinate_space", "") or ""),
        json.dumps(source.get("model_bindings", []), sort_keys=True, separators=(",", ":")),
        json.dumps(source.get("structured_sources", []), sort_keys=True, separators=(",", ":")),
        json.dumps(source.get("coordinate_reference", {}), sort_keys=True, separators=(",", ":")),
    )


@dataclass(frozen=True)
class TemporalSceneStateProfile:
    enabled: bool = False
    association_distance_px: float = 48.0
    replacement_distance_px: float = 160.0
    loss_tolerance_frames: int = 2
    max_retained_age_ms: int = 750
    allow_spatial_reassociation: bool = True
    reset_on_source_identity_change: bool = True
    selection_policy: str = "sticky_confidence_continuity"
    schema_version: str = TEMPORAL_SCENE_STATE_PROFILE_SCHEMA
    identity_reacquisition: dict[str, Any] = field(default_factory=dict)
    entity_loss_tolerance_frames: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "TemporalSceneStateProfile":
        raw = dict(value or {})
        if not raw:
            return cls(enabled=False)
        schema = str(raw.get("schema_version", TEMPORAL_SCENE_STATE_PROFILE_SCHEMA) or TEMPORAL_SCENE_STATE_PROFILE_SCHEMA)
        if schema != TEMPORAL_SCENE_STATE_PROFILE_SCHEMA:
            raise ValueError(f"unsupported temporal scene profile schema: {schema}")
        selection_policy = str(raw.get("selection_policy", "sticky_confidence_continuity") or "sticky_confidence_continuity")
        if selection_policy != "sticky_confidence_continuity":
            raise ValueError(f"unsupported temporal scene selection_policy: {selection_policy}")
        for key in ("association_distance_px", "replacement_distance_px", "loss_tolerance_frames", "max_retained_age_ms"):
            if key in raw and (isinstance(raw[key], bool) or not math.isfinite(float(raw[key])) or float(raw[key]) < 0):
                raise ValueError(f"temporal scene profile requires a finite nonnegative {key}")
        association = max(0.0, float(raw.get("association_distance_px", 48.0) or 0.0))
        replacement = max(association, float(raw.get("replacement_distance_px", 160.0) or 0.0))
        if raw.get("reset_on_source_identity_change", True) is not True:
            raise ValueError("temporal scene continuity must reset on CaptureSource identity changes")
        identity = dict(raw.get('identity_reacquisition') or {})
        if identity:
            if set(identity) - {'enabled', 'minimum_similarity', 'confirmation_frames'}:
                raise ValueError('unsupported identity_reacquisition option')
            similarity = float(identity.get('minimum_similarity', .95))
            confirmations = int(identity.get('confirmation_frames', 2))
            if not math.isfinite(similarity) or not 0 < similarity <= 1 or not 2 <= confirmations <= 8:
                raise ValueError('identity reacquisition requires bounded similarity and 2..8 confirmation frames')
            identity = dict(enabled=bool(identity.get('enabled', False)),
                            minimum_similarity=similarity, confirmation_frames=confirmations)
        tolerances = dict(raw.get("entity_loss_tolerance_frames") or {})
        if any(type(value) is not int or not 0 <= value <= 120 for value in tolerances.values()):
            raise ValueError("scene entity loss tolerance requires an integer in 0..120")
        return cls(
            enabled=bool(raw.get("enabled", True)),
            association_distance_px=association,
            replacement_distance_px=replacement,
            loss_tolerance_frames=max(0, int(raw.get("loss_tolerance_frames", 2) or 0)),
            max_retained_age_ms=max(0, int(raw.get("max_retained_age_ms", 750) or 0)),
            allow_spatial_reassociation=bool(raw.get("allow_spatial_reassociation", True)),
            reset_on_source_identity_change=True,
            selection_policy=selection_policy,
            schema_version=schema,
            identity_reacquisition=identity,
            entity_loss_tolerance_frames=tolerances,
        )

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        if not self.identity_reacquisition:
            value.pop('identity_reacquisition')
        if not self.entity_loss_tolerance_frames:
            value.pop("entity_loss_tolerance_frames")
        return value


class ViewportSurvey:
    """Session-local cardinal odometry. Only measured transitions create return routes."""
    def __init__(self):
        self.origin = (0, 0)
        self.routes = {}
        self.blocked = set()
        self.tracks = {}
        self.checked = {}
        self.landmarks = {}
        self.rechecks = set()
        self.landmark_changed = False
        self.silent_recheck_done = False
        self.reidentified = 0
        self.avoided = set()
        self.generation = 0
        self.scale = {}

    def schedule_rechecks(self):
        self.landmark_changed = False
        self.silent_recheck_done = False
        self.rechecks.update(pos for pos in self.landmarks if pos != self.origin)

    def integrate(self, samples, direction):
        if len(samples) < 3:
            raise ValueError("SURVEY_ODOMETRY_UNCERTAIN")
        first, rest, last = samples[0], samples[1:], samples[-1]
        for a, b in zip(samples, samples[1:]):
            if not b["flow"] or b["flow"]["from"] != a["frame_id"]:
                raise ValueError("SURVEY_ODOMETRY_UNCERTAIN")
        if any(v["flow"]["x"] or v["flow"]["y"] for v in rest):
            raise ValueError("SURVEY_VIEW_UNSTABLE")
        if self.generation:
            if not first["flow"]:
                raise ValueError("SURVEY_ODOMETRY_UNCERTAIN")
            change = (-round(first["flow"]["x"]), -round(first["flow"]["y"]))
            old = self.origin
            if any(change):
                if not direction or sum(a*b for a,b in zip(change,direction)) != sum(map(abs,change)):
                    raise ValueError("SURVEY_UNEXPECTED_TRANSLATION")
                axis = tuple(map(abs, direction))
                if self.scale.setdefault(axis, tuple(map(abs, change))) != tuple(map(abs, change)):
                    raise ValueError("SURVEY_VARIABLE_STEP")
                self.origin = tuple(a+b for a,b in zip(old, change))
                self.routes[old, direction] = self.origin
                self.routes[self.origin, tuple(-d for d in direction)] = old
            elif direction:
                if (old, direction) in self.routes:
                    raise ValueError("SURVEY_ROUTE_CHANGED")
                self.blocked.add((old, direction))
        self.generation += 1
        # A transient screen overlay must not become a landmark at every camera position.
        initial = {(tuple(e["center"]), tuple(e["signature"])) for e in first["entities"]}
        local = {}
        for e in last["entities"]:
            if e["motion"] != "stationary":
                continue
            x,y = (v-s/2 for v,s in zip(e["center"], last["size"]))
            visible_at_start = (tuple(e["center"]), tuple(e["signature"])) in initial
            nearby = max(abs(x), abs(y)) < min(last["size"])/6
            if not nearby and not visible_at_start:
                continue
            key = (self.origin[0]+x, self.origin[1]+y, tuple(e["signature"]))
            if key not in self.tracks:
                matches = [k for k, t in self.tracks.items() if k[:2] == key[:2] and k[2][:3] == key[2][:3]
                           and visual_identity_similarity(t["appearance"], e["appearance"]) >= .95]
                if len(matches) > 1:
                    raise ValueError("SURVEY_AMBIGUOUS_IDENTITY")
                if matches:
                    key = matches[0]
            if key not in self.tracks:
                if len(self.tracks) >= 256:
                    raise ValueError("SURVEY_ENTITY_LIMIT")
                self.tracks[key] = dict(id=len(self.tracks), appearance=e["appearance"], first=self.generation, last=self.generation)
            track = self.tracks[key]
            if track["last"] < self.generation-1 or (track["last"] < self.generation and not visible_at_start):
                self.reidentified += 1
            track.update(last=self.generation, frame_id=e["frame_id"], motion=e["motion"],
                         box=e["box"], purpose="unknown", contrast=e["contrast"])
            if nearby:
                local[key] = track
        if self.origin in self.rechecks:
            self.rechecks.remove(self.origin)
            if set(local) != self.landmarks[self.origin]:
                self.landmark_changed = True
                self.blocked = {edge for edge in self.blocked if edge[0] != self.origin}
        return local

    def next_move(self, directions):
        from collections import deque
        for _ in range(2):
            queue = deque([(self.origin, None)])
            seen = {self.origin}
            while queue:
                at, first = queue.popleft()
                if at in self.rechecks:
                    return first
                # Prefer frontiers leading to uninspected stationary objects.
                def toward_candidate(d):
                    step = self.scale.get(tuple(map(abs, d)))
                    if not step:
                        return False
                    dest = tuple(p + delta * n for p, delta, n in zip(at, d, step))
                    return any(k[:2] == dest and k not in self.checked for k in self.tracks)

                for d in sorted(directions, key=toward_candidate, reverse=True):
                    edge = (at, d)
                    if edge in self.blocked:
                        self.avoided.add(edge)
                    elif edge not in self.routes:
                        return first or d
                    elif self.routes[edge] not in seen:
                        seen.add(self.routes[edge])
                        queue.append((self.routes[edge], first or d))
            if (any(v == "observed_change" for v in self.checked.values())
                    and not self.landmark_changed and not self.silent_recheck_done and self.blocked):
                self.silent_recheck_done = True
                self.blocked.clear()
                continue
            return None
        return None


def observed_visual_identity(record, frame):
    """Bounded appearance evidence from this accepted bbox and its leased RGB.

    This is an image descriptor, not an identity claim, tracker or predicted
    position. It is produced only for explicitly enabled identity reacquisition.
    """
    if record.status != 'accepted' or record.output_kind != 'entity_position' or not record.resolved_bbox:
        return None
    width, height = map(int, frame.content_size)
    if str(frame.pixel_format).lower() not in {'rgb', 'rgb8', 'rgb24'} or len(frame.payload) != width*height*3:
        return None
    box = record.resolved_bbox
    ox, oy = frame.capture_region[:2]
    x, y, w, h = (float(box[k]) for k in ('x', 'y', 'width', 'height'))
    if w <= 0 or h <= 0 or x < ox or y < oy or x+w > ox+width or y+h > oy+height:
        return None
    histogram = [0]*64
    # Central half reduces box-border/background sensitivity. The fixed sample
    # count bounds work independently of display size and actor coordinates.
    for row in range(8):
        for col in range(8):
            px = min(width-1, int(x-ox+w*(.25+(col+.5)/16)))
            py = min(height-1, int(y-oy+h*(.25+(row+.5)/16)))
            k = (py*width+px)*3
            r, g, b = frame.payload[k:k+3]
            histogram[(r//64)*16+(g//64)*4+b//64] += 1
    return dict(contract='accepted_bbox_rgb_histogram_v1', frame_id=record.frame_id,
                evidence_id=record.evidence_id, coordinate_space=record.coordinate_space,
                observer_ids=list(record.source_observer_ids), class_name=record.class_name,
                bbox=dict(box), histogram=[v/64 for v in histogram])


def visual_identity_similarity(left, right):
    if (not left or not right or left.get('contract') != 'accepted_bbox_rgb_histogram_v1'
            or right.get('contract') != left['contract']):
        return None
    return sum(math.sqrt(a*b) for a, b in zip(left['histogram'], right['histogram']))


def _extract_visual_identity(entity: Mapping[str, Any]) -> dict[str, Any] | None:
    direct = entity.get("visual_identity")
    if isinstance(direct, Mapping) and direct.get("contract") == "accepted_bbox_rgb_histogram_v1":
        return dict(direct)
    provenance = entity.get("source_provenance") or ()
    found = [
        dict(p["visual_identity"])
        for p in provenance
        if isinstance(p, Mapping)
        and isinstance(p.get("visual_identity"), Mapping)
        and p["visual_identity"].get("contract") == "accepted_bbox_rgb_histogram_v1"
    ]
    return found[0] if len(found) == 1 else None


@dataclass(frozen=True)
class TemporalEntityTrack:
    track_id: str
    role: str
    source_entity_id: str
    position: dict[str, float]
    confidence: float
    first_seen_frame_id: str
    last_seen_frame_id: str
    first_seen_ms: int
    last_seen_ms: int
    observed_frames: int = 1
    consecutive_hits: int = 1
    missing_frames: int = 0
    continuity: str = CONTINUITY_NEW
    visible: bool = True
    source_evidence_ids: tuple[str, ...] = ()
    replacement_of_track_id: str = ""
    replaced_by_track_id: str = ""
    association_key: str = ""
    source_provenance: tuple[dict[str, Any], ...] = ()
    source_event_ids: tuple[str, ...] = ()
    first_seen_observation_id: str = ""
    last_seen_observation_id: str = ""
    facing_x: int = 0
    facing_observed_at_ms: int = 0
    velocity_px_per_s: tuple[float, float] = (0.0, 0.0)
    visual_identity: dict[str, Any] | None = None

    @property
    def age_ms(self) -> int:
        return max(0, int(self.last_seen_ms) - int(self.first_seen_ms))

    def to_dict(self, *, now_ms: int | None = None) -> dict[str, Any]:
        check_ms = self.last_seen_ms if now_ms is None else int(now_ms)
        payload: dict[str, Any] = {
            "track_id": self.track_id,
            "role": self.role,
            "source_entity_id": self.source_entity_id,
            "position": dict(self.position),
            "confidence": self.confidence,
            "first_seen_frame_id": self.first_seen_frame_id,
            "last_seen_frame_id": self.last_seen_frame_id,
            "first_seen_ms": self.first_seen_ms,
            "last_seen_ms": self.last_seen_ms,
            "observed_frames": self.observed_frames,
            "consecutive_hits": self.consecutive_hits,
            "missing_frames": self.missing_frames,
            "continuity": self.continuity,
            "visible": self.visible,
            "source_evidence_ids": self.source_evidence_ids,
            "replacement_of_track_id": self.replacement_of_track_id,
            "replaced_by_track_id": self.replaced_by_track_id,
            "association_key": self.association_key,
            "source_provenance": tuple(dict(p) for p in self.source_provenance),
            "source_event_ids": self.source_event_ids,
            "first_seen_observation_id": self.first_seen_observation_id,
            "last_seen_observation_id": self.last_seen_observation_id,
            "age_ms": max(0, check_ms - int(self.first_seen_ms)),
            "time_since_seen_ms": max(0, check_ms - int(self.last_seen_ms)),
            "stable_identity": self.track_id,
        }
        if self.velocity_px_per_s != (0.0, 0.0):
            payload["velocity_px_per_s"] = {"vx": self.velocity_px_per_s[0], "vy": self.velocity_px_per_s[1]}
        if self.visual_identity is not None:
            payload["visual_identity"] = dict(self.visual_identity)
        if self.facing_x:
            payload["facing_x"] = self.facing_x
            payload["facing_observed_at_ms"] = self.facing_observed_at_ms
        return payload


@dataclass(frozen=True)
class TemporalSceneStateProjection:
    ok: bool
    frame_id: str
    observed_at_ms: int
    source_identity: dict[str, Any]
    current_entities: tuple[dict[str, Any], ...]
    tracked_entities: tuple[TemporalEntityTrack, ...]
    visible_tracks: tuple[TemporalEntityTrack, ...]
    temporarily_lost_tracks: tuple[TemporalEntityTrack, ...]
    lost_tracks: tuple[TemporalEntityTrack, ...]
    role_selections: dict[str, dict[str, Any]]
    events: tuple[dict[str, Any], ...]
    diagnostics: dict[str, Any]
    schema_version: str = TEMPORAL_SCENE_STATE_SCHEMA
    contract: str = TEMPORAL_SCENE_STATE_CONTRACT
    navigation_role: str = "target"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": self.ok,
            "frame_id": self.frame_id,
            "observed_at_ms": self.observed_at_ms,
            "source_identity": dict(self.source_identity),
            "current_entities": [dict(item) for item in self.current_entities],
            "tracked_entities": [item.to_dict(now_ms=self.observed_at_ms) for item in self.tracked_entities],
            "visible_tracks": [item.to_dict(now_ms=self.observed_at_ms) for item in self.visible_tracks],
            "temporarily_lost_tracks": [item.to_dict(now_ms=self.observed_at_ms) for item in self.temporarily_lost_tracks],
            "lost_tracks": [item.to_dict(now_ms=self.observed_at_ms) for item in self.lost_tracks],
            "role_selections": {key: dict(value) for key, value in self.role_selections.items()},
            "events": [dict(item) for item in self.events],
            "diagnostics": dict(self.diagnostics),
            "stable_target_identity_is_observation_only": True,
            "real_input": False,
            "provider_business_orchestration": False,
        }


@dataclass(frozen=True)
class TemporalSceneStatePlan:
    base_revision: int
    next_revision: int
    tracks: dict[str, TemporalEntityTrack]
    selections: dict[str, str]
    source_identity_tuple: tuple[Any, ...]
    next_track_sequence: int
    projection: TemporalSceneStateProjection
    target_selection: tuple[str, ...]


@dataclass
class TemporalSceneStateTracker:
    profile: TemporalSceneStateProfile = field(default_factory=TemporalSceneStateProfile)
    _tracks: dict[str, TemporalEntityTrack] = field(default_factory=dict, init=False)
    _selections: dict[str, str] = field(default_factory=dict, init=False)
    _source_identity_tuple: tuple[Any, ...] | None = field(default=None, init=False)
    _next_track_sequence: int = field(default=1, init=False)
    _revision: int = field(default=0, init=False)
    _last_observed_at_ms: int = field(default=-1, init=False)
    _target_selection: tuple[str, ...] = field(default=("target", "", "", "", ""), init=False)

    def _track_id(self, role: str, sequence: int, source_identity: tuple[Any, ...]) -> str:
        digest = hashlib.sha256(
            f"{source_identity!r}:{role}:{sequence}".encode("utf-8")
        ).hexdigest()[:12]
        return f"track_{digest}"

    def _new_track(
        self,
        entity: Mapping[str, Any],
        *,
        frame_id: str,
        observation_id: str = "",
        observed_at_ms: int,
        sequence: int,
        source_identity: tuple[Any, ...],
        replacement_of_track_id: str = "",
    ) -> TemporalEntityTrack:
        role = str(entity.get("role", "entity") or "entity")
        position = _coerce_position(entity.get("position"))
        if position is None:
            raise ValueError("temporal entity requires a two-dimensional position")
        evidence_ids = tuple(str(item) for item in list(entity.get("evidence_ids", []) or []) if str(item))
        return TemporalEntityTrack(
            track_id=self._track_id(role, sequence, source_identity),
            role=role,
            source_entity_id=str(entity.get("entity_id", "") or ""),
            position=position,
            confidence=max(0.0, min(1.0, float(entity.get("confidence", 0.0) or 0.0))),
            first_seen_observation_id=observation_id,
            last_seen_observation_id=observation_id,
            first_seen_frame_id=str(frame_id),
            last_seen_frame_id=str(frame_id),
            first_seen_ms=int(observed_at_ms),
            last_seen_ms=int(observed_at_ms),
            source_evidence_ids=evidence_ids[-16:],
            replacement_of_track_id=str(replacement_of_track_id or ""),
            association_key=str(entity.get("temporal_association_key", "")),
            source_provenance=tuple(dict(p) for p in entity.get("source_provenance", [])),
            source_event_ids=tuple(str(e) for e in entity.get("source_event_ids", []))[-16:],
            visual_identity=_extract_visual_identity(entity),
        )

    @staticmethod
    def _continued_track(
        track: TemporalEntityTrack,
        entity: Mapping[str, Any],
        *,
        frame_id: str,
        observation_id: str = "",
        observed_at_ms: int,
    ) -> TemporalEntityTrack:
        position = _coerce_position(entity.get("position"))
        if position is None:
            raise ValueError("temporal entity requires a two-dimensional position")
        evidence_ids = tuple(str(item) for item in list(entity.get("evidence_ids", []) or []) if str(item))
        source_entity_id = str(entity.get("entity_id", "") or "") or track.source_entity_id
        dx = position["x"] - track.position["x"]
        dy = position["y"] - track.position["y"]
        dt_s = (int(observed_at_ms) - int(track.last_seen_ms)) / 1000.0
        if 0.005 <= dt_s <= 1.0:
            inst_vx, inst_vy = dx / dt_s, dy / dt_s
            if track.observed_frames >= 2:
                velocity_px_per_s = (
                    0.6 * inst_vx + 0.4 * track.velocity_px_per_s[0],
                    0.6 * inst_vy + 0.4 * track.velocity_px_per_s[1],
                )
            else:
                velocity_px_per_s = (inst_vx, inst_vy)
        else:
            velocity_px_per_s = track.velocity_px_per_s
        facing_observed = track.role == "player" and abs(dx) >= 1.0
        return replace(
            track,
            source_entity_id=source_entity_id,
            position=position,
            confidence=max(0.0, min(1.0, float(entity.get("confidence", 0.0) or 0.0))),
            last_seen_frame_id=str(frame_id),
            last_seen_observation_id=observation_id,
            last_seen_ms=int(observed_at_ms),
            observed_frames=track.observed_frames + 1,
            consecutive_hits=track.consecutive_hits + 1,
            missing_frames=0,
            continuity=CONTINUITY_CONTINUED,
            facing_x=(1 if dx > 0 else -1) if facing_observed else track.facing_x,
            facing_observed_at_ms=observed_at_ms if facing_observed else track.facing_observed_at_ms,
            velocity_px_per_s=velocity_px_per_s,
            visible=True,
            source_evidence_ids=(*track.source_evidence_ids, *evidence_ids)[-16:],
            replaced_by_track_id="",
            source_provenance=tuple(dict(p) for p in entity.get("source_provenance", [])),
            source_event_ids=tuple(str(e) for e in entity.get("source_event_ids", []))[-16:],
            visual_identity=_extract_visual_identity(entity) or track.visual_identity,
        )

    def plan(
        self,
        entities: Iterable[Mapping[str, Any]],
        *,
        frame_id: str,
        observation_id: str = "",
        observed_at_ms: int,
        source_identity: Mapping[str, Any] | None = None,
        target_direction: str = "",
        target_selection_scope: str = "",
        target_entity_role: str = "target",
        target_entity_id: str = "",
        entity_selector: str = "",
    ) -> TemporalSceneStatePlan:
        if not self.profile.enabled:
            raise RuntimeError("temporal scene tracker is disabled")
        incoming = [dict(item) for item in entities]
        for item in incoming:
            if _coerce_position(item.get("position")) is None:
                raise ValueError("temporal scene tracker accepts entity_position projections only")
        incoming.sort(key=lambda item: (
            str(item.get("role", "entity") or "entity"),
            str(item.get("entity_id", "") or ""),
            float(dict(item.get("position", {}) or {}).get("x", 0.0) or 0.0),
            float(dict(item.get("position", {}) or {}).get("y", 0.0) or 0.0),
        ))

        identity_tuple = _source_identity_tuple(source_identity)
        if (
            not identity_tuple[0]
            or (not (observation_id and dict(source_identity or {}).get('source_kind')=='structured'
                     and (not incoming or dict(source_identity or {}).get("structured_sources")))
                and any(value <= 0 for value in identity_tuple[1:5]))
            or not identity_tuple[5]
        ):
            raise ValueError("temporal scene tracking requires complete CaptureSource provenance")
        if int(observed_at_ms) < self._last_observed_at_ms:
            raise ValueError("temporal scene observation time must be monotonic")
        tracks = dict(self._tracks)
        selections = dict(self._selections)
        nearest = entity_selector == NEAREST_TO_PLAYER
        target_selection = (target_entity_role, target_entity_id, target_direction, target_selection_scope, entity_selector)
        explicitly_selected = bool(target_direction or target_entity_role != "target" or target_entity_id or nearest)
        if target_selection != self._target_selection:
            selections.pop(target_entity_role, None)
        next_sequence = self._next_track_sequence
        events: list[dict[str, Any]] = []
        lost_tracks: list[TemporalEntityTrack] = []
        source_reset = False

        if (
            self._source_identity_tuple is not None
            and identity_tuple != self._source_identity_tuple
            and self.profile.reset_on_source_identity_change
        ):
            source_reset = True
            for track in tracks.values():
                lost = replace(track, visible=False, continuity=CONTINUITY_LOST)
                lost_tracks.append(lost)
                events.append({
                    "event": "temporal_track_lost",
                    "reason": "source_identity_changed",
                    "track_id": track.track_id,
                    "role": track.role,
                })
            tracks = {}
            selections = {}
            events.append({
                "event": "temporal_source_identity_reset",
                "previous_source_identity": list(self._source_identity_tuple),
                "current_source_identity": list(identity_tuple),
            })

        # An expired identity cannot be revived by a matching detection. Retire
        # it before association, including after a long pause with no cycles.
        for track_id, track in list(tracks.items()):
            if int(observed_at_ms) - track.last_seen_ms > self.profile.max_retained_age_ms:
                lost_tracks.append(replace(track, visible=False, continuity=CONTINUITY_LOST))
                tracks.pop(track_id)
                events.append({"event": "temporal_track_lost", "reason": "retained_age_exceeded",
                    "track_id": track_id, "role": track.role})

        matched_track_ids: set[str] = set()
        matched_entity_indexes: set[int] = set()
        exact_far_replacements: dict[int, str] = {}
        players = [entity["position"] for entity in incoming if entity.get("role") == "player"]
        player_position = players[0] if len(players) == 1 else None
        locked_target = selections.get(target_entity_role) if explicitly_selected else None
        retained_target = tracks.get(locked_target) if locked_target else None
        def association_distance(track: TemporalEntityTrack, position: Mapping[str, float]) -> float:
            raw = _distance(track.position, position)
            if raw > self.profile.replacement_distance_px:
                return raw
            if track.observed_frames >= 2:
                dt_s = (int(observed_at_ms) - int(track.last_seen_ms)) / 1000.0
                vx, vy = track.velocity_px_per_s
                if 0.0 < dt_s <= 1.0 and (vx != 0.0 or vy != 0.0):
                    predicted = {
                        "x": track.position["x"] + vx * dt_s,
                        "y": track.position["y"] + vy * dt_s,
                    }
                    if _distance(track.position, predicted) <= self.profile.replacement_distance_px:
                        return min(raw, _distance(predicted, position))
            return raw

        min_visual_similarity = (
            float(self.profile.identity_reacquisition.get("minimum_similarity", 0.85))
            if self.profile.identity_reacquisition
            else 0.85
        )

        def visual_compatible(track: TemporalEntityTrack, entity: Mapping[str, Any]) -> tuple[bool, float | None]:
            if track.visual_identity is None:
                return True, None
            incoming_vis = _extract_visual_identity(entity)
            if incoming_vis is None:
                return True, None
            sim = visual_identity_similarity(track.visual_identity, incoming_vis)
            return bool(sim is not None and sim >= min_visual_similarity), sim

        reacquisition_candidates = [
            entity for entity in incoming
            if entity.get("role") == target_entity_role
            and str(entity.get("temporal_association_key", "")) == retained_target.association_key
            and visual_compatible(retained_target, entity)[0]
            and (not target_direction or target_in_direction(entity["position"], player_position, target_direction, alignment=0.5))
        ] if retained_target is not None and not retained_target.visible else []
        reacquisition_positions = [
            entity["position"] for entity in reacquisition_candidates
            if association_distance(retained_target, entity["position"]) <= (
                self.profile.replacement_distance_px
                if len(reacquisition_candidates) == 1
                and retained_target.source_entity_id == entity.get("entity_id")
                and retained_target.source_entity_id and ":" not in retained_target.source_entity_id
                else self.profile.association_distance_px
            )
        ]

        def may_continue(track, position):
            unique_reacquisition = len(reacquisition_positions) == 1 and position == reacquisition_positions[0]
            if track.track_id == locked_target and not track.visible:
                return unique_reacquisition
            return not (unique_reacquisition and track.role == target_entity_role
                        and track.association_key == retained_target.association_key)

        # First pass: explicit source identity. A large discontinuity is a replacement,
        # not a silent continuation of an old target identity.
        by_role_source: dict[tuple[str, str], list[TemporalEntityTrack]] = {}
        for track in tracks.values():
            if track.source_entity_id:
                by_role_source.setdefault((track.role, track.source_entity_id), []).append(track)
        for index, entity in enumerate(incoming):
            role = str(entity.get("role", "entity") or "entity")
            source_entity_id = str(entity.get("entity_id", "") or "")
            if not source_entity_id or entity.get("source_identity_scope") == "frame":
                continue
            candidates = [
                item for item in by_role_source.get((role, source_entity_id), [])
                if item.track_id not in matched_track_ids
                and item.association_key == str(entity.get("temporal_association_key", ""))
            ]
            if not candidates:
                continue
            position = _coerce_position(entity["position"])
            assert position is not None
            candidate = sorted(candidates, key=lambda item: (association_distance(item, position), item.track_id))[0]
            distance = association_distance(candidate, position)
            if not may_continue(candidate, position):
                continue
            vis_ok, vis_sim = visual_compatible(candidate, entity)
            if not vis_ok:
                events.append({
                    "event": "temporal_reassociation_visual_mismatch",
                    "track_id": candidate.track_id,
                    "role": role,
                    "similarity": vis_sim,
                })
                exact_far_replacements[index] = candidate.track_id
                matched_track_ids.add(candidate.track_id)
                continue
            if distance <= self.profile.replacement_distance_px:
                tracks[candidate.track_id] = self._continued_track(
                    candidate, entity, frame_id=str(frame_id), observation_id=observation_id, observed_at_ms=observed_at_ms
                )
                matched_track_ids.add(candidate.track_id)
                matched_entity_indexes.add(index)
                events.append({
                    "event": "temporal_track_continued",
                    "reason": "source_entity_identity_match",
                    "track_id": candidate.track_id,
                    "role": role,
                    "distance_px": distance,
                })
            else:
                exact_far_replacements[index] = candidate.track_id
                matched_track_ids.add(candidate.track_id)

        # Second pass: deterministic nearest-neighbour reassociation for changed or
        # absent source entity ids. This does not cross semantic roles.
        if self.profile.allow_spatial_reassociation:
            unmatched_entity_counts: dict[tuple[str, str], int] = {}
            for index, entity in enumerate(incoming):
                if index in matched_entity_indexes or index in exact_far_replacements:
                    continue
                key = (
                    str(entity.get("role", "entity") or "entity"),
                    str(entity.get("temporal_association_key", "")),
                )
                unmatched_entity_counts[key] = unmatched_entity_counts.get(key, 0) + 1
            unmatched_track_counts: dict[tuple[str, str], int] = {}
            for track in tracks.values():
                if track.track_id in matched_track_ids:
                    continue
                key = (track.role, track.association_key)
                unmatched_track_counts[key] = unmatched_track_counts.get(key, 0) + 1
            pairs: list[tuple[float, str, int]] = []
            for index, entity in enumerate(incoming):
                if index in matched_entity_indexes or index in exact_far_replacements:
                    continue
                role = str(entity.get("role", "entity") or "entity")
                assoc_key = str(entity.get("temporal_association_key", ""))
                source_entity_id = str(entity.get("entity_id", "") or "")
                position = _coerce_position(entity["position"])
                assert position is not None
                unique_pair = (
                    unmatched_entity_counts.get((role, assoc_key), 0) == 1
                    and unmatched_track_counts.get((role, assoc_key), 0) == 1
                )
                for track in tracks.values():
                    if (track.track_id in matched_track_ids or track.role != role
                            or track.association_key != assoc_key):
                        continue
                    if (target_direction and track.track_id == locked_target and track.visible
                            and target_in_direction(track.position, player_position, target_direction, alignment=0)
                            and not target_in_direction(position, player_position, target_direction, alignment=0)):
                        continue
                    distance = association_distance(track, position)
                    # A single visible player is not an identity proof. In
                    # particular, frame-local component ids change on displacement.
                    single_source_pair = (
                        unique_pair and source_entity_id and ":" not in source_entity_id
                        and track.source_entity_id == source_entity_id
                    )
                    max_distance = (
                        self.profile.replacement_distance_px
                        if single_source_pair
                        else self.profile.association_distance_px
                    )
                    if role == "player" and unique_pair and self.profile.max_retained_age_ms:
                        # A long sample gap can span a held movement. Scale the
                        # singleton allowance by the elapsed fraction of the
                        # retention window; older tracks were retired above.
                        elapsed = int(observed_at_ms) - track.last_seen_ms
                        max_distance = max(max_distance, self.profile.replacement_distance_px
                                           * elapsed / self.profile.max_retained_age_ms)
                    if distance <= max_distance and may_continue(track, position):
                        vis_ok, vis_sim = visual_compatible(track, entity)
                        if not vis_ok:
                            events.append({
                                "event": "temporal_reassociation_visual_mismatch",
                                "track_id": track.track_id,
                                "role": role,
                                "similarity": vis_sim,
                            })
                            continue
                        pairs.append((distance, track.track_id, index))
            for distance, track_id, index in sorted(pairs, key=lambda item: (item[0], item[1], item[2])):
                if track_id in matched_track_ids or index in matched_entity_indexes:
                    continue
                track = tracks[track_id]
                tracks[track_id] = self._continued_track(
                    track, incoming[index], frame_id=str(frame_id), observation_id=observation_id, observed_at_ms=observed_at_ms
                )
                matched_track_ids.add(track_id)
                matched_entity_indexes.add(index)
                events.append({
                    "event": "temporal_track_continued",
                    "reason": "spatial_reassociation",
                    "track_id": track_id,
                    "role": track.role,
                    "distance_px": distance,
                })

        # Explicit far jumps retire the old track and create a replacement identity.
        for index, old_track_id in sorted(exact_far_replacements.items()):
            old = tracks.pop(old_track_id)
            new_track = self._new_track(
                incoming[index],
                frame_id=str(frame_id),
                observation_id=observation_id,
                observed_at_ms=observed_at_ms,
                sequence=next_sequence,
                source_identity=identity_tuple,
                replacement_of_track_id=old_track_id,
            )
            next_sequence += 1
            retired = replace(
                old,
                visible=False,
                continuity=CONTINUITY_REPLACED,
                replaced_by_track_id=new_track.track_id,
            )
            lost_tracks.append(retired)
            tracks[new_track.track_id] = new_track
            matched_track_ids.add(new_track.track_id)
            matched_entity_indexes.add(index)
            events.append({
                "event": "temporal_track_replaced",
                "reason": "source_identity_reused_beyond_replacement_distance",
                "old_track_id": old_track_id,
                "new_track_id": new_track.track_id,
                "role": new_track.role,
                "distance_px": _distance(old.position, new_track.position),
            })

        # Unmatched observations become new tracks.
        for index, entity in enumerate(incoming):
            if index in matched_entity_indexes:
                continue
            track = self._new_track(
                entity,
                frame_id=str(frame_id),
                observation_id=observation_id,
                observed_at_ms=observed_at_ms,
                sequence=next_sequence,
                source_identity=identity_tuple,
            )
            next_sequence += 1
            tracks[track.track_id] = track
            matched_track_ids.add(track.track_id)
            matched_entity_indexes.add(index)
            events.append({
                "event": "temporal_track_created",
                "reason": "new_accepted_entity",
                "track_id": track.track_id,
                "role": track.role,
            })

        # Missing tracks remain identity-only observations for a bounded interval.
        for track_id, track in list(tracks.items()):
            if track_id in matched_track_ids:
                continue
            missing_frames = track.missing_frames + 1
            time_since_seen_ms = max(0, int(observed_at_ms) - int(track.last_seen_ms))
            tolerance = self.profile.entity_loss_tolerance_frames.get(
                track.source_entity_id.split(":", 1)[0], self.profile.loss_tolerance_frames
            )
            if (
                missing_frames <= tolerance
                and time_since_seen_ms <= self.profile.max_retained_age_ms
            ):
                retained = replace(
                    track,
                    missing_frames=missing_frames,
                    continuity=CONTINUITY_TEMPORARILY_LOST,
                    visible=False,
                    consecutive_hits=0,
                )
                tracks[track_id] = retained
                events.append({
                    "event": "temporal_track_temporarily_lost",
                    "reason": "accepted_entity_missing_within_tolerance",
                    "track_id": track_id,
                    "role": track.role,
                    "missing_frames": missing_frames,
                    "time_since_seen_ms": time_since_seen_ms,
                })
            else:
                lost = replace(
                    track,
                    missing_frames=missing_frames,
                    continuity=CONTINUITY_LOST,
                    visible=False,
                    consecutive_hits=0,
                )
                lost_tracks.append(lost)
                tracks.pop(track_id, None)
                events.append({
                    "event": "temporal_track_lost",
                    "reason": (
                        "missing_frame_tolerance_exceeded"
                        if missing_frames > tolerance
                        else "retained_age_exceeded"
                    ),
                    "track_id": track_id,
                    "role": track.role,
                    "missing_frames": missing_frames,
                    "time_since_seen_ms": time_since_seen_ms,
                })

        # Sticky role selection keeps identity during short occlusion, but never marks
        # the retained position as visible current evidence.
        roles = sorted({track.role for track in tracks.values()} | set(selections))
        role_selections: dict[str, dict[str, Any]] = {}
        for role in sorted(set(roles) | {target_entity_role}):
            selection_active = explicitly_selected and role == target_entity_role
            previous_id = selections.get(role, "")
            previous = tracks.get(previous_id) if previous_id else None
            if previous is not None:
                selected = previous
                if role == "player" and not selection_active and not previous.visible:
                    visible_players = [item for item in tracks.values() if item.role == role and item.visible]
                    if len(visible_players) == 1 and visible_players[0].association_key == previous.association_key:
                        selected = visible_players[0]
            elif selection_active and previous_id and not target_direction:
                # A directional filter can establish a new unique observation after
                # retirement. The Controller still pins any in-flight track identity.
                selected = None
            else:
                candidates = [item for item in tracks.values() if item.role == role and item.visible]
                if selection_active:
                    if target_entity_id:
                        candidates = [item for item in candidates if item.source_entity_id.split(":", 1)[0] == target_entity_id]
                    if target_direction:
                        candidates = directional_target_candidates(
                            candidates, player_position, target_direction, position_of=lambda item: item.position,
                        )
                    if nearest and player_position is not None:
                        selected = min(candidates, key=lambda item: nearest_target_key(
                            item.position, player_position, item.confidence, item.track_id), default=None)
                    elif target_direction:
                        selected = candidates[0] if len(candidates) == 1 else None
                    elif player_position is not None and candidates:
                        candidates.sort(key=lambda item: _distance(item.position, player_position))
                        selected = candidates[0] if (len(candidates) == 1
                            or _distance(candidates[0].position, player_position) < _distance(candidates[1].position, player_position)) else None
                    else:
                        selected = None
                else:
                    selected = sorted(
                        candidates,
                        key=lambda item: (-item.confidence, -item.observed_frames, item.track_id),
                    )[0] if candidates else None
            selected_id = selected.track_id if selected is not None else ""
            if selected_id:
                selections[role] = selected_id
            elif not (selection_active and previous_id):
                selections.pop(role, None)
            role_selections[role] = {
                "role": role,
                "track_id": selected_id,
                "source_entity_id": selected.source_entity_id if selected else "",
                "visible": bool(selected.visible) if selected else False,
                "continuity": selected.continuity if selected else CONTINUITY_LOST,
                "missing_frames": int(selected.missing_frames) if selected else 0,
                "selection_changed": previous_id != selected_id,
                "replaced_track_id": previous_id if previous_id and previous_id != selected_id else "",
            }
            if selection_active:
                role_selections[role].update(direction=target_direction, selection_scope=target_selection_scope)
                if target_entity_role != "target" or target_entity_id:
                    role_selections[role].update(entity_selector=target_entity_id or role)
                if nearest:
                    role_selections[role]["selection_rule"] = NEAREST_TO_PLAYER
            if previous_id != selected_id:
                events.append({
                    "event": "temporal_role_selection_changed",
                    "role": role,
                    "old_track_id": previous_id,
                    "new_track_id": selected_id,
                    "reason": "previous_selection_no_longer_active" if previous_id else "initial_selection",
                })

        # Annotate only current accepted entities. Retained lost tracks stay in the
        # temporal summary and are never converted into current-frame visibility.
        current_entities: list[dict[str, Any]] = []
        assigned_current_track_ids: set[str] = set()
        for entity in incoming:
            role = str(entity.get("role", "entity") or "entity")
            source_entity_id = str(entity.get("entity_id", "") or "")
            position = _coerce_position(entity.get("position"))
            assert position is not None
            matches = [
                track for track in tracks.values()
                if (
                    track.role == role
                    and track.association_key == str(entity.get("temporal_association_key", ""))
                    and track.visible
                    and (track.last_seen_observation_id == observation_id if observation_id else track.last_seen_frame_id == str(frame_id))
                    and track.track_id not in assigned_current_track_ids
                )
            ]
            exact = [item for item in matches if source_entity_id and item.source_entity_id == source_entity_id]
            candidate_pool = exact or matches
            if not candidate_pool:
                raise RuntimeError("accepted temporal entity was not assigned a visible track")
            track = sorted(candidate_pool, key=lambda item: (_distance(item.position, position), item.track_id))[0]
            assigned_current_track_ids.add(track.track_id)
            annotated = dict(entity)
            if track.role == "player" and track.facing_x:
                annotated["facing_x"] = track.facing_x
                annotated["facing_observed_at_ms"] = track.facing_observed_at_ms
            if track.visual_identity is not None and "visual_identity" not in annotated:
                annotated["visual_identity"] = dict(track.visual_identity)
            annotated.update({
                "track_id": track.track_id,
                "stable_identity": track.track_id,
                "continuity": track.continuity,
                "visible": True,
                "age_frames": track.observed_frames + track.missing_frames,
                "observed_frames": track.observed_frames,
                "consecutive_hits": track.consecutive_hits,
                "missing_frames": track.missing_frames,
                "first_seen_frame_id": track.first_seen_frame_id,
                "last_seen_frame_id": track.last_seen_frame_id,
                "first_seen_ms": track.first_seen_ms,
                "last_seen_ms": track.last_seen_ms,
                **({"first_seen_observation_id":track.first_seen_observation_id,"last_seen_observation_id":track.last_seen_observation_id} if observation_id else {}),
            })
            current_entities.append(annotated)

        tracked = tuple(sorted(tracks.values(), key=lambda item: (item.role, item.track_id)))
        visible = tuple(item for item in tracked if item.visible)
        temporarily_lost = tuple(item for item in tracked if not item.visible)
        projection = TemporalSceneStateProjection(
            ok=True,
            navigation_role=target_entity_role,
            frame_id=str(frame_id),
            observed_at_ms=int(observed_at_ms),
            source_identity={
                "materialization_id": identity_tuple[0],
                "backend_id": str(dict(source_identity or {}).get("backend_id", "")),
                "source_generation": identity_tuple[1],
                "backend_generation": identity_tuple[2],
                "device_generation": identity_tuple[3],
                "window_generation": identity_tuple[4],
                "coordinate_space": identity_tuple[5],
                "model_bindings": json.loads(identity_tuple[6]),
                **({"structured_sources": json.loads(identity_tuple[7])} if json.loads(identity_tuple[7]) else {}),
                **({"coordinate_reference": json.loads(identity_tuple[8])} if json.loads(identity_tuple[8]) else {}),
            } if frame_id else {"materialization_id":identity_tuple[0], "source_kind":"structured",
                "coordinate_space":identity_tuple[5], "structured_sources":json.loads(identity_tuple[7]),
                **({'coordinate_reference':json.loads(identity_tuple[8])} if json.loads(identity_tuple[8]) else {})},
            current_entities=tuple(current_entities),
            tracked_entities=tracked,
            visible_tracks=visible,
            temporarily_lost_tracks=temporarily_lost,
            lost_tracks=tuple(sorted(lost_tracks, key=lambda item: (item.role, item.track_id))),
            role_selections=role_selections,
            events=tuple(events),
            diagnostics={
                "profile": self.profile.to_dict(),
                "source_identity_reset": source_reset,
                "active_track_count": len(tracked),
                "visible_track_count": len(visible),
                "temporarily_lost_track_count": len(temporarily_lost),
                "lost_track_count": len(lost_tracks),
                "current_entity_count": len(current_entities),
                "cross_role_matching": False,
                "retained_tracks_are_currently_visible": False,
                "track_loss_proves_physical_absence": False,
                "real_input": False,
            },
        )
        return TemporalSceneStatePlan(
            base_revision=self._revision,
            next_revision=self._revision + 1,
            tracks=tracks,
            selections=selections,
            source_identity_tuple=identity_tuple,
            next_track_sequence=next_sequence,
            projection=projection,
            target_selection=target_selection,
        )

    def commit(self, plan: TemporalSceneStatePlan) -> TemporalSceneStateProjection:
        if plan.base_revision != self._revision:
            raise RuntimeError("temporal scene plan revision mismatch")
        self._tracks = dict(plan.tracks)
        self._selections = dict(plan.selections)
        self._target_selection = plan.target_selection
        self._source_identity_tuple = plan.source_identity_tuple
        self._next_track_sequence = int(plan.next_track_sequence)
        self._revision = int(plan.next_revision)
        self._last_observed_at_ms = int(plan.projection.observed_at_ms)
        return plan.projection

    def update(
        self,
        entities: Iterable[Mapping[str, Any]],
        *,
        frame_id: str,
        observation_id: str = "",
        observed_at_ms: int,
        source_identity: Mapping[str, Any] | None = None,
    ) -> TemporalSceneStateProjection:
        return self.commit(
            self.plan(
                entities,
                frame_id=frame_id,
                observation_id=observation_id,
                observed_at_ms=observed_at_ms,
                source_identity=source_identity,
            )
        )

    def snapshot(self, *, now_ms: int = 0) -> dict[str, Any]:
        return {
            "contract": TEMPORAL_SCENE_STATE_CONTRACT,
            "profile": self.profile.to_dict(),
            "revision": self._revision,
            "source_identity": list(self._source_identity_tuple or ()),
            "tracks": [item.to_dict(now_ms=now_ms or item.last_seen_ms) for item in sorted(self._tracks.values(), key=lambda value: (value.role, value.track_id))],
            "selections": dict(self._selections),
            "real_input": False,
        }


__all__ = [
    "CONTINUITY_CONTINUED",
    "CONTINUITY_LOST",
    "CONTINUITY_NEW",
    "CONTINUITY_REPLACED",
    "CONTINUITY_TEMPORARILY_LOST",
    "TEMPORAL_SCENE_STATE_CONTRACT",
    "TEMPORAL_SCENE_STATE_PROFILE_SCHEMA",
    "TEMPORAL_SCENE_STATE_SCHEMA",
    "TemporalEntityTrack",
    "TemporalSceneStatePlan",
    "TemporalSceneStateProfile",
    "TemporalSceneStateProjection",
    "TemporalSceneStateTracker",
]
