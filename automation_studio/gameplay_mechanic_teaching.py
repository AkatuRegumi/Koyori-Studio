from __future__ import annotations

"""Offline multi-phase human evidence in the existing Dataset transaction.

Object identity is independent of a phase's interpretation. Exact samples are
historical screen geometry, never live targets, damage proof or input authority.
"""

from dataclasses import asdict, dataclass
from pathlib import Path
import re
import uuid

from automation_studio.training_dataset_project import BoundingBox, TrainingDatasetProjectError
from automation_studio.gameplay_spatial_teaching import SpatialTeachingKeyframe
from automation_studio.gameplay_spatial_mask import (
    SpatialTeachingMask, MAX_MECHANIC_MASK_BYTES, MAX_DOCUMENT_MASK_BYTES, check_mask_payload_budget,
)
from automation_studio.gameplay_strategy_teaching import (
    sequence_frames, sequence_fingerprint, frame_position, teaching_records, validate_teaching_reference,
)

MECHANIC_KEY = "gameplay_mechanic_teaching"
MECHANIC_SCHEMA = "gameplay_mechanic_teaching_v1"
ROLE_LABELS = {"danger": "危险区域", "safe": "安全区域（人工解释）", "player": "玩家区域",
    "timing_indicator": "时机指示器（不是伤害边界）", "action_target": "建议目标（不是实时 ActionTarget）"}
REVIEW = ("draft", "human_reviewed", "rejected")


def new_id(kind):
    return kind + "." + uuid.uuid4().hex


def _require(ok, code):
    if not ok: raise TrainingDatasetProjectError("GAMEPLAY_MECHANIC_" + code)


def _text(value, *, required=False):
    return isinstance(value, str) and "\x00" not in value and len(value) <= 2000 and (bool(value.strip()) or not required)


def _identity(value, kind):
    return isinstance(value, str) and re.fullmatch(kind + r"\.[0-9a-f]{32}", value) is not None


def _fields(data, cls):
    _require(isinstance(data, dict) and set(data) == set(cls.__dataclass_fields__), "FIELDS_INVALID")


@dataclass(frozen=True)
class MechanicFrameReference:
    frame_id: str
    pts_us: int | None

    def to_dict(self): return asdict(self)

    @classmethod
    def from_dict(cls, data):
        _fields(data, cls)
        _require(_text(data["frame_id"], required=True) and (data["pts_us"] is None or
            type(data["pts_us"]) is int and data["pts_us"] >= 0), "FRAME_REFERENCE_INVALID")
        return cls(**data)


@dataclass(frozen=True)
class MechanicRecordReference:
    kind: str
    record_id: str
    revision: int

    def to_dict(self): return asdict(self)

    @classmethod
    def from_dict(cls, data):
        _fields(data, cls)
        _require(data["kind"] in ("observation", "danger_action", "result_verification") and
            _identity(data["record_id"], "teaching") and type(data["revision"]) is int and data["revision"] > 0,
            "RECORD_REFERENCE_INVALID")
        return cls(**data)


@dataclass(frozen=True)
class MechanicSpatialSample:
    frame_id: str
    pts_us: int | None
    shape: str
    region: BoundingBox | None
    review: str = "pending"
    # Optional exact link to an existing GTW2 keyframe (including tracker
    # provenance). A pending tracker cannot be relabelled as reviewed here.
    record_id: str = ""
    record_revision: int | None = None
    record_role: str = ""
    mask: SpatialTeachingMask | None = None

    def to_dict(self):
        result = {k:(self.region.to_dict() if self.region is not None else None) if k == "region" else getattr(self,k)
            for k in self.__dataclass_fields__ if k != "mask"}
        if self.mask is not None: result["mask"] = self.mask.to_dict()
        return result

    @classmethod
    def from_dict(cls, data):
        keys = set(cls.__dataclass_fields__)
        _require(isinstance(data,dict) and set(data) in (keys,keys-{"mask"}), "FIELDS_INVALID")
        _require(data["region"] is None or isinstance(data["region"],dict) and
            set(data["region"]) == {"x","y","width","height"}, "SPATIAL_GEOMETRY_INVALID")
        mask = SpatialTeachingMask.from_dict(data["mask"]) if data.get("mask") is not None else None
        region = BoundingBox.from_dict(data["region"]) if data["region"] is not None else None
        if data["shape"] == "mask":
            MechanicFrameReference.from_dict({"frame_id":data["frame_id"],"pts_us":data["pts_us"]})
            _require(mask is not None and region == mask.bounds and data["review"] in ("pending","human_reviewed","rejected")
                and not data["record_id"], "MASK_SAMPLE_INVALID")
        else:
            _require(mask is None and region is not None, "SPATIAL_GEOMETRY_INVALID")
            SpatialTeachingKeyframe.from_dict(SpatialTeachingKeyframe(data["frame_id"],data["pts_us"],
                "danger",data["shape"],region,review=data["review"]).to_dict())
        linked = bool(data["record_id"])
        _require((_identity(data["record_id"], "teaching") and type(data["record_revision"]) is int
            and data["record_revision"] > 0 and data["record_role"] in ("danger", "player")) if linked else
            data["record_id"] == "" and data["record_revision"] is None and data["record_role"] == "",
            "SPATIAL_LINK_INVALID")
        return cls(**{**data,"region":region,"mask":mask})


@dataclass(frozen=True)
class MechanicRegionObject:
    object_id: str
    name: str
    samples: tuple[MechanicSpatialSample, ...] = ()

    def to_dict(self):
        return {"object_id": self.object_id, "name": self.name, "samples": [s.to_dict() for s in self.samples]}

    @classmethod
    def from_dict(cls, data):
        _fields(data, cls)
        _require(_identity(data["object_id"], "zone") and _text(data["name"], required=True) and
            isinstance(data["samples"], list) and len(data["samples"]) <= 1000, "OBJECT_INVALID")
        samples = tuple(MechanicSpatialSample.from_dict(s) for s in data["samples"])
        _require(len({s.frame_id for s in samples}) == len(samples), "OBJECT_FRAME_DUPLICATE")
        return cls(data["object_id"], data["name"], samples)


@dataclass(frozen=True)
class MechanicRegionRole:
    object_id: str
    role: str
    frame_ids: tuple[str, ...] = ()

    def to_dict(self): return {"object_id": self.object_id, "role": self.role, "frame_ids": list(self.frame_ids)}

    @classmethod
    def from_dict(cls, data):
        _fields(data, cls)
        _require(_identity(data["object_id"], "zone") and data["role"] in ROLE_LABELS and
            isinstance(data["frame_ids"], list) and len(data["frame_ids"]) <= 1000 and
            all(_text(f, required=True) for f in data["frame_ids"]) and
            len(set(data["frame_ids"])) == len(data["frame_ids"]), "REGION_ROLE_INVALID")
        return cls(data["object_id"], data["role"], tuple(data["frame_ids"]))


@dataclass(frozen=True)
class MechanicPhase:
    phase_id: str
    name: str
    start: MechanicFrameReference
    end: MechanicFrameReference
    records: tuple[MechanicRecordReference, ...] = ()
    regions: tuple[MechanicRegionRole, ...] = ()
    transition_frames: tuple[MechanicFrameReference, ...] = ()
    entry_note: str = ""
    action_note: str = ""
    transition_note: str = ""
    success_note: str = ""
    uncertainty_note: str = ""
    action_target_object_id: str = ""
    warning_status: str = "unknown"
    evidence_state: str = "UNKNOWN"
    review_status: str = "draft"

    def to_dict(self):
        return {**asdict(self), "start": self.start.to_dict(), "end": self.end.to_dict(),
            "records": [r.to_dict() for r in self.records], "regions": [r.to_dict() for r in self.regions],
            "transition_frames": [f.to_dict() for f in self.transition_frames]}

    @classmethod
    def from_dict(cls, data):
        _fields(data, cls)
        _require(_identity(data["phase_id"], "phase") and _text(data["name"], required=True) and
            all(_text(data[k]) for k in ("entry_note", "action_note", "transition_note", "success_note", "uncertainty_note"))
            and data["review_status"] in REVIEW and data["warning_status"] in ("observed", "no_new_warning", "unknown")
            and (data["action_target_object_id"] == "" or _identity(data["action_target_object_id"], "zone"))
            and data["evidence_state"] in ("UNKNOWN", "HUMAN_OBSERVED"), "PHASE_INVALID")
        parsed = dict(data)
        for name, typ, maximum in (("records", MechanicRecordReference, 3), ("regions", MechanicRegionRole, 128),
                ("transition_frames", MechanicFrameReference, 32)):
            _require(isinstance(data[name], list) and len(data[name]) <= maximum, "PHASE_BUDGET")
            parsed[name] = tuple(typ.from_dict(x) for x in data[name])
        parsed["start"], parsed["end"] = (MechanicFrameReference.from_dict(data[k]) for k in ("start", "end"))
        _require(len({r.kind for r in parsed["records"]}) == len(parsed["records"]) and
            len({r.object_id for r in parsed["regions"]}) == len(parsed["regions"]) and
            len({f.frame_id for f in parsed["transition_frames"]}) == len(parsed["transition_frames"]), "PHASE_REFERENCE_DUPLICATE")
        phase = cls(**parsed)
        _require(phase.evidence_state == "UNKNOWN" or phase.review_status == "human_reviewed" and
            bool(phase.transition_note.strip()) and bool(phase.transition_frames), "TRANSITION_EVIDENCE_REQUIRED")
        return phase


@dataclass(frozen=True)
class GameplayMechanicTeaching:
    mechanic_id: str
    dataset_project_id: str
    sequence_id: str
    sequence_fingerprint: str
    name: str
    phases: tuple[MechanicPhase, ...] = ()
    objects: tuple[MechanicRegionObject, ...] = ()
    review_status: str = "draft"
    revision: int = 1

    def to_dict(self):
        return {**asdict(self), "phases": [p.to_dict() for p in self.phases], "objects": [o.to_dict() for o in self.objects]}

    @classmethod
    def from_dict(cls, data):
        _fields(data, cls)
        _require(_identity(data["mechanic_id"], "mechanic") and _text(data["dataset_project_id"], required=True) and
            _text(data["sequence_id"], required=True) and _text(data["name"], required=True) and
            isinstance(data["sequence_fingerprint"], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", data["sequence_fingerprint"])
            and data["review_status"] in REVIEW and type(data["revision"]) is int and data["revision"] > 0,
            "IDENTITY_INVALID")
        _require(isinstance(data["phases"], list) and 1 <= len(data["phases"]) <= 32 and
            isinstance(data["objects"], list) and len(data["objects"]) <= 128, "BUDGET")
        check_mask_payload_budget(data["objects"],MAX_MECHANIC_MASK_BYTES)
        phases = tuple(MechanicPhase.from_dict(p) for p in data["phases"])
        objects = tuple(MechanicRegionObject.from_dict(o) for o in data["objects"])
        _require(len({p.phase_id for p in phases}) == len(phases) and len({o.object_id for o in objects}) == len(objects)
            and sum(len(o.samples) for o in objects) <= 1000 and
            sum(len(r.frame_ids) for p in phases for r in p.regions) <= 4096, "IDENTITY_DUPLICATE_OR_BUDGET")
        _require(sum(s.mask.compressed_bytes for o in objects for s in o.samples if s.mask) <= MAX_MECHANIC_MASK_BYTES,
            "MASK_BUDGET")
        return cls(**{**data, "phases": phases, "objects": objects})


def mechanic_records(project):
    payload = project.extras.get(MECHANIC_KEY)
    if payload is None: return ()
    _require(isinstance(payload, dict) and set(payload) == {"schema", "mechanics"} and
        payload["schema"] == MECHANIC_SCHEMA and isinstance(payload["mechanics"], list) and
        len(payload["mechanics"]) <= 100, "DOCUMENT_INVALID")
    check_mask_payload_budget([o for m in payload["mechanics"] if isinstance(m,dict) and isinstance(m.get("objects"),list)
        for o in m["objects"]],MAX_DOCUMENT_MASK_BYTES)
    records = tuple(GameplayMechanicTeaching.from_dict(m) for m in payload["mechanics"])
    _require(len({m.mechanic_id for m in records}) == len(records) and
        all(m.dataset_project_id == project.project_id for m in records), "DATASET_IDENTITY_MISMATCH")
    _require(sum(s.mask.compressed_bytes for m in records for o in m.objects for s in o.samples if s.mask) <= MAX_DOCUMENT_MASK_BYTES,
        "MASK_DOCUMENT_BUDGET")
    return records


def validate_mechanic_reference(project, mechanic, *, root):
    from automation_studio.gameplay_video import video_assets, read_index, media_path
    _require(mechanic.dataset_project_id == project.project_id and
        mechanic.sequence_fingerprint == sequence_fingerprint(project, mechanic.sequence_id), "RECORDING_CHANGED")
    frames = sequence_frames(project, mechanic.sequence_id)
    asset = next((a for a in video_assets(project) if a["sequence_id"] == mechanic.sequence_id), None)
    rows = read_index(media_path(Path(root), asset["index_path"]), frame_count=asset["frame_count"],
        expected_sha256=asset["index_sha256"]) if asset else None
    def position(ref):
        i = frame_position(frames, ref.frame_id)
        _require(ref.pts_us == (rows[i][0] if rows else None), "PTS_MISMATCH")
        return i
    records = {r.record_id: r for r in teaching_records(project)}
    objects = {o.object_id: o for o in mechanic.objects}
    validated = {}
    def validate_record(record):
        # Local to this exact immutable project snapshot, never a persistent
        # evidence cache. Each distinct record retains the full Store/index
        # check; repeated object/phase references do not rehash the same index.
        if record.record_id not in validated:
            validated[record.record_id] = validate_teaching_reference(project,record,root=root)
        return validated[record.record_id]
    for obj in mechanic.objects:
        prior = -1
        for sample in obj.samples:
            i = position(sample)
            _require(i >= prior, "SPATIAL_ORDER_INVALID"); prior = i
            b = sample.region
            _require(b is None or b.x + b.width <= frames[i].width + 1e-9 and b.y + b.height <= frames[i].height + 1e-9,
                "SPATIAL_OUT_OF_BOUNDS")
            if sample.mask:
                _require((sample.mask.width,sample.mask.height) == (frames[i].width,frames[i].height), "MASK_FRAME_DIMENSIONS_MISMATCH")
            if sample.record_id:
                record = records.get(sample.record_id)
                _require(record is not None and record.revision == sample.record_revision and
                    record.sequence_id == mechanic.sequence_id, "SPATIAL_SOURCE_CHANGED")
                validate_record(record)
                key = next((k for k in record.spatial_keyframes if k.frame_id == sample.frame_id and k.role == sample.record_role), None)
                _require(key is not None and (key.pts_us, key.shape, key.region, key.review) ==
                    (sample.pts_us, sample.shape, sample.region, sample.review), "SPATIAL_SOURCE_CHANGED")
    prior = -1
    for phase in mechanic.phases:
        start, end = position(phase.start), position(phase.end)
        _require(prior <= start <= end, "PHASE_ORDER_INVALID"); prior = start
        _require(not phase.action_target_object_id or phase.action_target_object_id in objects, "ACTION_TARGET_OBJECT_MISSING")
        for ref in phase.records:
            record = records.get(ref.record_id)
            _require(record is not None and record.revision == ref.revision and record.kind == ref.kind
                and record.sequence_id == mechanic.sequence_id, "TEACHING_SOURCE_CHANGED")
            lo, hi = validate_record(record)
            _require(lo <= end and hi >= start, "TEACHING_NOT_IN_PHASE")
        for ref in phase.transition_frames:
            _require(start <= position(ref) <= end, "TRANSITION_NOT_IN_PHASE")
        for meaning in phase.regions:
            obj = objects.get(meaning.object_id)
            _require(obj is not None, "OBJECT_MISSING")
            samples = {s.frame_id: s for s in obj.samples}
            for fid in meaning.frame_ids:
                _require(fid in samples and start <= position(samples[fid]) <= end, "REGION_NOT_IN_PHASE")
    return mechanic


def phase_transition_truth(phase):
    # Neither cursor/elapsed time nor the previous phase's completion is input.
    return "HUMAN_OBSERVED" if phase.review_status == "human_reviewed" and phase.transition_frames and \
        phase.transition_note.strip() and phase.evidence_state == "HUMAN_OBSERVED" else "UNKNOWN"


def mechanic_authoring_gaps(mechanic):
    gaps = []
    for index, phase in enumerate(mechanic.phases, 1):
        prefix = f"阶段 {index} · {phase.name}："
        if phase.review_status != "human_reviewed": gaps.append(prefix + "人工教学尚未复核。")
        missing = {"observation", "danger_action", "result_verification"} - {r.kind for r in phase.records}
        if missing: gaps.append(prefix + "缺少已保存的触发／动作／结果教学引用。")
        if phase_transition_truth(phase) == "UNKNOWN": gaps.append(prefix + "转场证据 UNKNOWN；时间窗结束不会证明下一阶段。")
        gaps.append(prefix + "尚未绑定该阶段的实时 Observer、语义动作和可信转场后验；现有单动作 Controller／层级技能组合不能从人工解释生成多阶段运行。")
        if phase.regions: gaps.append(prefix + "区域角色／时机指示是历史屏幕教学，尚无实时 ActionTarget 或伤害时刻证明。")
    return tuple(gaps)


def role_samples(mechanic, phase, frame_id):
    """Only exact same-frame samples; never carry a previous phase's role."""
    objects = {o.object_id: o for o in mechanic.objects}
    return tuple((objects[r.object_id], r, s) for r in phase.regions if r.object_id in objects
        and frame_id in r.frame_ids for s in objects[r.object_id].samples
        if s.frame_id == frame_id and s.review != "rejected")


def mechanic_geometry(mechanic, phase, frame_id):
    """Reuses existing screen geometry, without asserting safety or damage."""
    from automation_studio.gameplay_spatial_teaching import relative_geometry
    exact = role_samples(mechanic, phase, frame_id)
    players = [(obj, s) for obj, r, s in exact if r.role == "player" and s.review == "human_reviewed" and s.mask is None]
    facts = []
    for player, sample in players:
        for obj, meaning, region in exact:
            if meaning.role not in ("danger", "safe") or region.review != "human_reviewed" or region.mask is not None: continue
            result = relative_geometry([SpatialTeachingKeyframe(sample.frame_id,sample.pts_us,"player",sample.shape,sample.region,review="human_reviewed"),
                SpatialTeachingKeyframe(region.frame_id,region.pts_us,"danger",region.shape,region.region,review="human_reviewed")])
            if result:
                inside = result.pop("player_center_inside_danger")
                facts.append({**result,"player_object_id":player.object_id,"region_object_id":obj.object_id,
                    "human_region_role":meaning.role,"player_center_inside_region":inside})
    return tuple(facts)
