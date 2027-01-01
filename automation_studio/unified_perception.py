from __future__ import annotations
import math

import hashlib
import inspect
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from automation_studio.capture_backend_v2_runtime import CaptureBackendV2Config, CaptureBackendV2Session
from automation_studio.evidence_resolution import (
    ACCEPTED,
    EVIDENCE_RESOLUTION_CONTRACT,
    HELD,
    REJECTED,
    EvidenceResolutionProfile,
    EvidenceResolver,
    ResolvedEvidence,
)
from automation_studio.evidence_fusion import (
    EVIDENCE_FUSION_CONTRACT,
    EvidenceFusionEngine,
    EvidenceFusionProfile,
)
from automation_studio.framebus_latest_only import FrameSnapshot as BusFrameSnapshot
from automation_studio.scene_entity_resources import SCENE_ENTITY_TEMPLATE_MATCH_MODES
from automation_studio.observation_barrier import (
    OBSERVATION_BARRIER_CONTRACT,
    ObservationBarrierRequest,
    ObservationBarrierResult,
    frame_identity_from_manifest,
    identity_mismatch,
)
from automation_studio.perception_telemetry import (
    BoundedPerceptionTelemetry,
    PerceptionTelemetryProfile,
    PERCEPTION_TELEMETRY_SUMMARY_SCHEMA,
    TelemetryClock,
    default_telemetry_clock_ns,
    elapsed_ms,
)
from automation_studio.scene_context_classifier import (
    SCENE_CONTEXT_CLASSIFIER_CONTRACT,
    SceneContextClassifier,
    SceneContextClassifierProfile,
)
from automation_studio.resolved_evidence_scene_projection import (
    RESOLVED_EVIDENCE_SCENE_PROJECTION_CONTRACT,
    ResolvedEvidenceSceneProjection,
    ResolvedEvidenceSceneProjector,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot as HeadlessFrameSnapshot
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.scene_entity_resources import SCENE_ENTITY_ROLES
from automation_studio.toy_scene_state import ToyObservationEvent, ToySceneStateBuilder, ToySceneStateConfig, ToySceneStateSnapshot
from automation_studio.temporal_scene_state import (
    CARDINAL_TARGET_DIRECTIONS,
    TEMPORAL_SCENE_STATE_CONTRACT,
    TemporalSceneStatePlan,
    TemporalSceneStateProfile,
    TemporalSceneStateProjection,
    TemporalSceneStateTracker,
)

UNIFIED_PERCEPTION_PROFILE_SCHEMA = "unified_perception_profile_v0_1"
UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2 = "unified_perception_profile_v0_2"
UNIFIED_PERCEPTION_LEGACY_PROFILE_SCHEMA = UNIFIED_PERCEPTION_PROFILE_SCHEMA
UNIFIED_PERCEPTION_CONTRACT = "capture_framebus_observer_registry_detectionbus_resolved_evidence_fusion_scenestate_provider_v0_5"
UNIFIED_PERCEPTION_SCENE_SCHEMA = "scene_state_v0_1"
CANONICAL_GAMEPLAY_SCENE_STATE_CONSUMER_CONTRACT = "canonical_gameplay_scenestate_new_consumer_v0_1"
TOY_SCENE_STATE_COMPATIBILITY_CONTRACT = "toy_scene_state_snapshot_legacy_compatibility_v0_1"
RGB_COLOR_REGION_OBSERVER = "rgb_color_region"
RGB_PATCH_TEMPLATE_OBSERVER = "rgb_patch_template"
RGB_REGION_COVERAGE_OBSERVER = "rgb_region_coverage"
APPROVED_RGB_LINEAR_MODEL_OBSERVER = "approved_rgb_linear_classifier"
YOLO_DETECT_OBSERVER = "yolo_detect"
OCR_TEXT_OBSERVER = "ocr_text"
STRUCTURED_STATE_FILE_OBSERVER = "structured_state_file"
STRUCTURED_STATE_MEMORY_OBSERVER = "structured_state_memory"
STRUCTURED_STATE_OBSERVERS = {STRUCTURED_STATE_FILE_OBSERVER, STRUCTURED_STATE_MEMORY_OBSERVER}
OBSERVER_SCENE_MODE = "observer_scene"
FRAME_PROBE_ONLY_MODE = "frame_probe_only"
SUPPORTED_OBSERVATION_MODES = frozenset({OBSERVER_SCENE_MODE, FRAME_PROBE_ONLY_MODE})
OBSERVER_EVALUATION_ALL = "all"
OBSERVER_EVALUATION_ORDERED_FIRST_MATCH = "ordered_first_match"
SUPPORTED_OBSERVER_EVALUATION_MODES = frozenset({
    OBSERVER_EVALUATION_ALL,
    OBSERVER_EVALUATION_ORDERED_FIRST_MATCH,
})
OBSERVER_CONTEXT_ACTIVATION_SCHEMA = "observer_context_activation_v0_1"
OBSERVER_CONTEXT_ACTIVATION_CONTRACT = (
    "observer_profile_binding_scope_contextual_activation_global_fallback_no_model_replacement_no_action_authority_v0_1"
)
OBSERVER_CONTEXT_ACTIVATION_ALL = "all"
OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE = "binding_scope"
SUPPORTED_OBSERVER_CONTEXT_ACTIVATION_MODES = frozenset({
    OBSERVER_CONTEXT_ACTIVATION_ALL,
    OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE,
})
DEFAULT_OBSERVER_CONTEXT_SCOPE_KEYS = ("scene_id", "room_id", "phase_id", "ui_state", "scene_state")


def _rgb(value: Any) -> tuple[int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("target_rgb must contain exactly three channels")
    return tuple(max(0, min(255, int(item))) for item in value)


def _template_rgb(value: Any) -> list[list[list[int]]]:
    if not isinstance(value, list) or not value:
        raise ValueError("template_rgb must be a non-empty list of rows")
    if len(value) > 64:
        raise ValueError("template_rgb height must be <= 64")
    rows: list[list[list[int]]] = []
    width = 0
    for row in value:
        if not isinstance(row, list) or not row:
            raise ValueError("template_rgb rows must be non-empty lists")
        if not width:
            width = len(row)
            if width > 64:
                raise ValueError("template_rgb width must be <= 64")
        elif len(row) != width:
            raise ValueError("template_rgb rows must have equal width")
        rows.append([list(_rgb(pixel)) for pixel in row])
    return rows


def _search_region(value: Any) -> dict[str, int] | None:
    if value in (None, {}, []):
        return None
    if not isinstance(value, Mapping):
        raise ValueError("search_region must be an object")
    region = {
        "x": max(0, int(value.get("x", 0) or 0)),
        "y": max(0, int(value.get("y", 0) or 0)),
        "width": max(1, int(value.get("width", 1) or 1)),
        "height": max(1, int(value.get("height", 1) or 1)),
    }
    return region


_TACTICAL_SCENE_ENTITY_ROLES = ("ally", "building", "resource", "obstacle", "hazard")
_COUNTED_SCENE_ENTITY_ROLES = (*SCENE_ENTITY_ROLES, *_TACTICAL_SCENE_ENTITY_ROLES)


@dataclass(frozen=True)
class ObserverOutputProfile:
    kind: str = "entity_position"
    entity_role: str = "entity"
    entity_id: str = ""
    scene_path: str = ""
    present_value: Any = True
    measurement_unit: str = "ratio"
    position_anchor: str = "source"
    position_offset_x: float = 0.0
    position_offset_y: float = 0.0

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ObserverOutputProfile":
        kind = str(value.get("kind", "entity_position") or "entity_position")
        if kind not in {"entity_position", "presence_flag", "scalar_measurement", "text_observation"}:
            raise ValueError(f"unsupported observer output kind: {kind}")
        role = str(value.get("entity_role", "entity") or "entity")
        if kind == "entity_position" and role not in (*_COUNTED_SCENE_ENTITY_ROLES, "target", "entity"):
            raise ValueError(f"unsupported entity_role: {role}")
        scene_path = str(value.get("scene_path", "") or "")
        if kind == "presence_flag" and not scene_path.startswith(("facts.", "ui.")):
            raise ValueError("presence_flag scene_path must start with facts. or ui.")
        if kind == "scalar_measurement" and not scene_path.startswith("measurements."):
            raise ValueError("scalar_measurement scene_path must start with measurements.")
        if kind == "text_observation" and not scene_path.startswith("text."):
            raise ValueError("text_observation scene_path must start with text.")
        from automation_studio.evidence_resolution import BBOX_ANCHORS
        anchor = str(value.get('position_anchor', 'source'))
        if anchor not in ('source', *BBOX_ANCHORS):
            raise ValueError(f'unsupported position_anchor: {anchor}')
        ox, oy = float(value.get('position_offset_x', 0)), float(value.get('position_offset_y', 0))
        if not all(math.isfinite(v) for v in (ox, oy)):
            raise ValueError('position offsets must be finite')
        if kind != 'entity_position' and (anchor != 'source' or ox or oy):
            raise ValueError('position anchors require entity_position output')
        return cls(
            kind=kind,
            entity_role=role,
            entity_id=str(value.get("entity_id", "") or ""),
            scene_path=scene_path,
            present_value=value.get("present_value", True),
            measurement_unit=str(value.get("measurement_unit", "ratio") or "ratio"),
            position_anchor=anchor, position_offset_x=ox, position_offset_y=oy,
        )

    def to_dict(self) -> dict[str, Any]:
        # Preserve old serialized resources/profile identities when no projection
        # was selected. In particular RGB's existing centroid stays unchanged.
        result = asdict(self)
        for key, default in [('position_anchor', 'source'), ('position_offset_x', 0), ('position_offset_y', 0)]:
            if result[key] == default:
                result.pop(key)
        return result


@dataclass(frozen=True)
class DeclarativeObserverProfile:
    observer_id: str
    observer_type: str
    params: dict[str, Any]
    output: ObserverOutputProfile
    enabled: bool = True
    activation_scope: str = ""
    min_interval_ms: float = 0.0
    roi_dirty_threshold: float = 0.0
    cadence_tier: str = "l1"

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DeclarativeObserverProfile":
        # V4.233 compatibility: old entries had color fields and entity projection at the same level.
        observer_type = str(value.get("observer_type", "") or "")
        if not observer_type and "target_rgb" in value:
            observer_type = RGB_COLOR_REGION_OBSERVER
            params = {
                "target_rgb": list(value.get("target_rgb", (0, 0, 0))),
                "tolerance": value.get("tolerance", 12),
                "min_pixels": value.get("min_pixels", 8),
            }
            output = ObserverOutputProfile.from_dict({
                "kind": "entity_position",
                "entity_role": value.get("entity_role", "entity"),
                "entity_id": value.get("entity_id", ""),
            })
        else:
            params = dict(value.get("params", {}) or {})
            output = ObserverOutputProfile.from_dict(dict(value.get("output", {}) or {}))
        if observer_type == RGB_COLOR_REGION_OBSERVER:
            params["target_rgb"] = list(_rgb(params.get("target_rgb", (0, 0, 0))))
            params["tolerance"] = max(0, int(params.get("tolerance", 12) or 0))
            params["min_pixels"] = max(1, int(params.get("min_pixels", 8) or 1))
            params["multi_instance"] = bool(params.get("multi_instance", False))
            params["component_connectivity"] = 8 if int(params.get("component_connectivity", 8) or 8) == 8 else 4
            params["component_min_pixels"] = max(1, int(params.get("component_min_pixels", params["min_pixels"]) or params["min_pixels"]))
            params["component_max_instances"] = max(1, min(256, int(params.get("component_max_instances", 64) or 64)))
            raw_density = params.get("component_density_threshold")
            params["component_density_threshold"] = max(0.05, min(1.0, 0.65 if raw_density is None or raw_density == "" else float(raw_density)))
            params["component_max_queries"] = max(1, min(512, int(params.get("component_max_queries", 96) or 96)))
            params["component_max_depth"] = max(1, min(16, int(params.get("component_max_depth", 10) or 10)))
            raw_merge_gap = params.get("component_merge_gap_px")
            params["component_merge_gap_px"] = max(0, min(8, 1 if raw_merge_gap is None or raw_merge_gap == "" else int(raw_merge_gap)))
        elif observer_type == "rgb_discovery":
            if (
                output.kind not in {"entity_position", "presence_flag"}
                or (params.get("survey") is True and output.kind != "presence_flag")
                or params.get("motion", "any") not in {"left", "right", "any", "salient"}
                or params.get("shape") not in {None, "square", "wide", "ring"}
            ):
                raise ValueError("invalid RGB discovery profile")
        elif observer_type == RGB_PATCH_TEMPLATE_OBSERVER:
            mode = params.get("template_match_mode", SCENE_ENTITY_TEMPLATE_MATCH_MODES[0])
            if mode not in SCENE_ENTITY_TEMPLATE_MATCH_MODES:
                raise ValueError(f"unsupported PNG template_match_mode: {mode!r}")
            if params.get("template_path"):
                params["template_path"] = str(params["template_path"])
            else:
                params["template_rgb"] = _template_rgb(params.get("template_rgb"))
            params["minimum_similarity"] = max(0.0, min(1.0, float(params.get("minimum_similarity", 0.98) or 0.0)))
            params["anchor_tolerance"] = max(0, min(255, int(params.get("anchor_tolerance", 24) or 0)))
            if not params.get("search_region_space"):
                params["search_region"] = _search_region(params.get("search_region"))
            if "reject_ambiguous" in params:
                params["reject_ambiguous"] = bool(params["reject_ambiguous"])
        elif observer_type == RGB_REGION_COVERAGE_OBSERVER:
            params["target_rgb"] = list(_rgb(params.get("target_rgb", (0, 0, 0))))
            params["tolerance"] = max(0, int(params.get("tolerance", 12) or 0))
            params["sample_region"] = _search_region(params.get("sample_region"))
            if params["sample_region"] is None:
                raise ValueError("rgb_region_coverage requires sample_region")
            if output.kind != "scalar_measurement":
                raise ValueError("rgb_region_coverage requires scalar_measurement output")
        elif observer_type in STRUCTURED_STATE_OBSERVERS:
            from automation_studio.structured_state_provider import validate_observer_params
            if output.kind == "entity_position":
                if output.position_anchor != "source" or not output.entity_id:
                    raise ValueError("structured_state_file requires entity_position with source anchor")
            elif output.kind not in {"scalar_measurement", "presence_flag"}:
                raise ValueError("structured_state_file supports entity_position, scalar_measurement, or presence_flag")
            params = validate_observer_params(params, observer_type, output_kind=output.kind)
        elif observer_type == OCR_TEXT_OBSERVER:
            if output.kind != "text_observation":
                raise ValueError("ocr_text requires text_observation output")
            region = _search_region(params.get("region"))
            if region is None:
                raise ValueError("ocr_text requires explicit bounded region")
            params["region"] = region
            backend_id = str(params.get("backend_id", "auto") or "auto").strip().lower()
            if backend_id not in {"auto", "rapidocr", "tesseract_cli"}:
                raise ValueError(f"ocr_text backend_id unsupported: {backend_id}")
            params["backend_id"] = backend_id
            from automation_studio.ocr_languages import normalize_ocr_languages

            params["languages"] = list(
                normalize_ocr_languages(params.get("languages", "eng"))
            )
            match_mode = str(params.get("match_mode", "non_empty") or "non_empty")
            if match_mode not in {"non_empty", "contains", "equals", "regex", "always"}:
                raise ValueError(f"ocr_text match_mode unsupported: {match_mode}")
            params["match_mode"] = match_mode
            params["expected_text"] = str(params.get("expected_text", "") or "")
            params["case_sensitive"] = bool(params.get("case_sensitive", False))
            params["min_confidence"] = max(
                0.0, min(1.0, float(params.get("min_confidence", 0.0) or 0.0))
            )
            params["max_chars"] = max(
                1, min(100000, int(params.get("max_chars", 4096) or 4096))
            )
        elif observer_type == APPROVED_RGB_LINEAR_MODEL_OBSERVER:
            forbidden = {
                "model_path", "artifact_path", "sha256", "weights", "bias",
                "callable", "python_callable", "module", "module_path", "import_path",
                "code", "eval", "exec", "authorization_token",
            }
            present = sorted(forbidden.intersection(str(key) for key in params))
            if present:
                raise ValueError(f"approved model observer params contain runtime/model secrets: {present}")
            if output.kind != "presence_flag":
                raise ValueError("approved_rgb_linear_classifier requires presence_flag output")
            params = {}
        elif observer_type == YOLO_DETECT_OBSERVER:
            forbidden = {
                "model_path", "artifact_path", "sha256", "weights", "backend_id", "device",
                "callable", "python_callable", "module", "module_path", "import_path",
                "code", "eval", "exec", "authorization_token",
            }
            present = sorted(forbidden.intersection(str(key) for key in params))
            if present:
                raise ValueError(f"yolo_detect observer params contain runtime/model secrets: {present}")
            allowed = {"confidence_threshold", "iou_threshold", "max_detections", "class_filter",
                       "search_region", "search_region_space", "multi_instance"}
            unknown = sorted(set(str(key) for key in params) - allowed)
            if unknown:
                raise ValueError(f"yolo_detect observer params contain unsupported fields: {unknown}")
            if output.kind != "entity_position":
                raise ValueError("yolo_detect requires entity_position output")
            params["confidence_threshold"] = max(0.0, min(1.0, float(params.get("confidence_threshold", 0.25) or 0.0)))
            params["iou_threshold"] = max(0.0, min(1.0, float(params.get("iou_threshold", 0.45) or 0.0)))
            params["max_detections"] = max(1, min(2000, int(params.get("max_detections", 100) or 100)))
            raw_filter = params.get("class_filter", [])
            if isinstance(raw_filter, str):
                raw_filter = [item.strip() for item in raw_filter.replace(";", ",").split(",") if item.strip()]
            if not isinstance(raw_filter, (list, tuple, set)):
                raise ValueError("yolo_detect class_filter must be a list of numeric class ids")
            parsed_filter: list[int] = []
            for item in raw_filter:
                try:
                    class_id = int(item)
                except (TypeError, ValueError) as exc:
                    raise ValueError("yolo_detect class_filter must contain numeric class ids") from exc
                if class_id < 0:
                    raise ValueError("yolo_detect class_filter class ids must be >= 0")
                parsed_filter.append(class_id)
            params["class_filter"] = sorted(set(parsed_filter))
        else:
            raise ValueError(f"unsupported observer_type: {observer_type}")
        raw_min_interval = value.get("min_interval_ms", 0.0)
        if raw_min_interval is None:
            min_interval_ms = 0.0
        else:
            if isinstance(raw_min_interval, bool) or not isinstance(raw_min_interval, (int, float)):
                raise ValueError("observer min_interval_ms must be a finite number >= 0")
            min_interval_ms = float(raw_min_interval)
            if not math.isfinite(min_interval_ms) or min_interval_ms < 0.0:
                raise ValueError("observer min_interval_ms must be a finite number >= 0")
        raw_roi_dirty = value.get("roi_dirty_threshold", 0.0)
        if raw_roi_dirty is None:
            roi_dirty_threshold = 0.0
        else:
            if isinstance(raw_roi_dirty, bool) or not isinstance(raw_roi_dirty, (int, float)):
                raise ValueError("observer roi_dirty_threshold must be a finite number in [0.0, 1.0]")
            roi_dirty_threshold = float(raw_roi_dirty)
            if not math.isfinite(roi_dirty_threshold) or not (0.0 <= roi_dirty_threshold <= 1.0):
                raise ValueError("observer roi_dirty_threshold must be a finite number in [0.0, 1.0]")
        cadence_tier = str(value.get("cadence_tier", "l1") or "l1").strip().lower()
        if cadence_tier not in {"l1", "l2"}:
            raise ValueError(f"unsupported observer cadence_tier: {cadence_tier!r}")
        return cls(
            observer_id=str(value.get("observer_id", "") or ""),
            observer_type=observer_type,
            params=params,
            output=output,
            enabled=bool(value.get("enabled", True)),
            activation_scope=str(value.get("activation_scope", "") or ""),
            min_interval_ms=min_interval_ms,
            roi_dirty_threshold=roi_dirty_threshold,
            cadence_tier=cadence_tier,
        )

    @property
    def entity_role(self) -> str:
        return self.output.entity_role

    @property
    def entity_id(self) -> str:
        return self.output.entity_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "observer_id": self.observer_id,
            "observer_type": self.observer_type,
            **({"activation_scope": self.activation_scope} if self.activation_scope else {}),
            **({"min_interval_ms": float(self.min_interval_ms)} if self.min_interval_ms > 0.0 else {}),
            **({"roi_dirty_threshold": float(self.roi_dirty_threshold)} if self.roi_dirty_threshold > 0.0 else {}),
            **({"cadence_tier": self.cadence_tier} if self.cadence_tier != "l1" else {}),
            "params": dict(self.params),
            "output": self.output.to_dict(),
            "enabled": self.enabled,
        }


# Public compatibility alias retained for V4.233 imports.
ColorEntityObserverProfile = DeclarativeObserverProfile


@dataclass
class SceneFactDemand:
    """Narrow one Resident fresh cycle to registered, active read-only observers."""

    allowed: tuple[str, ...]
    paths: set[str]
    stop_reason: Callable[[], str]
    error: str = ""
    excluded: set[str] = field(default_factory=set)
    selected: dict[str, str] = field(default_factory=dict)
    alternatives: set[str] = field(default_factory=set)
    # Optional only during provider search. SC3 still requires every predicate
    # on the chosen route; it cannot infer a false value from an absent fact.
    candidates: set[str] = field(default_factory=set)
    unavailable: dict[str, str] = field(default_factory=dict)

    def help_required(self, missing):
        attempted = self.excluded.union(self.unavailable[p] for p in missing if self.unavailable.get(p))
        attempted.update(self.selected[p] for p in missing if p in self.selected)
        return ("STEPWISE_OBSERVATION_HELP_REQUIRED:missing=" + ",".join(sorted(missing))
                + ";attempted=" + ",".join(sorted(attempted)))

    @staticmethod
    def declared_paths(observer):
        output = observer.output
        if output.kind == "entity_position":
            return {f"observations.{observer.observer_id}.matched": "boolean"}
        path = output.scene_path
        if output.kind == "scalar_measurement":
            return {path: "object", path + ".value": "number"}
        if output.kind == "text_observation":
            return {path: "object", path + ".value": "string", path + ".remaining": "number"}
        return {path: "boolean"}

    def select(self, active):
        chosen = []
        for observer in active:
            key = observer.observer_id
            if not observer.enabled or key not in self.allowed or key in self.excluded:
                continue
            outputs = set(self.declared_paths(observer))
            needed = (self.paths | self.candidates) & outputs
            if needed.intersection(self.selected):
                self.alternatives.update(needed.intersection(self.selected))
            elif needed:
                self.selected.update(dict.fromkeys(needed, key))
                chosen.append(observer)
        return tuple(chosen)


# Scoped to the synchronous fresh call. Never change the shared profile or
# the observer set used by another thread (including low frequency capture).
resident_fact_demand: ContextVar[SceneFactDemand | None] = ContextVar("resident_fact_demand", default=None)


@dataclass(frozen=True)
class UnifiedPerceptionProfile:
    source_id: str
    observers: tuple[DeclarativeObserverProfile, ...]
    observation_mode: str = OBSERVER_SCENE_MODE
    observer_evaluation_mode: str = OBSERVER_EVALUATION_ALL
    coordinate_space: str = "toy_window_content"
    frame_max_age_ms: int = 1000
    event_ttl_ms: int = 1000
    state_ttl_ms: int = 1000
    target_loss_tolerance_frames: int = 0
    minimum_confidence: float = 0.5
    diagnostics: dict[str, Any] = field(default_factory=dict)
    capture_backend: dict[str, Any] = field(default_factory=dict)
    profile_id: str = ""
    scope: dict[str, Any] = field(default_factory=dict)
    model_binding: dict[str, Any] = field(default_factory=dict)
    model_bindings: tuple[dict[str, Any], ...] = ()
    context_activation: dict[str, Any] = field(default_factory=dict)
    schema_version: str = UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2
    # Legacy-only behavior projection fields. They are ignored for v0_2 profiles.
    move_requested: bool = False
    target_id: str = "target"
    stop_radius: float = 28.0
    observation_coordinate_space: str = ""
    coordinate_reference: dict[str, Any] = field(default_factory=dict)
    interrupt_mask_l1_observer_ids: tuple[str, ...] = ()

    @property
    def legacy_behavior_projection(self) -> bool:
        return self.schema_version == UNIFIED_PERCEPTION_LEGACY_PROFILE_SCHEMA

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "UnifiedPerceptionProfile":
        if not isinstance(value, dict):
            raise TypeError("perception_profile must be a dict")
        raw_observers = value.get("observers", [])
        if not isinstance(raw_observers, list):
            raise TypeError("perception_profile.observers must be a list")
        observers = tuple(DeclarativeObserverProfile.from_dict(dict(item)) for item in raw_observers)
        from automation_studio.position_reference import coordinate_reference, observation_coordinate_space
        position_space = str(value.get("coordinate_space", "toy_window_content") or "toy_window_content")
        reference = coordinate_reference(position_space, value.get("coordinate_reference"))
        observation_space = observation_coordinate_space(position_space, reference, str(value.get("observation_coordinate_space", "") or ""))
        for observer in observers:
            if position_space == "world" and observer.enabled and observer.observer_type not in STRUCTURED_STATE_OBSERVERS:
                raise ValueError("world profile requires observers with an explicit world position contract")
            if observer.enabled and observer.observer_type in STRUCTURED_STATE_OBSERVERS:
                if observer.params["coordinate_space"] != value.get("coordinate_space"):
                    raise ValueError("structured_state_file coordinate_space must match perception_profile")
                if observer.params.get("coordinate_reference", {}) != reference:
                    raise ValueError("observer coordinate_reference must match perception_profile")
        enabled = tuple(item for item in observers if item.enabled)
        observation_mode = str(value.get("observation_mode", OBSERVER_SCENE_MODE) or OBSERVER_SCENE_MODE)
        if observation_mode not in SUPPORTED_OBSERVATION_MODES:
            raise ValueError(f"unsupported perception observation_mode: {observation_mode}")
        if observation_mode == OBSERVER_SCENE_MODE and not enabled:
            raise ValueError("perception_profile requires at least one enabled observer")
        if observation_mode == FRAME_PROBE_ONLY_MODE and enabled:
            raise ValueError("frame_probe_only perception_profile must not define enabled observers")
        observer_evaluation_mode = str(
            value.get("observer_evaluation_mode", OBSERVER_EVALUATION_ALL)
            or OBSERVER_EVALUATION_ALL
        )
        if observer_evaluation_mode not in SUPPORTED_OBSERVER_EVALUATION_MODES:
            raise ValueError(
                f"unsupported perception observer_evaluation_mode: {observer_evaluation_mode}"
            )
        if observation_mode == FRAME_PROBE_ONLY_MODE and observer_evaluation_mode != OBSERVER_EVALUATION_ALL:
            raise ValueError("frame_probe_only perception_profile cannot short-circuit observers")
        ids = [item.observer_id for item in enabled]
        if not all(ids) or len(set(ids)) != len(ids):
            raise ValueError("observer_id values must be non-empty and unique")
        schema = str(value.get("schema_version", UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2) or UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2)
        if schema not in {UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2, UNIFIED_PERCEPTION_LEGACY_PROFILE_SCHEMA}:
            raise ValueError(f"unsupported perception profile schema: {schema}")
        if schema == UNIFIED_PERCEPTION_LEGACY_PROFILE_SCHEMA:
            entity_roles = {item.output.entity_role for item in enabled if item.output.kind == "entity_position"}
            if "player" not in entity_roles or "target" not in entity_roles:
                raise ValueError("legacy perception_profile requires player and target observers")
        diagnostics = value.get("diagnostics", {})
        if diagnostics in (None, ""):
            diagnostics = {}
        if not isinstance(diagnostics, Mapping):
            raise TypeError("perception_profile.diagnostics must be an object")
        capture_backend = value.get("capture_backend", {})
        if capture_backend in (None, ""):
            capture_backend = {}
        if not isinstance(capture_backend, Mapping):
            raise TypeError("perception_profile.capture_backend must be an object")
        scope = value.get("scope", {})
        if scope in (None, ""):
            scope = {}
        if not isinstance(scope, Mapping):
            raise TypeError("perception_profile.scope must be an object")
        model_binding = value.get("model_binding", {})
        if model_binding in (None, ""):
            model_binding = {}
        if not isinstance(model_binding, Mapping):
            raise TypeError("perception_profile.model_binding must be an object")
        if model_binding:
            allowed_binding_fields = {"model_resource_id", "model_role", "scope"}
            unknown_binding_fields = set(model_binding) - allowed_binding_fields
            if unknown_binding_fields:
                raise ValueError(
                    "perception_profile.model_binding contains unsupported fields: "
                    + ", ".join(sorted(str(item) for item in unknown_binding_fields))
                )
            if not str(model_binding.get("model_resource_id", "") or ""):
                raise ValueError("perception_profile.model_binding.model_resource_id is required")
            if not str(model_binding.get("model_role", "") or ""):
                raise ValueError("perception_profile.model_binding.model_role is required")
            binding_scope = model_binding.get("scope", scope)
            if not isinstance(binding_scope, Mapping):
                raise TypeError("perception_profile.model_binding.scope must be an object")
            model_binding = {
                "model_resource_id": str(model_binding.get("model_resource_id", "") or ""),
                "model_role": str(model_binding.get("model_role", "") or ""),
                "scope": dict(binding_scope),
            }
        raw_model_bindings = value.get("model_bindings", [])
        if raw_model_bindings in (None, ""):
            raw_model_bindings = []
        if not isinstance(raw_model_bindings, list):
            raise TypeError("perception_profile.model_bindings must be a list")
        if model_binding and raw_model_bindings:
            raise ValueError("perception_profile may define model_binding or model_bindings, not both")
        model_bindings: list[dict[str, Any]] = []
        seen_binding_observers: set[str] = set()
        enabled_by_id = {item.observer_id: item for item in enabled}
        model_backed_types = {APPROVED_RGB_LINEAR_MODEL_OBSERVER, YOLO_DETECT_OBSERVER}
        for index, raw_binding in enumerate(raw_model_bindings):
            if not isinstance(raw_binding, Mapping):
                raise TypeError(f"perception_profile.model_bindings[{index}] must be an object")
            allowed_binding_fields = {"observer_id", "model_resource_id", "model_role", "scope"}
            unknown_binding_fields = set(raw_binding) - allowed_binding_fields
            if unknown_binding_fields:
                raise ValueError(
                    f"perception_profile.model_bindings[{index}] contains unsupported fields: "
                    + ", ".join(sorted(str(item) for item in unknown_binding_fields))
                )
            observer_id = str(raw_binding.get("observer_id", "") or "").strip()
            model_resource_id = str(raw_binding.get("model_resource_id", "") or "").strip()
            model_role = str(raw_binding.get("model_role", "") or "").strip()
            if not observer_id:
                raise ValueError(f"perception_profile.model_bindings[{index}].observer_id is required")
            if observer_id in seen_binding_observers:
                raise ValueError(f"perception_profile.model_bindings duplicate observer_id: {observer_id}")
            if not model_resource_id:
                raise ValueError(f"perception_profile.model_bindings[{index}].model_resource_id is required")
            if not model_role:
                raise ValueError(f"perception_profile.model_bindings[{index}].model_role is required")
            target_observer = enabled_by_id.get(observer_id)
            if target_observer is None:
                raise ValueError(f"perception_profile.model_bindings references unknown enabled observer_id: {observer_id}")
            if target_observer.observer_type not in model_backed_types:
                raise ValueError(
                    f"perception_profile.model_bindings observer_id {observer_id!r} is not model-backed"
                )
            binding_scope = raw_binding.get("scope", scope)
            if not isinstance(binding_scope, Mapping):
                raise TypeError(f"perception_profile.model_bindings[{index}].scope must be an object")
            model_bindings.append({
                "observer_id": observer_id,
                "model_resource_id": model_resource_id,
                "model_role": model_role,
                "scope": dict(binding_scope),
            })
            seen_binding_observers.add(observer_id)

        raw_context_activation = value.get("context_activation", {})
        if raw_context_activation in (None, ""):
            raw_context_activation = {}
        if not isinstance(raw_context_activation, Mapping):
            raise TypeError("perception_profile.context_activation must be an object")
        context_activation: dict[str, Any] = {}
        if raw_context_activation:
            allowed_context_activation_fields = {"schema_version", "mode", "scope_keys", "require_fresh_context"}
            unknown_context_activation_fields = set(raw_context_activation) - allowed_context_activation_fields
            if unknown_context_activation_fields:
                raise ValueError(
                    "perception_profile.context_activation contains unsupported fields: "
                    + ", ".join(sorted(str(item) for item in unknown_context_activation_fields))
                )
            activation_schema = str(
                raw_context_activation.get("schema_version", OBSERVER_CONTEXT_ACTIVATION_SCHEMA)
                or OBSERVER_CONTEXT_ACTIVATION_SCHEMA
            )
            if activation_schema != OBSERVER_CONTEXT_ACTIVATION_SCHEMA:
                raise ValueError(
                    f"perception_profile.context_activation.schema_version must equal {OBSERVER_CONTEXT_ACTIVATION_SCHEMA!r}"
                )
            activation_mode = str(
                raw_context_activation.get("mode", OBSERVER_CONTEXT_ACTIVATION_ALL)
                or OBSERVER_CONTEXT_ACTIVATION_ALL
            )
            if activation_mode not in SUPPORTED_OBSERVER_CONTEXT_ACTIVATION_MODES:
                raise ValueError(f"unsupported perception context_activation.mode: {activation_mode}")
            raw_scope_keys = raw_context_activation.get("scope_keys", list(DEFAULT_OBSERVER_CONTEXT_SCOPE_KEYS))
            if not isinstance(raw_scope_keys, list):
                raise TypeError("perception_profile.context_activation.scope_keys must be a list")
            scope_keys = tuple(str(item or "").strip() for item in raw_scope_keys)
            if any(not item for item in scope_keys) or len(set(scope_keys)) != len(scope_keys):
                raise ValueError("perception_profile.context_activation.scope_keys must be unique non-empty strings")
            if activation_mode == OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE and not scope_keys:
                raise ValueError("binding_scope context activation requires at least one scope key")
            context_activation = {
                "schema_version": activation_schema,
                "mode": activation_mode,
                "scope_keys": list(scope_keys),
                "require_fresh_context": bool(raw_context_activation.get("require_fresh_context", True)),
            }
        raw_irq_ids = value.get("interrupt_mask_l1_observer_ids", ())
        if raw_irq_ids in (None, ""):
            irq_ids: tuple[str, ...] = ()
        elif isinstance(raw_irq_ids, (list, tuple)):
            irq_ids = tuple(str(item or "").strip() for item in raw_irq_ids if str(item or "").strip())
            unknown_irq = [oid for oid in irq_ids if oid not in enabled_by_id]
            if unknown_irq:
                raise ValueError(f"perception_profile.interrupt_mask_l1_observer_ids unknown: {unknown_irq}")
        else:
            raise TypeError("perception_profile.interrupt_mask_l1_observer_ids must be a list")
        return cls(
            source_id=str(value.get("source_id", "unified_perception") or "unified_perception"),
            observers=enabled,
            observation_mode=observation_mode,
            observer_evaluation_mode=observer_evaluation_mode,
            coordinate_space=position_space,
            observation_coordinate_space=observation_space if position_space == "world" else "",
            coordinate_reference=reference,
            frame_max_age_ms=max(1, int(value.get("frame_max_age_ms", 1000) or 1)),
            event_ttl_ms=max(1, int(value.get("event_ttl_ms", 1000) or 1)),
            state_ttl_ms=max(1, int(value.get("state_ttl_ms", 1000) or 1)),
            target_loss_tolerance_frames=max(0, int(value.get("target_loss_tolerance_frames", 0) or 0)),
            minimum_confidence=max(0.0, min(1.0, float(value.get("minimum_confidence", 0.5) or 0.0))),
            diagnostics=dict(diagnostics),
            capture_backend=dict(capture_backend),
            profile_id=str(value.get("profile_id", "") or ""),
            scope=dict(scope),
            model_binding=dict(model_binding),
            model_bindings=tuple(dict(item) for item in model_bindings),
            context_activation=dict(context_activation),
            schema_version=schema,
            move_requested=bool(value.get("move_requested", False)),
            target_id=str(value.get("target_id", "target") or "target"),
            stop_radius=max(0.0, float(value.get("stop_radius", 28.0) or 0.0)),
            interrupt_mask_l1_observer_ids=irq_ids,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "source_id": self.source_id,
            "observers": [item.to_dict() for item in self.observers],
            "observation_mode": self.observation_mode,
            "coordinate_space": self.coordinate_space,
            "frame_max_age_ms": self.frame_max_age_ms,
            "event_ttl_ms": self.event_ttl_ms,
            "state_ttl_ms": self.state_ttl_ms,
            "target_loss_tolerance_frames": self.target_loss_tolerance_frames,
            "minimum_confidence": self.minimum_confidence,
            "diagnostics": dict(self.diagnostics),
            "capture_backend": dict(self.capture_backend),
            "schema_version": self.schema_version,
            "legacy_behavior_projection": self.legacy_behavior_projection,
        }
        if self.observer_evaluation_mode != OBSERVER_EVALUATION_ALL:
            payload["observer_evaluation_mode"] = self.observer_evaluation_mode
        if self.profile_id:
            payload["profile_id"] = self.profile_id
        if self.scope:
            payload["scope"] = dict(self.scope)
        if self.model_binding:
            payload["model_binding"] = dict(self.model_binding)
        if self.model_bindings:
            payload["model_bindings"] = [dict(item) for item in self.model_bindings]
        if self.context_activation:
            payload["context_activation"] = dict(self.context_activation)
        if self.coordinate_reference:
            payload["coordinate_reference"] = dict(self.coordinate_reference)
            payload["observation_coordinate_space"] = self.observation_coordinate_space
        if self.interrupt_mask_l1_observer_ids:
            payload["interrupt_mask_l1_observer_ids"] = list(self.interrupt_mask_l1_observer_ids)
        return payload


@dataclass(frozen=True)
class ObserverInstanceResult:
    instance_id: str
    point_x: float
    point_y: float
    bbox: tuple[int, int, int, int]
    match_count: int
    confidence: float
    reason: str = "matched"
    class_id: int | None = None
    model_class_id: int | None = None
    class_label: str = ""
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, output: ObserverOutputProfile | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "instance_id": str(self.instance_id),
            "point": {"x": float(self.point_x), "y": float(self.point_y)},
            "box": {
                "x": int(self.bbox[0]),
                "y": int(self.bbox[1]),
                "width": int(self.bbox[2]),
                "height": int(self.bbox[3]),
            },
            "match_count": int(self.match_count),
            "score": float(self.confidence),
            "confidence": float(self.confidence),
            "reason": str(self.reason),
        }
        if self.class_id is not None:
            payload["class_id"] = int(self.class_id)
        if self.model_class_id is not None:
            payload["model_class_id"] = int(self.model_class_id)
        if self.class_label:
            payload["class_label"] = str(self.class_label)
        if self.attributes:
            payload["attributes"] = dict(self.attributes)
        if output is not None:
            base_entity_id = str(output.entity_id or output.entity_role or "entity")
            instance_entity_id = f"{base_entity_id}:{self.instance_id}"
            payload.update({
                "entity_role": output.entity_role,
                "entity_id": instance_entity_id,
                "output": {**output.to_dict(), "entity_id": instance_entity_id},
            })
        return payload


@dataclass(frozen=True)
class ObserverResult:
    matched: bool
    observer_id: str
    observer_type: str
    output: ObserverOutputProfile
    point_x: float | None = None
    point_y: float | None = None
    bbox: tuple[int, int, int, int] | None = None
    match_count: int = 0
    confidence: float = 0.0
    scalar_value: float | None = None
    sample_count: int = 0
    reason: str = ""
    instances: tuple[ObserverInstanceResult, ...] = ()
    aggregate_match_count: int = 0
    component_extraction_complete: bool = True
    authoritative_negative: bool = False
    authoritative_absence: bool = False
    negative_confidence: float = 0.0
    source_metadata: dict[str, Any] = field(default_factory=dict)
    text_value: str = ""
    text_lines: tuple[str, ...] = ()
    text_words: tuple[dict[str, Any], ...] = ()
    text_boxes: tuple[dict[str, Any], ...] = ()
    # Optional producer time, on the existing monotonic evidence clock. None
    # preserves the image observer's observation-cycle timestamp and TTL.
    observed_at_monotonic: float | None = None
    evidence_ttl_ms: int | None = None
    coordinate_reference: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "matched": self.matched,
            "observer_id": self.observer_id,
            "observer_type": self.observer_type,
            "output": self.output.to_dict(),
            "entity_role": self.output.entity_role,
            "entity_id": self.output.entity_id,
            "point": ({"x": self.point_x, "y": self.point_y} if self.point_x is not None and self.point_y is not None else None),
            "box": ({"x": self.bbox[0], "y": self.bbox[1], "width": self.bbox[2], "height": self.bbox[3]} if self.bbox else None),
            "match_count": int(self.match_count),
            "aggregate_match_count": int(self.aggregate_match_count or self.match_count),
            "instance_count": len(self.instances),
            "instances": [item.to_dict(self.output) for item in self.instances],
            "component_extraction_complete": bool(self.component_extraction_complete),
            "authoritative_negative": bool(self.authoritative_negative),
            "authoritative_absence": bool(self.authoritative_absence),
            "negative_confidence": float(self.negative_confidence),
            "score": float(self.confidence),
            "confidence": float(self.confidence),
            "measurement": ({"value": float(self.scalar_value), "unit": self.output.measurement_unit} if self.scalar_value is not None else None),
            "sample_count": int(self.sample_count),
            "reason": self.reason,
            "source_metadata": dict(self.source_metadata),
            **({"coordinate_reference": dict(self.coordinate_reference)} if self.coordinate_reference else {}),
        }
        if self.output.kind == "text_observation":
            payload.update(
                {
                    "text": str(self.text_value),
                    "lines": list(self.text_lines),
                    "words": [dict(item) for item in self.text_words],
                    "boxes": [dict(item) for item in self.text_boxes],
                }
            )
        return payload


ColorObservation = ObserverResult


def _project_observation_to_frame_coordinate_space(
    observation: ObserverResult,
    frame: BusFrameSnapshot,
    *,
    coordinate_space: str,
) -> ObserverResult:
    """Project ROI-local observer geometry into the declared absolute frame space."""
    if observation.observer_type in STRUCTURED_STATE_OBSERVERS:
        return observation  # Already declared in the exact CaptureSource space.
    if not observation.matched or str(coordinate_space or "") != "screen":
        return observation
    region = tuple(int(value) for value in (frame.capture_region or (0, 0, *frame.content_size)))
    if len(region) != 4:
        return observation
    offset_x, offset_y = region[0], region[1]
    if offset_x == 0 and offset_y == 0:
        return observation
    bbox = observation.bbox
    projected_bbox = (bbox[0] + offset_x, bbox[1] + offset_y, bbox[2], bbox[3]) if bbox is not None else None
    projected_instances = tuple(
        replace(
            item,
            point_x=item.point_x + offset_x,
            point_y=item.point_y + offset_y,
            bbox=(item.bbox[0] + offset_x, item.bbox[1] + offset_y, item.bbox[2], item.bbox[3]),
        )
        for item in observation.instances
    )

    def _project_text_box(raw: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(raw)
        if all(key in value for key in ("x", "y")):
            value["x"] = float(value.get("x", 0.0) or 0.0) + offset_x
            value["y"] = float(value.get("y", 0.0) or 0.0) + offset_y
        if "left" in value:
            value["left"] = float(value.get("left", 0.0) or 0.0) + offset_x
        if "top" in value:
            value["top"] = float(value.get("top", 0.0) or 0.0) + offset_y
        if "right" in value:
            value["right"] = float(value.get("right", 0.0) or 0.0) + offset_x
        if "bottom" in value:
            value["bottom"] = float(value.get("bottom", 0.0) or 0.0) + offset_y
        if "center_x" in value:
            value["center_x"] = float(value.get("center_x", 0.0) or 0.0) + offset_x
        if "center_y" in value:
            value["center_y"] = float(value.get("center_y", 0.0) or 0.0) + offset_y
        return value

    projected_words: list[dict[str, Any]] = []
    for raw_word in observation.text_words:
        word = dict(raw_word)
        if isinstance(word.get("box"), Mapping):
            word["box"] = _project_text_box(word["box"])
        projected_words.append(word)
    projected_text_boxes = tuple(
        _project_text_box(item) for item in observation.text_boxes
    )
    return replace(
        observation,
        point_x=(observation.point_x + offset_x if observation.point_x is not None else None),
        point_y=(observation.point_y + offset_y if observation.point_y is not None else None),
        bbox=projected_bbox,
        instances=projected_instances,
        text_words=tuple(projected_words),
        text_boxes=projected_text_boxes,
    )


def _extract_roi_dirty_sample(
    frame: BusFrameSnapshot,
    observer: DeclarativeObserverProfile,
) -> bytes | None:
    """Extract a bounded subsampled byte grid (<= 32x32) from the observer's ROI for O(1) dirty-bit comparison."""
    payload = frame.payload or b""
    width, height = int(frame.content_size[0]), int(frame.content_size[1])
    if width <= 0 or height <= 0 or not payload:
        return None
    fmt = str(frame.pixel_format or "").lower()
    channels = (
        4
        if fmt in {"rgba", "bgra", "rgba8", "bgra8", "rgba32", "bgra32"}
        else (3 if fmt in {"rgb", "rgb8", "rgb24", "bgr", "bgr8", "bgr24"} else 0)
    )
    if channels == 0 or len(payload) < width * height * channels:
        return None
    roi = (
        observer.params.get("search_region")
        or observer.params.get("sample_region")
        or observer.params.get("region")
    )
    if isinstance(roi, Mapping):
        rx = max(0, min(width - 1, int(roi.get("x", 0) or 0)))
        ry = max(0, min(height - 1, int(roi.get("y", 0) or 0)))
        rw = max(1, min(width - rx, int(roi.get("width", width) or width)))
        rh = max(1, min(height - ry, int(roi.get("height", height) or height)))
    else:
        rx, ry, rw, rh = 0, 0, width, height
    step_x = max(1, rw // 32)
    step_y = max(1, rh // 32)
    mv = memoryview(payload)
    stride = width * channels
    out = bytearray()
    for y in range(ry, ry + rh, step_y):
        row_off = y * stride
        for x in range(rx, rx + rw, step_x):
            off = row_off + x * channels
            out.extend(mv[off : off + 3])
    return bytes(out)


def _roi_dirty_delta(prev_sample: bytes, curr_sample: bytes) -> float:
    if not prev_sample or len(prev_sample) != len(curr_sample):
        return 1.0
    if prev_sample == curr_sample:
        return 0.0
    total = sum(abs(a - b) for a, b in zip(prev_sample, curr_sample))
    return total / (255.0 * float(len(prev_sample)))


def _component_instance_id(index: int, bbox: tuple[int, int, int, int], match_count: int) -> str:
    # Frame-local identity is geometry-derived rather than list-order-derived so
    # adding an unrelated component earlier in sort order does not rename every
    # surviving detection. Cross-frame continuity still belongs to TemporalSceneState.
    digest = hashlib.sha256(f"{bbox!r}:{int(match_count)}".encode("utf-8")).hexdigest()[:16]
    return f"instance_{digest}"


def _scene_entity_local_region(observer, frame):
    space = observer.params.get("search_region_space")
    if not space:
        return observer
    if space == "active_target_client":
        client = dict(frame.metadata).get("target_handoff_client_rect")
        if not client:
            raise ValueError(f"DESKTOP_HANDOFF_ACTIVE_TARGET_REQUIRED:{observer.observer_id}")
        region = dict(zip(("x", "y", "width", "height"), map(int, client.split(",")), strict=True))
    else:
        region = dict(observer.params["search_region"])
    if space != "capture":
        region["x"] -= frame.capture_region[0]
        region["y"] -= frame.capture_region[1]
    x, y, w, h = (region[key] for key in ("x", "y", "width", "height"))
    if not (0 <= x < x+w <= frame.content_size[0] and 0 <= y < y+h <= frame.content_size[1]):
        raise ValueError(f"SCENE_ENTITY_ROI_OUTSIDE_CAPTURE:{observer.observer_id}")
    return replace(observer, params=dict(observer.params, search_region=region))


def _component_instances_from_points(
    points: Iterable[tuple[int, int]],
    *,
    min_pixels: int,
    max_instances: int,
    connectivity: int,
) -> tuple[tuple[ObserverInstanceResult, ...], bool, int]:
    remaining = {(int(x), int(y)) for x, y in points}
    aggregate_match_count = len(remaining)
    neighbor_offsets = (
        ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1))
        if int(connectivity) == 8
        else ((-1, 0), (1, 0), (0, -1), (0, 1))
    )
    components: list[tuple[tuple[int, int, int, int], int, float, float, float]] = []
    for seed in sorted(remaining, key=lambda item: (item[1], item[0])):
        if seed not in remaining:
            continue
        queue = deque([seed])
        remaining.remove(seed)
        count = sum_x = sum_y = 0
        min_x = min_y = 2**31 - 1
        max_x = max_y = -1
        while queue:
            x, y = queue.popleft()
            count += 1
            sum_x += x
            sum_y += y
            min_x, min_y = min(min_x, x), min(min_y, y)
            max_x, max_y = max(max_x, x), max(max_y, y)
            for dx, dy in neighbor_offsets:
                neighbor = (x + dx, y + dy)
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    queue.append(neighbor)
        if count < int(min_pixels):
            continue
        bbox = (min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)
        confidence = max(0.01, min(1.0, count / float(max(1, bbox[2] * bbox[3]))))
        components.append((bbox, count, sum_x / count, sum_y / count, confidence))
    components.sort(key=lambda item: (item[0][1], item[0][0], item[0][3], item[0][2], -item[1]))
    if len(components) > int(max_instances):
        return (), False, aggregate_match_count
    return tuple(
        ObserverInstanceResult(
            instance_id=_component_instance_id(index, bbox, count),
            point_x=point_x,
            point_y=point_y,
            bbox=bbox,
            match_count=count,
            confidence=confidence,
            reason="cpu_connected_component",
        )
        for index, (bbox, count, point_x, point_y, confidence) in enumerate(components)
    ), True, aggregate_match_count


def _component_instances_from_mask(
    mask: Any,
    *,
    min_pixels: int,
    max_instances: int,
    connectivity: int,
) -> tuple[tuple[ObserverInstanceResult, ...], bool, int]:
    """Extract exact CPU connected components from one boolean mask.

    OpenCV is used when available.  The sparse Python fallback exists for the
    headless/test path and preserves the same deterministic ordering.  This
    function never invents cross-frame identity; TemporalSceneState owns that.
    """

    import numpy as np  # type: ignore

    bool_mask = np.asarray(mask, dtype=np.uint8)
    aggregate_match_count = int(np.count_nonzero(bool_mask))
    components: list[tuple[tuple[int, int, int, int], int, float, float, float]] = []
    try:
        import cv2  # type: ignore

        label_count, _labels, stats, centroids = cv2.connectedComponentsWithStats(
            bool_mask,
            connectivity=8 if int(connectivity) == 8 else 4,
        )
        for label in range(1, int(label_count)):
            count = int(stats[label, cv2.CC_STAT_AREA])
            if count < int(min_pixels):
                continue
            x = int(stats[label, cv2.CC_STAT_LEFT])
            y = int(stats[label, cv2.CC_STAT_TOP])
            width = int(stats[label, cv2.CC_STAT_WIDTH])
            height = int(stats[label, cv2.CC_STAT_HEIGHT])
            confidence = max(0.01, min(1.0, count / float(max(1, width * height))))
            components.append(((x, y, width, height), count, float(centroids[label][0]), float(centroids[label][1]), confidence))
    except Exception:
        ys, xs = np.nonzero(bool_mask)
        remaining = {(int(x), int(y)) for x, y in zip(xs.tolist(), ys.tolist())}
        neighbor_offsets = (
            ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1))
            if int(connectivity) == 8
            else ((-1, 0), (1, 0), (0, -1), (0, 1))
        )
        for seed in sorted(remaining, key=lambda item: (item[1], item[0])):
            if seed not in remaining:
                continue
            queue = deque([seed])
            remaining.remove(seed)
            count = 0
            sum_x = 0
            sum_y = 0
            min_x = min_y = 2**31 - 1
            max_x = max_y = -1
            while queue:
                x, y = queue.popleft()
                count += 1
                sum_x += x
                sum_y += y
                min_x, min_y = min(min_x, x), min(min_y, y)
                max_x, max_y = max(max_x, x), max(max_y, y)
                for dx, dy in neighbor_offsets:
                    neighbor = (x + dx, y + dy)
                    if neighbor in remaining:
                        remaining.remove(neighbor)
                        queue.append(neighbor)
            if count < int(min_pixels):
                continue
            bbox = (min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)
            confidence = max(0.01, min(1.0, count / float(max(1, bbox[2] * bbox[3]))))
            components.append((bbox, count, sum_x / count, sum_y / count, confidence))

    components.sort(key=lambda item: (item[0][1], item[0][0], item[0][3], item[0][2], -item[1]))
    complete = len(components) <= int(max_instances)
    if not complete:
        return (), False, aggregate_match_count
    instances = tuple(
        ObserverInstanceResult(
            instance_id=_component_instance_id(index, bbox, count),
            point_x=point_x,
            point_y=point_y,
            bbox=bbox,
            match_count=count,
            confidence=confidence,
            reason="cpu_connected_component",
        )
        for index, (bbox, count, point_x, point_y, confidence) in enumerate(components)
    )
    return instances, True, aggregate_match_count


def _observe_rgb_color(frame: BusFrameSnapshot, profile: DeclarativeObserverProfile, timing_ms: dict[str, float] | None = None) -> ObserverResult:
    width, height = map(int, frame.content_size)
    expected_size = profile.params.get('expected_content_size')
    expected_region = profile.params.get('expected_capture_region')
    if ((expected_size is not None and list(expected_size) != [width, height])
            or (expected_region is not None and list(expected_region) != list(frame.capture_region))):
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output,
                              reason="navigation_authoring_geometry_changed")
    payload = frame.payload or b""
    if width <= 0 or height <= 0 or len(payload) < width * height * 3:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output, reason="frame_payload_missing")
    fmt = str(frame.pixel_format or "").lower()
    if fmt not in {"rgb", "rgb8", "rgb24"}:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output, reason=f"unsupported_pixel_format:{fmt}")
    tr, tg, tb = _rgb(profile.params.get("target_rgb"))
    tolerance = int(profile.params.get("tolerance", 12))
    min_pixels = int(profile.params.get("min_pixels", 8))
    multi_instance = bool(profile.params.get("multi_instance", False))
    component_min_pixels = int(profile.params.get("component_min_pixels", min_pixels) or min_pixels)
    component_max_instances = int(profile.params.get("component_max_instances", 64) or 64)
    component_connectivity = int(profile.params.get("component_connectivity", 8) or 8)
    count = sx = sy = 0
    min_x, min_y, max_x, max_y = width, height, -1, -1
    instances: tuple[ObserverInstanceResult, ...] = ()
    aggregate_match_count = 0
    component_complete = True
    roi = profile.params.get("search_region")
    preprocess_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
    try:
        import numpy as np  # type: ignore
        image = np.frombuffer(payload, dtype=np.uint8, count=width * height * 3).reshape((height, width, 3))
        target = (tr, tg, tb)
        if timing_ms is not None:
            timing_ms["observer_preprocess_ms"] = elapsed_ms(preprocess_started_ns, time.perf_counter_ns())
        match_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        try:
            import cv2
        except ImportError:
            cv2 = None
            mask = np.all(np.abs(image.astype(np.int16) - np.asarray(target, dtype=np.int16)) <= tolerance, axis=2)
        else:
            mask = cv2.inRange(image, tuple(c - tolerance for c in target),
                               tuple(c + tolerance for c in target))
        if roi:
            x, y, w, h = (roi[key] for key in ("x", "y", "width", "height"))
            limited_mask = np.zeros_like(mask)
            limited_mask[y:y+h, x:x+w] = mask[y:y+h, x:x+w]
            mask = limited_mask
        if multi_instance:
            instances, component_complete, aggregate_match_count = _component_instances_from_mask(
                mask,
                min_pixels=component_min_pixels,
                max_instances=component_max_instances,
                connectivity=component_connectivity,
            )
            count = aggregate_match_count
        else:
            if cv2 is None:
                ys, xs = np.nonzero(mask)
            else:
                points = cv2.findNonZero(mask)
                if points is None:
                    xs = ys = np.empty(0, dtype=np.int32)
                else:
                    xs, ys = points[:, 0].T
            count = int(xs.size)
            if count:
                sx, sy = int(xs.sum()), int(ys.sum())
                min_x, max_x, min_y, max_y = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
        if timing_ms is not None:
            timing_ms["observer_match_ms"] = elapsed_ms(match_started_ns, time.perf_counter_ns())
    except Exception:
        fallback_preprocess_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        view = memoryview(payload)
        matched_points: list[tuple[int, int]] = []
        if timing_ms is not None:
            timing_ms["observer_preprocess_ms"] = elapsed_ms(fallback_preprocess_started_ns, time.perf_counter_ns())
        match_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        for y in range(height):
            for x in range(width):
                if roi and not (roi["x"] <= x < roi["x"] + roi["width"]
                                and roi["y"] <= y < roi["y"] + roi["height"]):
                    continue
                idx = (y * width + x) * 3
                r, g, b = int(view[idx]), int(view[idx + 1]), int(view[idx + 2])
                if abs(r - tr) <= tolerance and abs(g - tg) <= tolerance and abs(b - tb) <= tolerance:
                    count += 1
                    sx += x
                    sy += y
                    min_x, min_y, max_x, max_y = min(min_x, x), min(min_y, y), max(max_x, x), max(max_y, y)
                    if multi_instance:
                        matched_points.append((x, y))
        if multi_instance:
            instances, component_complete, aggregate_match_count = _component_instances_from_points(
                matched_points,
                min_pixels=component_min_pixels,
                max_instances=component_max_instances,
                connectivity=component_connectivity,
            )
        if timing_ms is not None:
            timing_ms["observer_match_ms"] = elapsed_ms(match_started_ns, time.perf_counter_ns())

    if multi_instance:
        if not component_complete:
            return ObserverResult(
                False, profile.observer_id, profile.observer_type, profile.output,
                match_count=count, aggregate_match_count=aggregate_match_count or count,
                reason="component_instance_limit_exceeded",
                component_extraction_complete=False,
            )
        if not instances:
            return ObserverResult(
                False, profile.observer_id, profile.observer_type, profile.output,
                match_count=count, aggregate_match_count=aggregate_match_count or count,
                reason="color_components_missing_or_below_min_pixels",
                instances=(),
                authoritative_negative=(profile.output.kind == "presence_flag"),
                authoritative_absence=(profile.output.kind == "entity_position"),
                negative_confidence=1.0,
            )
        first = instances[0]
        return ObserverResult(
            True, profile.observer_id, profile.observer_type, profile.output,
            point_x=first.point_x, point_y=first.point_y, bbox=first.bbox,
            match_count=first.match_count, confidence=first.confidence,
            reason="multi_instance_matched", instances=instances,
            aggregate_match_count=aggregate_match_count or sum(item.match_count for item in instances),
            component_extraction_complete=True,
        )

    if count < min_pixels:
        return ObserverResult(
            False, profile.observer_id, profile.observer_type, profile.output,
            match_count=count, reason="color_target_missing_or_below_min_pixels",
            authoritative_negative=(profile.output.kind == "presence_flag"),
            authoritative_absence=(profile.output.kind == "entity_position"),
            negative_confidence=1.0,
        )
    bbox = (min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)
    confidence = max(0.01, min(1.0, float(count) / float(max(1, bbox[2] * bbox[3]))))
    return ObserverResult(True, profile.observer_id, profile.observer_type, profile.output,
                          point_x=float(sx) / count, point_y=float(sy) / count,
                          bbox=bbox, match_count=count, aggregate_match_count=count, confidence=confidence, reason="matched")


@lru_cache(maxsize=32)
def _decode_png_template(path: str, revision: int, outlined: bool):
    import cv2
    import numpy as np
    from automation_studio.services.opencv_image_io import decode_cv_image_file

    image = decode_cv_image_file(path, flags=cv2.IMREAD_UNCHANGED if outlined else cv2.IMREAD_COLOR, cv2_module=cv2)
    if image is None:
        return None, None
    if image.dtype == np.uint16:
        image = (image >> 8).astype(np.uint8)
    rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB if image.ndim == 2 else cv2.COLOR_BGR2RGB)
    if not outlined:
        return rgb, None
    if image.ndim == 3 and image.shape[2] == 4 and np.any(image[..., 3] < 255):
        mask = cv2.compare(image[..., 3], 128, cv2.CMP_GE)
        if 0 < cv2.countNonZero(mask) < mask.size:
            return rgb, mask
    r, g, _ = cv2.split(rgb)
    glyphs = (g >= 190) & (r >= 135)
    if np.count_nonzero(glyphs) < .05 * glyphs.size:
        luminance = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        glyphs = luminance >= np.percentile(luminance, 85)
    # Include one pixel of outline around the bright glyphs; leave gaps unweighted.
    mask = cv2.dilate(glyphs.astype(np.uint8) * 255, np.ones((3, 3), np.uint8))
    return rgb, mask if 0 < cv2.countNonZero(mask) < mask.size else None


def _observe_saved_png(frame, profile, timing_ms):
    import cv2
    import numpy as np

    t0 = time.perf_counter_ns() if timing_ms is not None else 0
    path = Path(profile.params["template_path"])
    mode = profile.params.get("template_match_mode", SCENE_ENTITY_TEMPLATE_MATCH_MODES[0])
    outlined = mode == "outlined_text_ccoeff"
    correlation = outlined or mode == "ccoeff_normed"
    try:
        template, mask = _decode_png_template(str(path), path.stat().st_mtime_ns, outlined)
    except OSError:
        template = None
    result_args = (profile.observer_id, profile.observer_type, profile.output)
    if template is None:
        return ObserverResult(False, *result_args, reason="template_file_missing_or_invalid",
                              component_extraction_complete=False)
    width, height = map(int, frame.content_size)
    pixels = np.frombuffer(frame.payload, dtype=np.uint8, count=width*height*3).reshape(height, width, 3)
    region = profile.params.get("search_region")
    x, y, w, h = (region[key] for key in ("x", "y", "width", "height")) if region else (0, 0, width, height)
    search = pixels[y:y+h, x:x+w]
    th, tw = template.shape[:2]
    if search.shape[0] < th or search.shape[1] < tw:
        return ObserverResult(False, *result_args, reason="template_larger_than_search_region",
                              component_extraction_complete=False)
    if timing_ms is not None:
        timing_ms["observer_preprocess_ms"] = elapsed_ms(t0, time.perf_counter_ns())
        t0 = time.perf_counter_ns()
    minimum_similarity = profile.params["minimum_similarity"]
    if correlation:
        if not outlined and not np.ptp(template, axis=(0, 1)).any():
            return ObserverResult(False, *result_args, reason="template_constant_for_correlation",
                                  component_extraction_complete=False)
        scores = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED, mask=mask)
        scores[~np.isfinite(scores)] = -1.0
    else:
        scores = cv2.matchTemplate(search, template, cv2.TM_SQDIFF_NORMED)
    multi = profile.params.get("multi_instance", False)
    unique = profile.params.get("reject_ambiguous", False)
    instances = []
    for index in range(65 if multi else 2 if unique else 1):
        difference, maximum, minimum_at, maximum_at = cv2.minMaxLoc(scores)
        if correlation:
            if maximum < minimum_similarity:
                break
            score, (left, top) = min(1.0, maximum), maximum_at
        else:
            if difference > 1.0 - minimum_similarity:
                break
            score, (left, top) = 1.0 - difference, minimum_at
        if index and unique:
            return ObserverResult(False, *result_args, reason="template_ambiguous",
                                  component_extraction_complete=False)
        if index == 64:
            return ObserverResult(False, *result_args, reason="template_instance_limit_exceeded",
                                  component_extraction_complete=False)
        sx, sy = x + left, y + top
        instances.append(ObserverInstanceResult(
            f"png:{sx}:{sy}", sx + tw / 2, sy + th / 2,
            (sx, sy, tw, th), tw * th, score,
        ))
        # Suppress overlapping placements of the same template footprint.
        scores[max(0, top-th//2):top+th//2+1, max(0, left-tw//2):left+tw//2+1] = -1.0 if correlation else 2
    if timing_ms is not None:
        timing_ms["observer_match_ms"] = elapsed_ms(t0, time.perf_counter_ns())
    if not instances:
        return ObserverResult(False, *result_args, reason="template_missing_or_below_similarity",
                              authoritative_negative=(profile.output.kind == "presence_flag"),
                              authoritative_absence=True, negative_confidence=1.0)
    first = instances[0]
    return ObserverResult(True, *result_args, point_x=first.point_x, point_y=first.point_y,
                          bbox=first.bbox, confidence=first.confidence, match_count=first.match_count,
                          instances=tuple(instances) if multi else (), reason="matched")


def _observe_rgb_patch_template(frame: BusFrameSnapshot, profile: DeclarativeObserverProfile, timing_ms: dict[str, float] | None = None) -> ObserverResult:
    width, height = map(int, frame.content_size)
    expected_size = profile.params.get('expected_content_size')
    expected_region = profile.params.get('expected_capture_region')
    if ((expected_size is not None and list(expected_size) != [width, height])
            or (expected_region is not None and list(expected_region) != list(frame.capture_region))):
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output,
                              reason="navigation_authoring_geometry_changed")
    payload = frame.payload or b""
    if width <= 0 or height <= 0 or len(payload) < width * height * 3:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output, reason="frame_payload_missing")
    fmt = str(frame.pixel_format or "").lower()
    if fmt not in {"rgb", "rgb8", "rgb24"}:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output, reason=f"unsupported_pixel_format:{fmt}")
    if profile.params.get("template_path"):
        return _observe_saved_png(frame, profile, timing_ms)
    template_rows = _template_rgb(profile.params.get("template_rgb"))
    template_height = len(template_rows)
    template_width = len(template_rows[0])
    region = profile.params.get("search_region")
    if isinstance(region, Mapping):
        left = max(0, min(width, int(region.get("x", 0) or 0)))
        top = max(0, min(height, int(region.get("y", 0) or 0)))
        right = max(left, min(width, left + int(region.get("width", width) or width)))
        bottom = max(top, min(height, top + int(region.get("height", height) or height)))
    else:
        left, top, right, bottom = 0, 0, width, height
    if right - left < template_width or bottom - top < template_height:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output,
                              reason="template_larger_than_search_region")
    minimum_similarity = float(profile.params.get("minimum_similarity", 0.98))
    anchor_tolerance = int(profile.params.get("anchor_tolerance", 24))
    best_score = -1.0
    best_xy: tuple[int, int] | None = None
    unique_required = bool(profile.params.get("reject_ambiguous", False))
    matches: list[tuple[int, int]] = []
    expected = profile.params.get("expected_content_size")
    if expected is not None and list(expected) != [width, height]:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output,
                              reason="template_geometry_changed")
    preprocess_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
    try:
        import numpy as np  # type: ignore
        image = np.frombuffer(payload, dtype=np.uint8, count=width * height * 3).reshape((height, width, 3))
        template = np.asarray(template_rows, dtype=np.uint8)
        search = image[top:bottom, left:right]
        if timing_ms is not None:
            timing_ms["observer_preprocess_ms"] = elapsed_ms(preprocess_started_ns, time.perf_counter_ns())
        match_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        try:
            import cv2  # type: ignore
            result = cv2.matchTemplate(search, template, cv2.TM_SQDIFF_NORMED)
            min_value, _max_value, min_location, _max_location = cv2.minMaxLoc(result)
            best_score = max(0.0, min(1.0, 1.0 - float(min_value)))
            best_xy = (left + int(min_location[0]), top + int(min_location[1]))
            if unique_required and best_score >= minimum_similarity:
                # Overlapping offsets belong to one patch; a disjoint qualifying
                # patch is ambiguous. Never silently choose the first instance.
                candidates = result <= 1.0 - minimum_similarity
                bx, by = min_location
                candidates[max(0,by-template_height+1):by+template_height,
                           max(0,bx-template_width+1):bx+template_width] = False
                if bool(candidates.any()):
                    return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output,
                                          reason="template_ambiguous")
        except Exception:
            anchor = template[0, 0].astype(np.int16)
            candidate_area = search[: search.shape[0] - template_height + 1, : search.shape[1] - template_width + 1]
            mask = np.all(np.abs(candidate_area.astype(np.int16) - anchor) <= anchor_tolerance, axis=2)
            ys, xs = np.nonzero(mask)
            if unique_required and len(ys) > 4096:
                return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output,
                                      reason="template_search_incomplete")
            for local_y, local_x in zip(ys.tolist()[:4096], xs.tolist()[:4096]):
                patch = search[local_y: local_y + template_height, local_x: local_x + template_width]
                score = 1.0 - float(np.abs(patch.astype(np.int16) - template.astype(np.int16)).mean()) / 255.0
                if unique_required and score >= minimum_similarity:
                    matches.append((left + int(local_x), top + int(local_y)))
                if score > best_score:
                    best_score = score
                    best_xy = (left + int(local_x), top + int(local_y))
        if timing_ms is not None:
            timing_ms["observer_match_ms"] = elapsed_ms(match_started_ns, time.perf_counter_ns())
    except Exception:
        fallback_preprocess_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        view = memoryview(payload)
        anchor = template_rows[0][0]
        if timing_ms is not None:
            timing_ms["observer_preprocess_ms"] = elapsed_ms(fallback_preprocess_started_ns, time.perf_counter_ns())
        match_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        for y in range(top, bottom - template_height + 1):
            for x in range(left, right - template_width + 1):
                idx = (y * width + x) * 3
                if any(abs(int(view[idx + channel]) - int(anchor[channel])) > anchor_tolerance for channel in range(3)):
                    continue
                total = 0
                for py in range(template_height):
                    for px in range(template_width):
                        source_idx = ((y + py) * width + (x + px)) * 3
                        pixel = template_rows[py][px]
                        total += sum(abs(int(view[source_idx + channel]) - int(pixel[channel])) for channel in range(3))
                score = 1.0 - float(total) / float(template_width * template_height * 3 * 255)
                if unique_required and score >= minimum_similarity:
                    matches.append((x, y))
                if score > best_score:
                    best_score = score
                    best_xy = (x, y)
        if timing_ms is not None:
            timing_ms["observer_match_ms"] = elapsed_ms(match_started_ns, time.perf_counter_ns())
    if unique_required and best_xy is not None and any(
            abs(x-best_xy[0]) >= template_width or abs(y-best_xy[1]) >= template_height for x,y in matches):
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output,
                              reason="template_ambiguous")
    if best_xy is None or best_score < minimum_similarity:
        return ObserverResult(
            False, profile.observer_id, profile.observer_type, profile.output,
            confidence=max(0.0, best_score), reason="template_missing_or_below_similarity",
            authoritative_negative=(profile.output.kind == "presence_flag"),
            authoritative_absence=(profile.output.kind == "entity_position"),
            negative_confidence=1.0,
        )
    x, y = best_xy
    bbox = (x, y, template_width, template_height)
    return ObserverResult(True, profile.observer_id, profile.observer_type, profile.output,
                          point_x=x + template_width / 2.0, point_y=y + template_height / 2.0,
                          bbox=bbox, match_count=template_width * template_height,
                          confidence=max(0.0, min(1.0, best_score)), reason="matched")


def _observe_rgb_region_coverage(frame: BusFrameSnapshot, profile: DeclarativeObserverProfile, timing_ms: dict[str, float] | None = None) -> ObserverResult:
    width, height = map(int, frame.content_size)
    payload = frame.payload or b""
    if width <= 0 or height <= 0 or len(payload) < width * height * 3:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output, reason="frame_payload_missing")
    fmt = str(frame.pixel_format or "").lower()
    if fmt not in {"rgb", "rgb8", "rgb24"}:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output, reason=f"unsupported_pixel_format:{fmt}")
    region = profile.params.get("sample_region")
    if not isinstance(region, Mapping):
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output, reason="sample_region_missing")
    left = max(0, min(width, int(region.get("x", 0) or 0)))
    top = max(0, min(height, int(region.get("y", 0) or 0)))
    right = max(left, min(width, left + int(region.get("width", 1) or 1)))
    bottom = max(top, min(height, top + int(region.get("height", 1) or 1)))
    sample_count = max(0, (right - left) * (bottom - top))
    if sample_count <= 0:
        return ObserverResult(False, profile.observer_id, profile.observer_type, profile.output, reason="sample_region_outside_frame")
    tr, tg, tb = _rgb(profile.params.get("target_rgb"))
    tolerance = int(profile.params.get("tolerance", 12))
    count = sx = sy = 0
    min_x, min_y, max_x, max_y = width, height, -1, -1
    preprocess_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
    try:
        import numpy as np  # type: ignore
        image = np.frombuffer(payload, dtype=np.uint8, count=width * height * 3).reshape((height, width, 3))
        sample = image[top:bottom, left:right]
        target = np.asarray((tr, tg, tb), dtype=np.int16)
        if timing_ms is not None:
            timing_ms["observer_preprocess_ms"] = elapsed_ms(preprocess_started_ns, time.perf_counter_ns())
        match_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        mask = np.all(np.abs(sample.astype(np.int16) - target) <= tolerance, axis=2)
        ys, xs = np.nonzero(mask)
        count = int(xs.size)
        if count:
            xs = xs + left; ys = ys + top
            sx, sy = int(xs.sum()), int(ys.sum())
            min_x, max_x, min_y, max_y = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
        if timing_ms is not None:
            timing_ms["observer_match_ms"] = elapsed_ms(match_started_ns, time.perf_counter_ns())
    except Exception:
        fallback_preprocess_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        view = memoryview(payload)
        if timing_ms is not None:
            timing_ms["observer_preprocess_ms"] = elapsed_ms(fallback_preprocess_started_ns, time.perf_counter_ns())
        match_started_ns = time.perf_counter_ns() if timing_ms is not None else 0
        for y in range(top, bottom):
            for x in range(left, right):
                idx = (y * width + x) * 3
                r, g, b = int(view[idx]), int(view[idx + 1]), int(view[idx + 2])
                if abs(r - tr) <= tolerance and abs(g - tg) <= tolerance and abs(b - tb) <= tolerance:
                    count += 1; sx += x; sy += y
                    min_x, min_y, max_x, max_y = min(min_x, x), min(min_y, y), max(max_x, x), max(max_y, y)
        if timing_ms is not None:
            timing_ms["observer_match_ms"] = elapsed_ms(match_started_ns, time.perf_counter_ns())
    ratio = float(count) / float(sample_count)
    bbox = (min_x, min_y, max_x - min_x + 1, max_y - min_y + 1) if count else None
    return ObserverResult(
        True, profile.observer_id, profile.observer_type, profile.output,
        point_x=(float(sx) / count if count else None),
        point_y=(float(sy) / count if count else None),
        bbox=bbox, match_count=count, confidence=1.0, scalar_value=ratio, sample_count=sample_count, reason="measured",
    )


def _observe_ocr_text(
    frame: BusFrameSnapshot,
    profile: DeclarativeObserverProfile,
    backend_registry: Any,
) -> ObserverResult:
    """Run the existing bounded OCR backend over the current FrameBus frame only."""

    width, height = (int(value) for value in frame.content_size)
    payload = bytes(frame.payload or b"")
    if width <= 0 or height <= 0 or not payload:
        return ObserverResult(
            False,
            profile.observer_id,
            profile.observer_type,
            profile.output,
            reason="ocr_cpu_frame_unavailable",
        )
    region = profile.params.get("region")
    if not isinstance(region, Mapping):
        return ObserverResult(
            False,
            profile.observer_id,
            profile.observer_type,
            profile.output,
            reason="ocr_region_missing",
        )

    from automation_studio.canonical_ocr_product import (
        crop_frame_snapshot_to_region,
        frame_snapshot_to_png_bytes,
    )
    from automation_studio.runtime_adapters import OCRImageFrame
    from automation_studio.runtime_plan.capture_contract import (
        FrameSnapshot as HeadlessFrameSnapshot,
    )
    from automation_studio.runtime_plan.ocr_runtime import (
        OCRBackendRequest,
        OCR_RECOGNITION_RESULT_CONTRACT,
        OCR_RUNTIME_FOUNDATION_CONTRACT,
        build_ocr_recognition_result,
    )

    x = int(region.get("x", 0) or 0)
    y = int(region.get("y", 0) or 0)
    region_width = int(region.get("width", 0) or 0)
    region_height = int(region.get("height", 0) or 0)
    if x < 0 or y < 0 or region_width <= 0 or region_height <= 0:
        return ObserverResult(
            False,
            profile.observer_id,
            profile.observer_type,
            profile.output,
            reason="ocr_region_invalid",
        )

    headless = HeadlessFrameSnapshot(
        width=width,
        height=height,
        pixel_format=str(frame.pixel_format or "RGB"),
        data=payload,
        bytes_per_line=0,
        frame_id=int(frame.frame_id),
        source=str(profile.observer_id),
        provider_id=str(frame.backend_id),
        coordinate_space=str(frame.coordinate_space),
        region=(0, 0, width, height),
        metadata={"framebus_manifest": frame.manifest()},
        captured_at_monotonic=float(frame.captured_at_monotonic),
    )
    try:
        cropped = crop_frame_snapshot_to_region(
            headless,
            region=(x, y, region_width, region_height),
            coordinate_space=str(frame.coordinate_space),
        )
        png_bytes = frame_snapshot_to_png_bytes(cropped)
    except Exception as exc:
        return ObserverResult(
            False,
            profile.observer_id,
            profile.observer_type,
            profile.output,
            reason=f"ocr_frame_crop_failed:{type(exc).__name__}:{exc}",
        )

    request_region = {
        "x": x,
        "y": y,
        "width": region_width,
        "height": region_height,
        "left": x,
        "top": y,
        "right": x + region_width,
        "bottom": y + region_height,
        "center_x": x + region_width // 2,
        "center_y": y + region_height // 2,
        "coordinate_space": str(frame.coordinate_space),
    }
    request = OCRBackendRequest(
        node_id=str(profile.observer_id),
        backend_id=str(profile.params.get("backend_id", "auto") or "auto"),
        languages=tuple(str(item) for item in profile.params.get("languages", ["eng"])),
        region=request_region,
        capture_source={
            "source": "unified_perception_framebus",
            "provider_id": str(frame.backend_id),
        },
        match_mode=str(profile.params.get("match_mode", "non_empty") or "non_empty"),
        expected_text=str(profile.params.get("expected_text", "") or ""),
        case_sensitive=bool(profile.params.get("case_sensitive", False)),
        min_confidence=float(profile.params.get("min_confidence", 0.0) or 0.0),
        max_chars=int(profile.params.get("max_chars", 4096) or 4096),
        params=dict(profile.params),
    )
    image = OCRImageFrame(
        png_bytes=png_bytes,
        width=region_width,
        height=region_height,
        frame_id=str(frame.frame_id),
        coordinate_space=str(frame.coordinate_space),
        origin_x=x,
        origin_y=y,
        source_id=str(profile.observer_id),
        source_type="unified_perception_observer",
        capture_backend=str(frame.backend_id),
        metadata={"framebus_manifest": frame.manifest()},
    )
    backend_result = backend_registry.execute(request.backend_id, image, request)
    recognition = build_ocr_recognition_result(request, backend_result)
    if recognition.get("ok") is not True:
        return ObserverResult(
            False,
            profile.observer_id,
            profile.observer_type,
            profile.output,
            confidence=float(recognition.get("confidence", 0.0) or 0.0),
            reason="ocr_backend_failed:" + str(
                dict(recognition.get("metadata", {}) or {}).get("backend_detail", "")
            ),
            source_metadata={
                "ocr_backend_id": str(recognition.get("backend", "") or ""),
                "ocr_runtime_contract": OCR_RUNTIME_FOUNDATION_CONTRACT,
                "ocr_recognition_contract": OCR_RECOGNITION_RESULT_CONTRACT,
                "ocr_backend_ok": False,
            },
        )

    point = dict(recognition.get("point", {}) or {})
    box = dict(recognition.get("box", {}) or {})
    bounded_words = tuple(
        dict(item)
        for item in list(recognition.get("words", []) or [])[:256]
        if isinstance(item, Mapping)
    )
    bounded_boxes = tuple(
        dict(item)
        for item in list(recognition.get("boxes", []) or [])[:256]
        if isinstance(item, Mapping)
    )
    return ObserverResult(
        matched=bool(recognition.get("matched", False)),
        observer_id=profile.observer_id,
        observer_type=profile.observer_type,
        output=profile.output,
        point_x=(float(point.get("x")) if "x" in point else None),
        point_y=(float(point.get("y")) if "y" in point else None),
        bbox=(
            (
                int(box.get("x", 0) or 0),
                int(box.get("y", 0) or 0),
                int(box.get("width", 0) or 0),
                int(box.get("height", 0) or 0),
            )
            if all(key in box for key in ("x", "y", "width", "height"))
            else None
        ),
        match_count=len(bounded_words) or (1 if str(recognition.get("text", "") or "") else 0),
        confidence=float(recognition.get("confidence", 0.0) or 0.0),
        sample_count=region_width * region_height,
        reason=str(recognition.get("predicate_reason", "ocr_observed") or "ocr_observed"),
        source_metadata={
            "ocr_backend_id": str(recognition.get("backend", "") or ""),
            "ocr_runtime_contract": OCR_RUNTIME_FOUNDATION_CONTRACT,
            "ocr_recognition_contract": OCR_RECOGNITION_RESULT_CONTRACT,
            "ocr_languages": list(request.languages),
            "ocr_match_mode": request.match_mode,
            "ocr_backend_ok": True,
            "ocr_word_count": len(bounded_words),
            "ocr_unclip_ratio": dict(recognition.get("metadata", {}).get("backend_raw", {})).get("unclip_ratio"),
            "ocr_box_count": len(bounded_boxes),
            "ocr_items_bounded_to": 256,
        },
        text_value=str(recognition.get("text", "") or ""),
        text_lines=tuple(str(item) for item in list(recognition.get("lines", []) or [])[:256]),
        text_words=bounded_words,
        text_boxes=bounded_boxes,
    )


class _PixelDiscovery:
    """One RGB stream. Keep the previous texture and bounded component history off receipts."""

    def __init__(self):
        self.previous_survey = []
        self.prior_survey = []
        self.sample_key = None
        self.history = []
        self.recent_changes = []
        self.effect = None
        self.flow = None

    def _survey(self, frame):
        import cv2
        import numpy as np

        w, h = frame.content_size
        rgb = np.frombuffer(frame.payload, np.uint8).reshape(h, w, 3)
        # Outliers on either side of the luminance distribution include neutral objects.
        median = np.median(self.gray)
        contrast = np.abs(self.gray.astype(np.float32) - median)
        mask = (contrast > max(32, 4 * np.median(contrast))) | (np.ptp(rgb, axis=2) > 64)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
        entities = []
        for idx in range(1, count):
            x, y, bw, bh, area = map(int, stats[idx])
            if area < 12 or area > w*h/4 or min(bw, bh) < 2:
                continue
            if len(entities) == 64:
                return None
            patch = labels[y:y+bh, x:x+bw] == idx
            pixels = rgb[y:y+bh, x:x+bw][patch]
            shape = cv2.resize(patch.astype(np.uint8), (8,8), interpolation=cv2.INTER_NEAREST)
            color = tuple(map(int, pixels.mean(axis=0)))
            signature = (bw, bh, np.packbits(shape).tobytes().hex(), *color)
            histogram = np.bincount((pixels[:,0]//64)*16 + (pixels[:,1]//64)*4 + pixels[:,2]//64, minlength=64)
            appearance = dict(contract="accepted_bbox_rgb_histogram_v1", histogram=(histogram/area).tolist())
            entities.append(dict(purpose="unknown", appearance=appearance, box=[x,y,bw,bh], center=[x+bw/2, y+bh/2],
                signature=signature, contrast=round(float(contrast[y:y+bh, x:x+bw][patch].mean()), 2),
                motion="unknown", proximity_cue=False, frame_id=str(frame.frame_id)))
        if self.flow and self.previous_survey:
            dx, dy = self.flow["x"], self.flow["y"]
            for e in entities:
                old = [o for o in self.previous_survey if o["signature"] == e["signature"]]
                aligned = [o for o in old if max(abs(b-a-d) for a,b,d in zip(
                    o["center"], e["center"], (dx,dy))) <= 1]
                if len(aligned) == 1:
                    e["motion"] = "camera_coupled" if dx or dy else "stationary"
                elif len(old) == 1 and old[0]["center"] != tuple(e["center"]):
                    e["motion"] = "moving_independent"
                elif not dx and not dy and self.prior_survey:
                    prev2 = [o for o in self.prior_survey if o["signature"] == e["signature"]
                             and max(abs(b-a) for a,b in zip(o["center"], e["center"])) <= 1]
                    if len(prev2) == 1:
                        e["motion"] = "stationary"
        return dict(entities=entities, size=[w,h], frame_id=str(frame.frame_id), flow=self.flow)

    def _sample(self, frame, key):
        import cv2
        import numpy as np
        from automation_studio.visual_aim import background_translation

        w, h = frame.content_size
        rgb = np.frombuffer(frame.payload, np.uint8).reshape(h, w, 3)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        self.flow = None
        if (
            not self.sample_key
            or self.sample_key[2:] != key[2:]
            or key[0] < self.sample_key[0]
            or (key[0] == self.sample_key[0] and key[1] == self.sample_key[1])
        ):
            self.history.clear()
            self.recent_changes.clear()
            self.previous_survey = []
            self.prior_survey = []
        else:
            delta = background_translation(self.gray, gray)
            if delta:
                self.flow = {"from": str(self.sample_key[1]), "x": delta[0], "y": delta[1]}
        self.gray, self.sample_key = gray, key
        # Segment chromatic outliers relative to this view, independent of hue.
        chroma = np.ptp(rgb, axis=2)
        mask = (chroma > max(16, np.percentile(chroma, 50) * 1.5)).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
        self.colors = colors = {}
        boxes = {}
        for idx in range(1, count):
            x, y, bw, bh, size = map(int, stats[idx])
            if size < 12 or size > w * h * 0.25:
                continue
            patch = labels[y : y + bh, x : x + bw] == idx
            signature = cv2.resize(patch.astype(np.uint8), (8, 8), interpolation=cv2.INTER_NEAREST).tobytes()
            boxes[(x, y, bw, bh)] = signature
            colors[(x, y, bw, bh)] = tuple(map(int, rgb[y:y+bh, x:x+bw][patch].mean(axis=0)))
            if len(boxes) > 64:
                break
        if not self.flow or max(abs(self.flow["x"]), abs(self.flow["y"])) > 1:
            self.history.clear()
        if not self.history or (self.effect and boxes.get(self.effect[0]) != self.effect[1]):
            self.effect = None
        self.history = [*self.history[-3:], (boxes, frame.captured_at_monotonic)]

    def __call__(self, frame, profile):
        args = (profile.observer_id, profile.observer_type, profile.output)
        w, h = frame.content_size
        if (
            frame.pixel_format.lower() not in {"rgb", "rgb24", "rgb8"}
            or min(w, h) < 16
            or len(frame.payload) != w * h * 3
        ):
            return ObserverResult(
                False, *args, reason="RGB_FRAME_REQUIRED", component_extraction_complete=False
            )
        key = (
            frame.captured_at_monotonic,
            frame.frame_id,
            frame.backend_id,
            frame.materialization_id,
            frame.window_generation,
            frame.source_generation,
            frame.device_generation,
            frame.backend_generation,
            frame.capture_region,
            frame.content_size,
        )
        if self.sample_key != key:
            self._sample(frame, key)
        boxes = self.history[-1][0]
        meta = {"background_flow": self.flow}
        if profile.params.get("survey") is True:
            survey = self._survey(frame)
            if survey is None:
                return ObserverResult(
                    False,
                    *args,
                    reason="SURVEY_CAPACITY",
                    component_extraction_complete=False,
                    source_metadata={**meta, "survey_error": "SURVEY_CAPACITY"},
                )
            survey["controls"] = profile.params.get("survey_controls", {})
            if self.flow and not self.flow["x"] and not self.flow["y"]:
                self.prior_survey = self.previous_survey
            else:
                self.prior_survey = []
            self.previous_survey = [dict(signature=e["signature"], center=tuple(e["center"])) for e in survey["entities"]]
            meta["survey"] = survey
            return ObserverResult(bool(self.previous_survey), *args, confidence=1.0,
                                  match_count=len(self.previous_survey), source_metadata=meta)
        if len(boxes) > 64:
            return ObserverResult(
                False, *args, reason="TARGET_AMBIGUOUS", component_extraction_complete=False
            )
        if profile.output.kind == "presence_flag":
            meta["components"] = list(boxes)
            meta["features"] = [[*rect, *self.colors[rect], sig.hex()] for rect, sig in boxes.items()]
            if profile.params.get("shape") == "ring":
                present = any(sig[36] == 0 and sum(sig) >= 12 for sig in boxes.values())
                return ObserverResult(
                    present,
                    *args,
                    confidence=1.0,
                    negative_confidence=1.0,
                    authoritative_negative=not present,
                    source_metadata=meta,
                )
            if len(self.history) < 2:
                return ObserverResult(
                    False,
                    *args,
                    reason="NO_STATIONARY_BASELINE",
                    component_extraction_complete=False,
                    source_metadata=meta,
                )
            # A new stationary component must survive a second capture and
            # have no overlap with motion/noise in either baseline frame.
            stable = []
            if len(self.history) == 4:
                (a, _), (b, _), (c, t), _ = self.history
                for rect, sig in boxes.items():
                    x, y, bw, bh = rect
                    if (
                        sum(sig) == 64
                        and c.get(rect) == sig
                        and not any(
                            u < x + bw and v < y + bh and u + uw > x and v + vh > y
                            for u, v, uw, vh in a.keys() | b.keys()
                        )
                    ):
                        stable.append(rect)
                if len(stable) == 1:
                    self.effect = stable[0], boxes[stable[0]], t
                    self.recent_changes = [*self.recent_changes[-15:], (stable[0], t)]
                if self.effect and len(stable) <= 1:
                    rect, _, first = self.effect
                    stable = [rect]
                    meta.update(first_change=first, region=rect, signature=[*rect[2:], *self.colors[rect], boxes[rect].hex()])
                    meta["change_history"] = list(self.recent_changes)
            return ObserverResult(
                len(stable) == 1,
                *args,
                confidence=1.0,
                negative_confidence=1.0,
                authoritative_negative=not stable,
                source_metadata=meta,
                component_extraction_complete=len(stable) <= 1,
            )
        prior = self.history[-2][0] if len(self.history) > 1 else {}
        cue = profile.params.get("motion", "any")
        candidates = []
        stationary = self.flow and max(abs(self.flow["x"]), abs(self.flow["y"])) <= 1
        for rect, sig in boxes.items():
            x, y, bw, bh = rect
            if profile.params.get("shape") == "wide" and bw < 3 * bh:
                continue
            if profile.params.get("shape") == "square" and abs(bw - bh) > 1:
                continue
            if cue == "salient":
                candidates.append(rect)
            elif stationary and rect not in prior:
                nearby = [
                    (x - u, y - v)
                    for (u, v, uw, vh), old in prior.items()
                    if old == sig and (uw, vh) == (bw, bh) and 0 < max(abs(x - u), abs(y - v)) <= max(bw, bh)
                ]
                if len(nearby) > 1:
                    return ObserverResult(False, *args, reason="TARGET_AMBIGUOUS",
                                          component_extraction_complete=False, source_metadata=meta)
                if len(nearby) == 1 and (
                    cue == "any"
                    or (cue == "right" and nearby[0][0] > 0)
                    or (cue == "left" and nearby[0][0] < 0)
                ):
                    candidates.append(rect)
        if len(candidates) != 1:
            reason = "TARGET_AMBIGUOUS" if candidates else "MOTION_PAIR_REQUIRED"
            return ObserverResult(
                False,
                *args,
                reason=reason,
                component_extraction_complete=not candidates,
                source_metadata=meta,
            )
        x, y, bw, bh = candidates[0]
        return ObserverResult(
            True,
            *args,
            point_x=x + bw / 2,
            point_y=y + bh / 2,
            bbox=(x, y, bw, bh),
            match_count=1,
            confidence=1.0,
            source_metadata=meta,
        )


class ObserverRuntimeRegistry:
    """Dispatch CPU observers or the host-owned native GPU color slice.

    The GPU dispatcher receives only an immutable FrameSnapshot carrying an
    opaque surface token plus the already-validated ObserverProfile.  It never
    exposes a native pointer to Python and it may only return scalar geometry
    and bounded timing/diagnostic values.
    """

    _GPU_COLOR_TYPES = frozenset({RGB_COLOR_REGION_OBSERVER, RGB_REGION_COVERAGE_OBSERVER})

    def __init__(
        self,
        handlers: Mapping[str, Callable[[BusFrameSnapshot, DeclarativeObserverProfile], ObserverResult]] | None = None,
        *,
        gpu_color_dispatcher: Callable[[BusFrameSnapshot, DeclarativeObserverProfile], Mapping[str, Any]] | None = None,
        gpu_color_batch_dispatcher: Callable[[BusFrameSnapshot, list[DeclarativeObserverProfile]], list[Mapping[str, Any]]] | None = None,
        observer_batch_dispatcher: Callable[[BusFrameSnapshot, list[DeclarativeObserverProfile]], list[ObserverResult]] | None = None,
        observer_batch_timed_dispatcher: Callable[[BusFrameSnapshot, list[DeclarativeObserverProfile]], list[tuple[ObserverResult, dict[str, Any]]]] | None = None,
        observer_batch_support_predicate: Callable[[BusFrameSnapshot, list[DeclarativeObserverProfile]], bool] | None = None,
        ocr_backend_registry: Any | None = None,
    ) -> None:
        if ocr_backend_registry is None:
            from automation_studio.runtime_adapters import OCRBackendRegistry

            ocr_backend_registry = OCRBackendRegistry()
        self._ocr_backend_registry = ocr_backend_registry
        from automation_studio.structured_state_provider import FileStructuredStateObserver
        self._structured_state_observer = FileStructuredStateObserver()
        self._handlers = {
            STRUCTURED_STATE_FILE_OBSERVER: self._structured_state_observer,
            STRUCTURED_STATE_MEMORY_OBSERVER: self._structured_state_observer,
            RGB_COLOR_REGION_OBSERVER: _observe_rgb_color,
            "rgb_discovery": _PixelDiscovery(),
            RGB_PATCH_TEMPLATE_OBSERVER: _observe_rgb_patch_template,
            RGB_REGION_COVERAGE_OBSERVER: _observe_rgb_region_coverage,
            OCR_TEXT_OBSERVER: (
                lambda frame, profile, _registry=ocr_backend_registry:
                _observe_ocr_text(frame, profile, _registry)
            ),
        }
        if handlers:
            self._handlers.update(dict(handlers))
        self._gpu_color_dispatcher = gpu_color_dispatcher
        self._gpu_color_batch_dispatcher = gpu_color_batch_dispatcher
        self._observer_batch_dispatcher = observer_batch_dispatcher
        self._observer_batch_timed_dispatcher = observer_batch_timed_dispatcher
        self._observer_batch_support_predicate = observer_batch_support_predicate
        self._observer_batch_call_count = 0
        self._observer_batch_observer_count = 0
        self._gpu_color_dispatcher_accepts_timing = self._accepts_collect_timing(gpu_color_dispatcher)
        self._gpu_color_batch_dispatcher_accepts_timing = self._accepts_collect_timing(gpu_color_batch_dispatcher)
        self._gpu_dispatch_count = 0
        self._gpu_batch_call_count = 0
        self._gpu_batch_observer_count = 0
        self._gpu_batch_fallback_call_count = 0
        self._gpu_batch_fallback_observer_count = 0
        self._last_gpu_batch_fallback_reason = ""
        self._last_gpu_dispatch: dict[str, Any] = {}

    def prepare(self, profiles: Iterable[DeclarativeObserverProfile]) -> None:
        for profile in profiles:
            if profile.enabled and profile.observer_type == OCR_TEXT_OBSERVER:
                region = profile.params["region"]
                self._ocr_backend_registry.prepare(
                    str(profile.params.get("backend_id", "auto") or "auto"),
                    width=int(region["width"]), height=int(region["height"]),
                )

    @staticmethod
    def _accepts_collect_timing(callback: Callable[..., Any] | None) -> bool:
        if callback is None:
            return False
        try:
            parameters = inspect.signature(callback).parameters.values()
        except (TypeError, ValueError):
            return False
        return any(
            parameter.name == "collect_timing"
            or parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters
        )

    def observe_source(self, profile, *, run_id, observation_id):
        return self._structured_state_observer.observe_source(profile, run_id=run_id, observation_id=observation_id)

    def close(self) -> None:
        self._structured_state_observer.close()

    @property
    def supported_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))

    @staticmethod
    def _gpu_only(frame: BusFrameSnapshot) -> bool:
        payload = getattr(frame, "payload", getattr(frame, "data", b""))
        return getattr(frame, "gpu_surface", None) is not None and not bool(payload)

    @staticmethod
    def _result_from_gpu_payload(
        profile: DeclarativeObserverProfile, payload: Mapping[str, Any]
    ) -> ObserverResult:
        point_present = bool(payload.get("point_present", False))
        bbox_present = bool(payload.get("bbox_present", False))
        bbox = None
        if bbox_present:
            bbox = (
                int(payload.get("bbox_x", 0) or 0),
                int(payload.get("bbox_y", 0) or 0),
                int(payload.get("bbox_width", 0) or 0),
                int(payload.get("bbox_height", 0) or 0),
            )
        scalar_value = payload.get("scalar_value")
        parsed_instances: list[ObserverInstanceResult] = []
        for index, raw_instance in enumerate(list(payload.get("instances", []) or [])):
            if not isinstance(raw_instance, Mapping):
                continue
            raw_box = raw_instance.get("box") if isinstance(raw_instance.get("box"), Mapping) else {}
            raw_point = raw_instance.get("point") if isinstance(raw_instance.get("point"), Mapping) else {}
            instance_bbox = (
                int(raw_instance.get("bbox_x", raw_box.get("x", 0)) or 0),
                int(raw_instance.get("bbox_y", raw_box.get("y", 0)) or 0),
                int(raw_instance.get("bbox_width", raw_box.get("width", 0)) or 0),
                int(raw_instance.get("bbox_height", raw_box.get("height", 0)) or 0),
            )
            if instance_bbox[2] <= 0 or instance_bbox[3] <= 0:
                continue
            instance_count = max(0, int(raw_instance.get("match_count", 0) or 0))
            parsed_instances.append(
                ObserverInstanceResult(
                    instance_id=str(raw_instance.get("instance_id", f"instance_{index:04d}") or f"instance_{index:04d}"),
                    point_x=float(raw_instance.get("point_x", raw_point.get("x", 0.0)) or 0.0),
                    point_y=float(raw_instance.get("point_y", raw_point.get("y", 0.0)) or 0.0),
                    bbox=instance_bbox,
                    match_count=instance_count,
                    confidence=max(0.0, min(1.0, float(raw_instance.get("confidence", raw_instance.get("score", 0.0)) or 0.0))),
                    reason=str(raw_instance.get("reason", "gpu_component") or "gpu_component"),
                    class_id=(int(raw_instance["class_id"]) if raw_instance.get("class_id") is not None else None),
                    model_class_id=(int(raw_instance["model_class_id"]) if raw_instance.get("model_class_id") is not None else None),
                    class_label=str(raw_instance.get("class_label", raw_instance.get("label", "")) or ""),
                )
            )
        instances = tuple(parsed_instances)
        if instances and not point_present:
            first = instances[0]
            point_present = True
            bbox_present = True
            bbox = first.bbox
        else:
            first = instances[0] if instances else None
        return ObserverResult(
            matched=bool(payload.get("matched", False)),
            observer_id=profile.observer_id,
            observer_type=profile.observer_type,
            output=profile.output,
            point_x=(float(payload.get("point_x", first.point_x if first else 0.0) or 0.0) if point_present else None),
            point_y=(float(payload.get("point_y", first.point_y if first else 0.0) or 0.0) if point_present else None),
            bbox=bbox,
            match_count=max(0, int(payload.get("match_count", first.match_count if first else 0) or 0)),
            aggregate_match_count=max(0, int(payload.get("aggregate_match_count", payload.get("match_count", 0)) or 0)),
            confidence=max(0.0, min(1.0, float(payload.get("confidence", first.confidence if first else 0.0) or 0.0))),
            scalar_value=(float(scalar_value) if scalar_value is not None else None),
            sample_count=max(0, int(payload.get("sample_count", 0) or 0)),
            reason=str(payload.get("reason", "gpu_observer_result") or "gpu_observer_result"),
            instances=instances,
            component_extraction_complete=bool(payload.get("component_extraction_complete", True)),
            authoritative_negative=bool(
                profile.output.kind == "presence_flag"
                and payload.get("matched") is False
                and payload.get("component_extraction_complete", True) is True
                and int(payload.get("sample_count", 0) or 0) > 0
            ),
            negative_confidence=1.0,
        )

    def _record_gpu_dispatch(
        self,
        frame: BusFrameSnapshot,
        profile: DeclarativeObserverProfile,
        payload: Mapping[str, Any],
        result: ObserverResult,
        *,
        batch_observer_count: int | None = None,
    ) -> None:
        self._gpu_dispatch_count += 1
        record = {
            "observer_id": profile.observer_id,
            "observer_type": profile.observer_type,
            "surface_token_present": bool(frame.gpu_surface and frame.gpu_surface.surface_token),
            "matched": bool(result.matched),
            "match_count": int(result.match_count),
            "aggregate_match_count": int(result.aggregate_match_count or result.match_count),
            "instance_count": len(result.instances),
            "component_extraction_complete": bool(result.component_extraction_complete),
            "sample_count": int(result.sample_count),
            "result_readback_bytes": int(payload.get("result_readback_bytes", 0) or 0),
            "whole_frame_cpu_readback": bool(payload.get("whole_frame_cpu_readback", False)),
            "gpu_roi_executed": bool(payload.get("gpu_roi_executed", False)),
        }
        if batch_observer_count is not None:
            execution_backend = str(payload.get("execution_backend", "native_gpu_batch") or "native_gpu_batch")
            dispatch_mode = str(payload.get("gpu_dispatch_mode", execution_backend) or execution_backend)
            record.update({
                "batch_observer_count": int(payload.get("batch_observer_count", batch_observer_count) or batch_observer_count),
                "batch_round_count": int(payload.get("batch_round_count", 0) or 0),
                "batch_total_query_count": int(payload.get("batch_total_query_count", 0) or 0),
                "execution_backend": execution_backend,
                "gpu_dispatch_mode": dispatch_mode,
                "batch_fallback_reason": str(payload.get("batch_fallback_reason", "") or ""),
            })
        self._last_gpu_dispatch = record

    def _observe_gpu(
        self,
        frame: BusFrameSnapshot,
        profile: DeclarativeObserverProfile,
        *,
        collect_timing: bool,
    ) -> tuple[ObserverResult, dict[str, Any]]:
        if profile.observer_type not in self._GPU_COLOR_TYPES:
            raise ValueError(
                f"GPU_OBSERVER_TYPE_UNSUPPORTED: {profile.observer_type}; "
                "native GPU observer supports rgb_color_region and rgb_region_coverage only"
            )
        if self._gpu_color_dispatcher is None:
            raise ValueError("GPU_OBSERVER_RUNTIME_UNAVAILABLE: native GPU color dispatcher is missing")
        if self._gpu_color_dispatcher_accepts_timing:
            payload = self._gpu_color_dispatcher(
                frame, profile, collect_timing=collect_timing
            ) or {}
        else:
            payload = self._gpu_color_dispatcher(frame, profile) or {}
        if payload.get("ok") is not True:
            raise RuntimeError(
                "GPU_OBSERVER_EXECUTION_FAILED: "
                + str(payload.get("error", payload.get("reason", "unknown native GPU observer failure")))
            )
        result = self._result_from_gpu_payload(profile, payload)
        self._record_gpu_dispatch(frame, profile, payload, result)
        if not collect_timing:
            return result, {}
        timing = dict(payload.get("timing_ms", {}) or {})
        timing["execution_backend"] = "native_gpu"
        timing["gpu_result_readback_bytes"] = float(payload.get("result_readback_bytes", 0) or 0)
        timing["whole_frame_cpu_readback"] = 1.0 if bool(payload.get("whole_frame_cpu_readback", False)) else 0.0
        return result, timing

    def supports_batch_execution(
        self,
        frame: BusFrameSnapshot,
        profiles: list[DeclarativeObserverProfile],
        *,
        timed: bool = False,
    ) -> bool:
        if not profiles:
            return False
        custom_supported = True
        if self._observer_batch_support_predicate is not None:
            try:
                custom_supported = bool(self._observer_batch_support_predicate(frame, list(profiles)))
            except Exception:
                custom_supported = False
        if custom_supported and timed and self._observer_batch_timed_dispatcher is not None:
            return True
        if custom_supported and not timed and self._observer_batch_dispatcher is not None:
            return True
        return self.supports_native_batch(frame, profiles)

    def supports_native_batch(
        self, frame: BusFrameSnapshot, profiles: list[DeclarativeObserverProfile]
    ) -> bool:
        return bool(
            profiles
            and self._gpu_only(frame)
            and self._gpu_color_batch_dispatcher is not None
            and all(profile.observer_type in self._GPU_COLOR_TYPES for profile in profiles)
        )

    def _record_gpu_batch_mode(
        self, payloads: list[Mapping[str, Any]], observer_count: int
    ) -> None:
        dispatch_modes = {
            str(payload.get("gpu_dispatch_mode", payload.get("execution_backend", "native_gpu_batch")) or "native_gpu_batch")
            for payload in payloads
        }
        if dispatch_modes == {"native_gpu_batch"}:
            self._gpu_batch_call_count += 1
            self._gpu_batch_observer_count += observer_count
            return
        self._gpu_batch_fallback_call_count += 1
        self._gpu_batch_fallback_observer_count += observer_count
        self._last_gpu_batch_fallback_reason = next((
            str(payload.get("batch_fallback_reason", "") or "")
            for payload in payloads
            if payload.get("batch_fallback_reason")
        ), "batch_dispatcher_returned_non_batch_backend")

    def observe_many(
        self, frame: BusFrameSnapshot, profiles: list[DeclarativeObserverProfile]
    ) -> list[ObserverResult]:
        """Execute an approved bounded observer batch when one is registered."""
        if not profiles:
            return []
        if self._observer_batch_dispatcher is not None:
            results = list(self._observer_batch_dispatcher(frame, list(profiles)))
            if len(results) != len(profiles):
                raise RuntimeError("OBSERVER_BATCH_RESULT_COUNT_MISMATCH")
            self._observer_batch_call_count += 1
            self._observer_batch_observer_count += len(profiles)
            return results
        if not self._gpu_only(frame) or self._gpu_color_batch_dispatcher is None:
            return [self.observe(frame, profile) for profile in profiles]
        unsupported = [profile.observer_type for profile in profiles if profile.observer_type not in self._GPU_COLOR_TYPES]
        if unsupported:
            raise ValueError(f"GPU_OBSERVER_TYPE_UNSUPPORTED: {sorted(set(unsupported))}")
        if self._gpu_color_batch_dispatcher_accepts_timing:
            payloads = list(self._gpu_color_batch_dispatcher(
                frame, list(profiles), collect_timing=False
            ))
        else:
            payloads = list(self._gpu_color_batch_dispatcher(frame, list(profiles)))
        if len(payloads) != len(profiles):
            raise RuntimeError("GPU_OBSERVER_BATCH_RESULT_COUNT_MISMATCH")
        self._record_gpu_batch_mode(payloads, len(profiles))
        results: list[ObserverResult] = []
        for profile, payload in zip(profiles, payloads):
            if payload.get("ok") is not True:
                raise RuntimeError(
                    "GPU_OBSERVER_EXECUTION_FAILED: "
                    + str(payload.get("error", payload.get("reason", "unknown native GPU batch failure")))
                )
            result = self._result_from_gpu_payload(profile, payload)
            self._record_gpu_dispatch(
                frame, profile, payload, result, batch_observer_count=len(profiles)
            )
            results.append(result)
        return results

    def observe_many_timed(
        self, frame: BusFrameSnapshot, profiles: list[DeclarativeObserverProfile]
    ) -> list[tuple[ObserverResult, dict[str, Any]]]:
        if not profiles:
            return []
        if self._observer_batch_timed_dispatcher is not None:
            results = list(self._observer_batch_timed_dispatcher(frame, list(profiles)))
            if len(results) != len(profiles):
                raise RuntimeError("OBSERVER_BATCH_RESULT_COUNT_MISMATCH")
            self._observer_batch_call_count += 1
            self._observer_batch_observer_count += len(profiles)
            return results
        if not self._gpu_only(frame) or self._gpu_color_batch_dispatcher is None:
            return [self.observe_timed(frame, profile) for profile in profiles]
        unsupported = [profile.observer_type for profile in profiles if profile.observer_type not in self._GPU_COLOR_TYPES]
        if unsupported:
            raise ValueError(f"GPU_OBSERVER_TYPE_UNSUPPORTED: {sorted(set(unsupported))}")
        started_ns = time.perf_counter_ns()
        if self._gpu_color_batch_dispatcher_accepts_timing:
            raw_payloads = self._gpu_color_batch_dispatcher(
                frame, list(profiles), collect_timing=True
            )
        else:
            raw_payloads = self._gpu_color_batch_dispatcher(frame, list(profiles))
        payloads = [dict(item or {}) for item in raw_payloads]
        if len(payloads) != len(profiles):
            raise RuntimeError("GPU_OBSERVER_BATCH_RESULT_COUNT_MISMATCH")
        total_ms = elapsed_ms(started_ns, time.perf_counter_ns())
        self._record_gpu_batch_mode(payloads, len(profiles))
        results: list[tuple[ObserverResult, dict[str, Any]]] = []
        for profile, payload in zip(profiles, payloads):
            if payload.get("ok") is not True:
                raise RuntimeError("GPU_OBSERVER_EXECUTION_FAILED: " + str(payload.get("error", payload.get("reason", "unknown native GPU batch failure"))))
            result = self._result_from_gpu_payload(profile, payload)
            timing = dict(payload.get("timing_ms", {}) or {})
            execution_backend = str(payload.get("execution_backend", "native_gpu_batch") or "native_gpu_batch")
            dispatch_mode = str(payload.get("gpu_dispatch_mode", execution_backend) or execution_backend)
            timing["execution_backend"] = execution_backend
            timing["gpu_dispatch_mode"] = dispatch_mode
            timing["gpu_result_readback_bytes"] = float(payload.get("result_readback_bytes", 0) or 0)
            timing["whole_frame_cpu_readback"] = 1.0 if bool(payload.get("whole_frame_cpu_readback", False)) else 0.0
            timing.setdefault("observer_preprocess_ms", float(timing.get("gpu_setup_ms", 0.0) or 0.0))
            timing.setdefault("observer_match_ms", float(timing.get("gpu_dispatch_and_readback_ms", 0.0) or 0.0))
            if dispatch_mode == "native_gpu_batch":
                observer_total_ms = float(timing.get("gpu_batch_host_roundtrip_share_ms", total_ms / max(1, len(profiles))) or 0.0)
            else:
                observer_total_ms = float(timing.get("gpu_host_roundtrip_ms", total_ms / max(1, len(profiles))) or 0.0)
                timing["batch_fallback_reason"] = str(payload.get("batch_fallback_reason", "") or "")
            timing["observer_total_ms"] = observer_total_ms
            self._record_gpu_dispatch(
                frame, profile, payload, result, batch_observer_count=len(profiles)
            )
            results.append((result, timing))
        return results

    def observe(self, frame: BusFrameSnapshot, profile: DeclarativeObserverProfile) -> ObserverResult:
        if self._gpu_only(frame) and profile.observer_type not in STRUCTURED_STATE_OBSERVERS:
            if profile.observer_type not in self._GPU_COLOR_TYPES:
                raise ValueError(f"GPU_OBSERVER_TYPE_UNSUPPORTED: {profile.observer_type}")
            result, _timing = self._observe_gpu(frame, profile, collect_timing=False)
            return result
        handler = self._handlers.get(profile.observer_type)
        if handler is None:
            raise ValueError(f"observer runtime missing: {profile.observer_type}")
        return handler(frame, profile)

    def observe_timed(
        self, frame: BusFrameSnapshot, profile: DeclarativeObserverProfile
    ) -> tuple[ObserverResult, dict[str, Any]]:
        started_ns = time.perf_counter_ns()
        if self._gpu_only(frame) and profile.observer_type not in STRUCTURED_STATE_OBSERVERS:
            if profile.observer_type not in self._GPU_COLOR_TYPES:
                raise ValueError(f"GPU_OBSERVER_TYPE_UNSUPPORTED: {profile.observer_type}")
            result, timing = self._observe_gpu(frame, profile, collect_timing=True)
            total_ms = elapsed_ms(started_ns, time.perf_counter_ns())
            timing.setdefault("observer_preprocess_ms", float(timing.get("gpu_setup_ms", 0.0) or 0.0))
            timing.setdefault("observer_match_ms", float(timing.get("gpu_dispatch_and_readback_ms", total_ms) or total_ms))
            timing["observer_total_ms"] = total_ms
            return result, timing

        handler = self._handlers.get(profile.observer_type)
        if handler is None:
            raise ValueError(f"observer runtime missing: {profile.observer_type}")
        timing: dict[str, Any] = {}
        if handler in {_observe_rgb_color, _observe_rgb_patch_template, _observe_rgb_region_coverage}:
            result = handler(frame, profile, timing)
        else:
            result = handler(frame, profile)
        total_ms = elapsed_ms(started_ns, time.perf_counter_ns())
        timing.setdefault("observer_preprocess_ms", 0.0)
        timing.setdefault("observer_match_ms", total_ms)
        timing["observer_total_ms"] = total_ms
        timing["execution_backend"] = "cpu"
        return result, timing

    def summary(self) -> dict[str, Any]:
        return {
            "supported_types": list(self.supported_types),
            "gpu_color_dispatcher_present": self._gpu_color_dispatcher is not None,
            "gpu_color_batch_dispatcher_present": self._gpu_color_batch_dispatcher is not None,
            "observer_batch_dispatcher_present": self._observer_batch_dispatcher is not None,
            "observer_batch_timed_dispatcher_present": self._observer_batch_timed_dispatcher is not None,
            "observer_batch_support_predicate_present": self._observer_batch_support_predicate is not None,
            "observer_batch_call_count": int(self._observer_batch_call_count),
            "observer_batch_observer_count": int(self._observer_batch_observer_count),
            "gpu_supported_types": sorted(self._GPU_COLOR_TYPES),
            "gpu_dispatch_count": int(self._gpu_dispatch_count),
            "gpu_batch_call_count": int(self._gpu_batch_call_count),
            "gpu_batch_observer_count": int(self._gpu_batch_observer_count),
            "gpu_batch_fallback_call_count": int(self._gpu_batch_fallback_call_count),
            "gpu_batch_fallback_observer_count": int(self._gpu_batch_fallback_observer_count),
            "last_gpu_batch_fallback_reason": self._last_gpu_batch_fallback_reason,
            "last_gpu_dispatch": dict(self._last_gpu_dispatch),
            "native_pointer_exposed": False,
        }


def _set_fact(root: dict[str, Any], path: str, value: Any) -> None:
    parts = [part for part in path.split(".") if part]
    if len(parts) < 2 or parts[0] != "facts":
        raise ValueError("fact projection path must start with facts.")
    facts = root.setdefault("facts", {})
    current = facts
    for part in parts[1:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = value


def _set_measurement(root: dict[str, Any], path: str, value: float, unit: str) -> None:
    parts = [part for part in path.split(".") if part]
    if len(parts) < 2 or parts[0] != "measurements":
        raise ValueError("measurement projection path must start with measurements.")
    measurements = root.setdefault("measurements", {})
    current = measurements
    for part in parts[1:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = {"value": float(value), "unit": str(unit or "ratio")}


def _frame_manifest_with_generations(frame: BusFrameSnapshot, session: CaptureBackendV2Session, *, now: float) -> dict[str, Any]:
    manifest = frame.manifest(now=now)
    metadata = dict(manifest.get("metadata", {}) or {})
    manifest["source_generation"] = int(getattr(frame, "source_generation", metadata.get("source_generation", session.source_generation)) or session.source_generation)
    manifest["device_generation"] = int(getattr(frame, "device_generation", metadata.get("device_generation", session.device_generation)) or session.device_generation)
    # A bound-window capture provider owns live window geometry generation.
    # Preserve it when present instead of overwriting it with the generic
    # CaptureBackendV2 session default. This keeps resize/DPI/display changes
    # visible to Detection provenance and SceneState freshness checks.
    manifest["window_generation"] = int(getattr(frame, "window_generation", metadata.get("window_generation", session.window_generation)) or session.window_generation)
    manifest["materialization_id"] = str(getattr(frame, "materialization_id", metadata.get("materialization_id", session.materialization_id)) or session.materialization_id)
    return manifest


ENTITY_OBSERVATION_COVERAGE_CONTRACT = "observer_evaluated_entity_absence_coverage_v0_1"


def _entity_observation_coverage(observation_records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for raw in observation_records:
        if not isinstance(raw, Mapping):
            continue
        output = raw.get("output", {})
        output = dict(output) if isinstance(output, Mapping) else {}
        if str(output.get("kind", "") or "") != "entity_position":
            continue
        records.append({
            "observer_id": str(raw.get("observer_id", "") or ""),
            "observer_type": str(raw.get("observer_type", "") or ""),
            "entity_role": str(output.get("entity_role", raw.get("entity_role", "")) or ""),
            "entity_id": str(output.get("entity_id", raw.get("entity_id", "")) or ""),
            "matched": raw.get("matched") is True,
            "authoritative_absence": raw.get("authoritative_absence") is True,
            "component_extraction_complete": raw.get("component_extraction_complete") is True,
            "reason": str(raw.get("reason", "") or ""),
        })
    return {
        "contract": ENTITY_OBSERVATION_COVERAGE_CONTRACT,
        "record_count": len(records),
        "records": records,
    }


def _finite_coord(position: Mapping[str, Any] | None, axis: str) -> float | None:
    if not position or axis not in position:
        return None
    try:
        value = float(position.get(axis))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _scene_state_from_snapshot(snapshot: ToySceneStateSnapshot, *, profile: UnifiedPerceptionProfile,
                               frame_manifest: dict[str, Any], raw_detection_events: Iterable[dict[str, Any]],
                               observation_records: Iterable[dict[str, Any]],
                               resolved_evidence: Iterable[ResolvedEvidence],
                               provenance_resolved_evidence: Iterable[ResolvedEvidence] = (),
                               fusion_summary: Mapping[str, Any] | None = None,
                               fusion_profile: EvidenceFusionProfile | None = None,
                               scene_projection: ResolvedEvidenceSceneProjection | None = None,
                               temporal_projection: TemporalSceneStateProjection | None = None,
                               activation_summary: Mapping[str, Any] | None = None,
                               scene_context_classifier_summary: Mapping[str, Any] | None = None,
                               observation_manifest: Mapping[str, Any] | None = None) -> dict[str, Any]:
    now_ms = int(snapshot.updated_ms)
    fresh = snapshot.is_fresh(now_ms)
    resolved_records = list(resolved_evidence)
    provenance_records = list(provenance_resolved_evidence)
    projection = scene_projection or ResolvedEvidenceSceneProjector().project(
        resolved_records,
        frame_id=str(snapshot.frame_id),
        coordinate_space=profile.coordinate_space,
        coordinate_reference=profile.coordinate_reference,
    )
    if not projection.ok:
        raise RuntimeError(f"resolved evidence scene projection failed closed: {projection.projection_errors}")

    entities = [
        dict(item)
        for item in (temporal_projection.current_entities if temporal_projection is not None else projection.entities)
    ]
    from automation_studio.temporal_scene_state import project_selected_role_entity
    selections = temporal_projection.role_selections if temporal_projection is not None else {}
    navigation_role = temporal_projection.navigation_role if temporal_projection is not None else "target"
    player_entity = project_selected_role_entity(entities, 'player', selections.get('player'))
    target_entity = project_selected_role_entity(entities, navigation_role, selections.get(navigation_role))
    player_position = dict(player_entity.get("position", {}) or {}) if player_entity else None
    target_position = dict(target_entity.get("position", {}) or {}) if target_entity else None
    player_x = _finite_coord(player_position, "x")
    player_y = _finite_coord(player_position, "y")
    target_x = _finite_coord(target_position, "x")
    target_y = _finite_coord(target_position, "y")
    delta_x = (target_x - player_x) if (player_x is not None and target_x is not None) else None
    delta_y = (target_y - player_y) if (player_y is not None and target_y is not None) else None
    relative_vector = (
        {"x": delta_x, "y": delta_y}
        if (delta_x is not None and delta_y is not None)
        else ({"x": delta_x} if delta_x is not None else None)
    )
    distance = (
        math.hypot(delta_x, delta_y)
        if (delta_x is not None and delta_y is not None)
        else (abs(delta_x) if delta_x is not None else None)
    )

    raw_events = [dict(item) for item in raw_detection_events]
    raw_event_ids = [str(item.get("event_id", "") or "") for item in raw_events if item.get("event_id")]
    observations_by_id: dict[str, Any] = {}
    for record in observation_records:
        observer_id = str(record.get("observer_id", "") or "")
        observations_by_id[observer_id] = dict(record)
    entity_observation_coverage = _entity_observation_coverage(observation_records)
    entity_counts: dict[str, int | None] = {}
    counts_by_id: dict[str, int | None] = {}
    tracked_card_ids = (temporal_projection.diagnostics.get("profile", {}).get("entity_loss_tolerance_frames", {})
                        if temporal_projection is not None else {})
    if tracked_card_ids or any(
        observer.output.entity_role in (*SCENE_ENTITY_ROLES[1:], *_TACTICAL_SCENE_ENTITY_ROLES)
        for observer in profile.observers
    ):
        for record in observation_records:
            role = record["entity_role"]
            entity_id = record["entity_id"]
            if record["output"]["kind"] != "entity_position" or role not in _COUNTED_SCENE_ENTITY_ROLES:
                continue
            count = sum(record["observer_id"] in item["source_observer_ids"] for item in entities)
            qualified = (fresh and record["component_extraction_complete"]
                         and (count > 0 or record["authoritative_absence"]))
            counts_by_id[entity_id] = count if qualified else None
            previous_count = entity_counts.get(role, 0)
            entity_counts[role] = previous_count + count if qualified and previous_count is not None else None
    target_absence_observed = any(
        str(item.get("entity_role", "") or "") == navigation_role
        and item.get("authoritative_absence") is True
        and item.get("component_extraction_complete") is True
        and item.get("matched") is False
        for item in list(entity_observation_coverage.get("records", []) or [])
        if isinstance(item, Mapping)
    )

    target_id = str(target_entity.get("entity_id", "") or "") if target_entity else ""
    target_track_id = str(target_entity.get("track_id", "") or "") if target_entity else ""
    target_continuity = str(target_entity.get("continuity", "") or "") if target_entity else ""
    target_role_selection = (
        dict(temporal_projection.role_selections.get(navigation_role, {}) or {})
        if temporal_projection is not None
        else {}
    )
    classifier_summary = dict(scene_context_classifier_summary or {})
    classifier_activation = classifier_summary.get("activation_context", {})
    classifier_activation = dict(classifier_activation) if isinstance(classifier_activation, Mapping) else {}
    classified_context = classifier_activation.get("context", {}) if classifier_activation.get("fresh") else {}
    classified_context = dict(classified_context) if isinstance(classified_context, Mapping) else {}
    scene = {
        "schema_version": UNIFIED_PERCEPTION_SCENE_SCHEMA,
        "contract": UNIFIED_PERCEPTION_CONTRACT,
        "frame_id": str(frame_manifest.get("frame_id", "")),
        **({"observation_id":observation_manifest["observation_id"]} if observation_manifest else {}),
        "observed_at_ms": now_ms,
        "expires_at_ms": int(snapshot.expires_ms),
        "fresh": bool(fresh),
        "coordinate_space": profile.coordinate_space,
        **({"coordinate_reference": dict(profile.coordinate_reference)} if profile.coordinate_reference else {}),
        "scene_id": str(classified_context.get("scene_id", "") or ""),
        "room_id": str(classified_context.get("room_id", "") or ""),
        "phase_id": str(classified_context.get("phase_id", "") or ""),
        "ui_state": str(classified_context.get("ui_state", "") or ""),
        "scene_context": dict(classified_context),
        "evidence_ids": list(projection.evidence_ids),
        "entities": entities,
        **({"entity_counts": entity_counts, "entity_counts_by_id": counts_by_id} if counts_by_id else {}),
        "player": {
            "position": player_position,
            "evidence_ids": list(player_entity.get("evidence_ids", [])) if player_entity else [],
            **({"facing_x": player_entity["facing_x"], "facing_x_basis": "observed_horizontal_motion",
                "facing_observed_at_ms": player_entity["facing_observed_at_ms"]}
               if player_entity and player_entity.get("facing_x") else {}),
        },
        "navigation": {
            "target_id": target_id,
            **({"target_entity_role": navigation_role} if navigation_role != "target" else {}),
            "target_track_id": target_track_id or str(target_role_selection.get("track_id", "") or ""),
            "target_continuity": target_continuity or str(target_role_selection.get("continuity", "") or ""),
            "target_temporarily_lost": bool(target_role_selection.get("track_id")) and str(target_role_selection.get("continuity", "")) == "temporarily_lost",
            "target_position": target_position,
            "delta_x": delta_x,
            "delta_y": delta_y,
            "relative_vector": relative_vector,
            "distance": distance,
            "evidence_ids": list(target_entity.get("evidence_ids", [])) if target_entity else [],
        },
        "facts": dict(projection.facts),
        "measurements": dict(projection.measurements),
        "temporal_scene": temporal_projection.to_dict() if temporal_projection is not None else {},
        "observations": observations_by_id,
        "ui": dict(projection.ui),
        "perception": {
            "source_id": profile.source_id,
            "profile_schema": profile.schema_version,
            "observation_mode": profile.observation_mode,
            "observer_evaluation_mode": profile.observer_evaluation_mode,
            "observer_types": sorted({item.observer_type for item in profile.observers}),
            "frame_manifest": dict(frame_manifest),
            **({"observation_manifest":dict(observation_manifest)} if observation_manifest else {}),
            **({"observation_coordinate_space": profile.observation_coordinate_space} if profile.coordinate_reference else {}),
            "detection_event_ids": raw_event_ids,
            "raw_detection_events": raw_events,
            "provenance_resolved_evidence": [item.to_dict() for item in provenance_records],
            "resolved_evidence": [item.to_dict() for item in resolved_records],
            "evidence_summary": dict(projection.evidence_summary),
            "fusion_profile": fusion_profile.to_dict() if fusion_profile is not None else {},
            "fusion_summary": dict(fusion_summary or {}),
            "scene_projection": projection.to_dict(),
            "scene_projection_contract": RESOLVED_EVIDENCE_SCENE_PROJECTION_CONTRACT,
            "temporal_scene_state_enabled": temporal_projection is not None,
            "temporal_scene_state_contract": TEMPORAL_SCENE_STATE_CONTRACT if temporal_projection is not None else "",
            "temporal_scene_state": temporal_projection.to_dict() if temporal_projection is not None else {},
            "source_stack_summary": dict(projection.source_stack_summary),
            "model_stack_summary": dict(projection.source_stack_summary),
            "observer_activation": dict(activation_summary or {}),
            "entity_observation_coverage": entity_observation_coverage,
            "scene_context_classifier": classifier_summary,
            "conflict_summary": dict(projection.conflict_summary),
            "scene_state_consumes_only_accepted_resolved_evidence": True,
            "raw_detection_event_projection_authority": False,
            "provider_business_orchestration": False,
        },
    }
    if projection.text:
        scene["text"] = dict(projection.text)

    if target_position is not None:
        scene["navigation"]["target_visible"] = True
    elif target_absence_observed:
        scene["navigation"]["target_visible"] = False

    if profile.legacy_behavior_projection:
        move_requested = bool(profile.move_requested and fresh and distance is not None and distance > profile.stop_radius)
        scene["navigation"].update({"move_requested": move_requested, "stop_radius": profile.stop_radius})
        scene["policy"] = {
            "move_requested": move_requested,
            "urgent_requested": False,
            "target_id": target_id or profile.target_id,
        }
    # Advisory facts are derived from the same accepted frame, never from Canvas
    # overlays or retained/lost tracks. Controllers must recheck at issue time.
    from automation_studio.navigation_scene_evidence import inspect_navigation_scene
    scene["navigation"]["control_readiness"] = inspect_navigation_scene(scene, now_ms=now_ms)
    # Preserve the existing saved read-only gate, but label it explicitly as
    # preview-only. The Controller always rechecks context with control use;
    # this advisory projection cannot authorize real room-dependent movement.
    scene["navigation"]["context_control_readiness"] = inspect_navigation_scene(
        scene, now_ms=now_ms, require_scene_context=True, context_use="preview")
    scene["navigation"]["context_candidate_readiness"] = dict(scene["navigation"]["context_control_readiness"])
    scene["navigation"]["qualified_context_control_readiness"] = inspect_navigation_scene(
        scene, now_ms=now_ms, require_scene_context=True)
    return scene


def _normalize_observer_activation_context(value: Any) -> dict[str, Any]:
    """Normalize one read-only contextual activation fact from a host capability.

    The provider is deliberately not a SceneState provider and has no authority to
    select a Runner, mutate a Blueprint, approve a model, capture a frame, or issue
    input.  It only reports the latest scene/room/phase-like context.
    """

    if value in (None, ""):
        return {
            "schema_version": OBSERVER_CONTEXT_ACTIVATION_SCHEMA,
            "fresh": False,
            "context": {},
            "generation": "",
            "reason": "context_unavailable",
        }
    if not isinstance(value, Mapping):
        raise TypeError("observer activation context provider must return an object")
    if "context" in value or "fresh" in value or "schema_version" in value:
        schema = str(value.get("schema_version", OBSERVER_CONTEXT_ACTIVATION_SCHEMA) or OBSERVER_CONTEXT_ACTIVATION_SCHEMA)
        if schema != OBSERVER_CONTEXT_ACTIVATION_SCHEMA:
            raise ValueError(f"observer activation context schema must equal {OBSERVER_CONTEXT_ACTIVATION_SCHEMA!r}")
        raw_context = value.get("context", {})
        if raw_context in (None, ""):
            raw_context = {}
        if not isinstance(raw_context, Mapping):
            raise TypeError("observer activation context.context must be an object")
        return {
            "schema_version": schema,
            "fresh": bool(value.get("fresh", False)),
            "context": {str(key): item for key, item in raw_context.items()},
            "generation": str(value.get("generation", "") or ""),
            "reason": str(value.get("reason", "") or ("fresh" if value.get("fresh") else "stale")),
        }
    # Plain mapping is accepted as a convenience capability result and is fresh
    # for this call only; it is never cached across observation cycles.
    return {
        "schema_version": OBSERVER_CONTEXT_ACTIVATION_SCHEMA,
        "fresh": True,
        "context": {str(key): item for key, item in value.items()},
        "generation": "",
        "reason": "fresh_plain_mapping",
    }


def _scope_matches_activation_context(
    binding_scope: Mapping[str, Any],
    context: Mapping[str, Any],
    *,
    scope_keys: Iterable[str],
    context_fresh: bool,
    require_fresh_context: bool,
) -> bool:
    for key in scope_keys:
        if key not in binding_scope:
            continue
        expected = binding_scope.get(key)
        if expected == "*":
            continue
        if require_fresh_context and not context_fresh:
            return False
        if key not in context or context.get(key) != expected:
            return False
    return True


def resolve_contextual_observer_activation(
    profile: UnifiedPerceptionProfile,
    context_provider: Callable[[], Any] | None,
) -> tuple[tuple[DeclarativeObserverProfile, ...], dict[str, Any]]:
    configured = tuple(profile.observers)
    activation = dict(profile.context_activation or {})
    mode = str(activation.get("mode", OBSERVER_CONTEXT_ACTIVATION_ALL) or OBSERVER_CONTEXT_ACTIVATION_ALL)
    if mode == OBSERVER_CONTEXT_ACTIVATION_ALL:
        return configured, {
            "contract": OBSERVER_CONTEXT_ACTIVATION_CONTRACT,
            "enabled": False,
            "mode": OBSERVER_CONTEXT_ACTIVATION_ALL,
            "scope_keys": [],
            "context_provider_present": context_provider is not None,
            "context_fresh": False,
            "context": {},
            "context_generation": "",
            "context_reason": "activation_disabled",
            "active_observer_ids": [item.observer_id for item in configured],
            "inactive_observer_ids": [],
            "active_model_resource_ids": [
                str(item.get("model_resource_id", "") or "")
                for item in profile.model_bindings
                if str(item.get("model_resource_id", "") or "")
            ],
            "inactive_model_resource_ids": [],
            "automatic_model_replacement": False,
            "model_output_direct_action": False,
        }

    scope_keys = tuple(str(item) for item in activation.get("scope_keys", DEFAULT_OBSERVER_CONTEXT_SCOPE_KEYS))
    require_fresh = bool(activation.get("require_fresh_context", True))
    context_envelope: dict[str, Any]
    if context_provider is None:
        context_envelope = _normalize_observer_activation_context(None)
        context_envelope["reason"] = "context_provider_missing"
    else:
        try:
            context_envelope = _normalize_observer_activation_context(context_provider())
        except Exception as exc:
            context_envelope = _normalize_observer_activation_context(None)
            context_envelope["reason"] = f"context_provider_error:{type(exc).__name__}"
    context = dict(context_envelope.get("context", {}) or {})
    context_fresh = bool(context_envelope.get("fresh", False))

    binding_by_observer = {
        str(item.get("observer_id", "") or ""): dict(item)
        for item in profile.model_bindings
        if str(item.get("observer_id", "") or "")
    }
    if profile.model_binding:
        model_backed = [
            observer for observer in configured
            if observer.observer_type in {APPROVED_RGB_LINEAR_MODEL_OBSERVER, YOLO_DETECT_OBSERVER}
        ]
        if len(model_backed) == 1:
            binding_by_observer.setdefault(model_backed[0].observer_id, dict(profile.model_binding))

    active: list[DeclarativeObserverProfile] = []
    inactive: list[DeclarativeObserverProfile] = []
    active_models: list[str] = []
    inactive_models: list[str] = []
    decisions: list[dict[str, Any]] = []
    for observer in configured:
        binding = binding_by_observer.get(observer.observer_id)
        if not binding:
            active.append(observer)
            decisions.append({
                "observer_id": observer.observer_id,
                "active": True,
                "reason": "non_model_observer_not_context_gated",
            })
            continue
        binding_scope = binding.get("scope", {})
        binding_scope = dict(binding_scope) if isinstance(binding_scope, Mapping) else {}
        matched = _scope_matches_activation_context(
            binding_scope,
            context,
            scope_keys=scope_keys,
            context_fresh=context_fresh,
            require_fresh_context=require_fresh,
        )
        model_id = str(binding.get("model_resource_id", "") or "")
        if matched:
            active.append(observer)
            if model_id:
                active_models.append(model_id)
        else:
            inactive.append(observer)
            if model_id:
                inactive_models.append(model_id)
        decisions.append({
            "observer_id": observer.observer_id,
            "model_resource_id": model_id,
            "model_role": str(binding.get("model_role", "") or ""),
            "binding_scope": binding_scope,
            "active": matched,
            "reason": "scope_match" if matched else "scope_mismatch_or_context_unavailable",
        })

    return tuple(active), {
        "contract": OBSERVER_CONTEXT_ACTIVATION_CONTRACT,
        "enabled": True,
        "mode": OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE,
        "scope_keys": list(scope_keys),
        "require_fresh_context": require_fresh,
        "context_provider_present": context_provider is not None,
        "context_fresh": context_fresh,
        "context": context,
        "context_generation": str(context_envelope.get("generation", "") or ""),
        "context_reason": str(context_envelope.get("reason", "") or ""),
        "active_observer_ids": [item.observer_id for item in active],
        "inactive_observer_ids": [item.observer_id for item in inactive],
        "active_model_resource_ids": sorted(set(active_models)),
        "inactive_model_resource_ids": sorted(set(inactive_models)),
        "decisions": decisions,
        "automatic_model_replacement": False,
        "model_output_direct_action": False,
    }


LOCAL_ROI_MAX_CONSECUTIVE_HITS = 8


class UnifiedPerceptionSceneSource:
    """Capture/observer/evidence/SceneState provider with no intent or input authority."""

    def __init__(self, *, profile: UnifiedPerceptionProfile | dict[str, Any],
                 capture_provider: Callable[..., HeadlessFrameSnapshot] | None, run_id: str,
                 fresh_capture_provider: Callable[..., HeadlessFrameSnapshot] | None = None,
                 frame_resource_releaser: Callable[[BusFrameSnapshot, str], Mapping[str, Any] | bool | None] | None = None,
                 backend_id: str = "unified_perception_injected_capture",
                 observer_registry: ObserverRuntimeRegistry | None = None,
                 own_observer_registry: bool = False,
                 evidence_resolution_profile: EvidenceResolutionProfile | Mapping[str, Any] | None = None,
                 evidence_fusion_profile: EvidenceFusionProfile | Mapping[str, Any] | None = None,
                 temporal_scene_profile: TemporalSceneStateProfile | Mapping[str, Any] | None = None,
                 product_clock: Callable[[], float] | None = None,
                 telemetry_clock_ns: TelemetryClock | None = None,
                 capture_diagnostics_observer: Callable[[Mapping[str, Any]], Any] | None = None,
                 frame_data_plane_publisher: Callable[[BusFrameSnapshot], Mapping[str, Any]] | None = None,
                 scene_state_projection_observer: Callable[[Mapping[str, Any]], Any] | None = None,
                 observation_commit_validator: Callable[[], Any] | None = None,
                 perception_diagnostics_observer: Callable[[Mapping[str, Any]], Any] | None = None,
                 observer_activation_context_provider: Callable[[], Any] | None = None,
                 scene_context_classifier_profile: SceneContextClassifierProfile | Mapping[str, Any] | None = None) -> None:
        self.profile = profile if isinstance(profile, UnifiedPerceptionProfile) else UnifiedPerceptionProfile.from_dict(profile)
        self.run_id = str(run_id or "unified_perception_run")
        self.observation_commit_validator = observation_commit_validator
        self.product_clock = product_clock or time.monotonic
        self.telemetry_clock_ns = telemetry_clock_ns or default_telemetry_clock_ns
        telemetry_value = dict(self.profile.diagnostics.get("telemetry", {}) or {})
        self.telemetry_profile = PerceptionTelemetryProfile.from_dict(telemetry_value)
        # Detailed perception timing is an opt-in external diagnostic stream.
        # The product source retains only O(1) counters and never aggregates
        # samples, percentiles, raw cycle records, or Runtime Events internally.
        self.scene_state_projection_observer = scene_state_projection_observer
        self.scene_state_projection_emit_count = 0
        self.scene_state_projection_failure_count = 0
        self.perception_diagnostics_observer = perception_diagnostics_observer
        self.perception_diagnostics_enabled = bool(
            self.telemetry_profile.enabled and perception_diagnostics_observer is not None
        )
        self.perception_diagnostics_emit_count = 0
        self.perception_diagnostics_dropped_count = 0
        self.perception_diagnostics_failure_count = 0
        self.observer_activation_context_provider = observer_activation_context_provider
        self.last_observer_activation: dict[str, Any] = {}
        self._owns_observer_registry = observer_registry is None or own_observer_registry
        self.observer_registry = observer_registry or ObserverRuntimeRegistry()
        self.observer_registry.prepare(self.profile.observers)
        if isinstance(scene_context_classifier_profile, SceneContextClassifierProfile):
            self.scene_context_classifier_profile = scene_context_classifier_profile
        elif scene_context_classifier_profile is not None:
            self.scene_context_classifier_profile = SceneContextClassifierProfile.from_dict(scene_context_classifier_profile)
        else:
            self.scene_context_classifier_profile = None
        self.scene_context_classifier = (
            SceneContextClassifier(self.scene_context_classifier_profile)
            if self.scene_context_classifier_profile is not None
            else None
        )
        self.last_scene_context_classifier: dict[str, Any] = {}
        if self.scene_context_classifier_profile is not None:
            if self.profile.observer_evaluation_mode != OBSERVER_EVALUATION_ALL:
                raise ValueError("scene context classifier requires observer_evaluation_mode='all'")
            observers_by_id = {item.observer_id: item for item in self.profile.observers}
            for observer_id in self.scene_context_classifier_profile.observer_ids:
                observer = observers_by_id.get(observer_id)
                if observer is None:
                    raise ValueError(f"scene context classifier references unknown observer_id: {observer_id}")
                if observer.observer_type in {APPROVED_RGB_LINEAR_MODEL_OBSERVER, YOLO_DETECT_OBSERVER}:
                    raise ValueError(
                        "scene context classifier v0_1 signal observers must be non-model observers so classification remains "
                        "available before specialized model activation"
                    )
        self.evidence_resolution_profile_from_blueprint = evidence_resolution_profile is not None
        if isinstance(evidence_resolution_profile, EvidenceResolutionProfile):
            self.evidence_resolution_profile = evidence_resolution_profile
        elif evidence_resolution_profile is not None:
            self.evidence_resolution_profile = EvidenceResolutionProfile.from_dict(
                evidence_resolution_profile,
                default_coordinate_space=self.profile.coordinate_space,
                default_max_evidence_age_ms=self.profile.event_ttl_ms,
                default_minimum_confidence=self.profile.minimum_confidence,
            )
        else:
            self.evidence_resolution_profile = EvidenceResolutionProfile.default_for(
                coordinate_space=self.profile.coordinate_space,
                max_evidence_age_ms=self.profile.event_ttl_ms,
                minimum_confidence=self.profile.minimum_confidence,
                reference=self.profile.coordinate_reference,
            )
        self.evidence_resolver = EvidenceResolver(self.evidence_resolution_profile)
        self.evidence_fusion_profile_from_blueprint = evidence_fusion_profile is not None
        if isinstance(evidence_fusion_profile, EvidenceFusionProfile):
            self.evidence_fusion_profile = evidence_fusion_profile
        elif evidence_fusion_profile is not None:
            self.evidence_fusion_profile = EvidenceFusionProfile.from_dict(evidence_fusion_profile)
        else:
            self.evidence_fusion_profile = None
        self.evidence_fusion_engine = EvidenceFusionEngine(self.evidence_fusion_profile) if self.evidence_fusion_profile is not None else None
        self.temporal_scene_profile_from_blueprint = temporal_scene_profile is not None
        if isinstance(temporal_scene_profile, TemporalSceneStateProfile):
            self.temporal_scene_profile = temporal_scene_profile
        else:
            self.temporal_scene_profile = TemporalSceneStateProfile.from_dict(temporal_scene_profile)
        self.temporal_scene_tracker = (
            TemporalSceneStateTracker(self.temporal_scene_profile)
            if self.temporal_scene_profile.enabled
            else None
        )
        self.scene_projector = ResolvedEvidenceSceneProjector()
        self.capture_session = None
        if capture_provider is not None:
            liveness_diag = dict(self.profile.diagnostics or {})
            self.capture_session = CaptureBackendV2Session(
                CaptureBackendV2Config(
                    backend_id=str(backend_id),
                    max_age_ms=float(self.profile.frame_max_age_ms),
                    coordinate_space=self.profile.observation_coordinate_space or self.profile.coordinate_space,
                    provider_mode="injected",
                    allow_real_capture=True,
                    allow_synthetic_fallback=False,
                    track_source_liveness=bool(liveness_diag.get("track_source_liveness", False)),
                    max_source_stall_ms=float(liveness_diag.get("max_source_stall_ms", 0.0) or 0.0),
                ),
                capture_provider=capture_provider,
                fresh_capture_provider=fresh_capture_provider,
                frame_resource_releaser=frame_resource_releaser,
                capture_diagnostics_observer=capture_diagnostics_observer,
                frame_data_plane_publisher=frame_data_plane_publisher,
                product_clock=product_clock,
            )
            self.capture_session.start()
        self.detection_bus = DetectionBusPrototype(run_id=self.run_id, default_ttl_ms=self.profile.event_ttl_ms,
                                                   default_claim_lease_ms=min(self.profile.event_ttl_ms, 500))
        self.builder = ToySceneStateBuilder(ToySceneStateConfig(state_ttl_ms=self.profile.state_ttl_ms,
                                                                 event_ttl_ms=self.profile.event_ttl_ms,
                                                                 target_loss_tolerance_frames=self.profile.target_loss_tolerance_frames,
                                                                 min_confidence=self.profile.minimum_confidence))
        self.last_snapshot: ToySceneStateSnapshot | None = None
        self._last_successful_frame_id = 0
        self.last_scene_state: dict[str, Any] = {}
        self._navigation_target_selection = ("", "")
        self._navigation_entity_selector = ("target", "", "")
        self._observer_monitor_scope = ""
        self._observer_last_local_bbox: dict[str, tuple[int, int, int, int]] = {}
        self._observer_local_roi_streak: dict[str, int] = {}
        self._observer_last_bbox_source_sig: tuple[Any, ...] | None = None
        # B1 L1/L2 cadence & ROI dirty-skip caches (strictly keyed & flushed on source/gen change)
        self._observer_cadence_cache: dict[str, dict[str, Any]] = {}
        self._observer_roi_sample_cache: dict[str, bytes] = {}
        self._total_observer_evals_saved = 0
        self.node_profiles: dict[str, UnifiedPerceptionProfile] = {}
        self.last_cycle: dict[str, Any] = {}
        self.cycle_count = 0
        self._legacy_toy_snapshot_observe_count = 0
        self._prefetched_snapshot: ToySceneStateSnapshot | None = None
        self._prefetched_scene_state: dict[str, Any] | None = None
        self._observation_barrier_wait_count = 0
        self._observation_barrier_success_count = 0
        self._observation_barrier_timeout_count = 0
        self._observation_barrier_failure_count = 0
        self._observation_barrier_prefetch_count = 0
        self._observation_barrier_prefetch_consumed_count = 0
        self._scene_handoff_prefetch_count = 0
        self._scene_handoff_prefetch_reject_count = 0
        self._observation_barrier_total_wait_ms = 0.0
        self._last_observation_barrier_result: dict[str, Any] = {}

    def _observe_capture_idle(self, capture_event: Any) -> ToySceneStateSnapshot:
        """Project a bounded no-new-frame cycle without reusing prior evidence.

        Event-driven capture may legitimately produce no newer frame while the
        source may still be running; health is not established by idle. The
        resulting SceneState is fresh only for control flow, and intentionally
        carries no dynamic target, frame provenance or fresh-pixel authority.
        """
        now_mono = self.product_clock()
        now_ms = int(now_mono * 1000.0)
        last_successful_frame_id = int(self._last_successful_frame_id)
        snapshot = ToySceneStateSnapshot(
            frame_id=0,
            updated_ms=now_ms,
            expires_ms=now_ms + self.profile.state_ttl_ms,
            player=None,
            targets=(),
            current_target=None,
            confidence=0.0,
            source_evidence_ids=(),
        )
        scene_state = {
            "schema_version": UNIFIED_PERCEPTION_SCENE_SCHEMA,
            "contract": UNIFIED_PERCEPTION_CONTRACT,
            "frame_id": "",
            "observed_at_ms": now_ms,
            "expires_at_ms": now_ms + self.profile.state_ttl_ms,
            "fresh": True,
            "coordinate_space": self.profile.coordinate_space,
            "evidence_ids": [],
            "entities": [],
            "player": {"position": None, "evidence_ids": []},
            "navigation": {
                "target_id": "",
                "target_track_id": "",
                "target_continuity": "",
                "target_temporarily_lost": False,
                "target_position": None,
                "delta_x": None,
                "delta_y": None,
                "relative_vector": None,
                "distance": None,
                "evidence_ids": [],
            },
            "facts": {},
            "measurements": {},
            "temporal_scene": {},
            "observations": {},
            "ui": {},
            "perception": {
                "source_id": self.profile.source_id,
                "profile_schema": self.profile.schema_version,
                "observation_mode": self.profile.observation_mode,
                "observer_evaluation_mode": self.profile.observer_evaluation_mode,
                "observer_types": [item.observer_type for item in self.profile.observers],
                "capture_idle": True,
                "capture_idle_reason": str(getattr(capture_event, "reason", "") or "capture_provider_transient_idle"),
                "capture_idle_detail": str(getattr(capture_event, "detail", "") or ""),
                "capture_health": dict(capture_event.capture_health or {"status": "UNKNOWN", "fresh_capture": False}),
                "source_frame_reused": False,
                "last_successful_frame_id": str(last_successful_frame_id) if last_successful_frame_id > 0 else "",
                "action_target_admissible": False,
                "frame_manifest": {},
                "detection_event_ids": [],
                "raw_detection_events": [],
                "resolved_evidence": [],
                "entity_observation_coverage": {
                    "contract": ENTITY_OBSERVATION_COVERAGE_CONTRACT,
                    "record_count": 0,
                    "records": [],
                },
                "scene_state_consumes_only_accepted_resolved_evidence": True,
                "raw_detection_event_projection_authority": False,
                "provider_business_orchestration": False,
            },
        }
        self.last_snapshot = snapshot
        self.last_scene_state = scene_state
        self.last_cycle = {
            "cycle": self.cycle_count,
            "ok": True,
            "capture_idle": True,
            "capture_event": capture_event.to_dict(),
            "scene_state": scene_state,
            "capture_count_this_cycle": 1,
            "lease_acquire_count_this_cycle": 0,
            "lease_release_count_this_cycle": 0,
            "scene_state_committed": True,
            "partial_scene_state_committed": False,
            "source_frame_reused": False,
            "action_target_admissible": False,
            "hidden_retry_capture_count": 0,
        }
        return snapshot

    def _observe_cycle_snapshot(
        self,
        *,
        _detached_frame_sink: dict[str, Any] | None = None,
        require_fresh_frame: bool = False,
    ) -> ToySceneStateSnapshot:
        """Run one perception cycle and keep the canonical mapping in last_scene_state."""
        self.cycle_count += 1
        telemetry_enabled = bool(self.perception_diagnostics_enabled)
        cycle_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
        stage_spans: dict[str, float] | None = {} if telemetry_enabled else None
        per_observer_spans: list[dict[str, Any]] | None = [] if telemetry_enabled else None

        # Lease counters are product state and already available as O(1)
        # properties.  Do not build the full CaptureSession diagnostic summary
        # on every SceneState cycle.
        summary_build_ms = 0.0
        has_structured = any(o.enabled and o.observer_type in STRUCTURED_STATE_OBSERVERS for o in self.profile.observers)
        observation_id = f"{self.run_id}:observation:{self.cycle_count}" if has_structured else ""
        observation_manifest = {"observation_id":observation_id, "kind":"structured", "sources":{},
            "materialization_id":self.run_id+":observation_source:"+self.profile.source_id,
            "coordinate_space":self.profile.coordinate_space} if has_structured else {}
        if observation_manifest and self.capture_session:
            observation_manifest['capture_identity'] = dict(self.last_scene_state.get('perception', {}).get(
                'observation_manifest', {}).get('capture_identity', {}))
        lease_acquire_count_before = self.capture_session.lease_acquire_count if self.capture_session else 0
        lease_release_count_before = self.capture_session.lease_release_count if self.capture_session else 0
        capture_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
        capture_event = lease = None
        if self.capture_session:
            capture_event, lease, acquire_reason = (self.capture_session.capture_and_acquire(require_fresh_frame=True)
                if require_fresh_frame else self.capture_session.capture_and_acquire())
            if capture_event.ok and capture_event.event == "capture_idle" and not has_structured:
                return self._observe_capture_idle(capture_event)
            if not capture_event.ok and not has_structured:
                raise RuntimeError(f"unified perception capture failed: {capture_event.reason}: {capture_event.detail}")
            if lease is None and not has_structured:
                raise RuntimeError(f"unified perception frame lease unavailable: {acquire_reason}")
        if telemetry_enabled:
            stage_spans["capture_ms"] = elapsed_ms(capture_start_ns, self.telemetry_clock_ns()) if self.capture_session else 0.0
            if capture_event is not None:
                for name, value in dict(capture_event.stage_timing_ms or {}).items():
                    if isinstance(value, (int, float)):
                        stage_spans[str(name)] = float(value)
            stage_spans['framelease_acquire_ms'] = 0.0
            stage_spans['frame_lease_acquire_ms'] = 0.0
        lease_hold_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0

        observation_records: list[dict[str, Any]] = []
        published_records: list[dict[str, Any]] = []
        staged_publications: list[dict[str, Any]] = []
        claimed_records: list[dict[str, Any]] = []
        ack_records: list[dict[str, Any]] = []
        raw_detection_events: list[dict[str, Any]] = []
        provenance_records: list[ResolvedEvidence] = []
        resolved_records: list[ResolvedEvidence] = []
        toy_events: list[ToyObservationEvent] = []
        frame_manifest: dict[str, Any] = {}
        query: dict[str, Any] = {}
        scene_projection: ResolvedEvidenceSceneProjection | None = None
        temporal_plan: TemporalSceneStatePlan | None = None
        temporal_projection: TemporalSceneStateProjection | None = None
        fusion_summary: dict[str, Any] = {}
        now_mono = self.product_clock()
        try:
            frame = lease.frame if lease else None
            frame_id = str(frame.frame_id) if frame else ""
            now_mono = self.product_clock()
            recognition_started_at_monotonic = now_mono
            now_ms = int(now_mono * 1000.0)
            if frame is not None:
                frame_manifest = _frame_manifest_with_generations(frame, self.capture_session, now=now_mono)
                if observation_manifest:
                    observation_manifest['capture_identity'] = {key:frame_manifest[key] for key in (
                        'materialization_id','source_generation','backend_generation','device_generation','window_generation')}
                data_plane_projection = self.capture_session.frame_data_plane_projection(
                    int(frame.frame_id) if frame else 0
                )
                if data_plane_projection.get("accepted") is True:
                    for key in (
                        "payload_ref",
                        "payload_transport",
                        "payload_byte_size",
                    ):
                        value = data_plane_projection.get(key)
                        if value not in (None, ""):
                            frame_manifest[key] = value
                if _detached_frame_sink is not None:
                    # Copy the exact frame while the observation cycle still owns the
                    # original valid FrameLease. Slow observer/model inference may
                    # outlive frame_max_age_ms; re-acquiring latest afterwards would
                    # incorrectly reject this already-admitted source frame as stale.
                    _detached_frame_sink.clear()
                    _detached_frame_sink.update(
                        {
                            "frame_manifest": dict(frame_manifest),
                            "payload": bytes(getattr(frame, "payload", b"") or b""),
                            "pixel_format": str(getattr(frame, "pixel_format", "") or ""),
                            "content_size": tuple(
                                int(value)
                                for value in getattr(frame, "content_size", (0, 0))
                            ),
                        }
                    )
            frame_metadata = dict(frame_manifest.get("metadata", {}) or {})
            device_generation = int(frame_manifest.get("device_generation", frame_metadata.get("device_generation", 0)) or 0)
            window_generation = int(frame_manifest.get("window_generation", 0) or 0)
            activation_context_source = "external_provider" if self.observer_activation_context_provider is not None else "none"
            activation_context_provider = self.observer_activation_context_provider
            if activation_context_provider is None and self.scene_context_classifier is not None:
                activation_context_source = "internal_scene_context_classifier_previous_cycle"
                activation_context_provider = lambda: self.scene_context_classifier.activation_context(
                    now_monotonic=self.product_clock()
                )
            active_observers, activation_summary = resolve_contextual_observer_activation(
                self.profile, activation_context_provider
            )
            active_observers = tuple(
                _scene_entity_local_region(observer, frame) if frame is not None else observer
                for observer in active_observers
                if not observer.activation_scope or observer.activation_scope == self._observer_monitor_scope
            )
            demand = resident_fact_demand.get()
            if demand is not None:
                active_observers = demand.select(active_observers)
            activation_summary = dict(activation_summary)
            activation_summary["context_source"] = activation_context_source
            activation_summary["scene_context_classifier_present"] = self.scene_context_classifier is not None
            activation_summary["classifier_context_previous_cycle_only"] = self.scene_context_classifier is not None
            self.last_observer_activation = dict(activation_summary)

            observer_total_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
            observer_preprocess_total_ms = 0.0
            observer_match_total_ms = 0.0
            observer_projection_total_ms = 0.0
            publish_total_ms = 0.0
            evaluated_observer_count = 0
            short_circuit_observer_id = ""
            irq_trigger_ids = frozenset(self.profile.interrupt_mask_l1_observer_ids)
            has_cadence_features = bool(
                irq_trigger_ids
                or any(
                    o.min_interval_ms > 0.0 or o.roi_dirty_threshold > 0.0 or o.cadence_tier == "l2"
                    for o in active_observers
                )
            )
            if irq_trigger_ids and self.profile.observer_evaluation_mode == OBSERVER_EVALUATION_ALL:
                active_observers = tuple(
                    sorted(
                        active_observers,
                        key=lambda o: (
                            0 if o.observer_id in irq_trigger_ids else (1 if o.cadence_tier == "l1" else 2)
                        ),
                    )
                )
            cadence_stats: dict[str, Any] = {
                "l1_evaluated_count": 0,
                "l2_evaluated_count": 0,
                "l2_cadence_cache_hit_count": 0,
                "roi_clean_skip_count": 0,
                "l1_interrupt_masked_count": 0,
                "l1_interrupt_triggered_ids": [],
                "cache_bypassed_for_fresh_barrier": bool(require_fresh_frame),
            }
            max_reusable_age_ms = float(
                min(self.profile.event_ttl_ms, self.evidence_resolution_profile.max_evidence_age_ms)
            )
            batched_observations: list[tuple[ObserverResult, dict[str, Any]]] | None = None
            batched_results: list[ObserverResult] | None = None
            if (
                frame is not None and not has_structured and not has_cadence_features
                and self.profile.observer_evaluation_mode == OBSERVER_EVALUATION_ALL
                and self.observer_registry.supports_batch_execution(
                    frame, list(active_observers), timed=telemetry_enabled
                )
            ):
                if telemetry_enabled:
                    batched_observations = self.observer_registry.observe_many_timed(
                        frame, list(active_observers)
                    )
                else:
                    batched_results = self.observer_registry.observe_many(
                        frame, list(active_observers)
                    )
            if frame is not None:
                bbox_source_sig = (
                    str(frame_manifest.get("materialization_id", "") or ""),
                    int(frame_manifest.get("source_generation", 0) or 0),
                    int(frame_manifest.get("backend_generation", 0) or 0),
                    int(frame_manifest.get("device_generation", 0) or 0),
                    int(frame_manifest.get("window_generation", 0) or 0),
                    tuple(int(v) for v in frame.content_size),
                )
                if bbox_source_sig != self._observer_last_bbox_source_sig:
                    self._observer_last_local_bbox.clear()
                    self._observer_local_roi_streak.clear()
                    self._observer_cadence_cache.clear()
                    self._observer_roi_sample_cache.clear()
                    self._observer_last_bbox_source_sig = bbox_source_sig

            for observer_index, observer in enumerate(active_observers):
                observer_timing: Mapping[str, Any] | None
                independent = observer.observer_type in STRUCTURED_STATE_OBSERVERS
                # B1 Embodied-CPU fast-path: L2 cadence cache / ROI dirty-bit skip / L1 IRQ mask
                # Strictly bypassed when require_fresh_frame=True (causal barrier) or when cached
                # observation has reached TTL; NEVER fakes observed_at_monotonic!
                cached_entry = self._observer_cadence_cache.get(observer.observer_id)
                cache_reused_reason = ""
                curr_roi_sample: bytes | None = None
                if (
                    not require_fresh_frame
                    and not independent
                    and frame is not None
                    and has_cadence_features
                    and (
                        observer.min_interval_ms > 0.0
                        or observer.roi_dirty_threshold > 0.0
                        or (observer.cadence_tier == "l2" and bool(cadence_stats["l1_interrupt_triggered_ids"]))
                    )
                ):
                    if observer.roi_dirty_threshold > 0.0:
                        curr_roi_sample = _extract_roi_dirty_sample(frame, observer)
                    if cached_entry is not None:
                        cached_mono = float(cached_entry["observed_at_monotonic"])
                        cached_age_ms = max(0.0, (now_mono - cached_mono) * 1000.0)
                        if cached_age_ms < max_reusable_age_ms:
                            if observer.cadence_tier == "l2" and cadence_stats["l1_interrupt_triggered_ids"]:
                                cache_reused_reason = "l1_interrupt_mask"
                                cadence_stats["l1_interrupt_masked_count"] += 1
                            elif observer.min_interval_ms > 0.0 and cached_age_ms < observer.min_interval_ms:
                                cache_reused_reason = "cadence_l2"
                                cadence_stats["l2_cadence_cache_hit_count"] += 1
                            elif (
                                observer.roi_dirty_threshold > 0.0
                                and curr_roi_sample is not None
                                and observer.observer_id in self._observer_roi_sample_cache
                                and _roi_dirty_delta(self._observer_roi_sample_cache[observer.observer_id], curr_roi_sample)
                                < observer.roi_dirty_threshold
                            ):
                                cache_reused_reason = "roi_clean_skip"
                                cadence_stats["roi_clean_skip_count"] += 1
                    elif observer.cadence_tier == "l2" and cadence_stats["l1_interrupt_triggered_ids"]:
                        # No cached L2 value yet while L1 interrupt is firing -> yield cycle without faking data
                        cadence_stats["l1_interrupt_masked_count"] += 1
                        self._total_observer_evals_saved += 1
                        continue

                if cache_reused_reason and cached_entry is not None:
                    self._total_observer_evals_saved += 1
                    cached_obs: ObserverResult = cached_entry["observation"]
                    cached_mono = float(cached_entry["observed_at_monotonic"])
                    cached_age_ms = max(0.0, (now_mono - cached_mono) * 1000.0)
                    reused_meta = {
                        **dict(cached_obs.source_metadata or {}),
                        "cache_reused": True,
                        "cache_reason": cache_reused_reason,
                        "cached_origin_frame_id": str(cached_entry["frame_id"]),
                        "cached_age_ms": round(cached_age_ms, 3),
                    }
                    observation = replace(
                        cached_obs,
                        observed_at_monotonic=cached_mono,
                        evidence_ttl_ms=max(1, int(max_reusable_age_ms)),
                        source_metadata=reused_meta,
                    )
                    observer_timing = {"observer_total_ms": 0.0, "observer_preprocess_ms": 0.0, "observer_match_ms": 0.0, "execution_backend": f"cache:{cache_reused_reason}"} if telemetry_enabled else None
                else:
                    evaluated_observer_count += 1
                    if observer.cadence_tier == "l2":
                        cadence_stats["l2_evaluated_count"] += 1
                    else:
                        cadence_stats["l1_evaluated_count"] += 1
                    local_roi_eligible = (
                        not independent
                        and frame is not None
                        and observer.observer_type == RGB_PATCH_TEMPLATE_OBSERVER
                        and bool(observer.params.get("template_path"))
                        and not observer.params.get("search_region")
                        and not observer.params.get("multi_instance", False)
                    )
                    if independent:
                        observer_started = self.telemetry_clock_ns() if telemetry_enabled else 0
                        observation = self.observer_registry.observe_source(observer, run_id=self.run_id, observation_id=observation_id)
                        observer_timing = {"observer_total_ms":elapsed_ms(observer_started,self.telemetry_clock_ns())} if telemetry_enabled else None
                        meta = dict(observation.source_metadata.get('structured_state',{}))
                        if meta: observation_manifest['sources'][observer.observer_id] = meta
                    elif frame is None:
                        observation = ObserverResult(False,observer.observer_id,observer.observer_type,observer.output,reason='visual_frame_unavailable',component_extraction_complete=False)
                        observer_timing = {"observer_total_ms":0.0} if telemetry_enabled else None
                    elif batched_observations is not None:
                        observation, observer_timing = batched_observations[observer_index]
                    elif batched_results is not None:
                        observation = batched_results[observer_index]
                        observer_timing = None
                    else:
                        # For single-instance saved PNG templates without a static ROI, search a
                        # bounded window around the previous matched local bbox first and fall back
                        # to the full leased frame on miss. Periodically refresh via a full-frame
                        # scan after LOCAL_ROI_MAX_CONSECUTIVE_HITS local hits to avoid false-track lock-in.
                        used_local_roi = False
                        local_hit_kept = False
                        if (
                            local_roi_eligible
                            and observer.observer_id in self._observer_last_local_bbox
                            and self._observer_local_roi_streak.get(observer.observer_id, 0) < LOCAL_ROI_MAX_CONSECUTIVE_HITS
                        ):
                            lx, ly, lw, lh = self._observer_last_local_bbox[observer.observer_id]
                            fw, fh = int(frame.content_size[0]), int(frame.content_size[1])
                            pad_x, pad_y = max(180, lw * 2), max(140, lh * 3)
                            rx0, ry0 = max(0, lx - pad_x), max(0, ly - pad_y)
                            rx1, ry1 = min(fw, lx + lw + pad_x), min(fh, ly + lh + pad_y)
                            rw, rh = rx1 - rx0, ry1 - ry0
                            if rw >= lw and rh >= lh and (rw * rh) < int(fw * fh * 0.75):
                                local_observer = replace(
                                    observer,
                                    params={**observer.params, "search_region": {"x": rx0, "y": ry0, "width": rw, "height": rh}},
                                )
                                if telemetry_enabled:
                                    observation, observer_timing = self.observer_registry.observe_timed(frame, local_observer)
                                else:
                                    observation = self.observer_registry.observe(frame, local_observer)
                                    observer_timing = None
                                used_local_roi = True
                                local_hit_kept = bool(observation.matched)
                        if not used_local_roi:
                            if telemetry_enabled:
                                observation, observer_timing = self.observer_registry.observe_timed(frame, observer)
                            else:
                                observation = self.observer_registry.observe(frame, observer)
                                observer_timing = None
                        elif not observation.matched:
                            if telemetry_enabled:
                                fb_obs, fb_timing = self.observer_registry.observe_timed(frame, observer)
                                observation = fb_obs
                                merged_timing = dict(fb_timing or {})
                                if observer_timing:
                                    for k in ("observer_total_ms", "observer_preprocess_ms", "observer_match_ms"):
                                        merged_timing[k] = float(merged_timing.get(k, 0.0) or 0.0) + float(observer_timing.get(k, 0.0) or 0.0)
                                observer_timing = merged_timing
                            else:
                                observation = self.observer_registry.observe(frame, observer)
                    if local_roi_eligible:
                        if observation.matched and observation.bbox is not None:
                            self._observer_last_local_bbox[observer.observer_id] = tuple(int(v) for v in observation.bbox)
                            if local_hit_kept:
                                self._observer_local_roi_streak[observer.observer_id] = self._observer_local_roi_streak.get(observer.observer_id, 0) + 1
                            else:
                                self._observer_local_roi_streak[observer.observer_id] = 0
                        else:
                            self._observer_last_local_bbox.pop(observer.observer_id, None)
                            self._observer_local_roi_streak.pop(observer.observer_id, None)
                    if observer.observer_type == YOLO_DETECT_OBSERVER and observation.instances:
                        roi = observer.params.get("search_region")
                        instances = observation.instances
                        if roi:
                            instances = tuple(item for item in instances
                                              if roi["x"] <= item.point_x < roi["x"] + roi["width"]
                                              and roi["y"] <= item.point_y < roi["y"] + roi["height"])
                        if observer.params.get("multi_instance") is False:
                            instances = instances[:1]
                        if instances != observation.instances:
                            observation = replace(observation, instances=instances, matched=bool(instances),
                                                  authoritative_absence=not instances)
                    if observer.params.get("scene_entity_single") and observation.instances:
                        instance = max(observation.instances, key=lambda item: item.match_count)
                        observation = replace(observation, instances=(), point_x=instance.point_x,
                                              point_y=instance.point_y, bbox=instance.bbox,
                                              confidence=instance.confidence, match_count=instance.match_count)
                    if has_cadence_features and not independent and frame is not None:
                        if observer.min_interval_ms > 0.0 or observer.roi_dirty_threshold > 0.0 or observer.cadence_tier == "l2":
                            obs_true_mono = (
                                float(observation.observed_at_monotonic)
                                if observation.observed_at_monotonic is not None
                                else float(frame_manifest.get("captured_at_monotonic", 0.0) or now_mono)
                            )
                            self._observer_cadence_cache[observer.observer_id] = {
                                "observation": observation,
                                "observed_at_monotonic": obs_true_mono,
                                "frame_id": frame_id,
                            }
                            if observer.roi_dirty_threshold > 0.0:
                                sample_to_store = curr_roi_sample if curr_roi_sample is not None else _extract_roi_dirty_sample(frame, observer)
                                if sample_to_store is not None:
                                    self._observer_roi_sample_cache[observer.observer_id] = sample_to_store
                    if observer.observer_id in irq_trigger_ids and observation.matched:
                        cadence_stats["l1_interrupt_triggered_ids"].append(observer.observer_id)
                projection_started_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                observation = _project_observation_to_frame_coordinate_space(
                    observation, frame, coordinate_space=self.profile.coordinate_space
                )
                projection_ms = elapsed_ms(projection_started_ns, self.telemetry_clock_ns()) if telemetry_enabled else 0.0
                if telemetry_enabled:
                    assert observer_timing is not None
                    observer_ms = float(observer_timing.get("observer_total_ms", 0.0) or 0.0)
                    observer_preprocess_total_ms += float(observer_timing.get("observer_preprocess_ms", 0.0) or 0.0)
                    observer_match_total_ms += float(observer_timing.get("observer_match_ms", 0.0) or 0.0)
                    observer_projection_total_ms += projection_ms
                if telemetry_enabled and self.telemetry_profile.include_per_observer_spans:
                    assert per_observer_spans is not None
                    assert observer_timing is not None
                    per_observer_spans.append({
                        "observer_id": observer.observer_id,
                        "observer_type": observer.observer_type,
                        "execution_backend": str(observer_timing.get("execution_backend", "cpu") or "cpu"),
                        "elapsed_ms": observer_ms + projection_ms,
                        "preprocess_ms": float(observer_timing.get("observer_preprocess_ms", 0.0) or 0.0),
                        "match_ms": float(observer_timing.get("observer_match_ms", 0.0) or 0.0),
                        "projection_ms": projection_ms,
                        "gpu_setup_ms": float(observer_timing.get("gpu_setup_ms", 0.0) or 0.0),
                        "gpu_dispatch_ms": float(observer_timing.get("gpu_dispatch_ms", 0.0) or 0.0),
                        "gpu_result_readback_ms": float(observer_timing.get("gpu_result_readback_ms", 0.0) or 0.0),
                        "gpu_result_readback_bytes": int(observer_timing.get("gpu_result_readback_bytes", 0) or 0),
                        "whole_frame_cpu_readback": bool(observer_timing.get("whole_frame_cpu_readback", 0.0)),
                        "matched": bool(observation.matched),
                    })
                record = observation.to_dict()
                observation_records.append(record)
                authoritative_negative = bool(
                    not observation.matched
                    and observation.output.kind == "presence_flag"
                    and observation.authoritative_negative
                )
                if not observation.matched and not authoritative_negative:
                    continue
                instance_publications: list[tuple[str, dict[str, Any], float]] = []
                if authoritative_negative:
                    negative_output = dict(record.get("output", {}) or {})
                    negative_output["present_value"] = False
                    negative_confidence = max(0.0, min(1.0, float(observation.negative_confidence or 0.0)))
                    instance_publications.append(("authoritative_negative", {
                        **record,
                        "frame_id": "" if independent else frame_id,
                        "matched": False,
                        "authoritative_negative": True,
                        "score": negative_confidence,
                        "confidence": negative_confidence,
                        "output": negative_output,
                        "instances": [],
                        "instance_count": 0,
                    }, negative_confidence))
                elif observation.instances:
                    for instance in observation.instances:
                        instance_record = {
                            **record,
                            **instance.to_dict(observer.output),
                            "frame_id": "" if independent else frame_id,
                            "matched": True,
                            "score": float(instance.confidence),
                            "confidence": float(instance.confidence),
                            "instances": [],
                            "instance_count": 1,
                            "aggregate_match_count": int(instance.match_count),
                        }
                        instance_publications.append((instance.instance_id, instance_record, float(instance.confidence)))
                else:
                    instance_publications.append(("legacy_single", {
                        **record,
                        "frame_id": "" if independent else frame_id,
                        "matched": True,
                        "score": float(observation.confidence),
                    }, float(observation.confidence)))

                for instance_id, publication_payload, publication_score in instance_publications:
                    event_id = "det_" + hashlib.sha256(
                        f"{self.run_id}:{observation_id or frame_id}:{observer.observer_id}:{instance_id}".encode()
                    ).hexdigest()[:16]
                    raw_source_metadata = publication_payload.get("source_metadata", {})
                    raw_source_metadata = dict(raw_source_metadata) if isinstance(raw_source_metadata, Mapping) else {}
                    source_metadata: dict[str, Any] = {}
                    for key in ("model_resource_id", "model_role", "resource_revision"):
                        text = str(raw_source_metadata.get(key, "") or "")
                        if text:
                            source_metadata[key] = text
                    model_scope = raw_source_metadata.get("model_scope", {})
                    if isinstance(model_scope, Mapping) and model_scope:
                        source_metadata["model_scope"] = {str(key): value for key, value in model_scope.items()}
                    staged_publications.append({
                        "event_id": event_id, "run_id": self.run_id, "frame_id": "" if independent else frame_id, "observation_id": observation_id, "source": self.profile.source_id,
                        "source_node": observer.observer_id, "source_op": observer.observer_type, "source_port": "detection_event",
                        "source_type": "observer", "scope": "perception", "state": "observed",
                        "ttl_ms": min(self.profile.event_ttl_ms, observation.evidence_ttl_ms)
                            if observation.evidence_ttl_ms is not None else self.profile.event_ttl_ms,
                        "timestamp_monotonic": observation.observed_at_monotonic
                            if observation.observed_at_monotonic is not None else now_mono,
                        "coordinate_space": self.profile.coordinate_space,
                        "payload": publication_payload,
                        "target_provenance": {
                            "run_id": self.run_id,
                            "materialization_id": str(frame_manifest.get("materialization_id", "") or "") if not independent else observation_manifest["materialization_id"],
                            "source_generation": int(frame_manifest.get("source_generation", 0) or 0) if not independent else None,
                            "backend_id": frame.backend_id if frame is not None and not independent else "",
                            "backend_generation": frame.backend_generation if frame is not None and not independent else None,
                            "device_generation": device_generation if not independent else None,
                            "window_generation": window_generation if not independent else None,
                            "observer_id": observer.observer_id,
                            "observer_type": observer.observer_type,
                            "instance_id": instance_id,
                            "confidence": publication_score,
                            **source_metadata,
                        },
                    })
                if self.profile.observer_evaluation_mode == OBSERVER_EVALUATION_ORDERED_FIRST_MATCH:
                    short_circuit_observer_id = observer.observer_id
                    break
            recognition_completed_at_monotonic = self.product_clock()
            if any(item.observer_type in STRUCTURED_STATE_OBSERVERS for item in active_observers):
                # File/worker latency must not freeze the evidence age at cycle start.
                now_mono = self.product_clock()
                now_ms = int(now_mono * 1000.0)
                if frame is not None: frame_manifest["frame_age_ms"] = frame.frame_age_ms(now=now_mono)
            if observation_manifest:
                observation_manifest.update(kind="mixed" if frame is not None else "structured", observed_at_monotonic=now_mono)
            scene_context_classifier_summary: dict[str, Any] = {}
            if self.scene_context_classifier is not None:
                scene_context_classifier_summary = self.scene_context_classifier.update(
                    observation_records,
                    observed_at_monotonic=now_mono,
                    source_identity={
                        "materialization_id": str(frame_manifest.get("materialization_id", "") or ""),
                        "source_generation": int(frame_manifest.get("source_generation", 0) or 0),
                        "backend_generation": int(frame_manifest.get("backend_generation", 0) or 0),
                        "device_generation": int(frame_manifest.get("device_generation", 0) or 0),
                        "window_generation": int(frame_manifest.get("window_generation", 0) or 0),
                    },
                )
                self.last_scene_context_classifier = dict(scene_context_classifier_summary)
            if lease is not None:
                lease_valid, lease_reason = self.capture_session.validate_lease(lease, expected_manifest=frame_manifest)
                if not lease_valid:
                    raise RuntimeError(f"CAPTURE_SOURCE_LEASE_INVALIDATED_BEFORE_COMMIT: {lease_reason}")
            with self.detection_bus.publication_transaction():
                for staged in staged_publications:
                    publish_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                    published = self.detection_bus.publish(**staged)
                    if published.get("ok") is not True:
                        raise RuntimeError(f"CAPTURE_SOURCE_SHARED_FRAME_CYCLE_FAILED: detection publish rejected: {published.get('reason')}")
                    if telemetry_enabled:
                        publish_total_ms += elapsed_ms(publish_start_ns, self.telemetry_clock_ns())
                    published_records.append(published)
                if telemetry_enabled:
                    assert stage_spans is not None
                    stage_spans["observer_total_ms"] = elapsed_ms(observer_total_start_ns, self.telemetry_clock_ns())
                    stage_spans["observer_preprocess_ms"] = observer_preprocess_total_ms
                    stage_spans["observer_match_ms"] = observer_match_total_ms
                    stage_spans["observer_projection_ms"] = observer_projection_total_ms
                    stage_spans["observer_configured_count"] = float(len(self.profile.observers))
                    stage_spans["observer_context_active_count"] = float(len(active_observers))
                    stage_spans["observer_context_inactive_count"] = float(max(0, len(self.profile.observers) - len(active_observers)))
                    stage_spans["observer_evaluated_count"] = float(evaluated_observer_count)
                    stage_spans["observer_skipped_count"] = float(max(0, len(self.profile.observers) - evaluated_observer_count))
                    registry_summary = self.observer_registry.summary()
                    stage_spans["observer_batch_call_count"] = float(registry_summary.get("gpu_batch_call_count", 0) or 0)
                    stage_spans["observer_batch_observer_count"] = float(registry_summary.get("gpu_batch_observer_count", 0) or 0)
                    if self.telemetry_profile.include_bus_spans:
                        stage_spans["detection_publish_ms"] = publish_total_ms
                query_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                query = self.detection_bus.query(run_id=self.run_id, scope="perception", source=self.profile.source_id,
                                                 source_type="observer", frame_id=None if observation_id else frame_id, observation_id=observation_id or None, matched=None,
                                                 active_only=True, unclaimed_only=True, now_monotonic=now_mono)
                if telemetry_enabled and self.telemetry_profile.include_bus_spans:
                    assert stage_spans is not None
                    stage_spans["detection_query_ms"] = elapsed_ms(query_start_ns, self.telemetry_clock_ns())
                claim_ack_total_ms = 0.0
                resolution_total_ms = 0.0
                for envelope in list(query.get("candidates", []) or []):
                    event_id = str(envelope.get("event_id", "") or "")
                    claim_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                    claim = self.detection_bus.claim(event_id, consumer_id="unified_evidence_resolver", run_id=self.run_id,
                                                     scope="perception", now_monotonic=now_mono)
                    if telemetry_enabled:
                        claim_ack_total_ms += elapsed_ms(claim_start_ns, self.telemetry_clock_ns())
                    claimed_records.append(claim)
                    if claim.get("ok") is not True:
                        continue
                    raw_detection_events.append(dict(envelope))
                    resolve_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                    resolved = self.evidence_resolver.resolve_one(
                        envelope,
                        frame_manifest=frame_manifest,
                        observation_manifest=observation_manifest,
                        now_monotonic=now_mono,
                    )
                    if telemetry_enabled:
                        resolution_total_ms += elapsed_ms(resolve_start_ns, self.telemetry_clock_ns())
                    provenance_records.append(resolved)
                    ack_status = (
                        "resolved_evidence_accepted"
                        if resolved.status == ACCEPTED
                        else "resolved_evidence_held"
                        if resolved.status == HELD
                        else "resolved_evidence_rejected"
                    )
                    ack_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                    ack = self.detection_bus.ack(event_id, claim_id=str(claim.get("claim_id", "") or ""),
                                                 consumer_id="unified_evidence_resolver", run_id=self.run_id,
                                                 now_monotonic=now_mono, status=ack_status)
                    if telemetry_enabled:
                        claim_ack_total_ms += elapsed_ms(ack_start_ns, self.telemetry_clock_ns())
                    ack_records.append(ack)
                if telemetry_enabled:
                    assert stage_spans is not None
                    stage_spans["evidence_resolution_ms"] = resolution_total_ms
                    stage_spans["evidence_resolve_ms"] = resolution_total_ms
                    if self.telemetry_profile.include_bus_spans:
                        stage_spans["detection_claim_ack_ms"] = claim_ack_total_ms
                        stage_spans["detection_bus_total_ms"] = publish_total_ms + stage_spans.get("detection_query_ms", 0.0) + claim_ack_total_ms
                fusion_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                if self.evidence_fusion_engine is not None:
                    fused_accepted = self.evidence_fusion_engine.fuse(provenance_records)
                    nonaccepted = [item for item in provenance_records if item.status != ACCEPTED]
                    resolved_records = [*fused_accepted, *nonaccepted]
                    resolved_records.sort(key=lambda item: (item.status != ACCEPTED, item.output_kind, item.semantic_role, item.entity_id, item.scene_path, item.evidence_id))
                    fusion_summary = self.evidence_fusion_engine.summary(fused_accepted)
                else:
                    resolved_records = list(provenance_records)
                    fusion_summary = {
                        "contract": EVIDENCE_FUSION_CONTRACT,
                        "enabled": False,
                        "fused_record_count": len([item for item in resolved_records if item.status == ACCEPTED]),
                        "multi_source_group_count": 0,
                    }
                if telemetry_enabled:
                    assert stage_spans is not None
                    stage_spans["evidence_fusion_ms"] = elapsed_ms(fusion_start_ns, self.telemetry_clock_ns())
                projection_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                if frame is not None and self.temporal_scene_tracker is not None and self.temporal_scene_tracker.profile.identity_reacquisition.get('enabled'):
                    from automation_studio.temporal_scene_state import observed_visual_identity
                    described_records = []
                    for record in resolved_records:
                        appearance = observed_visual_identity(record, frame)
                        if appearance is not None:
                            record = replace(record, source_provenance=tuple(
                                dict(p, visual_identity=appearance) for p in record.source_provenance))
                        described_records.append(record)
                    resolved_records = described_records
                scene_projection = self.scene_projector.project(
                    resolved_records,
                    frame_id=frame_id,
                    observation_id=observation_id,
                    coordinate_space=self.profile.coordinate_space,
                    coordinate_reference=self.profile.coordinate_reference,
                )
                if telemetry_enabled:
                    assert stage_spans is not None
                    stage_spans["scene_projection_ms"] = elapsed_ms(projection_start_ns, self.telemetry_clock_ns())
                if not scene_projection.ok:
                    raise RuntimeError(f"resolved evidence scene projection failed closed: {scene_projection.projection_errors}")
                for resolved in scene_projection.accepted_records:
                    if resolved.output_kind == "entity_position" and resolved.resolved_position is not None:
                        role = resolved.semantic_role or "entity"
                        toy_events.append(ToyObservationEvent(
                            event_id=resolved.evidence_id, frame_id=int(frame.frame_id) if frame else 0,
                            observed_ms=now_ms,
                            expires_ms=now_ms + self.profile.event_ttl_ms,
                            label="player" if role == "player" else "target" if role == "target" else "entity",
                            entity_id=resolved.entity_id,
                            x=float(resolved.resolved_position.get("x", 0.0) or 0.0),
                            confidence=float(resolved.confidence)))
                if lease is not None:
                    lease_valid, lease_reason = self.capture_session.validate_lease(lease, expected_manifest=frame_manifest)
                    if not lease_valid:
                        raise RuntimeError(f"CAPTURE_SOURCE_GENERATION_MISMATCH: {lease_reason}")
                if self.observation_commit_validator is not None:
                    self.observation_commit_validator()
                if self.temporal_scene_tracker is not None:
                    temporal_plan = self.temporal_scene_tracker.plan(
                        scene_projection.entities,
                        frame_id=frame_id,
                        observation_id=observation_id,
                        observed_at_ms=now_ms,
                        target_direction=self._navigation_target_selection[0],
                        target_selection_scope=self._navigation_target_selection[1],
                        target_entity_role=self._navigation_entity_selector[0],
                        target_entity_id=self._navigation_entity_selector[1],
                        entity_selector=self._navigation_entity_selector[2],
                        source_identity={
                            'source_kind': 'structured' if observation_id else 'capture',
                            "materialization_id": str(observation_manifest.get("materialization_id") or frame_manifest.get("materialization_id", "")),
                            "backend_id": str(frame_manifest.get("backend_id", "") or ""),
                            **{key:int(observation_manifest.get('capture_identity',frame_manifest).get(key,0) or 0)
                               for key in ('source_generation','backend_generation','device_generation','window_generation')},
                            "coordinate_space": self.profile.coordinate_space if observation_id else str(frame_manifest.get("coordinate_space", self.profile.coordinate_space) or self.profile.coordinate_space),
                            **({"coordinate_reference": dict(self.profile.coordinate_reference)} if self.profile.coordinate_reference else {}),
                            "model_bindings": sorted({
                                (str(record.get("observer_id", "")),
                                 str(dict(record.get("source_metadata", {}) or {}).get("model_resource_id", "")),
                                 str(dict(record.get("source_metadata", {}) or {}).get("resource_revision", "")))
                                for record in observation_records
                                if dict(record.get("source_metadata", {}) or {}).get("model_resource_id")
                            }),
                            "structured_sources": sorted({
                                (meta["provider_id"], meta["provider_version"],
                                 meta["source_locator_sha256"], meta["generation"])
                                for record in observation_records
                                for meta in [dict(record.get("source_metadata", {}) or {}).get("structured_state", {})]
                                if meta
                            }),
                        },
                    )
                    temporal_projection = temporal_plan.projection
                scene_builder_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
                snapshot = self.builder.update(toy_events, frame_id=int(frame.frame_id) if frame else 0, now_ms=now_ms)
                scene_state = _scene_state_from_snapshot(snapshot, profile=self.profile,
                                                         frame_manifest=frame_manifest,
                                                         raw_detection_events=raw_detection_events,
                                                         observation_records=observation_records,
                                                         resolved_evidence=resolved_records,
                                                         provenance_resolved_evidence=provenance_records,
                                                         fusion_summary=fusion_summary,
                                                         fusion_profile=self.evidence_fusion_profile,
                                                         scene_projection=scene_projection,
                                                         temporal_projection=temporal_projection,
                                                         activation_summary=activation_summary,
                                                         scene_context_classifier_summary=scene_context_classifier_summary,
                                                     observation_manifest=observation_manifest)
                if lease is not None:
                    lease_valid, lease_reason = self.capture_session.validate_lease(lease, expected_manifest=frame_manifest)
                    if not lease_valid:
                        raise RuntimeError(f"CAPTURE_SOURCE_GENERATION_MISMATCH_BEFORE_SCENE_COMMIT: {lease_reason}")
                if self.observation_commit_validator is not None:
                    self.observation_commit_validator()
                if temporal_plan is not None and self.temporal_scene_tracker is not None:
                    temporal_projection = self.temporal_scene_tracker.commit(temporal_plan)
                if telemetry_enabled:
                    assert stage_spans is not None
                    stage_spans["scene_state_build_ms"] = elapsed_ms(scene_builder_start_ns, self.telemetry_clock_ns())
                    stage_spans["scene_build_ms"] = stage_spans["scene_state_build_ms"]
                self.last_snapshot = snapshot
                self._last_successful_frame_id = int(snapshot.frame_id)
                published_at_monotonic = self.product_clock()
                captured_mono = float(frame_manifest.get("captured_at_monotonic", 0.0) or 0.0)
                if frame_manifest and self.capture_session.config.max_source_stall_ms > 0:
                    # A polling cycle cannot extend the validity of the last distinct surface.
                    expires = min(scene_state["expires_at_ms"],
                                  captured_mono * 1000 + self.capture_session.config.max_source_stall_ms)
                    scene_state["expires_at_ms"] = expires
                    scene_state["fresh"] = scene_state["fresh"] and published_at_monotonic * 1000 <= expires
                cycle_timestamps = {
                    "captured_at_monotonic": captured_mono,
                    "recognition_started_at_monotonic": float(recognition_started_at_monotonic),
                    "recognition_completed_at_monotonic": float(recognition_completed_at_monotonic),
                    "published_at_monotonic": float(published_at_monotonic),
                    "recognition_elapsed_ms": max(0.0, (recognition_completed_at_monotonic - recognition_started_at_monotonic) * 1000.0),
                    "capture_to_publish_ms": max(0.0, (published_at_monotonic - captured_mono) * 1000.0) if captured_mono > 0.0 else 0.0,
                }
                scene_state["perception"]["cycle_timestamps"] = dict(cycle_timestamps)
                scene_state["perception"]["capture_health"] = dict(capture_event.capture_health) if capture_event else {}
                cadence_stats["cumulative_observer_evals_saved"] = int(self._total_observer_evals_saved)
                if has_cadence_features:
                    scene_state["perception"]["cadence_stats"] = dict(cadence_stats)
                for observation in observation_records:
                    if observation["observer_type"] == "rgb_discovery":
                        scene_state["perception"]["background_flow"] = observation["source_metadata"].get("background_flow")
                        if "survey" in observation["source_metadata"]:
                            scene_state["perception"]["survey"] = observation["source_metadata"]["survey"]
                        if "survey_error" in observation["source_metadata"]:
                            scene_state["perception"]["survey_error"] = observation["source_metadata"]["survey_error"]
                # A cue candidate is local to the observed subject or shares its pigment.
                # Proximity and reversibility are tested by the author, not inferred here.
                for obs in observation_records:
                    if obs["observer_type"] != "rgb_discovery" or not obs["matched"] or obs["output"].get("entity_role") != "target":
                        continue
                    rect = [obs["box"][k] for k in ("x","y","width","height")]
                    parts = next((o["source_metadata"]["features"] for o in observation_records
                                  if o["observer_type"] == "rgb_discovery" and "features" in o["source_metadata"]), [])
                    anchor = next((part for part in parts if part[:4] == rect), None)
                    if anchor:
                        x, y, w, h = rect
                        cues = [p for p in parts if p != anchor and (p[4:7] == anchor[4:7] or
                                (abs(p[0]-x) <= 2*w and abs(p[1]-y) <= 2*h))]
                        if len(cues) <= 1:
                            scene_state["perception"].update(visual_cue=bool(cues), target_area=w*h)
                self.last_scene_state = scene_state
            observer = self.scene_state_projection_observer
            if observer is not None:
                try:
                    accepted = observer(dict(scene_state))
                    if accepted is not False:
                        self.scene_state_projection_emit_count += 1
                except Exception:
                    # Presentation overlay projection is non-authoritative and
                    # must never alter SceneState/FrameLease/Runner behavior.
                    self.scene_state_projection_failure_count += 1
            self.last_cycle = {
                "cycle": self.cycle_count, "capture_event": capture_event.to_dict() if capture_event else {},
                "lease": lease.to_dict(now=now_mono) if lease else {}, "observations": observation_records,
                "published": published_records, "query": query, "claims": claimed_records,
                "raw_detection_events": raw_detection_events,
                "provenance_resolved_evidence": [item.to_dict() for item in provenance_records],
                "resolved_evidence": [item.to_dict() for item in resolved_records],
                "evidence_summary": EvidenceResolver.summary(resolved_records),
                "fusion_summary": dict(fusion_summary),
                "scene_projection": scene_projection.to_dict(),
                "temporal_scene_state": temporal_projection.to_dict() if temporal_projection is not None else {},
                "source_stack_summary": dict(scene_projection.source_stack_summary),
                "observer_activation": dict(activation_summary),
                "scene_context_classifier": dict(scene_context_classifier_summary),
                "conflict_summary": dict(scene_projection.conflict_summary),
                "acks": ack_records, "scene_state": scene_state,
                "capture_count_this_cycle": 1 if self.capture_session else 0,
                "lease_acquire_count_this_cycle": (self.capture_session.lease_acquire_count - lease_acquire_count_before) if self.capture_session else 0,
                "lease_release_count_before_finally": (self.capture_session.lease_release_count - lease_release_count_before) if self.capture_session else 0,
                "staged_publication_count": len(staged_publications),
                "observer_evaluation_mode": self.profile.observer_evaluation_mode,
                "configured_observer_count": len(self.profile.observers),
                "context_active_observer_count": len(active_observers),
                "context_inactive_observer_count": max(0, len(self.profile.observers) - len(active_observers)),
                "evaluated_observer_count": evaluated_observer_count,
                "skipped_observer_count": max(0, len(self.profile.observers) - evaluated_observer_count),
                "short_circuit_observer_id": short_circuit_observer_id,
                "scene_state_committed": True,
                "partial_scene_state_committed": False,
                "shared_frame_manifest": dict(frame_manifest),
                "cycle_timestamps": dict(cycle_timestamps),
                "cadence_stats": dict(cadence_stats),
            }
            return snapshot
        except Exception as exc:
            self.last_cycle = {
                "cycle": self.cycle_count,
                "ok": False,
                "terminal_reason": "CAPTURE_SOURCE_SHARED_FRAME_CYCLE_FAILED",
                "error": f"{type(exc).__name__}: {exc}",
                "frame_manifest": dict(frame_manifest),
                "observations": list(observation_records),
                "staged_publication_count": len(staged_publications),
                "published": [],
                "discarded_publication_count": len(published_records),
                "scene_state_committed": False,
                "partial_scene_state_committed": False,
                "capture_count_this_cycle": 1 if self.capture_session else 0,
                "lease_acquire_count_this_cycle": 1 if lease else 0,
                "hidden_retry_capture_count": 0,
            }
            raise
        finally:
            release_start_ns = self.telemetry_clock_ns() if telemetry_enabled else 0
            if lease is not None: self.capture_session.release_lease(lease.lease_id, "unified_perception_cycle_complete")
            if telemetry_enabled:
                assert stage_spans is not None
                assert per_observer_spans is not None
                stage_spans["framelease_release_ms"] = elapsed_ms(release_start_ns, self.telemetry_clock_ns())
                stage_spans["frame_lease_release_ms"] = stage_spans["framelease_release_ms"]
                stage_spans["perception_source_total_ms"] = elapsed_ms(cycle_start_ns, self.telemetry_clock_ns())
                stage_spans["scene_total_ms"] = stage_spans["perception_source_total_ms"]
                stage_spans["summary_build_ms"] = summary_build_ms
                exclusive_stage_names = (
                    "capture_ms",
                    "framelease_acquire_ms",
                    "observer_total_ms",
                    "detection_bus_total_ms",
                    "evidence_resolution_ms",
                    "evidence_fusion_ms",
                    "scene_projection_ms",
                    "scene_state_build_ms",
                    "framelease_release_ms",
                )
                accounted_stage_total_ms = sum(float(stage_spans.get(name, 0.0) or 0.0) for name in exclusive_stage_names)
                scene_total_ms = float(stage_spans.get("scene_total_ms", 0.0) or 0.0)
                stage_spans["accounted_stage_total_ms"] = accounted_stage_total_ms
                stage_spans["timing_unattributed_ms"] = max(0.0, scene_total_ms - accounted_stage_total_ms)
                stage_spans["timing_overlap_ms"] = max(0.0, accounted_stage_total_ms - scene_total_ms)
                stage_spans["timing_closure_error_pct"] = (
                    abs(scene_total_ms - accounted_stage_total_ms) * 100.0 / scene_total_ms
                    if scene_total_ms > 0.0
                    else 0.0
                )
                lease_hold_ms = elapsed_ms(lease_hold_start_ns, self.telemetry_clock_ns())
                evidence_ages = [max(0.0, (float(now_mono) - float(item.observed_at_monotonic)) * 1000.0) for item in resolved_records]
                telemetry_prepare_start_ns = self.telemetry_clock_ns()
                telemetry_record = {
                    "cycle_id": self.cycle_count,
                    "correlation": {
                        "run_id": self.run_id,
                        "cycle_id": self.cycle_count,
                        "frame_id": str(frame_manifest.get("frame_id", "") or ""),
                        "evidence_ids": [item.evidence_id for item in resolved_records],
                        "source_event_ids": sorted({event_id for item in resolved_records for event_id in item.source_event_ids}),
                    },
                    "stage_spans_ms": dict(stage_spans),
                    "per_observer_spans": list(per_observer_spans),
                    "age_metrics_ms": {
                        "frame_age_ms": float(frame_manifest.get("frame_age_ms", 0.0) or 0.0),
                        "source_frame_to_scene_commit_age_ms": max(0.0, (self.product_clock() - float(frame_manifest.get("captured_at_monotonic", self.product_clock()) or self.product_clock())) * 1000.0),
                        "evidence_age_min_ms": min(evidence_ages) if evidence_ages else 0.0,
                        "evidence_age_max_ms": max(evidence_ages) if evidence_ages else 0.0,
                        "lease_hold_ms": lease_hold_ms,
                    },
                    "counts": {
                        "observer_count": evaluated_observer_count,
                        "configured_observer_count": len(self.profile.observers),
                        "context_active_observer_count": len(active_observers),
                        "context_inactive_observer_count": max(0, len(self.profile.observers) - len(active_observers)),
                        "evaluated_observer_count": evaluated_observer_count,
                        "skipped_observer_count": max(0, len(self.profile.observers) - evaluated_observer_count),
                        "short_circuit_count": 1 if short_circuit_observer_id else 0,
                        "matched_count": sum(1 for item in observation_records if item.get("matched") is True),
                        "published_count": len(published_records),
                        "claimed_count": sum(1 for item in claimed_records if item.get("ok") is True),
                        "acked_count": sum(1 for item in ack_records if item.get("ok") is True),
                        "accepted_count": sum(1 for item in resolved_records if item.status == ACCEPTED),
                        "held_count": sum(1 for item in resolved_records if item.status == HELD),
                        "rejected_count": sum(1 for item in resolved_records if item.status == REJECTED),
                        "fused_count": int(fusion_summary.get("fused_record_count", 0) or 0),
                        "projected_count": len(scene_projection.accepted_records) if scene_projection is not None else 0,
                        "projection_error_count": len(scene_projection.projection_errors) if scene_projection is not None else 0,
                    },
                }
                telemetry_record["telemetry_overhead_ms"] = elapsed_ms(telemetry_prepare_start_ns, self.telemetry_clock_ns())
                observer = self.perception_diagnostics_observer
                try:
                    accepted = observer(telemetry_record) if observer is not None else False
                    if accepted is False:
                        self.perception_diagnostics_dropped_count += 1
                    else:
                        self.perception_diagnostics_emit_count += 1
                except Exception:
                    # Diagnostics are non-authoritative and must never alter
                    # SceneState, FrameLease, or Runner behavior.
                    self.perception_diagnostics_failure_count += 1
            if self.last_cycle:
                self.last_cycle["lease_after_release"] = lease.to_dict() if lease else {}
                self.last_cycle["active_lease_count_after_release"] = (self.capture_session.active_lease_count if self.capture_session else 0)
                self.last_cycle["lease_release_count_this_cycle"] = (self.capture_session.lease_release_count - lease_release_count_before) if self.capture_session else 0

    def _current_capture_identity(self) -> dict[str, Any]:
        if self.capture_session is None or self.last_scene_state.get('perception', {}).get('observation_manifest', {}).get('sources'):
            from automation_studio.observation_barrier import frame_identity_from_scene_state
            return frame_identity_from_scene_state(self.last_scene_state)
        return {
            "materialization_id": str(self.capture_session.materialization_id or ""),
            "source_generation": int(self.capture_session.source_generation),
            "backend_generation": int(self.capture_session.backend_generation),
            "device_generation": int(self.capture_session.device_generation),
            "window_generation": int(self.capture_session.window_generation),
        }

    def observe_scene_state(
        self,
        *,
        _detached_frame_sink: dict[str, Any] | None = None,
        require_fresh_frame: bool = False,
    ) -> dict[str, Any]:
        """Canonical observation API for new gameplay consumers."""
        self._observe_cycle_snapshot(_detached_frame_sink=_detached_frame_sink, require_fresh_frame=require_fresh_frame)
        return dict(self.last_scene_state)

    def observe(
        self,
        *,
        _detached_frame_sink: dict[str, Any] | None = None,
    ) -> ToySceneStateSnapshot:
        """Legacy ToySceneStateSnapshot compatibility API."""
        self._legacy_toy_snapshot_observe_count += 1
        return self._observe_cycle_snapshot(_detached_frame_sink=_detached_frame_sink)

    def _scene_manifest(self, scene_state: Mapping[str, Any] | None = None) -> dict[str, Any]:
        scene = scene_state if isinstance(scene_state, Mapping) else self.last_scene_state
        perception = scene.get("perception") if isinstance(scene, Mapping) else {}
        if not isinstance(perception, Mapping):
            return {}
        manifest = perception.get('observation_manifest') if perception.get('observation_manifest', {}).get('sources') else perception.get("frame_manifest")
        return dict(manifest) if isinstance(manifest, Mapping) else {}

    def _cache_prefetched_scene(self) -> None:
        self._prefetched_snapshot = self.last_snapshot
        self._prefetched_scene_state = dict(self.last_scene_state)
        self._observation_barrier_prefetch_count += 1

    def retain_latest_scene_state_for_next_provider(
        self, scene_state: Mapping[str, Any] | None = None
    ) -> bool:
        """Retain the already-committed latest SceneState for one provider consumer.

        This is a generic factual handoff optimization for canonical control paths
        that have just performed an explicit observation and immediately need the
        same committed fact at the next SceneState source boundary.  It never
        captures, evaluates behavior, or changes the committed SceneState.

        When a caller supplies ``scene_state`` it must identify the exact latest
        committed frame.  A mismatch fails closed instead of replaying an older
        observation.
        """

        latest = dict(self.last_scene_state)
        if not latest:
            self._scene_handoff_prefetch_reject_count += 1
            return False
        supplied = dict(scene_state) if isinstance(scene_state, Mapping) else {}
        if supplied:
            if latest.get('observation_id') != supplied.get('observation_id'):
                self._scene_handoff_prefetch_reject_count += 1
                return False
            latest_manifest = self._scene_manifest(latest)
            supplied_manifest = self._scene_manifest(supplied)
            latest_frame_id = str(latest.get("frame_id", "") or "")
            supplied_frame_id = str(supplied.get("frame_id", "") or "")
            if latest_frame_id and supplied_frame_id and latest_frame_id != supplied_frame_id:
                self._scene_handoff_prefetch_reject_count += 1
                return False
            latest_captured = float(latest_manifest.get("captured_at_monotonic", 0.0) or 0.0)
            supplied_captured = float(supplied_manifest.get("captured_at_monotonic", 0.0) or 0.0)
            if latest_captured > 0.0 and supplied_captured > 0.0 and abs(latest_captured - supplied_captured) > 1e-9:
                self._scene_handoff_prefetch_reject_count += 1
                return False
        self._prefetched_snapshot = self.last_snapshot
        self._prefetched_scene_state = latest
        self._observation_barrier_prefetch_count += 1
        self._scene_handoff_prefetch_count += 1
        return True

    def await_fresh_observation(
        self,
        *,
        request: ObservationBarrierRequest | Mapping[str, Any],
        cancel_requested: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Wait inside the same canonical Runner for a post-anchor observation.

        The service owns no behavior policy and performs no post-action
        verification. It only guarantees that the returned SceneState was built
        from a capture whose monotonic timestamp is strictly later than the
        declared action anchor, while preserving the same capture identity when
        requested. The capture provider remains the only frame producer.
        """

        if isinstance(request, ObservationBarrierRequest):
            spec = request
        else:
            raw = dict(request or {})
            spec = ObservationBarrierRequest(
                anchor_monotonic=float(raw.get("anchor_monotonic", 0.0) or 0.0),
                timeout_ms=max(0, int(raw.get("timeout_ms", 1000) or 0)),
                minimum_delta_ms=max(0.0, float(raw.get("minimum_delta_ms", 0.0) or 0.0)),
                require_same_generation=bool(raw.get("require_same_generation", True)),
                prefetch_for_next_scene_source=bool(raw.get("prefetch_for_next_scene_source", True)),
                expected_identity=dict(raw.get("expected_identity", {}) or {}),
                run_id=str(raw.get("run_id", self.run_id) or self.run_id),
                node_id=str(raw.get("node_id", "") or ""),
                anchor_kind=str(raw.get("anchor_kind", "input_dispatch_issued_at_monotonic") or ""),
            )
        started = self.product_clock()
        deadline = started + max(0, int(spec.timeout_ms)) / 1000.0
        threshold = float(spec.anchor_monotonic) + max(0.0, float(spec.minimum_delta_ms)) / 1000.0
        expected_identity = dict(spec.expected_identity or {})
        if spec.require_same_generation and not any(expected_identity.values()):
            expected_identity = self._current_capture_identity()
        attempts = 0
        idle_count = 0
        stale_count = 0
        self._observation_barrier_wait_count += 1

        def _cancelled() -> bool:
            return bool(cancel_requested()) if cancel_requested is not None else False

        def _finish(result: ObservationBarrierResult) -> dict[str, Any]:
            payload = result.to_dict()
            observation = dict(result.scene_state.get('perception', {}).get('observation_manifest', {}))
            if observation.get('sources'):
                payload['observation_manifest'] = observation
                payload['frame_manifest'] = dict(result.scene_state.get('perception', {}).get('frame_manifest', {}))
            payload["anchor_kind"] = str(spec.anchor_kind or "")
            self._observation_barrier_total_wait_ms += float(payload.get("waited_ms", 0.0) or 0.0)
            status = str(payload.get("status", "") or "")
            if status == "fresh":
                self._observation_barrier_success_count += 1
            elif status == "timeout":
                self._observation_barrier_timeout_count += 1
            else:
                self._observation_barrier_failure_count += 1
            self._last_observation_barrier_result = dict(payload)
            return payload

        while True:
            now = self.product_clock()
            if _cancelled():
                return _finish(ObservationBarrierResult(
                    ok=False, status="cancelled", reason="OBSERVATION_BARRIER_CANCELLED",
                    waited_ms=(now - started) * 1000.0, attempts=attempts, idle_count=idle_count,
                    stale_observation_count=stale_count, expected_identity=expected_identity,
                    anchor_monotonic=spec.anchor_monotonic,
                ))
            if now > deadline and attempts > 0:
                return _finish(ObservationBarrierResult(
                    ok=False, status="timeout", reason="OBSERVATION_BARRIER_TIMEOUT",
                    waited_ms=(now - started) * 1000.0, attempts=attempts, idle_count=idle_count,
                    stale_observation_count=stale_count, expected_identity=expected_identity,
                    anchor_monotonic=spec.anchor_monotonic,
                ))
            try:
                scene_state = self.observe_scene_state(require_fresh_frame=True)
            except Exception as exc:
                now = self.product_clock()
                return _finish(ObservationBarrierResult(
                    ok=False, status="failure",
                    reason=f"OBSERVATION_BARRIER_PROVIDER_ERROR:{type(exc).__name__}:{exc}",
                    waited_ms=(now - started) * 1000.0, attempts=attempts + 1,
                    idle_count=idle_count, stale_observation_count=stale_count,
                    expected_identity=expected_identity, anchor_monotonic=spec.anchor_monotonic,
                ))
            attempts += 1
            scene_state = dict(scene_state)
            manifest = self._scene_manifest(scene_state)
            now = self.product_clock()
            if not manifest:
                idle_count += 1
                if now > deadline:
                    return _finish(ObservationBarrierResult(
                        ok=False, status="timeout", reason="OBSERVATION_BARRIER_TIMEOUT",
                        waited_ms=(now - started) * 1000.0, attempts=attempts, idle_count=idle_count,
                        stale_observation_count=stale_count, expected_identity=expected_identity,
                        anchor_monotonic=spec.anchor_monotonic,
                    ))
                # A transient event-driven idle may return within the same coarse
                # Windows monotonic tick as the action anchor. The next provider
                # call must not be spent producing a frame that is guaranteed to
                # fail the strict captured_at > threshold contract. Wait only
                # until the shared monotonic domain crosses that threshold; this
                # preserves two-attempt idle->fresh behavior without weakening
                # temporal causality.
                if now <= threshold:
                    wall_deadline = time.perf_counter() + min(
                        0.050, max(0.001, deadline - now)
                    )
                    while self.product_clock() <= threshold:
                        if _cancelled():
                            break
                        if time.perf_counter() >= wall_deadline:
                            break
                        time.sleep(0.001)
                continue
            from automation_studio.observation_barrier import frame_identity_from_scene_state
            actual_identity = frame_identity_from_scene_state(scene_state)
            mismatches = identity_mismatch(expected_identity, actual_identity) if spec.require_same_generation else []
            if mismatches:
                return _finish(ObservationBarrierResult(
                    ok=False, status="generation_changed",
                    reason="OBSERVATION_BARRIER_GENERATION_CHANGED",
                    waited_ms=(now - started) * 1000.0, attempts=attempts, idle_count=idle_count,
                    stale_observation_count=stale_count, scene_state=scene_state,
                    frame_manifest=manifest, expected_identity=expected_identity,
                    actual_identity=actual_identity, mismatched_identity_fields=tuple(mismatches),
                    anchor_monotonic=spec.anchor_monotonic,
                    observed_at_monotonic=min(float(s['observed_at_monotonic']) for s in manifest['sources'].values()) if manifest.get('sources') else float(manifest.get("captured_at_monotonic", 0.0) or 0.0),
                ))
            captured_at = min(float(s['observed_at_monotonic']) for s in manifest['sources'].values()) if manifest.get('sources') else float(manifest.get("captured_at_monotonic", 0.0) or 0.0)
            if captured_at > threshold:
                if spec.prefetch_for_next_scene_source:
                    self._cache_prefetched_scene()
                return _finish(ObservationBarrierResult(
                    ok=True, status="fresh", reason="OBSERVATION_BARRIER_FRESH_OBSERVATION",
                    waited_ms=(now - started) * 1000.0, attempts=attempts, idle_count=idle_count,
                    stale_observation_count=stale_count, scene_state=scene_state,
                    frame_manifest=manifest, expected_identity=expected_identity,
                    actual_identity=actual_identity,
                    prefetched_for_next_scene_source=bool(spec.prefetch_for_next_scene_source),
                    anchor_monotonic=spec.anchor_monotonic, observed_at_monotonic=captured_at,
                ))
            stale_count += 1
            if now > deadline:
                return _finish(ObservationBarrierResult(
                    ok=False, status="timeout", reason="OBSERVATION_BARRIER_TIMEOUT",
                    waited_ms=(now - started) * 1000.0, attempts=attempts, idle_count=idle_count,
                    stale_observation_count=stale_count, scene_state=scene_state,
                    frame_manifest=manifest, expected_identity=expected_identity,
                    actual_identity=actual_identity, anchor_monotonic=spec.anchor_monotonic,
                    observed_at_monotonic=captured_at,
                ))
            # Windows time.monotonic() commonly advances in coarse ticks. Yield until
            # the product clock advances before asking the provider for another frame,
            # preventing dozens of stale retries inside one identical clock tick.
            stale_clock_edge = now
            wall_deadline = time.perf_counter() + min(0.050, max(0.001, deadline - now))
            while self.product_clock() <= stale_clock_edge:
                if _cancelled():
                    break
                if time.perf_counter() >= wall_deadline:
                    break
                time.sleep(0.001)

    def _perception_diagnostics_state(self) -> dict[str, Any]:
        return {
            "schema_version": PERCEPTION_TELEMETRY_SUMMARY_SCHEMA,
            "contract": "perception_cycle_external_diagnostics_product_essential_state_v0_1",
            "detail_level": "essential",
            "diagnostics_only": True,
            "behavior_authority": False,
            "product_semantics_unchanged": True,
            "authored_profile_enabled": bool(self.telemetry_profile.enabled),
            "enabled": bool(self.perception_diagnostics_enabled),
            "external_observer_registered": self.perception_diagnostics_observer is not None,
            "external_observer_emit_count": int(self.perception_diagnostics_emit_count),
            "external_observer_dropped_count": int(self.perception_diagnostics_dropped_count),
            "external_observer_failure_count": int(self.perception_diagnostics_failure_count),
            "internal_stage_telemetry_enabled": False,
            "internal_raw_record_count": 0,
            "internal_percentile_updates": 0,
            "internal_runtime_event_count": 0,
            "raw_cycle_records": [],
            "metrics": {},
            "cycle_count": int(self.cycle_count),
            "measurement_cycle_count": 0,
            "sampled_cycle_count": 0,
            "hot_path_diagnostic_clock_reads": 0 if not self.perception_diagnostics_enabled else None,
            "instrumentation_detached": True,
            "full_summary_location": "external_diagnostics_collector",
            "bounded": True,
        }

    def _provider_payload(self, scene_state: Mapping[str, Any] | None, *, prefetched: bool) -> dict[str, Any]:
        source_scene = scene_state if scene_state is not None else self.last_scene_state
        if isinstance(source_scene, Mapping):
            canonical_scene = dict(source_scene)
        else:
            to_dict = getattr(source_scene, "to_dict", None)
            if not callable(to_dict):
                raise TypeError(
                    "UNIFIED_PERCEPTION_SCENE_STATE_MAPPING_REQUIRED:"
                    f"{type(source_scene).__name__}"
                )
            canonical_scene = dict(to_dict())
        diagnostics = {"contract": UNIFIED_PERCEPTION_CONTRACT, "provider_business_orchestration": False,
                                "canonical_scene_state_consumer_contract": CANONICAL_GAMEPLAY_SCENE_STATE_CONSUMER_CONTRACT,
                                "toy_scene_state_compatibility_contract": TOY_SCENE_STATE_COMPATIBILITY_CONTRACT,
                                "capture_backend_v2": self.capture_session is not None, "framebus_latest_only": self.capture_session is not None,
                                "framelease_released": self.capture_session is None or self.capture_session.active_lease_count == 0,
                                "observer_profile_from_blueprint": True,
                                "observer_runtime_registry": self.observer_registry.summary(),
                                "supported_observer_types": list(self.observer_registry.supported_types),
                                "detection_bus": True, "evidence_resolver": True,
                                "evidence_resolution_profile_from_blueprint": self.evidence_resolution_profile_from_blueprint,
                                "evidence_fusion": self.evidence_fusion_engine is not None,
                                "evidence_fusion_profile_from_blueprint": self.evidence_fusion_profile_from_blueprint,
                                "scene_state_builder": True,
                                "resolved_evidence_scene_projector": True,
                                "accepted_only_scene_projection": True,
                                "temporal_scene_state_enabled": self.temporal_scene_tracker is not None,
                                "temporal_scene_state_profile_from_blueprint": self.temporal_scene_profile_from_blueprint,
                                "temporal_scene_state_contract": TEMPORAL_SCENE_STATE_CONTRACT if self.temporal_scene_tracker is not None else "",
                                "cycle_count": self.cycle_count,
                                "perception_telemetry_profile": self.telemetry_profile.to_dict(),
                                "perception_telemetry_summary": self._perception_diagnostics_state(),
                                "observation_barrier_contract": OBSERVATION_BARRIER_CONTRACT,
                                "observation_barrier_prefetched_scene_state": bool(prefetched)}
        frame_id = str(canonical_scene.get("frame_id", "") or "")
        return {"ok": True, "scene_state": canonical_scene,
                "detail": f"unified_perception_scene:{frame_id}",
                "diagnostics": diagnostics}

    def invalidate_target_observation(self) -> None:
        self.capture_session.stop_continuous("desktop_target_handoff")
        self.capture_session.invalidate_source_generation("desktop_target_handoff")
        self._prefetched_scene_state = self._prefetched_snapshot = None
        self.last_scene_state = {}
        self.last_snapshot = None

    def peek_latest_scene_state(self) -> dict[str, Any]:
        """Return the latest committed SceneState without capturing or consuming prefetch.

        This is a non-blocking factual snapshot for exact pre-issue admission.
        It has no behavior authority and never advances Capture/FrameBus state.
        """

        scene = dict(self.last_scene_state)
        if scene and self.product_clock() * 1000 > scene["expires_at_ms"]:
            scene["fresh"] = False
        return scene

    def provider_with_detached_frame(
        self, **_kwargs: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return one fresh SceneState plus an immutable copy of that exact frame.

        The copy is made inside observe_scene_state() while its original FrameLease is still
        valid and held. No second capture or second lease acquisition is
        performed, and the returned payload is process-local evidence for the
        Resident visual materializer only.
        """

        detached: dict[str, Any] = {}
        scene_state = self.observe_scene_state(_detached_frame_sink=detached, require_fresh_frame=True)
        return self._provider_payload(scene_state, prefetched=False), detached

    def provider(self, **_kwargs: Any) -> dict[str, Any]:
        require_fresh_frame = _kwargs.get("phase") in {"before_action", "after_action", "fresh_observation"}
        if "scene_entity_scope" in _kwargs and self._observer_monitor_scope != _kwargs["scene_entity_scope"]:
            self._observer_monitor_scope = _kwargs["scene_entity_scope"]
            require_fresh_frame = True
        node = _kwargs.get("node")
        if self.node_profiles and node is not None and node.id in self.node_profiles:
            profile = self.node_profiles[node.id]
            if profile != self.profile:
                self.profile = profile
                self.builder = ToySceneStateBuilder(self.builder.config)
                if self.temporal_scene_tracker is not None:
                    self.temporal_scene_tracker = TemporalSceneStateTracker(self.temporal_scene_profile)
                self._observer_last_local_bbox.clear()
                self._observer_local_roi_streak.clear()
                require_fresh_frame = True
        envelope = _kwargs.get("envelope") or {}
        if node is not None:
            opts = node.params
        else:
            opts = envelope
        role = str(opts.get("target_entity_role", "") or "")
        entity_id = str(opts.get("target_entity_id", "") or "")
        rule = str(opts.get("entity_selector", "") or "")
        invocation_scope = envelope.get("target_selection_invocation")
        reset_rule = bool(self._navigation_entity_selector[2]) and (node is not None or envelope.get("controller_kind"))
        if "target_direction" in _kwargs or role or entity_id or rule or reset_rule:
            if entity_id and not role:
                [role] = {observer.output.entity_role for observer in self.profile.observers
                          if observer.output.entity_id == entity_id}
            selector = (role or "target", entity_id, rule)
            direction = _kwargs.get("target_direction", self._navigation_target_selection[0]
                                    if node is None and selector[:2] == self._navigation_entity_selector[:2] else "")
            if (("target_direction" in _kwargs and direction not in CARDINAL_TARGET_DIRECTIONS)
                    or self.temporal_scene_tracker is None):
                raise ValueError("TARGET_SELECTION_REQUIRES_VALID_DIRECTION_AND_TEMPORAL_TRACKER")
            if (node is not None or selector != self._navigation_entity_selector or not self._navigation_target_selection[1]
                    or (invocation_scope and invocation_scope != self._navigation_target_selection[1])):
                control = _kwargs.get("run_control")
                scope = invocation_scope or (f"{control.run_id}:{control.tick_index}" if control
                                             else f"{self.run_id}:frame:{self.cycle_count}")
                self._navigation_target_selection = (direction, scope)
                self._navigation_entity_selector = selector
                require_fresh_frame = True
        if self._prefetched_scene_state is not None:
            # Only hand off a still-current observation. A delayed consumer
            # must not rewind the source or revive an expired prefetch.
            snapshot = self._prefetched_snapshot
            self._prefetched_snapshot = None
            self._prefetched_scene_state = None
            if not require_fresh_frame and snapshot is self.last_snapshot:
                latest = self.peek_latest_scene_state()
                if latest["fresh"]:
                    self._observation_barrier_prefetch_consumed_count += 1
                    return self._provider_payload(latest, prefetched=True)
        scene_state = self.observe_scene_state(require_fresh_frame=require_fresh_frame)
        return self._provider_payload(scene_state, prefetched=False)

    def diagnostics(self) -> dict[str, Any]:
        barrier_summary = {
            "contract": OBSERVATION_BARRIER_CONTRACT,
            "wait_count": self._observation_barrier_wait_count,
            "success_count": self._observation_barrier_success_count,
            "timeout_count": self._observation_barrier_timeout_count,
            "failure_count": self._observation_barrier_failure_count,
            "prefetch_count": self._observation_barrier_prefetch_count,
            "prefetch_consumed_count": self._observation_barrier_prefetch_consumed_count,
            "scene_handoff_prefetch_count": self._scene_handoff_prefetch_count,
            "scene_handoff_prefetch_reject_count": self._scene_handoff_prefetch_reject_count,
            "prefetch_pending": self._prefetched_scene_state is not None,
            "total_wait_ms": self._observation_barrier_total_wait_ms,
            "last_result": dict(self._last_observation_barrier_result),
            "second_runner": False,
            "behavior_authority": False,
            "verification_authority": False,
        }
        return {"contract": UNIFIED_PERCEPTION_CONTRACT, "profile": self.profile.to_dict(),
                "observation_barrier": barrier_summary,
                "evidence_resolution_contract": EVIDENCE_RESOLUTION_CONTRACT,
                "evidence_resolution_profile": self.evidence_resolution_profile.to_dict(),
                "evidence_resolution_profile_from_blueprint": self.evidence_resolution_profile_from_blueprint,
                "evidence_fusion_contract": EVIDENCE_FUSION_CONTRACT,
                "evidence_fusion_profile": self.evidence_fusion_profile.to_dict() if self.evidence_fusion_profile is not None else {},
                "evidence_fusion_profile_from_blueprint": self.evidence_fusion_profile_from_blueprint,
                "temporal_scene_state_contract": TEMPORAL_SCENE_STATE_CONTRACT,
                "temporal_scene_state_profile": self.temporal_scene_profile.to_dict(),
                "temporal_scene_state_profile_from_blueprint": self.temporal_scene_profile_from_blueprint,
                "temporal_scene_state_tracker": (self.temporal_scene_tracker.snapshot() if self.temporal_scene_tracker is not None else {}),
                "observer_runtime_registry": self.observer_registry.summary(),
                "cycle_count": self.cycle_count, "capture": self.capture_session.summary() if self.capture_session else {},
                "detection_bus": self.detection_bus.snapshot(), "last_cycle": dict(self.last_cycle),
                "last_scene_state": dict(self.last_scene_state),
                "canonical_scene_state_consumer_contract": CANONICAL_GAMEPLAY_SCENE_STATE_CONSUMER_CONTRACT,
                "toy_scene_state_compatibility_contract": TOY_SCENE_STATE_COMPATIBILITY_CONTRACT,
                "legacy_toy_snapshot_observe_count": int(self._legacy_toy_snapshot_observe_count),
                "active_lease_count": self.capture_session.active_lease_count if self.capture_session else 0,
                "perception_telemetry_profile": self.telemetry_profile.to_dict(),
                "perception_telemetry_summary": self._perception_diagnostics_state(),
                "resolved_evidence_scene_projection_contract": RESOLVED_EVIDENCE_SCENE_PROJECTION_CONTRACT,
                "provider_business_orchestration": False}

    def close(self) -> None:
        if self.capture_session: self.capture_session.stop("unified_perception_closed")
        if self._owns_observer_registry: self.observer_registry.close()


__all__ = [
    "ColorEntityObserverProfile", "ColorObservation", "DeclarativeObserverProfile", "ObserverOutputProfile",
    "ObserverResult", "ObserverRuntimeRegistry", "UnifiedPerceptionProfile", "UnifiedPerceptionSceneSource",
    "EvidenceResolutionProfile", "EvidenceResolver", "ResolvedEvidence", "EvidenceFusionProfile", "EvidenceFusionEngine",
    "OBSERVER_CONTEXT_ACTIVATION_SCHEMA", "OBSERVER_CONTEXT_ACTIVATION_CONTRACT",
    "OBSERVER_CONTEXT_ACTIVATION_ALL", "OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE",
    "resolve_contextual_observer_activation",
    "ResolvedEvidenceSceneProjection", "ResolvedEvidenceSceneProjector",
    "TemporalSceneStateProfile", "TemporalSceneStateProjection", "TemporalSceneStateTracker",
    "PerceptionTelemetryProfile", "BoundedPerceptionTelemetry",
    "RGB_COLOR_REGION_OBSERVER", "RGB_PATCH_TEMPLATE_OBSERVER", "RGB_REGION_COVERAGE_OBSERVER",
    "APPROVED_RGB_LINEAR_MODEL_OBSERVER", "YOLO_DETECT_OBSERVER", "OCR_TEXT_OBSERVER",
    "OBSERVER_EVALUATION_ALL", "OBSERVER_EVALUATION_ORDERED_FIRST_MATCH",
    "UNIFIED_PERCEPTION_CONTRACT", "UNIFIED_PERCEPTION_PROFILE_SCHEMA",
    "UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2", "UNIFIED_PERCEPTION_LEGACY_PROFILE_SCHEMA",
    "CANONICAL_GAMEPLAY_SCENE_STATE_CONSUMER_CONTRACT", "TOY_SCENE_STATE_COMPATIBILITY_CONTRACT",
]
