from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Iterable, Mapping

from automation_studio.evidence_resolution import ACCEPTED, HELD, REJECTED, ResolvedEvidence

EVIDENCE_FUSION_PROFILE_SCHEMA = "evidence_fusion_profile_v0_1"
EVIDENCE_FUSION_CONTRACT = "accepted_resolved_evidence_deterministic_multi_source_fusion_scope_class_role_temporal_gate_v0_2"

_CONFLICT_MODES = {HELD, REJECTED, "priority_winner"}


@dataclass(frozen=True)
class EvidenceFusionProfile:
    profile_id: str
    observer_id_priorities: dict[str, int]
    observer_type_priorities: dict[str, int]
    default_priority: int = 0
    model_role_priorities: dict[str, int] = field(default_factory=dict)
    required_model_scope: dict[str, Any] = field(default_factory=dict)
    scope_mismatch_mode: str = REJECTED
    incompatible_model_role_pairs: tuple[tuple[str, str], ...] = ()
    model_role_conflict_mode: str = HELD
    class_disagreement_mode: str = HELD
    temporal_confirmation_frames_by_model_role: dict[str, int] = field(default_factory=dict)
    temporal_confirmation_iou_threshold: float = 0.4
    entity_association_mode: str = "exact_identity"
    entity_association_iou_threshold: float = 0.5
    position_merge_distance_px: float = 8.0
    position_conflict_mode: str = HELD
    scalar_merge_tolerance: float = 0.02
    scalar_conflict_mode: str = HELD
    presence_conflict_mode: str = "priority_winner"
    schema_version: str = EVIDENCE_FUSION_PROFILE_SCHEMA

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "EvidenceFusionProfile":
        if not isinstance(value, Mapping):
            raise TypeError("evidence_fusion_profile must be an object")
        schema = str(value.get("schema_version", EVIDENCE_FUSION_PROFILE_SCHEMA) or EVIDENCE_FUSION_PROFILE_SCHEMA)
        if schema != EVIDENCE_FUSION_PROFILE_SCHEMA:
            raise ValueError(f"unsupported evidence fusion profile schema: {schema}")
        profile_id = str(value.get("profile_id", "default_evidence_fusion") or "")
        if not profile_id:
            raise ValueError("evidence_fusion_profile.profile_id must be non-empty")
        position_mode = str(value.get("position_conflict_mode", HELD) or HELD)
        scalar_mode = str(value.get("scalar_conflict_mode", HELD) or HELD)
        presence_mode = str(value.get("presence_conflict_mode", "priority_winner") or "priority_winner")
        association_mode = str(value.get("entity_association_mode", "exact_identity") or "exact_identity")
        if association_mode not in {"exact_identity", "spatial_iou"}:
            raise ValueError("evidence_fusion_profile.entity_association_mode must be exact_identity or spatial_iou")
        association_iou = float(value.get("entity_association_iou_threshold", 0.5) or 0.0)
        if not 0.0 <= association_iou <= 1.0:
            raise ValueError("evidence_fusion_profile.entity_association_iou_threshold must be between 0 and 1")
        scope_mode = str(value.get("scope_mismatch_mode", REJECTED) or REJECTED)
        role_conflict_mode = str(value.get("model_role_conflict_mode", HELD) or HELD)
        class_disagreement_mode = str(value.get("class_disagreement_mode", HELD) or HELD)
        for label, mode in (
            ("position_conflict_mode", position_mode),
            ("scalar_conflict_mode", scalar_mode),
            ("presence_conflict_mode", presence_mode),
            ("scope_mismatch_mode", scope_mode),
            ("model_role_conflict_mode", role_conflict_mode),
            ("class_disagreement_mode", class_disagreement_mode),
        ):
            if mode not in _CONFLICT_MODES:
                raise ValueError(f"evidence_fusion_profile.{label} must be held, rejected or priority_winner")
        if scope_mode == "priority_winner":
            raise ValueError("evidence_fusion_profile.scope_mismatch_mode cannot be priority_winner")
        raw_pairs = value.get("incompatible_model_role_pairs", []) or []
        if not isinstance(raw_pairs, (list, tuple)):
            raise TypeError("evidence_fusion_profile.incompatible_model_role_pairs must be a list")
        parsed_pairs: list[tuple[str, str]] = []
        for raw_pair in raw_pairs:
            if not isinstance(raw_pair, (list, tuple)) or len(raw_pair) != 2:
                raise ValueError("incompatible_model_role_pairs entries must contain exactly two model roles")
            left, right = (str(raw_pair[0] or ""), str(raw_pair[1] or ""))
            if not left or not right or left == right:
                raise ValueError("incompatible_model_role_pairs entries must contain two distinct non-empty roles")
            parsed_pairs.append(tuple(sorted((left, right))))
        temporal_frames_raw = value.get("temporal_confirmation_frames_by_model_role", {}) or {}
        if not isinstance(temporal_frames_raw, Mapping):
            raise TypeError("temporal_confirmation_frames_by_model_role must be an object")
        temporal_frames = {str(key): max(1, int(raw)) for key, raw in temporal_frames_raw.items() if str(key)}
        temporal_iou = float(value.get("temporal_confirmation_iou_threshold", 0.4) or 0.0)
        if not 0.0 <= temporal_iou <= 1.0:
            raise ValueError("evidence_fusion_profile.temporal_confirmation_iou_threshold must be between 0 and 1")
        required_scope_raw = value.get("required_model_scope", {}) or {}
        if not isinstance(required_scope_raw, Mapping):
            raise TypeError("evidence_fusion_profile.required_model_scope must be an object")
        return cls(
            profile_id=profile_id,
            observer_id_priorities={str(key): int(raw) for key, raw in dict(value.get("observer_id_priorities", {}) or {}).items()},
            observer_type_priorities={str(key): int(raw) for key, raw in dict(value.get("observer_type_priorities", {}) or {}).items()},
            default_priority=int(value.get("default_priority", 0) or 0),
            model_role_priorities={str(key): int(raw) for key, raw in dict(value.get("model_role_priorities", {}) or {}).items()},
            required_model_scope={str(key): raw for key, raw in dict(required_scope_raw).items()},
            scope_mismatch_mode=scope_mode,
            incompatible_model_role_pairs=tuple(sorted(set(parsed_pairs))),
            model_role_conflict_mode=role_conflict_mode,
            class_disagreement_mode=class_disagreement_mode,
            temporal_confirmation_frames_by_model_role=temporal_frames,
            temporal_confirmation_iou_threshold=temporal_iou,
            entity_association_mode=association_mode,
            entity_association_iou_threshold=association_iou,
            position_merge_distance_px=max(0.0, float(value.get("position_merge_distance_px", 8.0) or 0.0)),
            position_conflict_mode=position_mode,
            scalar_merge_tolerance=max(0.0, float(value.get("scalar_merge_tolerance", 0.02) or 0.0)),
            scalar_conflict_mode=scalar_mode,
            presence_conflict_mode=presence_mode,
            schema_version=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EvidenceFusionEngine:
    """Generic in-process fusion of already accepted ResolvedEvidence.

    The engine has no capture, bus, SceneState, policy, Controller, or input
    authority. It groups semantic evidence deterministically and returns
    auditable ResolvedEvidence records with all source IDs retained.
    """

    def __init__(self, profile: EvidenceFusionProfile) -> None:
        self.profile = profile
        # Small in-memory confirmation state scoped to this runtime fusion engine.
        # It never persists training truth and is reset naturally with the runtime.
        self._temporal_epoch = 0
        self._temporal_candidates: list[dict[str, Any]] = []

    @staticmethod
    def _context_key(item: ResolvedEvidence) -> tuple[Any, ...]:
        if item.observation_id:
            return (item.observation_id, item.coordinate_space, str(sorted(item.coordinate_reference.items())))
        return (
            item.frame_id,
            item.coordinate_space,
            str(sorted(item.coordinate_reference.items())),
            item.backend_id,
            item.materialization_id,
            item.source_generation,
            item.backend_generation,
            item.device_generation,
            item.window_generation,
        )

    @staticmethod
    def _temporal_context_key(item: ResolvedEvidence) -> tuple[Any, ...]:
        # Same capture/source identity across frames; frame_id itself must not be
        # part of temporal continuity or every new frame would reset confirmation.
        return (
            item.coordinate_space,
            str(sorted(item.coordinate_reference.items())),
            item.backend_id,
            item.materialization_id,
            item.source_generation,
            item.backend_generation,
            item.device_generation,
            item.window_generation,
        )

    @staticmethod
    def _identity_key(item: ResolvedEvidence) -> tuple[str, ...]:
        if item.output_kind == "entity_position":
            return (item.output_kind, item.semantic_role or item.class_name, item.entity_id or item.class_name)
        if item.output_kind == "presence_flag":
            return (item.output_kind, item.scene_path)
        if item.output_kind == "scalar_measurement":
            return (item.output_kind, item.scene_path, item.scalar_unit)
        if item.output_kind == "text_observation":
            return (item.output_kind, item.scene_path)
        return (item.output_kind, item.class_name, item.entity_id, item.scene_path)

    @staticmethod
    def _group_key_text(identity: tuple[str, ...], context: tuple[Any, ...]) -> str:
        raw = "|".join([*map(str, identity), *map(str, context)])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]

    def _priority(self, item: ResolvedEvidence) -> int:
        observer_id = item.source_observer_ids[0] if item.source_observer_ids else ""
        observer_type = item.source_types[0] if item.source_types else ""
        model_role = ""
        if item.source_provenance:
            model_role = str(item.source_provenance[0].get("model_role", "") or "")
        return (
            int(self.profile.default_priority)
            + int(self.profile.observer_id_priorities.get(observer_id, 0))
            + int(self.profile.observer_type_priorities.get(observer_type, 0))
            + int(self.profile.model_role_priorities.get(model_role, 0))
        )

    def _ranked(self, items: Iterable[ResolvedEvidence]) -> list[ResolvedEvidence]:
        return sorted(
            items,
            key=lambda item: (
                -self._priority(item),
                -float(item.confidence),
                item.source_event_ids[0] if item.source_event_ids else item.evidence_id,
                item.evidence_id,
            ),
        )

    @staticmethod
    def _source_lists(
        items: Iterable[ResolvedEvidence],
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[dict[str, Any], ...]]:
        event_ids: list[str] = []
        observer_ids: list[str] = []
        source_types: list[str] = []
        provenance_rows: list[dict[str, Any]] = []
        provenance_keys: set[str] = set()
        for item in items:
            event_ids.extend(item.source_event_ids)
            observer_ids.extend(item.source_observer_ids)
            source_types.extend(item.source_types)
            for row in item.source_provenance:
                payload = dict(row)
                stable = repr(sorted((str(key), repr(value)) for key, value in payload.items()))
                if stable not in provenance_keys:
                    provenance_keys.add(stable)
                    provenance_rows.append(payload)
        return (
            tuple(dict.fromkeys(event_ids)),
            tuple(dict.fromkeys(observer_ids)),
            tuple(dict.fromkeys(source_types)),
            tuple(provenance_rows),
        )

    def _weight(self, item: ResolvedEvidence) -> float:
        # Priority is declarative and generic; confidence remains the primary
        # numeric evidence quality signal. The +1 keeps zero-priority sources valid.
        return max(0.000001, float(item.confidence)) * float(max(1, 1 + self._priority(item)))

    def _fused_id(self, group_key: str, items: Iterable[ResolvedEvidence], status: str, reason: str) -> str:
        ids = sorted(event_id for item in items for event_id in item.source_event_ids)
        raw = f"{self.profile.profile_id}:{group_key}:{','.join(ids)}:{status}:{reason}"
        return "resolved_fused_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]

    def _decorate(
        self,
        base: ResolvedEvidence,
        ranked: list[ResolvedEvidence],
        *,
        group_key: str,
        status: str,
        reason: str,
        method: str,
        selected: ResolvedEvidence | None = None,
        conflict_details: Mapping[str, Any] | None = None,
        **changes: Any,
    ) -> ResolvedEvidence:
        event_ids, observer_ids, source_types, source_provenance = self._source_lists(ranked)
        if base.observation_id:
            changes.update(observed_at_monotonic=min(item.observed_at_monotonic for item in ranked),
                           expires_at_monotonic=min(item.expires_at_monotonic for item in ranked))
        return replace(
            base,
            evidence_id=self._fused_id(group_key, ranked, status, reason),
            source_event_ids=event_ids,
            source_observer_ids=observer_ids,
            source_types=source_types,
            source_provenance=source_provenance,
            confidence=max((float(item.confidence) for item in ranked), default=float(base.confidence)),
            status=status,
            resolution_reason=reason,
            fusion_policy_id=self.profile.profile_id,
            fusion_group_key=group_key,
            fusion_method=method,
            source_count=len(ranked),
            selected_source_event_id=(selected.source_event_ids[0] if selected and selected.source_event_ids else ""),
            conflict_details=dict(conflict_details or {}),
            **changes,
        )

    def _conflict_result(
        self,
        ranked: list[ResolvedEvidence],
        *,
        group_key: str,
        mode: str,
        reason_prefix: str,
        details: Mapping[str, Any],
    ) -> ResolvedEvidence:
        winner = ranked[0]
        if mode == "priority_winner":
            return self._decorate(
                winner,
                ranked,
                group_key=group_key,
                status=ACCEPTED,
                reason=f"{reason_prefix}_priority_winner",
                method="priority_winner",
                selected=winner,
                conflict_details=details,
            )
        return self._decorate(
            winner,
            ranked,
            group_key=group_key,
            status=mode,
            reason=f"{reason_prefix}_{mode}",
            method=f"conflict_{mode}",
            selected=None,
            conflict_details=details,
            resolved_position=None if winner.output_kind == "entity_position" else winner.resolved_position,
            resolved_bbox=None if winner.output_kind == "entity_position" else winner.resolved_bbox,
            scalar_value=None if winner.output_kind == "scalar_measurement" else winner.scalar_value,
            presence_value=None if winner.output_kind == "presence_flag" else winner.presence_value,
        )

    @staticmethod
    def _bbox_iou(lhs: Mapping[str, Any] | None, rhs: Mapping[str, Any] | None) -> float:
        if not lhs or not rhs:
            return 0.0
        try:
            lx1, ly1 = float(lhs["x"]), float(lhs["y"])
            lw, lh = float(lhs["width"]), float(lhs["height"])
            rx1, ry1 = float(rhs["x"]), float(rhs["y"])
            rw, rh = float(rhs["width"]), float(rhs["height"])
        except (KeyError, TypeError, ValueError):
            return 0.0
        if lw <= 0.0 or lh <= 0.0 or rw <= 0.0 or rh <= 0.0:
            return 0.0
        lx2, ly2 = lx1 + lw, ly1 + lh
        rx2, ry2 = rx1 + rw, ry1 + rh
        ix1, iy1 = max(lx1, rx1), max(ly1, ry1)
        ix2, iy2 = min(lx2, rx2), min(ly2, ry2)
        iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
        intersection = iw * ih
        union = lw * lh + rw * rh - intersection
        return intersection / union if union > 0.0 else 0.0

    @staticmethod
    def _source_model_roles(item: ResolvedEvidence) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            str(row.get("model_role", "") or "")
            for row in item.source_provenance
            if str(row.get("model_role", "") or "")
        ))

    @staticmethod
    def _source_class_ids(item: ResolvedEvidence) -> tuple[int, ...]:
        values: list[int] = []
        for row in item.source_provenance:
            if row.get("class_id") is None:
                continue
            try:
                values.append(int(row.get("class_id")))
            except (TypeError, ValueError):
                continue
        return tuple(dict.fromkeys(values))

    @staticmethod
    def _scope_matches(actual: Mapping[str, Any] | None, required: Mapping[str, Any]) -> bool:
        if not required:
            return True
        source = dict(actual or {})
        return all(key in source and source.get(key) == expected for key, expected in required.items())

    def _apply_scope_gate(self, item: ResolvedEvidence) -> ResolvedEvidence:
        required = dict(self.profile.required_model_scope or {})
        if not required or item.status != ACCEPTED:
            return item
        model_rows = [row for row in item.source_provenance if str(row.get("model_resource_id", "") or "")]
        if not model_rows:
            return item
        mismatches = [
            {
                "model_resource_id": str(row.get("model_resource_id", "") or ""),
                "model_role": str(row.get("model_role", "") or ""),
                "actual_scope": dict(row.get("model_scope", {}) or {}) if isinstance(row.get("model_scope", {}), Mapping) else {},
            }
            for row in model_rows
            if not self._scope_matches(
                row.get("model_scope", {}) if isinstance(row.get("model_scope", {}), Mapping) else {},
                required,
            )
        ]
        if not mismatches:
            return item
        status = self.profile.scope_mismatch_mode
        reason = f"room_scope_mismatch_{status}"
        details = {
            "required_model_scope": required,
            "mismatched_sources": mismatches,
            "source_model_roles": list(self._source_model_roles(item)),
        }
        digest = hashlib.sha256(f"{item.evidence_id}:{status}:{reason}".encode("utf-8")).hexdigest()[:18]
        return replace(
            item,
            evidence_id=f"resolved_fused_{digest}",
            status=status,
            resolution_reason=reason,
            fusion_policy_id=self.profile.profile_id,
            fusion_method=f"scope_gate_{status}",
            selected_source_event_id="",
            conflict_details=details,
            resolved_position=None if item.output_kind == "entity_position" else item.resolved_position,
            resolved_bbox=None if item.output_kind == "entity_position" else item.resolved_bbox,
        )

    def _incompatible_role_pair(self, ranked: list[ResolvedEvidence]) -> tuple[str, str] | None:
        roles = set(role for item in ranked for role in self._source_model_roles(item))
        for pair in self.profile.incompatible_model_role_pairs:
            if pair[0] in roles and pair[1] in roles:
                return pair
        return None

    @staticmethod
    def _retag_status_id(item: ResolvedEvidence, status: str, reason: str) -> str:
        raw = f"{item.evidence_id}:{status}:{reason}"
        return "resolved_fused_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]

    def _required_temporal_frames(self, item: ResolvedEvidence) -> int:
        mapping = self.profile.temporal_confirmation_frames_by_model_role
        return max((int(mapping.get(role, 1)) for role in self._source_model_roles(item)), default=1)

    def _apply_temporal_confirmation(self, records: list[ResolvedEvidence]) -> list[ResolvedEvidence]:
        mapping = self.profile.temporal_confirmation_frames_by_model_role
        if not mapping:
            return records
        self._temporal_epoch += 1
        epoch = self._temporal_epoch
        current_candidates: list[dict[str, Any]] = []
        used_previous: set[int] = set()
        outputs: list[ResolvedEvidence] = []
        ordered = sorted(records, key=lambda item: (item.output_kind, item.semantic_role, item.entity_id, item.evidence_id))
        for item in ordered:
            required_frames = self._required_temporal_frames(item)
            if item.status != ACCEPTED or item.output_kind != "entity_position" or required_frames <= 1:
                outputs.append(item)
                continue
            context = self._temporal_context_key(item)
            class_ids = self._source_class_ids(item)
            roles = self._source_model_roles(item)
            best_index = -1
            best_iou = -1.0
            for index, candidate in enumerate(self._temporal_candidates):
                if index in used_previous:
                    continue
                if candidate["context"] != context or candidate["semantic_role"] != item.semantic_role:
                    continue
                if candidate["class_ids"] != class_ids or candidate["required_frames"] != required_frames:
                    continue
                if int(candidate["last_seen_epoch"]) != epoch - 1:
                    continue
                iou = self._bbox_iou(candidate.get("bbox"), item.resolved_bbox)
                exact = bool(item.entity_id and item.entity_id == candidate.get("entity_id"))
                if not exact and iou < self.profile.temporal_confirmation_iou_threshold:
                    continue
                score = 1.0 if exact else iou
                if score > best_iou:
                    best_iou = score
                    best_index = index
            if best_index >= 0:
                used_previous.add(best_index)
                previous = self._temporal_candidates[best_index]
                same_frame = str(previous.get("frame_id", "")) == str(item.frame_id)
                hits = int(previous.get("hits", 0)) if same_frame else int(previous.get("hits", 0)) + 1
                first_frame_id = str(previous.get("first_frame_id", item.frame_id))
            else:
                hits = 1
                first_frame_id = str(item.frame_id)
            candidate = {
                "context": context,
                "semantic_role": item.semantic_role,
                "class_ids": class_ids,
                "required_frames": required_frames,
                "bbox": dict(item.resolved_bbox or {}),
                "entity_id": item.entity_id,
                "frame_id": str(item.frame_id),
                "first_frame_id": first_frame_id,
                "last_seen_epoch": epoch,
                "hits": hits,
            }
            current_candidates.append(candidate)
            temporal_details = {
                **dict(item.conflict_details or {}),
                "temporal_confirmation_required_frames": required_frames,
                "temporal_confirmation_consecutive_hits": hits,
                "temporal_confirmation_first_frame_id": first_frame_id,
                "temporal_confirmation_current_frame_id": str(item.frame_id),
                "temporal_confirmation_iou_threshold": self.profile.temporal_confirmation_iou_threshold,
                "temporal_confirmation_model_roles": list(roles),
            }
            method = (item.fusion_method + "+temporal_confirmation_gate").strip("+")
            if hits < required_frames:
                reason = "temporal_confirmation_pending"
                outputs.append(replace(
                    item,
                    evidence_id=self._retag_status_id(item, HELD, reason),
                    status=HELD,
                    resolution_reason=reason,
                    fusion_method=method,
                    selected_source_event_id="",
                    conflict_details=temporal_details,
                    resolved_position=None,
                    resolved_bbox=None,
                ))
            else:
                reason = "temporal_confirmation_satisfied"
                outputs.append(replace(
                    item,
                    evidence_id=self._retag_status_id(item, ACCEPTED, reason),
                    status=ACCEPTED,
                    resolution_reason=reason,
                    fusion_method=method,
                    conflict_details=temporal_details,
                ))
        self._temporal_candidates = current_candidates
        return outputs

    def _fuse_position(
        self,
        ranked: list[ResolvedEvidence],
        group_key: str,
        *,
        association_details: Mapping[str, Any] | None = None,
    ) -> ResolvedEvidence:
        points = [item.resolved_position for item in ranked]
        if any(point is None for point in points):
            return self._conflict_result(
                ranked,
                group_key=group_key,
                mode=REJECTED,
                reason_prefix="position_payload_missing",
                details={
                    "missing_position_count": sum(point is None for point in points),
                    **dict(association_details or {}),
                },
            )
        values = [dict(point or {}) for point in points]
        max_distance = 0.0
        for index, lhs in enumerate(values):
            for rhs in values[index + 1 :]:
                max_distance = max(max_distance, math.hypot(float(lhs["x"]) - float(rhs["x"]), float(lhs["y"]) - float(rhs["y"])))
        details = {
            "max_distance_px": max_distance,
            "merge_distance_px": self.profile.position_merge_distance_px,
            "source_priorities": [self._priority(item) for item in ranked],
            "source_model_roles": [
                str(item.source_provenance[0].get("model_role", "") or "") if item.source_provenance else ""
                for item in ranked
            ],
            **dict(association_details or {}),
        }
        incompatible_pair = self._incompatible_role_pair(ranked)
        if incompatible_pair is not None:
            return self._conflict_result(
                ranked,
                group_key=group_key,
                mode=self.profile.model_role_conflict_mode,
                reason_prefix="model_role_conflict",
                details={**details, "incompatible_model_role_pair": list(incompatible_pair)},
            )
        class_ids = sorted({class_id for item in ranked for class_id in self._source_class_ids(item)})
        if len(class_ids) > 1:
            return self._conflict_result(
                ranked,
                group_key=group_key,
                mode=self.profile.class_disagreement_mode,
                reason_prefix="class_disagreement",
                details={**details, "distinct_class_ids": class_ids},
            )
        if max_distance > self.profile.position_merge_distance_px:
            return self._conflict_result(
                ranked,
                group_key=group_key,
                mode=self.profile.position_conflict_mode,
                reason_prefix="position_conflict",
                details=details,
            )
        weights = [self._weight(item) for item in ranked]
        total = sum(weights)
        merged = {
            "x": sum(float(point["x"]) * weight for point, weight in zip(values, weights)) / total,
            "y": sum(float(point["y"]) * weight for point, weight in zip(values, weights)) / total,
        }
        bbox_values = [item.resolved_bbox for item in ranked]
        merged_bbox = None
        if bbox_values and all(box is not None for box in bbox_values):
            boxes = [dict(box or {}) for box in bbox_values]
            merged_bbox = {
                key: sum(float(box[key]) * weight for box, weight in zip(boxes, weights)) / total
                for key in ("x", "y", "width", "height")
            }
        method = "confidence_priority_weighted_mean"
        reason = "fused_consistent_position_weighted"
        if association_details and association_details.get("association_mode") == "spatial_iou":
            method = "spatial_iou_then_confidence_priority_weighted_mean"
            reason = "fused_same_object_spatial_iou"
        return self._decorate(
            ranked[0],
            ranked,
            group_key=group_key,
            status=ACCEPTED,
            reason=reason,
            method=method,
            selected=ranked[0],
            conflict_details=details,
            resolved_position=merged,
            resolved_bbox=merged_bbox,
        )

    def _fuse_scalar(self, ranked: list[ResolvedEvidence], group_key: str) -> ResolvedEvidence:
        if any(item.scalar_value is None for item in ranked):
            return self._conflict_result(
                ranked,
                group_key=group_key,
                mode=REJECTED,
                reason_prefix="scalar_payload_missing",
                details={"missing_scalar_count": sum(item.scalar_value is None for item in ranked)},
            )
        values = [float(item.scalar_value) for item in ranked if item.scalar_value is not None]
        spread = max(values) - min(values)
        details = {
            "scalar_spread": spread,
            "scalar_merge_tolerance": self.profile.scalar_merge_tolerance,
            "source_priorities": [self._priority(item) for item in ranked],
        }
        if spread > self.profile.scalar_merge_tolerance:
            return self._conflict_result(
                ranked,
                group_key=group_key,
                mode=self.profile.scalar_conflict_mode,
                reason_prefix="scalar_conflict",
                details=details,
            )
        weights = [self._weight(item) for item in ranked]
        total = sum(weights)
        merged = sum(value * weight for value, weight in zip(values, weights)) / total
        return self._decorate(
            ranked[0],
            ranked,
            group_key=group_key,
            status=ACCEPTED,
            reason="fused_consistent_scalar_weighted",
            method="confidence_priority_weighted_mean",
            selected=ranked[0],
            conflict_details=details,
            scalar_value=merged,
        )

    def _fuse_text(self, ranked: list[ResolvedEvidence], group_key: str) -> ResolvedEvidence:
        values = [str(item.text_value) for item in ranked]
        if len(set(values)) == 1:
            return self._decorate(
                ranked[0],
                ranked,
                group_key=group_key,
                status=ACCEPTED,
                reason="fused_consistent_text",
                method="exact_text_consensus",
                selected=ranked[0],
                conflict_details={"text_value": values[0]},
            )
        return self._decorate(
            ranked[0],
            ranked,
            group_key=group_key,
            status=HELD,
            reason="text_conflict_held",
            method="conflict_held",
            selected=None,
            conflict_details={
                "text_values": values,
                "source_priorities": [self._priority(item) for item in ranked],
            },
            text_value="",
            text_lines=(),
            text_words=(),
            text_boxes=(),
            resolved_position=None,
            resolved_bbox=None,
        )

    def _fuse_presence(self, ranked: list[ResolvedEvidence], group_key: str) -> ResolvedEvidence:
        values = [item.presence_value for item in ranked]
        details = {
            "distinct_values": sorted({repr(value) for value in values}),
            "source_priorities": [self._priority(item) for item in ranked],
        }
        if all(value == values[0] for value in values):
            return self._decorate(
                ranked[0],
                ranked,
                group_key=group_key,
                status=ACCEPTED,
                reason="fused_consistent_presence",
                method="consistent_value",
                selected=ranked[0],
                conflict_details=details,
                presence_value=values[0],
            )
        return self._conflict_result(
            ranked,
            group_key=group_key,
            mode=self.profile.presence_conflict_mode,
            reason_prefix="presence_conflict",
            details=details,
        )

    def _fuse_group(
        self,
        items: list[ResolvedEvidence],
        identity: tuple[str, ...],
        context: tuple[Any, ...],
        *,
        association_details: Mapping[str, Any] | None = None,
    ) -> ResolvedEvidence:
        ranked = self._ranked(items)
        group_key = self._group_key_text(identity, context)
        if len(ranked) == 1:
            item = ranked[0]
            return replace(
                item,
                fusion_policy_id=self.profile.profile_id,
                fusion_group_key=group_key,
                fusion_method="single_source_passthrough",
                source_count=1,
                selected_source_event_id=item.source_event_ids[0] if item.source_event_ids else "",
                conflict_details={},
            )
        kind = ranked[0].output_kind
        if kind == "entity_position":
            return self._fuse_position(ranked, group_key, association_details=association_details)
        if kind == "scalar_measurement":
            return self._fuse_scalar(ranked, group_key)
        if kind == "presence_flag":
            return self._fuse_presence(ranked, group_key)
        if kind == "text_observation":
            return self._fuse_text(ranked, group_key)
        return self._decorate(
            ranked[0],
            ranked,
            group_key=group_key,
            status=ACCEPTED,
            reason="fused_generic_priority_winner",
            method="priority_winner",
            selected=ranked[0],
            conflict_details={"source_priorities": [self._priority(item) for item in ranked]},
        )

    @staticmethod
    def _observer_identity(item: ResolvedEvidence) -> str:
        return item.source_observer_ids[0] if item.source_observer_ids else ""

    def _associate_spatial_positions(
        self,
        items: Iterable[ResolvedEvidence],
    ) -> list[tuple[list[ResolvedEvidence], dict[str, Any]]]:
        ranked = self._ranked(items)
        groups: list[list[ResolvedEvidence]] = []
        for item in ranked:
            observer_id = self._observer_identity(item)
            best_group_index = -1
            best_iou = -1.0
            best_group_key = ""
            for index, group in enumerate(groups):
                if any(self._observer_identity(member) == observer_id for member in group):
                    continue
                anchor = group[0]
                exact_identity = bool(item.entity_id and item.entity_id == anchor.entity_id)
                iou = self._bbox_iou(item.resolved_bbox, anchor.resolved_bbox)
                if not exact_identity and iou < self.profile.entity_association_iou_threshold:
                    continue
                stable_group_key = anchor.source_event_ids[0] if anchor.source_event_ids else anchor.evidence_id
                score = 1.0 if exact_identity else iou
                if score > best_iou or (score == best_iou and stable_group_key < best_group_key):
                    best_group_index = index
                    best_iou = score
                    best_group_key = stable_group_key
            if best_group_index < 0:
                groups.append([item])
            else:
                groups[best_group_index].append(item)

        associated: list[tuple[list[ResolvedEvidence], dict[str, Any]]] = []
        for group in groups:
            ranked_group = self._ranked(group)
            anchor = ranked_group[0]
            pair_ious = [
                self._bbox_iou(anchor.resolved_bbox, member.resolved_bbox)
                for member in ranked_group[1:]
                if anchor.entity_id != member.entity_id
            ]
            associated.append((ranked_group, {
                "association_mode": "spatial_iou",
                "association_iou_threshold": self.profile.entity_association_iou_threshold,
                "anchor_event_id": anchor.source_event_ids[0] if anchor.source_event_ids else anchor.evidence_id,
                "anchor_observer_id": self._observer_identity(anchor),
                "associated_source_count": len(ranked_group),
                "minimum_anchor_iou": min(pair_ious) if pair_ious else (1.0 if len(ranked_group) > 1 else None),
            }))
        return associated

    def fuse(self, records: Iterable[ResolvedEvidence]) -> list[ResolvedEvidence]:
        source_records = list(records)
        scope_gated = [self._apply_scope_gate(item) for item in source_records if item.status == ACCEPTED]
        accepted = [item for item in scope_gated if item.status == ACCEPTED]
        outputs: list[ResolvedEvidence] = [item for item in scope_gated if item.status != ACCEPTED]

        if self.profile.entity_association_mode == "spatial_iou":
            position_buckets: dict[tuple[tuple[str, ...], tuple[Any, ...]], list[ResolvedEvidence]] = {}
            non_position: list[ResolvedEvidence] = []
            for item in accepted:
                if item.output_kind != "entity_position":
                    non_position.append(item)
                    continue
                semantic_identity = (
                    item.output_kind,
                    item.semantic_role or item.class_name,
                    item.class_name,
                )
                key = (semantic_identity, self._context_key(item))
                position_buckets.setdefault(key, []).append(item)

            for (semantic_identity, context), bucket in position_buckets.items():
                for group, association_details in self._associate_spatial_positions(bucket):
                    event_seed = sorted(
                        event_id for item in group for event_id in item.source_event_ids
                    )
                    identity = (*semantic_identity, "spatial", event_seed[0] if event_seed else group[0].evidence_id)
                    outputs.append(self._fuse_group(
                        group, identity, context, association_details=association_details
                    ))

            groups: dict[tuple[tuple[str, ...], tuple[Any, ...]], list[ResolvedEvidence]] = {}
            for item in non_position:
                key = (self._identity_key(item), self._context_key(item))
                groups.setdefault(key, []).append(item)
            outputs.extend(
                self._fuse_group(items, identity, context)
                for (identity, context), items in groups.items()
            )
        else:
            groups: dict[tuple[tuple[str, ...], tuple[Any, ...]], list[ResolvedEvidence]] = {}
            for item in accepted:
                key = (self._identity_key(item), self._context_key(item))
                groups.setdefault(key, []).append(item)
            outputs.extend(
                self._fuse_group(items, identity, context)
                for (identity, context), items in groups.items()
            )

        outputs = self._apply_temporal_confirmation(outputs)
        return sorted(outputs, key=lambda item: (
            item.output_kind, item.semantic_role, item.entity_id, item.scene_path, item.fusion_group_key
        ))

    @staticmethod
    def summary(records: Iterable[ResolvedEvidence]) -> dict[str, Any]:
        values = list(records)
        reasons: dict[str, int] = {}
        for item in values:
            reasons[item.resolution_reason] = reasons.get(item.resolution_reason, 0) + 1
        return {
            "contract": EVIDENCE_FUSION_CONTRACT,
            "fused_record_count": len(values),
            "accepted_count": sum(item.status == ACCEPTED for item in values),
            "held_count": sum(item.status == HELD for item in values),
            "rejected_count": sum(item.status == REJECTED for item in values),
            "multi_source_group_count": sum(item.source_count > 1 for item in values),
            "spatial_association_group_count": sum(
                item.source_count > 1
                and dict(item.conflict_details or {}).get("association_mode") == "spatial_iou"
                for item in values
            ),
            "candidate_count": sum(
                item.status == HELD and item.resolution_reason in {"low_confidence_candidate", "temporal_confirmation_pending"}
                for item in values
            ),
            "temporal_confirmation_pending_count": sum(item.resolution_reason == "temporal_confirmation_pending" for item in values),
            "temporal_confirmation_satisfied_count": sum(item.resolution_reason == "temporal_confirmation_satisfied" for item in values),
            "scope_mismatch_count": sum(item.resolution_reason.startswith("room_scope_mismatch") for item in values),
            "class_disagreement_count": sum(item.resolution_reason.startswith("class_disagreement") for item in values),
            "model_role_conflict_count": sum(item.resolution_reason.startswith("model_role_conflict") for item in values),
            "fusion_reasons": reasons,
        }


__all__ = [
    "EVIDENCE_FUSION_CONTRACT",
    "EVIDENCE_FUSION_PROFILE_SCHEMA",
    "EvidenceFusionEngine",
    "EvidenceFusionProfile",
]
