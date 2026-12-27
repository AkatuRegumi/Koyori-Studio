from __future__ import annotations

"""Stable Qt viewport for authoritative shared latest-frame pixels.

A0.4 supplies the read-only shared-memory frame. A0.5 adds presentation-only
coordinate inspection and region selection on top of that same frame. A0.10
also lets the human select one CURRENT accepted SceneState overlay by evidence
identity. The widget still owns no capture, Runner, RuntimePlan, input, observer
or authoring authority.
"""

from typing import Any, Mapping

from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from automation_studio.authoritative_visual_coordinates import (
    AuthoritativeVisualCoordinateError,
    VisualViewportTransform,
)
from automation_studio.authoritative_visual_live_client import LiveCanvasFrame


AUTHORITATIVE_LIVE_CANVAS_SCHEMA = "authoritative_live_canvas_qt_v0_2"
AUTHORITATIVE_LIVE_CANVAS_CONTRACT = (
    "stable_qimage_over_reusable_rgb_buffer_plus_letterbox_aware_source_pixel_"
    "inspection_region_and_current_accepted_detection_selection_no_qpixmap_file_"
    "decode_no_capture_no_frame_queue_no_runner_no_runtimeplan_no_input_no_authoring_v0_2"
)

INTERACTION_NONE = "none"
INTERACTION_INSPECT = "inspect"
INTERACTION_REGION = "region"
INTERACTION_ACCEPTED_DETECTION = "accepted_detection"
_INTERACTION_MODES = {
    INTERACTION_NONE,
    INTERACTION_INSPECT,
    INTERACTION_REGION,
    INTERACTION_ACCEPTED_DETECTION,
}


class AuthoritativeLiveCanvasWidget(QWidget):
    interactionCommitted = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 270)
        self.setMouseTracking(True)
        self._buffer_owner: bytearray | None = None
        self._image: QImage | None = None
        self._projection: dict[str, Any] = {}
        self._message = "Waiting for authoritative visual frame…"
        self._frame_token = ""
        self._interaction_mode = INTERACTION_INSPECT
        self._drag_origin: tuple[float, float] | None = None
        self._drag_current: tuple[float, float] | None = None
        self._drag_lineage_key: tuple[Any, ...] | None = None
        self._selected_coordinate_rect: tuple[int, int, int, int] | None = None
        self._selection_lineage_key: tuple[Any, ...] | None = None
        self._inspection_coordinate_point: tuple[float, float] | None = None
        self._inspection_lineage_key: tuple[Any, ...] | None = None
        self._selected_evidence_id = ""
        self._scene_overlays: list[dict[str, Any]] = []
        self._scene_overlay_revision = 0
        self._scene_overlay_state = ""
        self._temporal_scene: dict[str, Any] = {}
        self._authoring_layer_overlays: list[dict[str, Any]] = []
        self._authoring_layer_focus_key = ""
        self.setAutoFillBackground(False)

    def clear_frame(self, message: str = "") -> None:
        self._buffer_owner = None
        self._image = None
        self._projection = {}
        self._frame_token = ""
        self._drag_origin = None
        self._drag_current = None
        self._drag_lineage_key = None
        self.clear_interaction()
        self.clear_scene_overlays()
        self._message = str(message or "Waiting for authoritative visual frame…")
        self.update()

    def set_interaction_mode(self, mode: str) -> None:
        normalized = str(mode or "").strip().lower()
        if normalized not in _INTERACTION_MODES:
            raise ValueError(f"unsupported Live Canvas interaction mode: {mode}")
        self._interaction_mode = normalized
        self._drag_origin = None
        self._drag_current = None
        self._drag_lineage_key = None
        self.update()

    def interaction_mode(self) -> str:
        return self._interaction_mode

    def clear_interaction(self) -> None:
        self._selected_coordinate_rect = None
        self._selection_lineage_key = None
        self._inspection_coordinate_point = None
        self._inspection_lineage_key = None
        self._selected_evidence_id = ""
        self.update()

    def current_transform(self) -> VisualViewportTransform | None:
        if not self._projection or self.width() <= 0 or self.height() <= 0:
            return None
        try:
            return VisualViewportTransform.build(
                self._projection,
                viewport_width=self.width(),
                viewport_height=self.height(),
            )
        except AuthoritativeVisualCoordinateError:
            return None

    def set_live_frame(self, frame: LiveCanvasFrame) -> bool:
        if (
            not frame.updated
            or frame.buffer is None
            or frame.width <= 0
            or frame.height <= 0
            or frame.stride <= 0
            or str(frame.pixel_format or "").upper() != "RGB"
            or not isinstance(frame.projection, Mapping)
        ):
            return False

        projection = dict(frame.projection or {})
        try:
            next_transform = VisualViewportTransform.build(
                projection,
                viewport_width=max(1, self.width()),
                viewport_height=max(1, self.height()),
            )
        except AuthoritativeVisualCoordinateError:
            return False

        previous_transform = self.current_transform()
        previous_lineage = (
            previous_transform.identity.lineage_key
            if previous_transform is not None
            else None
        )
        next_lineage = next_transform.identity.lineage_key
        if (previous_transform is None
                or previous_transform.identity.exact_frame_key != next_transform.identity.exact_frame_key):
            # Frame pixels and SceneState arrive through independent reads. A
            # previous CURRENT box must not survive a newer pixel publication.
            self.clear_scene_overlays()
        if previous_lineage is not None and previous_lineage != next_lineage:
            self.clear_interaction()
            self.clear_scene_overlays()
            self._drag_origin = None
            self._drag_current = None
            self._drag_lineage_key = None

        self._buffer_owner = frame.buffer
        image = QImage(
            self._buffer_owner,
            int(frame.width),
            int(frame.height),
            int(frame.stride),
            QImage.Format.Format_RGB888,
        )
        if image.isNull():
            self.clear_frame("Authoritative RGB frame could not be wrapped by QImage")
            return False
        self._image = image
        self._projection = projection
        self._frame_token = (
            f"epoch={frame.authority_epoch} "
            f"seq={frame.publication_sequence} "
            f"frame={frame.frame_id}"
        )
        self._message = ""
        self.update()
        return True

    def frame_token(self) -> str:
        return self._frame_token

    def coordinate_mapping_snapshot(self) -> dict[str, Any]:
        transform = self.current_transform()
        return {
            "interaction_mode": self._interaction_mode,
            "transform": transform.to_dict() if transform is not None else {},
            "selected_coordinate_rect": list(self._selected_coordinate_rect or ()),
            "inspection_coordinate_point": list(
                self._inspection_coordinate_point or ()
            ),
            "authoring_committed": False,
            "input_dispatched": False,
        }

    def set_authoring_layer_overlays(self, overlays: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...]) -> bool:
        """Set read-only Project Observation Layer geometry overlays.

        These overlays visualize already-authored Layer regions only. They do not
        become SceneState evidence, do not affect observer execution, and grant no
        authoring/input authority.
        """

        items = [
            dict(item)
            for item in list(overlays or [])
            if isinstance(item, Mapping)
            and isinstance(item.get("coordinate_rect"), (list, tuple))
            and len(item.get("coordinate_rect")) == 4
        ]
        if items == self._authoring_layer_overlays:
            return False
        self._authoring_layer_overlays = items
        self.update()
        return True

    def set_authoring_layer_focus(self, layer_key: str = "") -> None:
        self._authoring_layer_focus_key = str(layer_key or "").strip()
        self.update()

    def clear_authoring_layer_overlays(self) -> None:
        self._authoring_layer_overlays = []
        self._authoring_layer_focus_key = ""
        self.update()

    def authoring_layer_overlay_snapshot(self) -> dict[str, Any]:
        return {
            "overlay_count": len(self._authoring_layer_overlays),
            "overlays": [dict(item) for item in self._authoring_layer_overlays],
            "focus_layer_key": self._authoring_layer_focus_key,
            "scene_state_authority": False,
            "authoring_authority": False,
            "input_authority": False,
        }

    def clear_scene_overlays(self) -> None:
        self._scene_overlays = []
        self._scene_overlay_revision = 0
        self._scene_overlay_state = ""
        self._temporal_scene = {}
        self.update()

    def set_scene_overlay_snapshot(self, snapshot: Mapping[str, Any]) -> bool:
        root = dict(snapshot or {})
        overlay_raw = root.get("overlay")
        overlay = dict(overlay_raw) if isinstance(overlay_raw, Mapping) else {}
        transform = self.current_transform()
        try:
            matches_pixels = bool(transform is not None
                and str(overlay.get("visual_frame_id", "")) == transform.identity.frame_id
                and int(overlay.get("authority_epoch", -1)) == transform.identity.authority_epoch
                and int(overlay.get("publication_sequence", -1)) == transform.identity.publication_sequence
                and str(overlay.get("coordinate_space", "")) == transform.identity.coordinate_space)
        except (TypeError, ValueError):
            matches_pixels = False
        if not matches_pixels:
            # Do not relabel foreign/delayed geometry as STALE: the host must
            # explicitly project stale evidence against this exact visual frame.
            self.clear_scene_overlays()
            return False
        revision = int(root.get("scene_state_revision", 0) or 0)
        state = str(overlay.get("state", "") or "")
        raw_items = overlay.get("overlays")
        temporal = dict(overlay.get("temporal_scene", {}) or {}) if overlay.get("ok") else {}
        items = [
            dict(item)
            for item in list(raw_items or [])
            if isinstance(item, Mapping)
        ]

        if (
            revision == self._scene_overlay_revision
            and state == self._scene_overlay_state
            and items == self._scene_overlays
            and temporal == self._temporal_scene
        ):
            return False

        # The host projector already rejects lineage mismatch. Empty/mismatch
        # projections therefore clear old boxes rather than leaving ghosts.
        self._scene_overlays = items if bool(overlay.get("ok", False)) else []
        self._scene_overlay_revision = revision
        self._scene_overlay_state = state
        self._temporal_scene = temporal
        if self._selected_evidence_id and not any(
            str(item.get("evidence_id", "") or "") == self._selected_evidence_id
            and str(item.get("state", "") or "") == "CURRENT"
            for item in self._scene_overlays
        ):
            self._selected_evidence_id = ""
        self.update()
        return True

    def scene_overlay_snapshot(self) -> dict[str, Any]:
        return {
            "scene_state_revision": int(self._scene_overlay_revision),
            "state": self._scene_overlay_state,
            "overlay_count": len(self._scene_overlays),
            "overlays": [dict(item) for item in self._scene_overlays],
            "temporal_scene": dict(self._temporal_scene),
            "authoring_committed": False,
            "input_dispatched": False,
        }

    def temporal_summary_text(self) -> str:
        """Present the Owner projection; no UI tracking or disappearance inference."""
        temporal = self._temporal_scene
        if not temporal:
            return ""
        parts = [f"Temporal {self._scene_overlay_state} · Frame {temporal.get('frame_id')}"]
        labels = {"new": "初次检出", "continued": "持续/重新检出",
            "temporarily_lost": "暂缺正向证据 UNKNOWN", "lost": "跟踪失效 UNKNOWN",
            "replaced": "旧身份已替换 UNKNOWN"}
        tracks = list(temporal.get("tracked_entities", [])) + list(temporal.get("lost_tracks", []))
        for track in tracks[:4]:
            current = bool(track.get("visible")) and self._scene_overlay_state == "CURRENT"
            pos_label = "当前位置" if current else f"最近有效位置 Frame {track.get('last_seen_frame_id')}"
            parts.append(f"{track.get('track_id')} · {labels.get(track.get('continuity'), 'UNKNOWN')} · "
                f"{pos_label} {track.get('position')}")
        if len(tracks) > 4:
            parts.append(f"另 {len(tracks) - 4} 条，详见识别 SceneState")
        if not tracks:
            parts.append("当前无可用轨迹 UNKNOWN")
        return "\n".join(parts)

    def authority_facts(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_LIVE_CANVAS_SCHEMA,
            "contract": AUTHORITATIVE_LIVE_CANVAS_CONTRACT,
            "qimage_wraps_reusable_buffer": True,
            "qimage_copy_per_frame": False,
            "qpixmap_file_decode": False,
            "letterbox_aware_coordinate_mapping": True,
            "source_pixel_interaction": True,
            "canonical_coordinate_interaction": True,
            "interaction_is_presentation_only": True,
            "accepted_scenestate_overlay_projection": True,
            "project_observation_layer_geometry_projection": True,
            "project_observation_layer_geometry_is_ui_only": True,
            "accepted_detection_selection_is_presentation_only": True,
            "raw_detection_event_overlay_authority": False,
            "authoring_authority": False,
            "frame_queue_depth": 0,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }

    def _emit_point_inspection(
        self,
        transform: VisualViewportTransform,
        x: float,
        y: float,
    ) -> bool:
        point = transform.viewport_to_source(x, y, clamp=False)
        if not point.ok or point.coordinate_point is None:
            return False
        self._inspection_coordinate_point = point.coordinate_point
        self._inspection_lineage_key = transform.identity.lineage_key
        self.interactionCommitted.emit(
            {
                "kind": "inspect_point",
                **point.to_dict(),
                "geometry_identity": transform.identity.to_dict(),
                "authoring_committed": False,
                "input_dispatched": False,
            }
        )
        self.update()
        return True

    def _emit_accepted_detection_selection(
        self,
        transform: VisualViewportTransform,
        x: float,
        y: float,
    ) -> bool:
        point = transform.viewport_to_source(x, y, clamp=False)
        if not point.ok or point.coordinate_point is None:
            return False
        if self._scene_overlay_state != "CURRENT":
            self.interactionCommitted.emit(
                {
                    "kind": INTERACTION_ACCEPTED_DETECTION,
                    "ok": False,
                    "reason": "LIVE_CANVAS_ACCEPTED_DETECTION_NOT_CURRENT",
                    "authoring_committed": False,
                    "input_dispatched": False,
                }
            )
            return True

        px, py = point.coordinate_point
        hits: list[dict[str, Any]] = []
        for item in self._scene_overlays:
            if str(item.get("state", "") or "") != "CURRENT":
                continue
            evidence_id = str(item.get("evidence_id", "") or "").strip()
            raw_rect = item.get("coordinate_rect")
            if not evidence_id or not isinstance(raw_rect, (list, tuple)) or len(raw_rect) != 4:
                continue
            try:
                left, top, width, height = [int(value) for value in raw_rect]
            except (TypeError, ValueError):
                continue
            if width <= 0 or height <= 0:
                continue
            if left <= px <= left + width and top <= py <= top + height:
                hits.append(dict(item))

        if len(hits) != 1:
            self._selected_evidence_id = ""
            self.interactionCommitted.emit(
                {
                    "kind": INTERACTION_ACCEPTED_DETECTION,
                    "ok": False,
                    "reason": (
                        "LIVE_CANVAS_ACCEPTED_DETECTION_NOT_FOUND"
                        if not hits
                        else "LIVE_CANVAS_ACCEPTED_DETECTION_AMBIGUOUS"
                    ),
                    "candidate_evidence_ids": [
                        str(item.get("evidence_id", "") or "") for item in hits
                    ],
                    "geometry_identity": transform.identity.to_dict(),
                    "authoring_committed": False,
                    "input_dispatched": False,
                }
            )
            self.update()
            return True

        selected = hits[0]
        evidence_id = str(selected.get("evidence_id", "") or "")
        self._selected_evidence_id = evidence_id
        self.interactionCommitted.emit(
            {
                "kind": INTERACTION_ACCEPTED_DETECTION,
                "ok": True,
                "reason": "LIVE_CANVAS_ACCEPTED_DETECTION_SELECTED",
                "evidence_id": evidence_id,
                "entity_id": str(selected.get("entity_id", "") or ""),
                "semantic_role": str(selected.get("semantic_role", "") or ""),
                "class_label": str(selected.get("class_label", "") or ""),
                "confidence": float(selected.get("confidence", 0.0) or 0.0),
                "coordinate_rect": list(selected.get("coordinate_rect", []) or []),
                "geometry_identity": transform.identity.to_dict(),
                "authoring_committed": False,
                "input_dispatched": False,
            }
        )
        self.update()
        return True

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        transform = self.current_transform()
        if transform is None or self._interaction_mode == INTERACTION_NONE:
            super().mousePressEvent(event)
            return
        point = event.position()
        x, y = float(point.x()), float(point.y())
        if self._interaction_mode == INTERACTION_INSPECT:
            if self._emit_point_inspection(transform, x, y):
                event.accept()
                return
        elif self._interaction_mode == INTERACTION_ACCEPTED_DETECTION:
            if self._emit_accepted_detection_selection(transform, x, y):
                event.accept()
                return
        elif (
            self._interaction_mode == INTERACTION_REGION
            and transform.contains_viewport_point(x, y)
        ):
            self._drag_origin = (x, y)
            self._drag_current = (x, y)
            self._drag_lineage_key = transform.identity.lineage_key
            event.accept()
            self.update()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt override
        if (
            self._interaction_mode == INTERACTION_REGION
            and self._drag_origin is not None
        ):
            transform = self.current_transform()
            if (
                transform is not None
                and transform.identity.lineage_key == self._drag_lineage_key
            ):
                point = event.position()
                self._drag_current = transform.clamp_viewport_point(
                    float(point.x()), float(point.y())
                )
                event.accept()
                self.update()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._interaction_mode == INTERACTION_REGION
            and self._drag_origin is not None
        ):
            transform = self.current_transform()
            origin = self._drag_origin
            current = self._drag_current or origin
            drag_lineage = self._drag_lineage_key
            self._drag_origin = None
            self._drag_current = None
            self._drag_lineage_key = None

            if (
                transform is None
                or transform.identity.lineage_key != drag_lineage
            ):
                self.interactionCommitted.emit(
                    {
                        "kind": "region",
                        "ok": False,
                        "reason": "LIVE_CANVAS_GEOMETRY_CHANGED_DURING_DRAG",
                        "authoring_committed": False,
                        "input_dispatched": False,
                    }
                )
                self.update()
                event.accept()
                return

            selection = transform.viewport_rect_to_selection(
                origin[0],
                origin[1],
                current[0],
                current[1],
                minimum_source_span=2,
            )
            payload = {"kind": "region", **selection.to_dict()}
            if selection.ok and selection.coordinate_rect is not None:
                self._selected_coordinate_rect = selection.coordinate_rect
                self._selection_lineage_key = transform.identity.lineage_key
            self.interactionCommitted.emit(payload)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().paintEvent(event)
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#11161d"))

        transform = self.current_transform()
        image = self._image
        if (
            image is not None
            and not image.isNull()
            and transform is not None
        ):
            target = QRectF(*transform.image_viewport_rect)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawImage(target, image)

            for overlay in self._authoring_layer_overlays:
                raw_rect = overlay.get("coordinate_rect")
                if not isinstance(raw_rect, (list, tuple)) or len(raw_rect) != 4:
                    continue
                try:
                    rect = QRectF(
                        *transform.coordinate_rect_to_viewport(
                            [int(value) for value in raw_rect]
                        )
                    )
                except (AuthoritativeVisualCoordinateError, TypeError, ValueError):
                    continue
                enabled = bool(overlay.get("enabled", True))
                focused = bool(
                    self._authoring_layer_focus_key
                    and str(overlay.get("layer_key", "") or "").strip()
                    == self._authoring_layer_focus_key
                )
                pen = QPen(
                    QColor(199, 146, 234, 245 if focused else (220 if enabled else 110)),
                    4 if focused else 2,
                    Qt.PenStyle.SolidLine if focused else Qt.PenStyle.DashLine,
                )
                painter.setPen(pen)
                painter.drawRect(rect)
                label = str(
                    overlay.get("label")
                    or overlay.get("layer_key")
                    or overlay.get("observer_id")
                    or "Observation Layer"
                )
                painter.drawText(
                    int(rect.left()) + 3,
                    max(14, int(rect.top()) - 4),
                    label,
                )

            for overlay in self._scene_overlays:
                raw_rect = overlay.get("coordinate_rect")
                if not isinstance(raw_rect, (list, tuple)) or len(raw_rect) != 4:
                    continue
                try:
                    rect = QRectF(
                        *transform.coordinate_rect_to_viewport(
                            [int(value) for value in raw_rect]
                        )
                    )
                except (AuthoritativeVisualCoordinateError, TypeError, ValueError):
                    continue
                stale = str(overlay.get("state", "") or "") == "STALE"
                selected = (
                    not stale
                    and str(overlay.get("evidence_id", "") or "")
                    == self._selected_evidence_id
                )
                if stale:
                    pen = QPen(QColor(255, 196, 80, 150), 2, Qt.PenStyle.DashLine)
                elif selected:
                    pen = QPen(QColor("#66d9ef"), 3)
                else:
                    pen = QPen(QColor(90, 220, 170, 220), 2)
                painter.setPen(pen)
                painter.drawRect(rect)
                label = str(
                    overlay.get("class_label")
                    or overlay.get("entity_id")
                    or overlay.get("semantic_role")
                    or "detection"
                )
                confidence = float(overlay.get("confidence", 0.0) or 0.0)
                suffix = " · STALE" if stale else ""
                painter.drawText(
                    int(rect.left()) + 3,
                    max(14, int(rect.top()) - 4),
                    f"{label} {confidence:.2f}{suffix}",
                )

            if (
                self._selected_coordinate_rect is not None
                and self._selection_lineage_key == transform.identity.lineage_key
            ):
                try:
                    rect = QRectF(
                        *transform.coordinate_rect_to_viewport(
                            self._selected_coordinate_rect
                        )
                    )
                    painter.setPen(QPen(QColor("#66d9ef"), 2))
                    painter.drawRect(rect)
                except AuthoritativeVisualCoordinateError:
                    pass

            if (
                self._inspection_coordinate_point is not None
                and self._inspection_lineage_key == transform.identity.lineage_key
            ):
                x, y = transform.coordinate_to_viewport(
                    *self._inspection_coordinate_point
                )
                painter.setPen(QPen(QColor("#ffcc66"), 1))
                painter.drawLine(int(x - 6), int(y), int(x + 6), int(y))
                painter.drawLine(int(x), int(y - 6), int(x), int(y + 6))

            if self._drag_origin is not None and self._drag_current is not None:
                x0, y0 = self._drag_origin
                x1, y1 = self._drag_current
                preview = QRectF(
                    min(x0, x1),
                    min(y0, y1),
                    abs(x1 - x0),
                    abs(y1 - y0),
                )
                painter.setPen(QPen(QColor("#ffffff"), 1, Qt.PenStyle.DashLine))
                painter.drawRect(preview)
        elif self._message:
            painter.setPen(QColor("#8f9cad"))
            painter.drawText(
                self.rect().adjusted(18, 18, -18, -18),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._message,
            )
        painter.end()


__all__ = [
    "AUTHORITATIVE_LIVE_CANVAS_SCHEMA",
    "AUTHORITATIVE_LIVE_CANVAS_CONTRACT",
    "INTERACTION_NONE",
    "INTERACTION_INSPECT",
    "INTERACTION_REGION",
    "INTERACTION_ACCEPTED_DETECTION",
    "AuthoritativeLiveCanvasWidget",
]
