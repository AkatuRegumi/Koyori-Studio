"""Living-Cell Continuous Spatial Task Workspace for Koyori Workbench (H2 Phase 2).

Provides continuous spatial exploration (L1 Organism Overview -> L2 Phase Cell
Interior -> L3 Conditional Organelle Internal Anatomy), viewport navigation
history, partial-blueprint honest projection, and truthful live/historical L3
Battle Report causal step-through — strictly projected over Saved Blueprint v2
via ``TaskWorkspaceAuthoring``.
"""

from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
import hashlib
import math
from pathlib import Path
import time
from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath,
    QPen, QRadialGradient,
)
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QScrollArea,
    QToolButton, QVBoxLayout, QWidget,
)

from automation_studio.run_reports import read_run_battle_report
from automation_studio.task_outline_authoring import (
    TERMINALS, apply_outline_ai_fill, can_start_outline, export_outline_ai_prompt, materialize_outline_scaffold,
)
from automation_studio.task_workspace_authoring import TaskWorkspaceAuthoring
from automation_studio.ui_qt.dialogs.conditional_task_dialog import ConditionalTaskDialog
from automation_studio.ui_qt.dialogs.task_outline_dialog import (
    TaskOutlineFillDialog, TaskOutlinePromptDialog, TaskOutlineStageDialog,
)
from automation_studio.blueprint_live_patch import build_stage_context_packet
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.ui_qt.widgets.task_stage_flow import StageFlowWorkbench
from automation_studio.ui_qt.dialogs.task_workspace_dialog import (
    open_add_task_form_dialog, open_phase_form_dialog,
)
from automation_studio.ui_qt.widgets.task_spatial_projection import (
    CausalStepProjection,
    PartialAnchorItem,
    PhaseOrganelle,
    ResourcePodItem,
    SpatialTaskSnapshot,
    TaskOrganelle,
    build_spatial_task_snapshot,
    compute_continuous_world_layout,
)


# ---------------------------------------------------------------------------
# OLED-Friendly Bioluminescent Semantic Palette
# ---------------------------------------------------------------------------
_BG_BASE = QColor("#0B0F15")
_BG_AMBIENT = QColor("#101A28")
_MEMBRANE_BORDER = QColor(42, 66, 94, 185)
_MEMBRANE_RUNNING = QColor(45, 212, 191, 225)
_MEMBRANE_REPLAY = QColor(125, 211, 252, 200)
_MEMBRANE_FAILED = QColor(248, 113, 113, 220)

_TEXT_PRIMARY = QColor("#E8F0F9")
_TEXT_SECONDARY = QColor("#91A5BC")
_TEXT_MUTED = QColor("#60758E")

_CYAN = QColor("#38BDF8")      # Active / Handoff intent / Nucleus core
_TEAL = QColor("#2DD4BF")      # Live pulse / Release confirmed
_BLUE = QColor("#60A5FA")      # Perception / Watcher receptor
_EMERALD = QColor("#34D399")   # Resume / Verified / Ready
_VIOLET = QColor("#A78BFA")    # Phase transition / SubBlueprint skill
_AMBER = QColor("#FBBF24")     # Dry-run / Unverified / Warning / Partial
_CORAL = QColor("#F87171")     # Genuine failure / Rejected only
_SLATE = QColor("#475569")     # Inactive / Disabled / Static relation

_DIRECTION_VECTORS: dict[str, tuple[float, float]] = {
    "上": (0.0, -1.0),
    "下": (0.0, 1.0),
    "左": (-1.0, 0.0),
    "右": (1.0, 0.0),
    "左上": (-0.707, -0.707),
    "右上": (0.707, -0.707),
    "左下": (-0.707, 0.707),
    "右下": (0.707, 0.707),
}


@dataclass(frozen=True)
class _ViewportMemory:
    focus_level: str   # "overview" | "phase" | "task"
    focus_id: str
    scale: float
    pan_x: float
    pan_y: float


# ---------------------------------------------------------------------------
# Continuous Multicellular Living-Cell Canvas (Pure QPainter, 0% Idle Burn)
# ---------------------------------------------------------------------------
class LivingCellSpatialCanvas(QWidget):
    """Continuous semantic-zoom Living-Cell spatial canvas."""

    item_selected = Signal(str, str)        # (kind, id)
    focus_changed = Signal(str, str)        # (focus_level, focus_id)
    phase_activated = Signal(str)           # phase_id
    subblueprint_drill_requested = Signal(str)  # child_instance_id
    locate_node_requested = Signal(str)     # node_id
    locate_group_requested = Signal(str)
    add_phase_requested = Signal()
    add_task_requested = Signal(str)        # phase_id
    open_canvas_requested = Signal()
    zoom_changed = Signal(float, str)       # (scale, lod_band)
    history_changed = Signal(bool)          # can_go_back

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LivingCellSpatialCanvas")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(420, 320)

        self._snapshot: SpatialTaskSnapshot | None = None
        self._selected: tuple[str, str] = ("goal", "")
        self._hovered: tuple[str, str] | None = None
        self._reduced_motion: bool = False

        # Continuous semantic focus & viewport history
        self._focus_level: str = "overview"  # "overview" | "phase" | "task"
        self._focus_id: str = ""
        self._nav_history: list[_ViewportMemory] = []
        self._user_camera_locked: bool = False

        # Active causal replay step (None = normal live/summary mode)
        self._replay_step: CausalStepProjection | None = None

        # Camera state: screen = center + (world + pan) * scale
        self._scale: float = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._lod_band: str = "L2"

        # Smooth camera glide animation (auto-stops immediately on settle)
        self._cam_anim_active: bool = False
        self._cam_anim_start_t: float = 0.0
        self._cam_anim_duration: float = 0.28
        self._cam_from_scale: float = 1.0
        self._cam_to_scale: float = 1.0
        self._cam_from_pan = QPointF(0.0, 0.0)
        self._cam_to_pan = QPointF(0.0, 0.0)

        # Panning drag state
        self._dragging: bool = False
        self._drag_last_pos = QPointF(0.0, 0.0)

        # World geometry & hitboxes
        self._hitboxes: list[tuple[str, str, QRectF]] = []
        self._world_bounds = QRectF(-500, -300, 1000, 600)
        self._layout_cache: dict[str, Any] = {}

        # Coalesced animation timer: ONLY active during camera glide or live running
        self._pulse_phase: float = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(50)  # calm 20 Hz max
        self._anim_timer.timeout.connect(self._on_anim_tick)

    @property
    def scale_factor(self) -> float:
        return self._scale

    @property
    def lod_band(self) -> str:
        return self._lod_band

    @property
    def focus_level(self) -> str:
        return self._focus_level

    @property
    def focus_id(self) -> str:
        return self._focus_id

    def can_navigate_back(self) -> bool:
        return bool(self._nav_history)

    def is_animating(self) -> bool:
        return self._anim_timer.isActive()

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        self._sync_anim_timer()
        self.update()

    def set_selection(self, kind: str, item_id: str) -> None:
        self._selected = (kind, item_id)
        self.update()

    def set_replay_step(self, step: CausalStepProjection | None, *, follow_camera: bool = False) -> None:
        self._replay_step = step
        if step is not None and follow_camera and self._snapshot is not None:
            if step.task_key:
                self._glide_to_world_rect(self._task_world_rect(step.task_key), max_scale=1.18, padding=140.0)
            elif step.phase_id:
                self._glide_to_world_rect(self._phase_world_rect(step.phase_id), max_scale=1.05, padding=90.0)
        self._sync_anim_timer()
        self.update()

    def set_snapshot(self, snapshot: SpatialTaskSnapshot, *, auto_fit: bool = False) -> None:
        prev_mode = self._snapshot.mode if self._snapshot else ""
        prev_name = self._snapshot.project_name if self._snapshot else ""
        self._snapshot = snapshot
        self._layout_cache = compute_continuous_world_layout(snapshot)
        self._world_bounds = self._layout_cache["bounds"]
        self._rebuild_hitboxes()

        # Keep focus valid if focused phase/task disappeared after undo/edit
        if self._focus_level == "task" and snapshot.find_task(self._focus_id) is None:
            self._focus_level = "phase" if snapshot.active_phase_id else "overview"
            self._focus_id = snapshot.active_phase_id
            self.focus_changed.emit(self._focus_level, self._focus_id)
        elif self._focus_level == "phase" and snapshot.find_phase(self._focus_id) is None:
            self._focus_level = "overview"
            self._focus_id = ""
            self.focus_changed.emit(self._focus_level, self._focus_id)

        if auto_fit or prev_mode != snapshot.mode or prev_name != snapshot.project_name:
            self._nav_history.clear()
            self.history_changed.emit(False)
            self._user_camera_locked = False
            if snapshot.mode == "staged" and len(snapshot.phases) == 1:
                self._focus_level = "phase"
                self._focus_id = snapshot.phases[0].phase_id
            else:
                self._focus_level = "overview"
                self._focus_id = ""
            self.focus_changed.emit(self._focus_level, self._focus_id)
            self.fit_to_view(animate=False)
        self._sync_anim_timer()
        self.update()

    # -----------------------------------------------------------------------
    # Continuous Spatial Focus & Viewport History
    # -----------------------------------------------------------------------
    def _push_history(self) -> None:
        entry = _ViewportMemory(
            focus_level=self._focus_level,
            focus_id=self._focus_id,
            scale=self._scale,
            pan_x=self._pan.x(),
            pan_y=self._pan.y(),
        )
        if self._nav_history and self._nav_history[-1] == entry:
            return
        self._nav_history.append(entry)
        if len(self._nav_history) > 24:
            self._nav_history.pop(0)
        self.history_changed.emit(True)

    def navigate_back(self) -> bool:
        """Restore the exact prior spatial focus and camera viewport."""
        if not self._nav_history:
            if self._focus_level != "overview":
                self.focus_overview(record_history=False)
                return True
            return False
        prev = self._nav_history.pop()
        self.history_changed.emit(bool(self._nav_history))
        self._focus_level = prev.focus_level
        self._focus_id = prev.focus_id
        self.focus_changed.emit(self._focus_level, self._focus_id)
        if prev.focus_level == "phase" and prev.focus_id:
            self.phase_activated.emit(prev.focus_id)
        self._animate_camera_to(prev.scale, QPointF(prev.pan_x, prev.pan_y))
        return True

    def focus_overview(self, *, record_history: bool = True) -> None:
        if record_history and (self._focus_level != "overview" or self._user_camera_locked):
            self._push_history()
        self._focus_level = "overview"
        self._focus_id = ""
        self._user_camera_locked = False
        self.focus_changed.emit("overview", "")
        target_scale, target_pan = self._fit_params_for_rect(self._world_bounds, min_s=0.42, max_s=0.92)
        if self._snapshot and len(self._snapshot.phases) > 1:
            target_scale = min(target_scale, 0.70)
        self._animate_camera_to(target_scale, target_pan)

    def focus_phase(self, phase_id: str, *, record_history: bool = True) -> None:
        rect = self._phase_world_rect(phase_id)
        if rect is None:
            return
        if record_history and (self._focus_level != "phase" or self._focus_id != phase_id):
            self._push_history()
        self._focus_level = "phase"
        self._focus_id = phase_id
        self._user_camera_locked = True
        self._selected = ("nucleus", phase_id)
        self.phase_activated.emit(phase_id)
        self.focus_changed.emit("phase", phase_id)
        self.item_selected.emit("nucleus", phase_id)
        target_scale, target_pan = self._fit_params_for_rect(rect.adjusted(-70, -56, 70, 56), min_s=0.84, max_s=1.18)
        self._animate_camera_to(target_scale, target_pan)

    def focus_task(self, task_key: str, *, record_history: bool = True) -> None:
        rect = self._task_world_rect(task_key)
        if rect is None:
            return
        if record_history and (self._focus_level != "task" or self._focus_id != task_key):
            self._push_history()
        task = self._snapshot.find_task(task_key) if self._snapshot else None
        self._focus_level = "task"
        self._focus_id = task_key
        self._user_camera_locked = True
        self._selected = ("task", task_key)
        if task and task.phase_id:
            self.phase_activated.emit(task.phase_id)
        self.focus_changed.emit("task", task_key)
        self.item_selected.emit("task", task_key)
        # Zoom cleanly into L3 Organelle Internal Anatomy (>= 1.38x)
        target_scale, target_pan = self._fit_params_for_rect(rect.adjusted(-120, -76, 120, 76), min_s=1.38, max_s=1.62)
        self._animate_camera_to(target_scale, target_pan)

    def _phase_world_rect(self, phase_id: str) -> QRectF | None:
        cells = self._layout_cache.get("phase_cells") or {}
        cell = cells.get(phase_id)
        return cell["rect"] if cell else None

    def _task_world_rect(self, task_key: str) -> QRectF | None:
        cells = self._layout_cache.get("phase_cells") or {}
        for cell in cells.values():
            if task_key in cell.get("tasks", {}):
                return cell["tasks"][task_key]
        return None

    def _fit_params_for_rect(self, rect: QRectF, *, min_s: float = 0.45, max_s: float = 1.12) -> tuple[float, QPointF]:
        w = max(260.0, float(self.width()) - 48.0)
        h = max(220.0, float(self.height()) - 48.0)
        scale = min(w / max(1.0, rect.width()), h / max(1.0, rect.height()))
        scale = max(min_s, min(max_s, scale))
        pan = QPointF(-rect.center().x(), -rect.center().y())
        return scale, pan

    def _glide_to_world_rect(self, rect: QRectF | None, *, max_scale: float = 1.15, padding: float = 70.0) -> None:
        if rect is None:
            return
        scale, pan = self._fit_params_for_rect(rect.adjusted(-padding, -padding, padding, padding), min_s=0.65, max_s=max_scale)
        self._animate_camera_to(scale, pan)

    def _animate_camera_to(self, target_scale: float, target_pan: QPointF, *, animate: bool = True) -> None:
        if not animate or self._reduced_motion or not self.isVisible():
            self._cam_anim_active = False
            self._scale = target_scale
            self._pan = QPointF(target_pan)
            self._update_lod_band()
            self._sync_anim_timer()
            self.update()
            return
        self._cam_from_scale = self._scale
        self._cam_to_scale = target_scale
        self._cam_from_pan = QPointF(self._pan)
        self._cam_to_pan = QPointF(target_pan)
        self._cam_anim_start_t = time.monotonic()
        self._cam_anim_active = True
        self._sync_anim_timer()

    def zoom_by(self, factor: float, anchor_screen: QPointF | None = None) -> None:
        old_scale = self._scale
        new_scale = max(0.40, min(1.90, old_scale * factor))
        if abs(new_scale - old_scale) < 1e-4:
            return
        self._cam_anim_active = False
        self._user_camera_locked = True
        if anchor_screen is not None:
            world_before = self._screen_to_world(anchor_screen)
            self._scale = new_scale
            cx, cy = self.width() * 0.5, self.height() * 0.5
            self._pan = QPointF(
                (anchor_screen.x() - cx) / self._scale - world_before.x(),
                (anchor_screen.y() - cy) / self._scale - world_before.y(),
            )
        else:
            self._scale = new_scale
        self._update_lod_band()
        self._sync_anim_timer()
        self.update()

    def fit_to_view(self, *, animate: bool = True) -> None:
        scale, pan = self._fit_params_for_rect(self._world_bounds, min_s=0.42, max_s=1.08)
        self._animate_camera_to(scale, pan, animate=animate)

    def _update_lod_band(self) -> None:
        prev = self._lod_band
        if prev == "L1":
            if self._scale > 0.78:
                self._lod_band = "L3" if self._scale > 1.28 else "L2"
        elif prev == "L3":
            if self._scale < 1.22:
                self._lod_band = "L1" if self._scale < 0.72 else "L2"
        else:
            if self._scale < 0.72:
                self._lod_band = "L1"
            elif self._scale > 1.28:
                self._lod_band = "L3"
        self.zoom_changed.emit(self._scale, self._lod_band)

    def _sync_anim_timer(self) -> None:
        need_live = bool(
            self._snapshot is not None
            and self._snapshot.running
            and not self._reduced_motion
            and self.isVisible()
        )
        need_cam = bool(self._cam_anim_active and not self._reduced_motion and self.isVisible())
        if need_live or need_cam:
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        elif self._anim_timer.isActive():
            self._anim_timer.stop()

    def _on_anim_tick(self) -> None:
        if self._cam_anim_active:
            t = (time.monotonic() - self._cam_anim_start_t) / self._cam_anim_duration
            if t >= 1.0:
                self._scale = self._cam_to_scale
                self._pan = QPointF(self._cam_to_pan)
                self._cam_anim_active = False
            else:
                eased = 1.0 - (1.0 - t) ** 3
                self._scale = self._cam_from_scale + (self._cam_to_scale - self._cam_from_scale) * eased
                self._pan = QPointF(
                    self._cam_from_pan.x() + (self._cam_to_pan.x() - self._cam_from_pan.x()) * eased,
                    self._cam_from_pan.y() + (self._cam_to_pan.y() - self._cam_from_pan.y()) * eased,
                )
            self._update_lod_band()
        if self._snapshot is not None and self._snapshot.running and not self._reduced_motion:
            self._pulse_phase = (self._pulse_phase + 0.045) % 1.0
        self._sync_anim_timer()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_anim_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if self._anim_timer.isActive():
            self._anim_timer.stop()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # Preserve the user's continuous camera position during window resizes
        if not self._user_camera_locked and not self._dragging and self._snapshot is not None:
            self.fit_to_view(animate=False)

    def _screen_to_world(self, pt: QPointF) -> QPointF:
        cx, cy = self.width() * 0.5, self.height() * 0.5
        return QPointF((pt.x() - cx) / self._scale - self._pan.x(), (pt.y() - cy) / self._scale - self._pan.y())

    # -----------------------------------------------------------------------
    # Hitbox Construction (Matches Continuous Multi-Cell Geometry)
    # -----------------------------------------------------------------------
    def _rebuild_hitboxes(self) -> None:
        self._hitboxes.clear()
        snap = self._snapshot
        cache = self._layout_cache
        if snap is None or not cache:
            return
        if snap.mode == "outline":
            self._hitboxes = [("outline_stage", sid, rect) for sid, rect in cache["outline_cards"].items()]
            return
        if snap.mode == "blank":
            self._hitboxes = [
                ("goal", "", cache["core"]),
                ("resources", "", cache["resources"]),
                ("safety", "", cache["safety"]),
            ]
            return
        if snap.mode in {"partial", "legacy"}:
            for item, rect in cache.get("partial_anchors", ()):
                self._hitboxes.append(("partial_anchor", item.node_id, rect))
            self._hitboxes.append(("legacy_canvas", "", cache["core"]))
            self._hitboxes.append(("resources", "", cache["resources"]))
            self._hitboxes.append(("safety", "", cache["safety"]))
            return

        # Staged multicellular hitboxes (specific organelles before outer phase chambers)
        self._hitboxes.append(("goal", snap.goal_node_id, cache["goal"]))
        self._hitboxes.append(("add_phase", "", cache["add_phase"]))
        for pid, cell in cache.get("phase_cells", {}).items():
            for tkey, trect in cell["tasks"].items():
                # L3 inline SubBlueprint drill button zone inside expanded organelle
                drill_rect = QRectF(trect.right() - 106, trect.bottom() - 28, 96, 22)
                self._hitboxes.append(("task_drill", tkey, drill_rect))
                self._hitboxes.append(("task", tkey, trect))
            if cell["add_task"] is not None:
                self._hitboxes.append(("add_task", pid, cell["add_task"]))
            self._hitboxes.append(("nucleus", pid, cell["nucleus_rect"]))
            self._hitboxes.append(("phase_cell", pid, cell["rect"]))
        self._hitboxes.append(("resources", "", cache["resources"]))
        self._hitboxes.append(("safety", "", cache["safety"]))

    def _hit_test(self, screen_pos: QPointF) -> tuple[str, str] | None:
        world = self._screen_to_world(screen_pos)
        for kind, item_id, rect in self._hitboxes:
            if kind == "task_drill" and self._lod_band != "L3":
                continue
            if rect.contains(world):
                return (kind, item_id)
        return None

    # -----------------------------------------------------------------------
    # Pointer & Keyboard Continuous Spatial Navigation
    # -----------------------------------------------------------------------
    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.13 if delta > 0 else 1.0 / 1.13
        self.zoom_by(factor, event.position())
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if event.button() in (Qt.LeftButton, Qt.MiddleButton):
            hit = self._hit_test(pos) if event.button() == Qt.LeftButton else None
            if hit is not None:
                kind, item_id = hit
                if kind == "add_phase":
                    self.add_phase_requested.emit()
                elif kind == "add_task":
                    self.add_task_requested.emit(item_id)
                elif kind == "legacy_canvas":
                    self.open_canvas_requested.emit()
                elif kind == "partial_anchor":
                    self._selected = ("partial_anchor", item_id)
                    self.item_selected.emit("partial_anchor", item_id)
                elif kind == "task_drill":
                    task = self._snapshot.find_task(item_id) if self._snapshot else None
                    if task and task.child_instance_id:
                        self.subblueprint_drill_requested.emit(task.child_instance_id)
                    elif task and task.observer_id:
                        self.locate_node_requested.emit(task.observer_id)
                elif kind == "phase_cell":
                    if self._lod_band == "L1" or (self._focus_level != "phase" or self._focus_id != item_id):
                        self.focus_phase(item_id)
                    else:
                        self._selected = ("nucleus", item_id)
                        self.phase_activated.emit(item_id)
                        self.item_selected.emit("nucleus", item_id)
                elif kind == "nucleus":
                    if self._lod_band == "L1":
                        self.focus_phase(item_id)
                    else:
                        self._selected = ("nucleus", item_id)
                        self.phase_activated.emit(item_id)
                        self.item_selected.emit("nucleus", item_id)
                elif kind == "task":
                    task = self._snapshot.find_task(item_id) if self._snapshot else None
                    self._selected = ("task", item_id)
                    if task and task.phase_id:
                        self.phase_activated.emit(task.phase_id)
                    self.item_selected.emit("task", item_id)
                else:
                    self._selected = hit
                    self.item_selected.emit(kind, item_id)
                self.update()
                event.accept()
                return
            self._dragging = True
            self._drag_last_pos = pos
            self._cam_anim_active = False
            self._user_camera_locked = True
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if self._dragging:
            delta = pos - self._drag_last_pos
            self._pan += QPointF(delta.x() / self._scale, delta.y() / self._scale)
            self._drag_last_pos = pos
            self.update()
            event.accept()
            return
        hit = self._hit_test(pos)
        if hit != self._hovered:
            self._hovered = hit
            self.setCursor(Qt.PointingHandCursor if hit is not None else Qt.OpenHandCursor)
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._dragging and event.button() in (Qt.LeftButton, Qt.MiddleButton):
            self._dragging = False
            self.setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            hit = self._hit_test(event.position())
            if hit is None:
                self.focus_overview()
                event.accept()
                return
            kind, item_id = hit
            if kind == "outline_stage":
                stage = next(s for s in self._snapshot.outline_stages if s.stage_id == item_id)
                self.locate_group_requested.emit(stage.group_id)
                event.accept()
                return
            if kind in {"phase_cell", "nucleus"} and item_id:
                self.focus_phase(item_id)
                event.accept()
                return
            if kind == "task":
                if self._focus_level == "task" and self._focus_id == item_id:
                    task = self._snapshot.find_task(item_id) if self._snapshot else None
                    if task and task.child_instance_id:
                        self.subblueprint_drill_requested.emit(task.child_instance_id)
                    elif task and task.observer_id:
                        self.locate_node_requested.emit(task.observer_id)
                else:
                    self.focus_task(item_id)
                event.accept()
                return
            if kind == "partial_anchor":
                self.locate_node_requested.emit(item_id)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Escape, Qt.Key_Backspace):
            if self.navigate_back():
                event.accept()
                return
        if event.key() == Qt.Key_F:
            self.focus_overview()
            event.accept()
            return
        if event.key() in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom_by(1.15)
            event.accept()
            return
        if event.key() == Qt.Key_Minus:
            self.zoom_by(1.0 / 1.15)
            event.accept()
            return
        super().keyPressEvent(event)

    # -----------------------------------------------------------------------
    # Painting: Continuous Living-Cell Organism & Semantic Zoom LOD
    # -----------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        self._paint_backdrop(painter)
        snap = self._snapshot
        if snap is None:
            return

        painter.save()
        painter.translate(self.width() * 0.5, self.height() * 0.5)
        painter.scale(self._scale, self._scale)
        painter.translate(self._pan)

        if snap.mode == "outline":
            self._paint_outline(painter, snap)
        elif snap.mode == "blank":
            self._paint_blank_seed(painter, snap)
        elif snap.mode in {"partial", "legacy"}:
            self._paint_partial_or_legacy(painter, snap)
        else:
            self._paint_multicellular_organism(painter, snap)

        painter.restore()

    def _paint_outline(self, painter: QPainter, snap: SpatialTaskSnapshot) -> None:
        cards = self._layout_cache["outline_cards"]
        stages = {stage.stage_id: stage for stage in snap.outline_stages}
        entry = next(stage.stage_id for stage in snap.outline_stages if stage.entry)
        for stage in snap.outline_stages:
            rect = cards[stage.stage_id]
            for index, (_, _, target) in enumerate(stage.exits):
                dest = entry if target == "__loop_entry__" else target
                if dest not in cards:
                    continue
                start = QPointF(rect.right(), rect.top() + 98 + index * 22)
                end = QPointF(cards[dest].right(), cards[dest].top() + 33)
                x = rect.right() + 35 + index * 13
                reverse = stages[dest].order <= stage.order or target == "__loop_entry__"
                painter.setPen(QPen(_VIOLET, 1.6, Qt.DashLine if reverse else Qt.SolidLine))
                path = QPainterPath(start)
                path.cubicTo(QPointF(x, start.y()), QPointF(x, end.y()), end)
                painter.drawPath(path)
                painter.drawLine(end, end + QPointF(8, -4))
                painter.drawLine(end, end + QPointF(8, 4))
        align = Qt.AlignLeft | Qt.AlignVCenter
        for stage in snap.outline_stages:
            rect = cards[stage.stage_id]
            selected = self._selected == ("outline_stage", stage.stage_id)
            painter.setPen(QPen(_CYAN if selected else _MEMBRANE_BORDER, 2))
            painter.setBrush(_BG_AMBIENT)
            painter.drawRoundedRect(rect, 10, 10)
            lines = [
                (13, f"{stage.order:02d}  {stage.title}", 13, True, _TEXT_PRIMARY),
                (36, stage.goal, 10, False, _TEXT_SECONDARY),
                (62, " · ".join(filter(None, ("入口" if stage.entry else "",
                     "已填充" if stage.filled else "待填充",
                     f"持键 {', '.join(stage.hold_keys)}" if stage.hold_keys else ""))),
                 10, True, _EMERALD if stage.filled else _AMBER),
            ]
            for index, (_, label, target) in enumerate(stage.exits):
                destination = stages[target].title if target in stages else TERMINALS.get(target, target)
                lines.append((86 + index * 22, f"{label} → {destination}", 9, False, _TEXT_SECONDARY))
            for y, label, size, bold, color in lines:
                self._draw_text(painter, QRectF(rect.left() + 14, rect.top() + y, rect.width() - 28, 20),
                                label, size, bold, color, align, elide=True)

    def _paint_backdrop(self, painter: QPainter) -> None:
        rect = self.rect()
        grad = QRadialGradient(rect.center(), max(rect.width(), rect.height()) * 0.68)
        grad.setColorAt(0.0, _BG_AMBIENT)
        grad.setColorAt(1.0, _BG_BASE)
        painter.fillRect(rect, grad)

        if self._scale >= 0.62:
            step = 52.0 * self._scale
            if step >= 24.0:
                ox = (self.width() * 0.5 + self._pan.x() * self._scale) % step
                oy = (self.height() * 0.5 + self._pan.y() * self._scale) % step
                painter.setPen(QPen(QColor(120, 150, 185, 16), 1.3))
                x = ox
                while x < rect.width():
                    y = oy
                    while y < rect.height():
                        painter.drawPoint(QPointF(x, y))
                        y += step
                    x += step

    def _paint_outer_membrane(self, painter: QPainter, rect: QRectF, snap: SpatialTaskSnapshot) -> None:
        border = QColor(_MEMBRANE_BORDER)
        if snap.running:
            pulse = 0.5 + 0.5 * math.sin(self._pulse_phase * math.tau) if not self._reduced_motion else 0.72
            border = QColor(_MEMBRANE_RUNNING)
            border.setAlpha(int(145 + 75 * pulse))
        elif self._replay_step is not None:
            border = QColor(_MEMBRANE_FAILED if self._replay_step.semantic_stage == "failure" else _MEMBRANE_REPLAY)
        elif snap.battle_bound and snap.battle_run_state == "failed":
            border = QColor(_MEMBRANE_FAILED)

        halo = QColor(border)
        halo.setAlpha(24)
        painter.setPen(QPen(halo, 11.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 40.0, 40.0)

        fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill.setColorAt(0.0, QColor(17, 26, 39, 212))
        fill.setColorAt(1.0, QColor(11, 17, 26, 226))
        painter.setPen(QPen(border, 1.6))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 38.0, 38.0)

    def _paint_blank_seed(self, painter: QPainter, snap: SpatialTaskSnapshot) -> None:
        cache = self._layout_cache
        self._paint_outer_membrane(painter, cache["membrane"], snap)
        core: QRectF = cache["core"]

        selected = self._selected[0] == "goal"
        hovered = self._hovered == ("goal", "")
        stroke = _TEAL if (selected or hovered) else QColor(56, 189, 248, 125)
        glow = QRadialGradient(core.center(), 195.0)
        glow.setColorAt(0.0, QColor(45, 212, 191, 34))
        glow.setColorAt(1.0, QColor(45, 212, 191, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(core.center(), 180.0, 128.0)

        painter.setPen(QPen(stroke, 2.0 if selected else 1.4, Qt.DashLine))
        painter.setBrush(QColor(17, 27, 39, 232))
        painter.drawRoundedRect(core, 28.0, 28.0)

        self._draw_text(painter, QRectF(core.left() + 20, core.top() + 24, core.width() - 40, 26),
                        "休眠任务种子", 15, True, _TEXT_PRIMARY, Qt.AlignCenter)
        self._draw_text(painter, QRectF(core.left() + 24, core.top() + 58, core.width() - 48, 48),
                        "这是一份空白 Blueprint v2。\n在右侧输入主目标并创建第一个阶段，即可唤醒活体任务结构。",
                        10, False, _TEXT_SECONDARY, Qt.AlignCenter)
        cta = QRectF(core.center().x() - 98, core.bottom() - 46, 196, 30)
        painter.setPen(QPen(_TEAL, 1.2))
        painter.setBrush(QColor(45, 212, 191, 34))
        painter.drawRoundedRect(cta, 15.0, 15.0)
        self._draw_text(painter, cta, "设定主目标 · 唤醒细胞", 10, True, _TEAL, Qt.AlignCenter)

        self._paint_compact_pod(
            painter, cache["resources"], "基础资源就绪度",
            f"已配置 {sum(1 for r in snap.resources if r.required and r.count > 0)}/4 项底座 · "
            f"观察资产 {sum(r.count for r in snap.resources if r.kind in {'template_image', 'color_point_set'})} 项",
            _EMERALD if all(r.count > 0 for r in snap.resources if r.required) else _AMBER,
            selected=self._selected[0] == "resources",
        )
        self._paint_compact_pod(
            painter, cache["safety"], "安全边界 · 默认演练模式",
            "生成节点默认 dry_run_only=True · 绝不静默授实体输入",
            _CYAN,
            selected=self._selected[0] == "safety",
        )

    def _paint_partial_or_legacy(self, painter: QPainter, snap: SpatialTaskSnapshot) -> None:
        cache = self._layout_cache
        self._paint_outer_membrane(painter, cache["membrane"], snap)
        core: QRectF = cache["core"]
        is_partial = snap.mode == "partial"

        hovered = self._hovered == ("legacy_canvas", "")
        painter.setPen(QPen(_AMBER if hovered else QColor(251, 191, 36, 165), 1.6))
        painter.setBrush(QColor(21, 29, 41, 236))
        painter.drawRoundedRect(core, 24.0, 24.0)

        badge_text = "部分结构投影 · 原图完整保留（只读保护）" if is_partial else "自定义节点图 · 原图完整保留（只读保护）"
        self._draw_text(painter, QRectF(core.left() + 20, core.top() + 14, core.width() - 40, 18),
                        badge_text, 9, True, _AMBER, Qt.AlignCenter)
        self._draw_text(painter, QRectF(core.left() + 22, core.top() + 36, core.width() - 44, 24),
                        snap.project_name, 13, True, _TEXT_PRIMARY, Qt.AlignCenter, elide=True)
        self._draw_text(
            painter, QRectF(core.left() + 24, core.top() + 64, core.width() - 48, 42),
            f"原 Blueprint 含 {snap.node_count} 个正式节点、{snap.edge_count} 条连线与 {snap.instance_count} 个子蓝图实例。\n"
            "原图全部执行逻辑未丢失、未修改；可进入节点画布查看全图，或逐步用 H3 建立阶段结构。",
            9, False, _TEXT_SECONDARY, Qt.AlignCenter,
        )
        cta = QRectF(core.center().x() - 122, core.bottom() - 38, 244, 28)
        painter.setPen(QPen(_CYAN, 1.2))
        painter.setBrush(QColor(56, 189, 248, 34))
        painter.drawRoundedRect(cta, 14.0, 14.0)
        self._draw_text(painter, cta, f"进入节点画布查看全部 {snap.node_count} 节点 →", 9.5, True, _CYAN, Qt.AlignCenter)

        # Real recognized partial anchors (task.goal / subblueprint_instances)
        for item, rect in cache.get("partial_anchors", ()):
            sel = self._selected == ("partial_anchor", item.node_id)
            hov = self._hovered == ("partial_anchor", item.node_id)
            accent = _VIOLET if item.kind == "subblueprint" else _TEAL
            painter.setPen(QPen(accent if (sel or hov) else QColor(52, 72, 96, 175), 1.6 if sel else 1.1))
            painter.setBrush(QColor(15, 23, 34, 230))
            painter.drawRoundedRect(rect, 14.0, 14.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(QPointF(rect.left() + 14, rect.top() + 20), 3.6, 3.6)
            self._draw_text(painter, QRectF(rect.left() + 24, rect.top() + 10, rect.width() - 32, 20),
                            item.title, 9.5, True, _TEXT_PRIMARY, Qt.AlignLeft | Qt.AlignVCenter, elide=True)
            self._draw_text(painter, QRectF(rect.left() + 14, rect.top() + 34, rect.width() - 24, 34),
                            item.subtitle, 8, False, _TEXT_SECONDARY, Qt.AlignLeft | Qt.AlignTop, elide=True)

        self._paint_compact_pod(
            painter, cache["resources"], "已有资源资产",
            f"共 {sum(r.count for r in snap.resources)} 个资源 · 底座 {sum(1 for r in snap.resources if r.required and r.count > 0)}/4 就绪",
            _BLUE,
            selected=self._selected[0] == "resources",
        )
        battle_line = (
            f"Run {snap.battle_run_id} · 状态 {snap.battle_run_state or '未知'}"
            if snap.battle_bound else "尚未针对当前版本运行 · 状态未知"
        )
        self._paint_compact_pod(
            painter, cache["safety"], "运行证据与安全终态", battle_line,
            _EMERALD if snap.battle_bound else _TEXT_MUTED,
            selected=self._selected[0] == "safety",
        )

    def _paint_compact_pod(
        self, painter: QPainter, rect: QRectF, title: str, subtitle: str, accent: QColor, *, selected: bool
    ) -> None:
        border = accent if selected else QColor(50, 68, 92, 165)
        painter.setPen(QPen(border, 1.6 if selected else 1.1))
        painter.setBrush(QColor(15, 22, 32, 225))
        painter.drawRoundedRect(rect, 16.0, 16.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(rect.left() + 18, rect.top() + 24), 4.0, 4.0)
        self._draw_text(painter, QRectF(rect.left() + 30, rect.top() + 14, rect.width() - 40, 20),
                        title, 10, True, _TEXT_PRIMARY, Qt.AlignLeft | Qt.AlignVCenter)
        self._draw_text(painter, QRectF(rect.left() + 16, rect.top() + 40, rect.width() - 32, 34),
                        subtitle, 8.8, False, _TEXT_SECONDARY, Qt.AlignLeft | Qt.AlignTop)

    # -----------------------------------------------------------------------
    # Multicellular Continuous Organism Rendering (L1 / L2 / L3 Semantic Zoom)
    # -----------------------------------------------------------------------
    def _paint_multicellular_organism(self, painter: QPainter, snap: SpatialTaskSnapshot) -> None:
        cache = self._layout_cache
        self._paint_outer_membrane(painter, cache["membrane"], snap)

        # 1. Top Goal Crest + Add Phase Slot
        self._paint_goal_crest(painter, cache["goal"], snap)
        self._paint_add_phase_pill(painter, cache["add_phase"])

        # 2. Left Resource Cluster (softly dimmed when deep inside a task at L3)
        painter.save()
        if self._focus_level == "task" and self._lod_band == "L3":
            painter.setOpacity(0.38)
        self._paint_resource_pod(painter, cache["resources"], snap)
        painter.restore()

        # 3. Inter-Phase Transition Filaments (drawn across cells in world space)
        self._paint_inter_phase_bridges(painter, snap)

        # 4. All Phase Cells in Continuous World Space (Peripheral context preserved!)
        phase_cells: dict[str, dict[str, Any]] = cache.get("phase_cells", {})
        for pid, cell in phase_cells.items():
            phase = snap.find_phase(pid)
            ptasks = snap.phase_tasks(pid)
            is_focused_cell = (
                self._focus_level == "overview"
                or (self._focus_level == "phase" and self._focus_id == pid)
                or (self._focus_level == "task" and any(t.key == self._focus_id for t in ptasks))
                or (self._replay_step is not None and self._replay_step.phase_id == pid)
            )
            painter.save()
            if not is_focused_cell and len(phase_cells) > 1:
                painter.setOpacity(0.36)
            self._paint_phase_cell_chamber(painter, pid, phase, ptasks, cell, snap, focused=is_focused_cell)
            painter.restore()

        # 5. Bottom Safety & L3 Causal Receipt Membrane Floor
        painter.save()
        if self._focus_level == "task" and self._lod_band == "L3" and (
            self._replay_step is None or self._replay_step.highlight_path != "safety"
        ):
            painter.setOpacity(0.45)
        self._paint_safety_floor(painter, cache["safety"], snap)
        painter.restore()

    def _paint_inter_phase_bridges(self, painter: QPainter, snap: SpatialTaskSnapshot) -> None:
        phase_cells: dict[str, dict[str, Any]] = self._layout_cache.get("phase_cells", {})
        if len(phase_cells) < 2:
            return
        replay = self._replay_step
        for task in snap.all_tasks:
            if not task.target_phase_id or task.target_phase_id not in phase_cells:
                continue
            src_cell = phase_cells.get(task.phase_id)
            dst_cell = phase_cells.get(task.target_phase_id)
            if not src_cell or not dst_cell:
                continue
            src_rect: QRectF = src_cell["tasks"].get(task.key, src_cell["rect"])
            dst_rect: QRectF = dst_cell["rect"]

            p0 = QPointF(src_rect.right(), src_rect.center().y())
            p3 = QPointF(dst_rect.left(), dst_rect.center().y() - 36.0)
            dx = max(70.0, abs(p3.x() - p0.x()) * 0.52)
            path = QPainterPath(p0)
            path.cubicTo(QPointF(p0.x() + dx, p0.y() - 32.0), QPointF(p3.x() - dx, p3.y() - 32.0), p3)

            is_replay_hit = bool(
                replay is not None
                and replay.highlight_path == "transition"
                and (replay.task_key == task.key or replay.phase_id == task.target_phase_id)
            )
            is_sel = self._selected == ("task", task.key)
            color = QColor(_VIOLET)
            color.setAlpha(240 if (is_replay_hit or is_sel) else 135)
            painter.setPen(QPen(color, 2.8 if is_replay_hit else (2.0 if is_sel else 1.6),
                                Qt.SolidLine if is_replay_hit else Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

            # Bridge label at apex
            mid = path.pointAtPercent(0.5)
            tag_r = QRectF(mid.x() - 62, mid.y() - 12, 124, 22)
            painter.setPen(QPen(color, 1.0))
            painter.setBrush(QColor(18, 22, 36, 232))
            painter.drawRoundedRect(tag_r, 11.0, 11.0)
            self._draw_text(painter, tag_r, f"→ {task.target_phase_title}", 8.2, True, color, Qt.AlignCenter, elide=True)

    def _paint_phase_cell_chamber(
        self,
        painter: QPainter,
        pid: str,
        phase: PhaseOrganelle | None,
        ptasks: tuple[TaskOrganelle, ...],
        cell: dict[str, Any],
        snap: SpatialTaskSnapshot,
        *,
        focused: bool,
    ) -> None:
        rect: QRectF = cell["rect"]
        nc: QPointF = cell["nucleus_center"]
        nr: float = cell["nucleus_r"]
        replay = self._replay_step
        replay_in_phase = bool(replay is not None and replay.phase_id == pid)
        hovered_cell = self._hovered == ("phase_cell", pid)

        # Inner Phase Cell Membrane
        cell_border = _TEAL if (phase and phase.active_now) else (
            _CYAN if (replay_in_phase or focused or hovered_cell) else QColor(50, 74, 104, 155)
        )
        painter.setPen(QPen(cell_border, 2.0 if (replay_in_phase or (phase and phase.active_now)) else 1.3))
        cell_fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
        cell_fill.setColorAt(0.0, QColor(20, 32, 48, 195))
        cell_fill.setColorAt(1.0, QColor(13, 21, 33, 205))
        painter.setBrush(cell_fill)
        painter.drawRoundedRect(rect, 30.0, 30.0)

        # Phase Cell Top Crest Label
        title = phase.title if phase else "未命名阶段"
        header_badge = f"阶段细胞 · {title}"
        if phase and phase.battle_switches:
            header_badge += f" · 切入 {phase.battle_switches} 次"
        self._draw_text(
            painter, QRectF(rect.left() + 24, rect.top() + 14, rect.width() - 48, 20),
            header_badge, 9.5, True, _CYAN if focused else _TEXT_SECONDARY, Qt.AlignLeft | Qt.AlignVCenter, elide=True,
        )

        # L1 MACRO VIEW: Clean Living Cell Silhouette (no technical clutter!)
        if self._lod_band == "L1":
            self._paint_nucleus_core(painter, nc, nr * 0.92, phase, snap, replay_in_phase=replay_in_phase, macro=True)
            for t in ptasks:
                trect = cell["tasks"][t.key]
                bud = QRectF(trect.left(), trect.center().y() - 26.0, trect.width() - 16.0, 52.0)
                self._paint_l1_organelle_bud(painter, nc, nr * 0.92, bud, t, replay=replay)
            return

        # L2 / L3 INTERIOR VIEW: Neural Pathways + Full Nucleus + Organelles
        for t in ptasks:
            trect = cell["tasks"][t.key]
            self._paint_intra_cell_pathways(painter, nc, nr, trect, t, snap, replay=replay)

        # Dim Nucleus slightly when focused deep inside a specific Task Organelle at L3
        painter.save()
        if self._focus_level == "task" and self._lod_band == "L3" and not (
            replay is not None and replay.semantic_stage in {"default", "resume"}
        ):
            painter.setOpacity(0.42)
        self._paint_nucleus_core(painter, nc, nr, phase, snap, replay_in_phase=replay_in_phase, macro=False)
        painter.restore()

        for t in ptasks:
            trect = cell["tasks"][t.key]
            is_deep_focus = self._lod_band == "L3" and (
                self._focus_id == t.key or self._selected == ("task", t.key)
            )
            painter.save()
            if self._focus_level == "task" and self._lod_band == "L3" and self._focus_id != t.key:
                painter.setOpacity(0.36)
            if is_deep_focus:
                self._paint_l3_organelle_anatomy(painter, trect, t, snap, replay=replay)
            else:
                self._paint_l2_organelle(painter, trect, t, snap, replay=replay)
            painter.restore()

        add_rect = cell.get("add_task")
        if add_rect is not None:
            painter.save()
            if self._focus_level == "task" and self._lod_band == "L3":
                painter.setOpacity(0.32)
            self._paint_add_task_slot(painter, add_rect, pid)
            painter.restore()

    def _paint_l1_organelle_bud(
        self,
        painter: QPainter,
        nc: QPointF,
        nr: float,
        bud: QRectF,
        task: TaskOrganelle,
        *,
        replay: CausalStepProjection | None,
    ) -> None:
        is_replay = bool(replay is not None and replay.task_key == task.key)
        accent = _TEAL if (is_replay or task.active_now) else (_CYAN if task.kind == "watched" else _BLUE)
        if not task.enabled:
            accent = _SLATE

        # Short organic stem from nucleus to bud
        p0 = QPointF(nc.x() + nr, nc.y())
        p3 = QPointF(bud.left(), bud.center().y())
        mx = (p0.x() + p3.x()) * 0.5
        path = QPainterPath(p0)
        path.cubicTo(QPointF(mx, p0.y()), QPointF(mx, p3.y()), p3)
        c_line = QColor(accent)
        c_line.setAlpha(210 if is_replay else 115)
        painter.setPen(QPen(c_line, 2.2 if is_replay else 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        painter.setPen(QPen(accent, 1.8 if is_replay else 1.2))
        painter.setBrush(QColor(17, 27, 40, 232))
        painter.drawRoundedRect(bud, 20.0, 20.0)

        painter.setPen(Qt.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(bud.left() + 18, bud.center().y()), 5.0, 5.0)
        self._draw_text(painter, QRectF(bud.left() + 30, bud.top() + 8, bud.width() - 96, 20),
                        task.name, 11, True, _TEXT_PRIMARY, Qt.AlignLeft | Qt.AlignVCenter, elide=True)
        self._draw_text(painter, QRectF(bud.left() + 30, bud.top() + 28, bud.width() - 96, 18),
                        f"→ {task.child_label}", 9, False, _VIOLET, Qt.AlignLeft | Qt.AlignVCenter, elide=True)
        if task.battle and task.battle.get("accepted") is not None:
            badge = QRectF(bud.right() - 56, bud.center().y() - 12, 44, 24)
            painter.setPen(QPen(_TEAL, 1.0))
            painter.setBrush(QColor(45, 212, 191, 32))
            painter.drawRoundedRect(badge, 12.0, 12.0)
            self._draw_text(painter, badge, f"×{task.battle['accepted']}", 10, True, _TEAL, Qt.AlignCenter)

    def _paint_intra_cell_pathways(
        self,
        painter: QPainter,
        nc: QPointF,
        nr: float,
        rect: QRectF,
        task: TaskOrganelle,
        snap: SpatialTaskSnapshot,
        *,
        replay: CausalStepProjection | None,
    ) -> None:
        start = QPointF(nc.x() + nr - 3.0, nc.y())
        end = QPointF(rect.left(), rect.center().y() - 10.0)
        mid_x = (start.x() + end.x()) * 0.5
        handoff_path = QPainterPath(start)
        handoff_path.cubicTo(QPointF(mid_x, start.y()), QPointF(mid_x, end.y()), end)

        replay_handoff = bool(
            replay is not None
            and replay.task_key == task.key
            and replay.highlight_path == "handoff"
        )
        replay_resume = bool(
            replay is not None
            and replay.task_key == task.key
            and replay.highlight_path == "resume"
        )
        is_sel = self._selected == ("task", task.key)
        triggered = bool(task.battle and (task.battle.get("accepted") or 0) > 0)

        if not task.enabled:
            color, width = QColor(_SLATE), 1.2
            color.setAlpha(95)
        elif replay_handoff or task.active_now:
            color = QColor(_TEAL if (replay and replay.semantic_stage == "release") else _CYAN)
            color.setAlpha(245)
            width = 3.0
        elif is_sel:
            color, width = QColor(_CYAN), 2.3
            color.setAlpha(220)
        elif triggered:
            color, width = QColor(_TEAL), 1.9
            color.setAlpha(175)
        else:
            color, width = QColor(_CYAN), 1.4
            color.setAlpha(95)

        painter.setPen(QPen(color, width))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(handoff_path)

        # Live directional pulse ONLY while actively running & not Reduced Motion
        if task.active_now and snap.running and not self._reduced_motion:
            pt = handoff_path.pointAtPercent(self._pulse_phase)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(45, 212, 191, 235))
            painter.drawEllipse(pt, 4.5, 4.5)

        # Release-confirmed static pill on the handoff pathway during replay
        if replay_handoff and replay is not None and replay.semantic_stage == "release":
            mid = handoff_path.pointAtPercent(0.52)
            tag = QRectF(mid.x() - 48, mid.y() - 11, 96, 20)
            c_rel = _TEAL if replay.release_confirmed is True else _AMBER
            painter.setPen(QPen(c_rel, 1.1))
            painter.setBrush(QColor(12, 24, 34, 240))
            painter.drawRoundedRect(tag, 10.0, 10.0)
            self._draw_text(
                painter, tag,
                "已确认释放" if replay.release_confirmed is True else "释放待确认",
                8, True, c_rel, Qt.AlignCenter,
            )

        # Return pathway back to Nucleus (for non-phase-switching watched tasks)
        if task.kind == "watched" and task.enabled and not task.target_phase_id:
            ret_start = QPointF(rect.left(), rect.center().y() + 14.0)
            ret_end = QPointF(nc.x() + nr * 0.72, nc.y() + nr * 0.68)
            ret_path = QPainterPath(ret_start)
            ret_path.cubicTo(
                QPointF(mid_x + 12.0, ret_start.y() + 18.0),
                QPointF(mid_x - 12.0, ret_end.y() + 16.0),
                ret_end,
            )
            resumed = bool(task.battle and (task.battle.get("resumed") or 0) > 0)
            c_ret = QColor(_EMERALD)
            c_ret.setAlpha(245 if replay_resume else (175 if (resumed or is_sel) else 80))
            painter.setPen(QPen(c_ret, 2.8 if replay_resume else 1.4, Qt.SolidLine if replay_resume else Qt.DashLine))
            painter.drawPath(ret_path)
            if replay_resume:
                mid = ret_path.pointAtPercent(0.5)
                tag = QRectF(mid.x() - 42, mid.y() - 10, 84, 20)
                painter.setPen(QPen(_EMERALD, 1.1))
                painter.setBrush(QColor(12, 28, 26, 240))
                painter.drawRoundedRect(tag, 10.0, 10.0)
                self._draw_text(painter, tag, "获准恢复", 8, True, _EMERALD, Qt.AlignCenter)

    def _paint_nucleus_core(
        self,
        painter: QPainter,
        center: QPointF,
        r: float,
        phase: PhaseOrganelle | None,
        snap: SpatialTaskSnapshot,
        *,
        replay_in_phase: bool,
        macro: bool,
    ) -> None:
        pid = phase.phase_id if phase else ""
        selected = self._selected == ("nucleus", pid)
        hovered = self._hovered == ("nucleus", pid)
        replay = self._replay_step
        replay_active_default = bool(
            replay_in_phase and replay is not None and replay.semantic_stage in {"start", "phase", "default", "resume"}
        )
        is_live = bool((phase and phase.active_now) or replay_active_default)

        base_c = _TEAL if is_live else (_CYAN if (phase and phase.is_supported_default) else _AMBER)
        halo_r = r + 32.0
        halo = QRadialGradient(center, halo_r)
        c0 = QColor(base_c)
        c0.setAlpha(74 if (is_live or selected) else 34)
        c1 = QColor(base_c)
        c1.setAlpha(0)
        halo.setColorAt(0.35, c0)
        halo.setColorAt(1.0, c1)
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, halo_r, halo_r)

        ring_pen = QPen(base_c if (selected or hovered or is_live) else QColor(56, 189, 248, 130),
                        2.5 if (selected or is_live) else 1.5)
        core_grad = QRadialGradient(QPointF(center.x() - r * 0.25, center.y() - r * 0.3), r * 1.3)
        core_grad.setColorAt(0.0, QColor(24, 42, 62, 246))
        core_grad.setColorAt(1.0, QColor(13, 21, 32, 248))
        painter.setPen(ring_pen)
        painter.setBrush(core_grad)
        painter.drawEllipse(center, r, r)

        painter.setPen(QPen(QColor(148, 163, 184, 52), 1.0, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(center, r - 12.0, r - 12.0)

        if phase is None:
            self._draw_text(painter, QRectF(center.x() - 78, center.y() - 26, 156, 22),
                            "等待建立阶段", 11, True, _TEXT_PRIMARY, Qt.AlignCenter)
            self._draw_text(painter, QRectF(center.x() - 78, center.y() + 2, 156, 32),
                            "点击「+ 新建阶段」\n设定常态默认行为", 8.8, False, _TEXT_SECONDARY, Qt.AlignCenter)
            return

        if phase.direction in _DIRECTION_VECTORS:
            vx, vy = _DIRECTION_VECTORS[phase.direction]
            origin = QPointF(center.x(), center.y() - r * 0.50)
            tip = QPointF(origin.x() + vx * 16.0, origin.y() + vy * 16.0)
            painter.setPen(QPen(_TEAL, 2.3, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(origin, tip)
            painter.setPen(Qt.NoPen)
            painter.setBrush(_TEAL)
            painter.drawEllipse(tip, 3.3, 3.3)

        self._draw_text(painter, QRectF(center.x() - 78, center.y() - 28, 156, 16),
                        "默认行为 · 细胞核" if not macro else "阶段核心", 8, True, _TEXT_MUTED, Qt.AlignCenter)
        self._draw_text(painter, QRectF(center.x() - 82, center.y() - 10, 164, 24),
                        phase.title, 12, True, _TEXT_PRIMARY, Qt.AlignCenter, elide=True)

        if phase.is_supported_default:
            sec = f"{phase.hold_ms / 1000.0:.1f}s" if phase.hold_ms >= 1000 else f"{phase.hold_ms}ms"
            self._draw_text(painter, QRectF(center.x() - 82, center.y() + 15, 164, 18),
                            f"向「{phase.direction or '方向'}」 · {sec}", 9, False, _CYAN, Qt.AlignCenter, elide=True)
            if not macro:
                safety_text = "实机已开" if (phase.allow_real_input and not phase.dry_run_only) else "演练安全模式"
                safety_color = _EMERALD if (phase.allow_real_input and not phase.dry_run_only) else _AMBER
                pill = QRectF(center.x() - 48, center.y() + 40, 96, 20)
                painter.setPen(QPen(safety_color, 1.0))
                bg = QColor(safety_color)
                bg.setAlpha(28)
                painter.setBrush(bg)
                painter.drawRoundedRect(pill, 10.0, 10.0)
                self._draw_text(painter, pill, safety_text, 8, True, safety_color, Qt.AlignCenter)
        else:
            self._draw_text(painter, QRectF(center.x() - 80, center.y() + 16, 160, 32),
                            "自定义阶段流程\n（请在画布编辑）", 8.8, False, _AMBER, Qt.AlignCenter)

    def _paint_l2_organelle(
        self,
        painter: QPainter,
        rect: QRectF,
        task: TaskOrganelle,
        snap: SpatialTaskSnapshot,
        *,
        replay: CausalStepProjection | None,
    ) -> None:
        selected = self._selected == ("task", task.key)
        hovered = self._hovered == ("task", task.key)
        is_replay = bool(replay is not None and replay.task_key == task.key)
        accent = _SLATE if not task.enabled else (_TEAL if (task.active_now or is_replay) else (_CYAN if task.kind == "watched" else _BLUE))
        if is_replay and replay is not None:
            if replay.semantic_stage == "failure" or replay.effect_state == "REJECTED":
                accent = _CORAL
            elif replay.semantic_stage == "skill":
                accent = _VIOLET
            elif replay.semantic_stage == "resume" or replay.effect_state == "VERIFIED":
                accent = _EMERALD
            elif replay.effect_state == "UNVERIFIED":
                accent = _AMBER
        elif task.battle and "FAILED" in str(task.battle.get("effect", "")):
            accent = _CORAL

        border = accent if (selected or hovered or task.active_now or is_replay) else QColor(44, 62, 86, 185)
        painter.setPen(QPen(border, 2.2 if (selected or task.active_now or is_replay) else 1.2))
        fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill.setColorAt(0.0, QColor(21, 33, 49, 240) if (selected or is_replay) else QColor(15, 23, 34, 230))
        fill.setColorAt(1.0, QColor(14, 21, 31, 244))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 18.0, 18.0)

        bar = QRectF(rect.left() + 4, rect.top() + 14, 4.0, rect.height() - 28)
        painter.setPen(Qt.NoPen)
        painter.setBrush(accent)
        painter.drawRoundedRect(bar, 2.0, 2.0)

        self._draw_text(painter, QRectF(rect.left() + 16, rect.top() + 10, rect.width() - 104, 22),
                        task.name, 11, True, _TEXT_PRIMARY if task.enabled else _TEXT_MUTED,
                        Qt.AlignLeft | Qt.AlignVCenter, elide=True)

        pill_text = f"P{task.priority}" if task.kind == "watched" else "顺序"
        pill_color = _BLUE
        if is_replay and replay is not None:
            pill_text = replay.label[:8]
            pill_color = accent
        elif task.battle and task.battle.get("accepted") is not None:
            pill_text = f"交接 ×{task.battle['accepted']}"
            pill_color = _TEAL
        elif not task.enabled:
            pill_text = "已停用"
            pill_color = _SLATE
        pill_r = QRectF(rect.right() - 86, rect.top() + 10, 74, 21)
        painter.setPen(QPen(pill_color, 1.0))
        pbg = QColor(pill_color)
        pbg.setAlpha(30)
        painter.setBrush(pbg)
        painter.drawRoundedRect(pill_r, 10.5, 10.5)
        self._draw_text(painter, pill_r, pill_text, 8, True, pill_color, Qt.AlignCenter, elide=True)

        if task.kind == "watched":
            timing = f"{task.observer_kind} · {task.interval_ms}ms · 连击×{task.stable_hits} · 冷却{task.cooldown_ms/1000.0:.1f}s"
        else:
            timing = f"{task.observer_kind} · 流程到达时求值"
        self._draw_text(painter, QRectF(rect.left() + 16, rect.top() + 38, rect.width() - 28, 18),
                        timing, 8.5, False, _TEXT_SECONDARY, Qt.AlignLeft | Qt.AlignVCenter, elide=True)

        dest = f"→ {task.target_phase_title}" if task.target_phase_title else "← 恢复默认"
        action_line = f"技能: {task.child_label}   {dest}"
        self._draw_text(painter, QRectF(rect.left() + 16, rect.top() + 62, rect.width() - 28, 18),
                        action_line, 9, True, _VIOLET if task.child_instance_id else _TEXT_SECONDARY,
                        Qt.AlignLeft | Qt.AlignVCenter, elide=True)

        if task.battle:
            b = task.battle
            b_line = f"释放 {b['released']} · 返回 {b['returned']} · 恢复 {b['resumed']}"
            b_color = _EMERALD
            if b["effect"]:
                b_line += f" · {b['effect']}"
                if "FAILED" in b["effect"] or "REJECTED" in b["effect"]:
                    b_color = _CORAL
                elif "UNVERIFIED" in b["effect"]:
                    b_color = _AMBER
            self._draw_text(painter, QRectF(rect.left() + 16, rect.top() + 90, rect.width() - 28, 18),
                            b_line, 8.2, False, b_color, Qt.AlignLeft | Qt.AlignVCenter, elide=True)
        else:
            self._draw_text(painter, QRectF(rect.left() + 16, rect.top() + 90, rect.width() - 28, 18),
                            "双击深入器官内部剖析 · 单击右侧编辑", 8, False, _TEXT_MUTED,
                            Qt.AlignLeft | Qt.AlignVCenter, elide=True)

    def _paint_l3_organelle_anatomy(
        self,
        painter: QPainter,
        rect: QRectF,
        task: TaskOrganelle,
        snap: SpatialTaskSnapshot,
        *,
        replay: CausalStepProjection | None,
    ) -> None:
        """L3 Semantic Zoom: expand organelle membrane into 4-stage internal causal anatomy."""
        is_replay = bool(replay is not None and replay.task_key == task.key)
        accent = _TEAL if (is_replay or task.active_now) else _CYAN
        painter.setPen(QPen(accent, 2.2))
        fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill.setColorAt(0.0, QColor(18, 30, 46, 248))
        fill.setColorAt(1.0, QColor(11, 18, 29, 250))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 16.0, 16.0)

        # Header
        self._draw_text(painter, QRectF(rect.left() + 12, rect.top() + 6, rect.width() - 110, 18),
                        f"L3 器官剖析 · {task.name}", 8.8, True, _TEXT_PRIMARY,
                        Qt.AlignLeft | Qt.AlignVCenter, elide=True)
        self._draw_text(painter, QRectF(rect.right() - 96, rect.top() + 6, 86, 18),
                        f"P{task.priority} · {task.interval_ms}ms", 7.6, True, _BLUE,
                        Qt.AlignRight | Qt.AlignVCenter, elide=True)

        # 4 Internal Micro-Chambers side-by-side:
        # 1. Observer -> 2. Handoff -> 3. Skill -> 4. Check & Exit
        stages = [
            ("① 感知", task.observer_kind, task.observer_resource_summary, _BLUE,
             is_replay and replay is not None and replay.semantic_stage == "watch"),
            ("② 交接", "安全让出", f"连击×{task.stable_hits} · 冷却{task.cooldown_ms/1000.0:.1f}s", _TEAL,
             is_replay and replay is not None and replay.semantic_stage == "release"),
            ("③ 技能", task.child_label, "正式子蓝图" if task.child_instance_id else "画布节点", _VIOLET,
             is_replay and replay is not None and replay.semantic_stage == "skill"),
            ("④ 验证/去向",
             f"→ {task.target_phase_title}" if task.target_phase_title else "← 恢复默认",
             task.check_label or f"失败→{task.failure_exit_label}", _EMERALD,
             is_replay and replay is not None and replay.semantic_stage in {"effect", "resume", "phase"}),
        ]
        pad_x = 10.0
        gap = 6.0
        cw = (rect.width() - pad_x * 2 - gap * 3) / 4.0
        cy = rect.top() + 28.0
        ch = 62.0
        for idx, (st_title, st_main, st_sub, st_col, lit) in enumerate(stages):
            sr = QRectF(rect.left() + pad_x + idx * (cw + gap), cy, cw, ch)
            painter.setPen(QPen(st_col if lit else QColor(st_col.red(), st_col.green(), st_col.blue(), 115),
                                1.7 if lit else 1.0))
            bg = QColor(st_col)
            bg.setAlpha(42 if lit else 16)
            painter.setBrush(bg)
            painter.drawRoundedRect(sr, 8.0, 8.0)
            self._draw_text(painter, QRectF(sr.left() + 5, sr.top() + 4, sr.width() - 10, 14),
                            st_title, 7.2, True, st_col, Qt.AlignLeft | Qt.AlignVCenter, elide=True)
            self._draw_text(painter, QRectF(sr.left() + 5, sr.top() + 20, sr.width() - 10, 16),
                            st_main, 7.6, True, _TEXT_PRIMARY, Qt.AlignLeft | Qt.AlignVCenter, elide=True)
            self._draw_text(painter, QRectF(sr.left() + 5, sr.top() + 38, sr.width() - 10, 18),
                            st_sub, 6.8, False, _TEXT_SECONDARY, Qt.AlignLeft | Qt.AlignVCenter, elide=True)

        # Bottom inline provenance + direct drilldown pill
        footer_left = f"obs:{task.observer_id[:14]} · inst:{task.child_instance_id[:14] or '-'}"
        if task.battle and task.battle.get("effect"):
            footer_left = f"最近效果: {task.battle['effect']} · 交接 {task.battle.get('accepted', 0)}"
        self._draw_text(painter, QRectF(rect.left() + 12, rect.bottom() - 25, rect.width() - 124, 18),
                        footer_left, 7.2, False, _TEXT_MUTED, Qt.AlignLeft | Qt.AlignVCenter, elide=True)

        drill_r = QRectF(rect.right() - 106, rect.bottom() - 28, 96, 22)
        hov = self._hovered == ("task_drill", task.key)
        painter.setPen(QPen(_VIOLET if task.child_instance_id else _CYAN, 1.2 if hov else 1.0))
        painter.setBrush(QColor(167, 139, 250, 48 if hov else 26))
        painter.drawRoundedRect(drill_r, 11.0, 11.0)
        self._draw_text(
            painter, drill_r,
            "进入子蓝图 →" if task.child_instance_id else "定位节点 →",
            7.6, True, _TEXT_PRIMARY, Qt.AlignCenter,
        )

    def _paint_goal_crest(self, painter: QPainter, rect: QRectF, snap: SpatialTaskSnapshot) -> None:
        selected = self._selected[0] == "goal"
        hovered = self._hovered is not None and self._hovered[0] == "goal"
        border = _TEAL if (selected or hovered) else QColor(56, 189, 248, 125)
        painter.setPen(QPen(border, 1.8 if selected else 1.2))
        painter.setBrush(QColor(16, 25, 37, 236))
        painter.drawRoundedRect(rect, 18.0, 18.0)

        painter.setPen(Qt.NoPen)
        painter.setBrush(_TEAL if snap.goal_name else _AMBER)
        painter.drawEllipse(QPointF(rect.left() + 18, rect.center().y()), 5.0, 5.0)
        self._draw_text(painter, QRectF(rect.left() + 32, rect.top() + 8, rect.width() - 42, 16),
                        f"主目标 · {len(snap.phases)} 阶段 · {len(snap.all_tasks)} 条件任务",
                        8, True, _TEXT_MUTED, Qt.AlignLeft | Qt.AlignVCenter, elide=True)
        title = snap.goal_name or "未命名主目标（点击设置）"
        self._draw_text(painter, QRectF(rect.left() + 32, rect.top() + 26, rect.width() - 42, 24),
                        title, 11.5, True, _TEXT_PRIMARY, Qt.AlignLeft | Qt.AlignVCenter, elide=True)

    def _paint_add_phase_pill(self, painter: QPainter, rect: QRectF) -> None:
        hovered = self._hovered == ("add_phase", "")
        painter.setPen(QPen(_TEAL if hovered else QColor(71, 85, 105, 180), 1.2, Qt.DashLine))
        painter.setBrush(QColor(20, 32, 46, 180 if hovered else 115))
        painter.drawRoundedRect(rect, 16.0, 16.0)
        self._draw_text(painter, rect, "+ 生长新阶段", 9.5, True,
                        _TEAL if hovered else _TEXT_SECONDARY, Qt.AlignCenter)

    def _paint_add_task_slot(self, painter: QPainter, rect: QRectF, phase_id: str) -> None:
        hovered = self._hovered == ("add_task", phase_id)
        painter.setPen(QPen(_TEAL if hovered else QColor(71, 85, 105, 175), 1.4, Qt.DashLine))
        painter.setBrush(QColor(20, 32, 46, 175 if hovered else 95))
        painter.drawRoundedRect(rect, 16.0, 16.0)
        self._draw_text(painter, rect, "+ 生长新条件任务（Watcher → 子蓝图）", 9.5, True,
                        _TEAL if hovered else _TEXT_SECONDARY, Qt.AlignCenter)

    def _paint_resource_pod(self, painter: QPainter, rect: QRectF, snap: SpatialTaskSnapshot) -> None:
        selected = self._selected[0] == "resources"
        hovered = self._hovered is not None and self._hovered[0] == "resources"
        border = _BLUE if (selected or hovered) else QColor(44, 62, 86, 165)
        painter.setPen(QPen(border, 1.8 if selected else 1.1))
        painter.setBrush(QColor(14, 21, 31, 224))
        painter.drawRoundedRect(rect, 18.0, 18.0)

        self._draw_text(painter, QRectF(rect.left() + 14, rect.top() + 12, rect.width() - 28, 18),
                        "资源与感知底座", 9.5, True, _TEXT_PRIMARY, Qt.AlignLeft | Qt.AlignVCenter)
        y = rect.top() + 40.0
        for item in snap.resources:
            dot_c = _EMERALD if item.count > 0 else (_AMBER if item.required else _SLATE)
            painter.setPen(Qt.NoPen)
            painter.setBrush(dot_c)
            painter.drawEllipse(QPointF(rect.left() + 18, y + 9), 3.4, 3.4)
            self._draw_text(painter, QRectF(rect.left() + 28, y, rect.width() - 62, 18),
                            item.label, 8.5, False, _TEXT_SECONDARY, Qt.AlignLeft | Qt.AlignVCenter)
            self._draw_text(painter, QRectF(rect.right() - 38, y, 26, 18),
                            str(item.count), 8.5, True, dot_c, Qt.AlignRight | Qt.AlignVCenter)
            y += 24.0

    def _paint_safety_floor(self, painter: QPainter, rect: QRectF, snap: SpatialTaskSnapshot) -> None:
        selected = self._selected[0] == "safety"
        hovered = self._hovered is not None and self._hovered[0] == "safety"
        replay = self._replay_step
        replay_safety = bool(replay is not None and replay.highlight_path == "safety")

        if replay_safety and replay is not None:
            accent = _CORAL if replay.semantic_stage == "failure" else _AMBER
        elif snap.battle_bound and snap.battle_run_state == "failed":
            accent = _CORAL
        elif snap.running:
            accent = _TEAL
        elif snap.battle_bound and snap.battle_effect_state == "UNVERIFIED":
            accent = _AMBER
        else:
            accent = _EMERALD

        border = accent if (selected or hovered or snap.running or replay_safety) else QColor(44, 62, 86, 165)
        painter.setPen(QPen(border, 2.0 if (selected or replay_safety) else 1.1))
        painter.setBrush(QColor(13, 20, 30, 234))
        painter.drawRoundedRect(rect, 16.0, 16.0)

        painter.setPen(Qt.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(rect.left() + 20, rect.center().y()), 5.0, 5.0)

        if snap.running:
            left_text = f"实时运行中 · Run {snap.live_run_id or '-'} · 当前节点 {snap.live_node_id or '-'}"
            right_text = "异常、预算或用户停止均自动释放输入并生成回执"
        elif replay is not None:
            prefix = f"历史回放 [{replay.index + 1}/{len(snap.causal_steps)}] · {replay.label}"
            if replay.release_confirmed is True:
                prefix += " · 输入释放已确认"
            if replay.effect_state:
                prefix += f" · 效果 {replay.effect_state}"
            left_text = prefix
            right_text = replay.detail or f"Run {snap.battle_run_id} · 证据指针 {replay.evidence_ref or '-'}"
        elif snap.battle_bound:
            rel_txt = "输入已释放" if snap.battle_input_release is True else (
                "释放未确认" if snap.battle_input_release is False else "释放未知"
            )
            eff_txt = snap.battle_effect_state or "UNVERIFIED"
            mode_tag = "历史归档" if snap.battle_historical_override else "本版本真实战报"
            left_text = (
                f"{mode_tag} · Run {snap.battle_run_id} · 终态 {snap.battle_run_state or '未知'} · "
                f"{rel_txt} · 效果 {eff_txt} · 交接 {snap.battle_total_handoffs}"
            )
            right_text = snap.battle_provenance_warning or snap.battle_error or "使用下方因果回放条逐事件步进查看"
        else:
            left_text = "安全终态保障：异常、预算结束或用户停止自动释放全部输入并生成回执"
            right_text = "尚未针对当前版本运行 · 状态未知（可运行或载入历史战报回放）"

        self._draw_text(painter, QRectF(rect.left() + 34, rect.top() + 10, rect.width() - 50, 20),
                        left_text, 9.5, True, _TEXT_PRIMARY, Qt.AlignLeft | Qt.AlignVCenter, elide=True)
        self._draw_text(painter, QRectF(rect.left() + 34, rect.top() + 34, rect.width() - 50, 18),
                        right_text, 8.4, False, _AMBER if snap.battle_provenance_warning else _TEXT_SECONDARY,
                        Qt.AlignLeft | Qt.AlignVCenter, elide=True)

    def _draw_text(
        self,
        painter: QPainter,
        rect: QRectF,
        text: str,
        size_pt: float,
        bold: bool,
        color: QColor,
        alignment: Qt.AlignmentFlag,
        *,
        elide: bool = False,
    ) -> None:
        font = QFont(self.font())
        font.setPointSizeF(size_pt)
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(color)
        rendered = text
        if elide and rect.width() > 20.0:
            rendered = QFontMetricsF(font).elidedText(text, Qt.ElideRight, rect.width())
        painter.drawText(rect, int(alignment) | int(Qt.TextWordWrap if not elide else 0), rendered)


# ---------------------------------------------------------------------------
# Full Task Spatial Workspace (Breadcrumb HUD + Canvas + Replay Bar + Inspector)
# ---------------------------------------------------------------------------
class TaskSpatialWorkspace(QWidget):
    """Full-bleed Continuous Living-Cell Spatial Task Workspace in FinalWorkbenchShell."""

    switch_to_canvas_requested = Signal()
    locate_node_requested = Signal(str)
    locate_group_requested = Signal(str)
    open_subblueprint_requested = Signal(str)
    open_panel_requested = Signal(str)
    create_subblueprint_requested = Signal()
    reduced_motion_toggled = Signal(bool)
    stage_review_requested = Signal(str)
    stage_replay_requested = Signal()
    stage_ai_requested = Signal(dict)

    def __init__(
        self,
        *,
        commit_callback: Callable[[Any], Any],
        ensure_saved_callback: Callable[[], bool],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TaskSpatialWorkspace")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._commit_callback = commit_callback
        self._ensure_saved_callback = ensure_saved_callback

        self._graph: TaskWorkspaceAuthoring | None = None
        self._source_path: Path | None = None
        self._saved: bool = False
        self._battle: dict[str, Any] = {}
        self._battle_historical_override: bool = False
        self._battle_provenance_warning: str = ""
        self._runtime_live: dict[str, Any] = {}
        self._focused_phase_id: str = ""
        self._selected: tuple[str, str] = ("goal", "")
        self._snapshot: SpatialTaskSnapshot | None = None
        self._reduced_motion: bool = False

        # Historical causal evidence playback state
        self._replay_index: int = -1
        self._replay_timer = QTimer(self)
        self._replay_timer.setInterval(950)
        self._replay_timer.timeout.connect(self._advance_replay_step)

        self.setStyleSheet(
            """
            QWidget#TaskSpatialWorkspace { background: #0B0F15; color: #E8F0F9; }
            QFrame#SpatialTopHud { background: #0F1620; border-bottom: 1px solid #1E2D3F; }
            QFrame#SpatialReplayBar { background: #0E151F; border-top: 1px solid #1E2D3F; }
            QFrame#SpatialInspector { background: #0F1621; border-left: 1px solid #1E2D3F; }
            QPushButton, QToolButton {
                background: #162131; color: #DCE7F5;
                border: 1px solid #26384E; border-radius: 7px;
                padding: 4px 9px; font-size: 12px;
            }
            QPushButton:hover, QToolButton:hover { background: #1D2D42; border-color: #38BDF8; }
            QPushButton:checked, QToolButton:checked {
                background: #173447; border-color: #2DD4BF; color: #7CEEE0;
            }
            QPushButton:disabled, QToolButton:disabled {
                background: #111824; color: #52647A; border-color: #1B2635;
            }
            QPushButton#SpatialPrimaryBtn {
                background: #123645; border-color: #2DD4BF; color: #B4FAF0; font-weight: 600;
            }
            QPushButton#SpatialPrimaryBtn:hover { background: #19485C; }
            QPushButton#SpatialBreadcrumbBtn {
                background: transparent; border: none; color: #93C5FD;
                padding: 2px 6px; font-size: 12px; font-weight: 600;
            }
            QPushButton#SpatialBreadcrumbBtn:hover { color: #E0F2FE; background: #162334; border-radius: 5px; }
            QLineEdit {
                background: #0B111A; color: #E8F0F9;
                border: 1px solid #293D55; border-radius: 6px; padding: 5px 8px;
            }
            QLineEdit:focus { border-color: #38BDF8; }
            QLabel#SpatialSectionTitle { color: #8BA4BF; font-size: 11px; font-weight: 600; }
            QLabel#SpatialCardValue { color: #E8F0F9; font-size: 13px; font-weight: 600; }
            QLabel#SpatialMuted { color: #8FA3BA; font-size: 11px; }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Top Spatial Depth & Control HUD ----
        hud = QFrame(self)
        hud.setObjectName("SpatialTopHud")
        hud_layout = QHBoxLayout(hud)
        hud_layout.setContentsMargins(10, 6, 10, 6)
        hud_layout.setSpacing(6)

        self.back_btn = QToolButton(hud)
        self.back_btn.setObjectName("SpatialNavBackButton")
        self.back_btn.setText("← 返回上层")
        self.back_btn.setToolTip("返回上一个空间聚焦位置（Esc / Backspace）")
        self.back_btn.setEnabled(False)
        self.back_btn.clicked.connect(self._navigate_back)
        hud_layout.addWidget(self.back_btn, 0)

        self._breadcrumb_host = QWidget(hud)
        self._breadcrumb_layout = QHBoxLayout(self._breadcrumb_host)
        self._breadcrumb_layout.setContentsMargins(2, 0, 2, 0)
        self._breadcrumb_layout.setSpacing(2)
        hud_layout.addWidget(self._breadcrumb_host, 0)
        self.flow_title = QLabel(hud)
        self.flow_title.setTextFormat(Qt.PlainText)
        self.flow_title.setStyleSheet("color:#E8F0F9;font-size:11pt;font-weight:600;padding:0 8px")
        self.flow_title.hide()
        hud_layout.addWidget(self.flow_title, 1)

        self.lod_label = QLabel("L2 阶段 · 100%", hud)
        self.lod_label.setStyleSheet(
            "background: #132132; color: #7DD3FC; border: 1px solid #243A54;"
            "border-radius: 9px; padding: 2px 8px; font-size: 11px;"
        )
        hud_layout.addWidget(self.lod_label, 0)

        self.zoom_out_btn = QToolButton(hud)
        self.zoom_out_btn.setText("−")
        self.zoom_out_btn.setToolTip("缩小（向任务宏观退出）")
        self.zoom_out_btn.clicked.connect(lambda: self.spatial_canvas.zoom_by(1.0 / 1.15))
        hud_layout.addWidget(self.zoom_out_btn, 0)

        self.zoom_in_btn = QToolButton(hud)
        self.zoom_in_btn.setText("+")
        self.zoom_in_btn.setToolTip("放大（向器官内部深入）")
        self.zoom_in_btn.clicked.connect(lambda: self.spatial_canvas.zoom_by(1.15))
        hud_layout.addWidget(self.zoom_in_btn, 0)

        self.fit_btn = QPushButton("任务全局", hud)
        self.fit_btn.setToolTip("平滑退回到完整任务生命体全局视图（快捷键 F）")
        self.fit_btn.clicked.connect(self._fit_selected_view)
        hud_layout.addWidget(self.fit_btn, 0)

        hud_layout.addSpacing(6)

        self.new_phase_btn = QPushButton("+ 新建阶段", hud)
        self.new_phase_btn.clicked.connect(lambda _checked=False: self._create_or_edit_phase(""))
        hud_layout.addWidget(self.new_phase_btn, 0)

        self.add_task_btn = QPushButton("+ 条件任务", hud)
        self.add_task_btn.setObjectName("SpatialPrimaryBtn")
        self.add_task_btn.clicked.connect(self._add_conditional_task)
        hud_layout.addWidget(self.add_task_btn, 0)

        self.add_outline_btn = QPushButton("+ 大纲步骤", hud)
        self.add_outline_btn.setObjectName("SpatialPrimaryBtn")
        self.add_outline_btn.clicked.connect(lambda: self._edit_outline_stage())
        hud_layout.addWidget(self.add_outline_btn, 0)
        self.export_outline_btn = QPushButton("导出 AI 提示词", hud)
        self.export_outline_btn.clicked.connect(self._export_outline)
        hud_layout.addWidget(self.export_outline_btn, 0)
        self.import_outline_btn = QPushButton("粘贴 AI 填充", hud)
        self.import_outline_btn.clicked.connect(self._import_outline)
        hud_layout.addWidget(self.import_outline_btn, 0)
        self.evidence_view_btn = QToolButton(hud)
        self.evidence_view_btn.setText("运行证据视图")
        self.evidence_view_btn.setCheckable(True)
        self.evidence_view_btn.toggled.connect(self._show_stage_or_evidence)
        self.evidence_view_btn.hide()
        hud_layout.addWidget(self.evidence_view_btn)

        hud_layout.addStretch(1)

        self.reduced_motion_btn = QToolButton(hud)
        self.reduced_motion_btn.setText("减少动效")
        self.reduced_motion_btn.setCheckable(True)
        self.reduced_motion_btn.setToolTip("关闭呼吸与镜头补间动效，保留全部语义缩放与真实战报")
        self.reduced_motion_btn.toggled.connect(self._on_reduced_motion_toggled)
        hud_layout.addWidget(self.reduced_motion_btn, 0)

        self.inspector_toggle_btn = QToolButton(hud)
        self.inspector_toggle_btn.setText("详情")
        self.inspector_toggle_btn.setCheckable(True)
        self.inspector_toggle_btn.setChecked(True)
        self.inspector_toggle_btn.toggled.connect(self._set_inspector_visible)
        hud_layout.addWidget(self.inspector_toggle_btn, 0)

        self.to_canvas_btn = QPushButton("节点画布 ↗", hud)
        self.to_canvas_btn.setToolTip("切换到传统 Blueprint 节点画布")
        self.to_canvas_btn.clicked.connect(self.switch_to_canvas_requested)
        hud_layout.addWidget(self.to_canvas_btn, 0)

        root.addWidget(hud, 0)

        # ---- Main Body: Spatial Canvas + Collapsible Contextual Inspector ----
        body = QWidget(self)
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        left_col = QWidget(body)
        left_layout = QVBoxLayout(left_col)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)

        self.spatial_canvas = LivingCellSpatialCanvas(left_col)
        self.spatial_canvas.item_selected.connect(self._on_canvas_item_selected)
        self.spatial_canvas.focus_changed.connect(self._on_focus_changed)
        self.spatial_canvas.phase_activated.connect(self._on_phase_activated)
        self.spatial_canvas.subblueprint_drill_requested.connect(self.open_subblueprint_requested)
        self.spatial_canvas.locate_node_requested.connect(self.locate_node_requested)
        self.spatial_canvas.locate_group_requested.connect(self.locate_group_requested)
        self.spatial_canvas.add_phase_requested.connect(lambda: self._create_or_edit_phase(""))
        self.spatial_canvas.add_task_requested.connect(self._add_conditional_task_for_phase)
        self.spatial_canvas.open_canvas_requested.connect(self.switch_to_canvas_requested)
        self.spatial_canvas.zoom_changed.connect(self._on_zoom_changed)
        self.spatial_canvas.history_changed.connect(self.back_btn.setEnabled)
        left_layout.addWidget(self.spatial_canvas, 1)
        self.stage_workbench = StageFlowWorkbench(left_col)
        self.stage_workbench.hide()
        self.stage_workbench.first_stage_requested.connect(lambda: self._edit_outline_stage())
        outline_menu = QMenu(self.stage_workbench.outline_menu)
        outline_menu.addAction("导出 AI 提示词", self.export_outline_btn.click)
        self._flow_import_action = outline_menu.addAction("粘贴 AI 填充", self.import_outline_btn.click)
        self.stage_workbench.outline_menu.setMenu(outline_menu)
        self.stage_workbench.view.stage_clicked.connect(self._select_flow_stage)
        self.stage_workbench.locate_requested.connect(self.locate_group_requested)
        self.stage_workbench.brief_saved.connect(self._save_stage_brief)
        self.stage_workbench.edit_requested.connect(self._open_group_stage)
        self.stage_workbench.export_requested.connect(self._export_stage_context)
        self.stage_workbench.ai_requested.connect(self._request_stage_ai)
        self.stage_workbench.review_requested.connect(self.stage_review_requested)
        self.stage_workbench.replay_requested.connect(self.stage_replay_requested)
        left_layout.addWidget(self.stage_workbench, 1)

        # ---- Bottom Causal Evidence Replay Bar (Strictly From Real L3 Battle Report) ----
        self.replay_bar = QFrame(left_col)
        self.replay_bar.setObjectName("SpatialReplayBar")
        rb = QHBoxLayout(self.replay_bar)
        rb.setContentsMargins(12, 6, 12, 6)
        rb.setSpacing(8)

        self.replay_mode_badge = QLabel("运行证据：未知", self.replay_bar)
        self.replay_mode_badge.setStyleSheet(
            "background: #141E2B; color: #91A5BC; border: 1px solid #25364B;"
            "border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
        )
        rb.addWidget(self.replay_mode_badge, 0)

        self.replay_prev_btn = QToolButton(self.replay_bar)
        self.replay_prev_btn.setText("← 上一步")
        self.replay_prev_btn.clicked.connect(lambda: self.step_replay(-1))
        rb.addWidget(self.replay_prev_btn, 0)

        self.replay_play_btn = QToolButton(self.replay_bar)
        self.replay_play_btn.setText("回放因果")
        self.replay_play_btn.setCheckable(True)
        self.replay_play_btn.toggled.connect(self._toggle_replay_playback)
        rb.addWidget(self.replay_play_btn, 0)

        self.replay_next_btn = QToolButton(self.replay_bar)
        self.replay_next_btn.setText("下一步 →")
        self.replay_next_btn.clicked.connect(lambda: self.step_replay(1))
        rb.addWidget(self.replay_next_btn, 0)

        self.replay_step_label = QLabel("尚未绑定运行证据", self.replay_bar)
        self.replay_step_label.setObjectName("SpatialMuted")
        self.replay_step_label.setTextFormat(Qt.PlainText)
        rb.addWidget(self.replay_step_label, 1)

        self.replay_exit_btn = QToolButton(self.replay_bar)
        self.replay_exit_btn.setText("退出回放")
        self.replay_exit_btn.clicked.connect(self.stop_replay)
        self.replay_exit_btn.hide()
        rb.addWidget(self.replay_exit_btn, 0)

        self.load_evidence_btn = QPushButton("载入历史战报…", self.replay_bar)
        self.load_evidence_btn.setToolTip("打开已保存的运行归档，在任务空间回放真实运行证据")
        self.load_evidence_btn.clicked.connect(self._load_historical_evidence_dialog)
        rb.addWidget(self.load_evidence_btn, 0)

        left_layout.addWidget(self.replay_bar, 0)
        body_layout.addWidget(left_col, 1)

        # ---- Right Contextual Inspector Drawer ----
        self.inspector_frame = QFrame(body)
        self.inspector_frame.setObjectName("SpatialInspector")
        self.inspector_frame.setFixedWidth(322)
        insp_outer = QVBoxLayout(self.inspector_frame)
        insp_outer.setContentsMargins(0, 0, 0, 0)
        insp_outer.setSpacing(0)

        scroll = QScrollArea(self.inspector_frame)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self._inspector_host = QWidget()
        self._inspector_host.setStyleSheet("background: transparent;")
        self._inspector_layout = QVBoxLayout(self._inspector_host)
        self._inspector_layout.setContentsMargins(14, 14, 14, 14)
        self._inspector_layout.setSpacing(10)
        scroll.setWidget(self._inspector_host)
        insp_outer.addWidget(scroll, 1)

        self.status_banner = QLabel("", self.inspector_frame)
        self.status_banner.setObjectName("SpatialMuted")
        self.status_banner.setWordWrap(True)
        self.status_banner.setTextFormat(Qt.PlainText)
        self.status_banner.setContentsMargins(14, 6, 14, 10)
        insp_outer.addWidget(self.status_banner, 0)

        body_layout.addWidget(self.inspector_frame, 0)
        root.addWidget(body, 1)

    # -----------------------------------------------------------------------
    # Public Projection API (Called by MainWindow — Zero Execution Authority)
    # -----------------------------------------------------------------------
    @property
    def snapshot(self) -> SpatialTaskSnapshot | None:
        return self._snapshot

    @property
    def active_replay_step(self) -> CausalStepProjection | None:
        snap = self._snapshot
        if snap is None or self._replay_index < 0 or self._replay_index >= len(snap.causal_steps):
            return None
        return snap.causal_steps[self._replay_index]

    def set_reduced_motion(self, enabled: bool) -> None:
        val = bool(enabled)
        self._reduced_motion = val
        self.reduced_motion_btn.blockSignals(True)
        self.reduced_motion_btn.setChecked(val)
        self.reduced_motion_btn.blockSignals(False)
        self.spatial_canvas.set_reduced_motion(val)

    def refresh_from_document(
        self,
        project: Any,
        registry: Any,
        source_path: Any,
        *,
        battle_report: dict[str, Any] | None = None,
        runtime_live: dict[str, Any] | None = None,
        auto_fit: bool = False,
    ) -> None:
        path = Path(source_path) if source_path else None
        if path != self._source_path:
            self.stage_workbench.current = ""
            self.evidence_view_btn.setChecked(False)
        self._graph = TaskWorkspaceAuthoring(project, registry, source_path)
        self._source_path = path
        self._saved = source_path is not None
        self._battle = dict(battle_report or {}) if isinstance(battle_report, dict) else {}
        self._battle_historical_override = False
        self._battle_provenance_warning = ""
        self._stop_replay_internal(update_canvas=False)
        if runtime_live is not None:
            self._runtime_live = dict(runtime_live)
        self._reproject(auto_fit=auto_fit)

    def update_runtime_live(
        self,
        *,
        running: bool,
        state: str = "",
        run_id: str = "",
        current_node: str = "",
        battle_report: dict[str, Any] | None = None,
    ) -> None:
        self._runtime_live = {
            "running": bool(running),
            "state": str(state or ("running" if running else "idle")),
            "run_id": str(run_id or ""),
            "current_node": str(current_node or ""),
        }
        if running:
            self._stop_replay_internal(update_canvas=False)
        if battle_report is not None:
            self._battle = dict(battle_report)
            self._battle_historical_override = False
            self._battle_provenance_warning = ""
        if self._graph is not None:
            self._reproject(auto_fit=False)

    def load_historical_battle_report(self, evidence_path: str | Path) -> dict[str, Any]:
        """Load a real saved Canonical Evidence archive for read-only historical replay."""
        battle = read_run_battle_report(evidence_path)
        warning = ""
        if self._source_path is not None and self._source_path.is_file():
            archive_sha = str(battle.get("source_blueprint_sha256", "") or "")
            current_sha = hashlib.sha256(self._source_path.read_bytes()).hexdigest()
            if archive_sha and archive_sha != current_sha:
                warning = "注意：该历史归档的蓝图 SHA-256 与当前文件不同，仅作历史证据对照（非当前版本运行结果）。"
        self._battle = battle
        self._battle_historical_override = True
        self._battle_provenance_warning = warning
        self._stop_replay_internal(update_canvas=False)
        self._reproject(auto_fit=False)
        if self._snapshot and self._snapshot.causal_steps:
            self.set_replay_step_index(0, follow_camera=True)
        return battle

    def set_replay_step_index(self, index: int, *, follow_camera: bool = True) -> None:
        snap = self._snapshot
        if snap is None or not snap.causal_steps or int(index) < 0:
            self.stop_replay()
            return
        clamped = max(0, min(len(snap.causal_steps) - 1, int(index)))
        self.evidence_view_btn.setChecked(True)
        self._replay_index = clamped
        step = snap.causal_steps[clamped]
        if step.phase_id:
            self._focused_phase_id = step.phase_id
        self.spatial_canvas.set_replay_step(step, follow_camera=follow_camera)
        self._refresh_replay_bar()
        self._rebuild_inspector()

    def step_replay(self, delta: int) -> None:
        snap = self._snapshot
        if snap is None or not snap.causal_steps:
            return
        if self._replay_index < 0:
            target = 0 if delta >= 0 else len(snap.causal_steps) - 1
        else:
            target = self._replay_index + delta
        self.set_replay_step_index(target, follow_camera=True)

    def stop_replay(self) -> None:
        self._stop_replay_internal(update_canvas=True)
        self._refresh_replay_bar()
        self._rebuild_inspector()

    def _stop_replay_internal(self, *, update_canvas: bool) -> None:
        if self._replay_timer.isActive():
            self._replay_timer.stop()
        self.replay_play_btn.blockSignals(True)
        self.replay_play_btn.setChecked(False)
        self.replay_play_btn.setText("回放因果")
        self.replay_play_btn.blockSignals(False)
        self._replay_index = -1
        if update_canvas:
            self.spatial_canvas.set_replay_step(None, follow_camera=False)

    def _toggle_replay_playback(self, checked: bool) -> None:
        snap = self._snapshot
        if not checked or snap is None or not snap.causal_steps:
            if self._replay_timer.isActive():
                self._replay_timer.stop()
            self.replay_play_btn.setText("回放因果")
            return
        self.replay_play_btn.setText("暂停回放")
        if self._replay_index < 0 or self._replay_index >= len(snap.causal_steps) - 1:
            self.set_replay_step_index(0, follow_camera=True)
        self._replay_timer.start()

    def _advance_replay_step(self) -> None:
        snap = self._snapshot
        if snap is None or not snap.causal_steps or not self.isVisible():
            self._toggle_replay_playback(False)
            return
        if self._replay_index + 1 >= len(snap.causal_steps):
            self.replay_play_btn.setChecked(False)
            return
        self.set_replay_step_index(self._replay_index + 1, follow_camera=True)

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if self._replay_timer.isActive():
            self._replay_timer.stop()
            self.replay_play_btn.blockSignals(True)
            self.replay_play_btn.setChecked(False)
            self.replay_play_btn.setText("回放因果")
            self.replay_play_btn.blockSignals(False)

    def _load_historical_evidence_dialog(self) -> None:
        start_dir = str(self._source_path.parent) if self._source_path else ""
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "载入历史运行证据",
            start_dir,
            "运行归档 (*.json *.json.gz)",
        )
        if not filename:
            return
        try:
            self.load_historical_battle_report(filename)
            self.status_banner.setText(f"已载入历史运行证据：{Path(filename).name}")
        except Exception as exc:
            self.status_banner.setText(f"无法读取运行证据：{exc}")

    # -----------------------------------------------------------------------
    # Internal Re-projection & Breadcrumb Sync
    # -----------------------------------------------------------------------
    def _reproject(self, *, auto_fit: bool) -> None:
        if self._graph is None:
            return
        snap = build_spatial_task_snapshot(
            self._graph,
            saved=self._saved,
            battle_report=self._battle,
            battle_historical_override=self._battle_historical_override,
            battle_provenance_warning=self._battle_provenance_warning,
            runtime_live=self._runtime_live,
            focused_phase_id=self._focused_phase_id,
        )
        self._snapshot = snap
        self._focused_phase_id = snap.active_phase_id

        active_phase = snap.find_phase(snap.active_phase_id)
        can_add_task = bool(
            active_phase is not None
            and active_phase.is_supported_default
            and active_phase.scope
            and active_phase.scope != "global"
        )
        self.add_task_btn.setEnabled(can_add_task)
        self.new_phase_btn.setEnabled(snap.mode in {"blank", "staged", "partial"})
        is_outline = snap.mode == "outline"
        self.import_outline_btn.setEnabled(is_outline and not snap.running)
        self._flow_import_action.setEnabled(is_outline and not snap.running)

        self._validate_selection(snap)
        preferred = next((stage.group_id for stage in snap.outline_stages
                          if stage.stage_id == self._selected[1]), "")
        has_stages = self.stage_workbench.refresh(
            self._graph.project, snap.outline_stages, snap.running, preferred=preferred,
            allow_empty=can_start_outline(self._graph.project),
        )
        self.evidence_view_btn.setVisible(has_stages)
        self._show_stage_or_evidence()
        if auto_fit and has_stages:
            self.stage_workbench.view.fit_flow()
        self.spatial_canvas.set_selection(*self._selected)
        self.spatial_canvas.set_snapshot(snap, auto_fit=auto_fit)
        self._on_zoom_changed(self.spatial_canvas.scale_factor, self.spatial_canvas.lod_band)
        self._rebuild_breadcrumbs()
        self._refresh_replay_bar()
        self._rebuild_inspector()

    def _show_stage_or_evidence(self):
        snap = self._snapshot
        if snap is None:
            return
        show_flow = not self.evidence_view_btn.isHidden() and not self.evidence_view_btn.isChecked()
        outline = snap.mode == "outline"
        can_add_outline = outline or can_start_outline(self._graph.project)
        self.stage_workbench.setVisible(show_flow)
        self.spatial_canvas.setVisible(not show_flow)
        self.inspector_frame.setVisible(not show_flow and self.inspector_toggle_btn.isChecked())
        self.replay_bar.setVisible(not show_flow)
        for widget in (self.back_btn, self._breadcrumb_host, self.lod_label, self.zoom_out_btn, self.zoom_in_btn,
                       self.reduced_motion_btn, self.inspector_toggle_btn):
            widget.setVisible(not show_flow)
        self.flow_title.setText(snap.project_name or "任务空间")
        self.flow_title.setVisible(show_flow)
        self.new_phase_btn.setVisible(not show_flow and not outline)
        self.add_task_btn.setVisible(not show_flow and not outline)
        self.add_outline_btn.setVisible(can_add_outline)
        self.add_outline_btn.setEnabled(can_add_outline and not snap.running)
        self.add_outline_btn.setText("+ 添加阶段" if show_flow else "+ 大纲步骤")
        self.export_outline_btn.setVisible(outline and not show_flow)
        self.import_outline_btn.setVisible(outline and not show_flow)
        self.fit_btn.setText("适配流程图" if show_flow else "任务全局")
        self.fit_btn.setToolTip("按窗口宽度适配阶段流程图" if show_flow else "返回任务全局视图")
        self.evidence_view_btn.setText("返回阶段流程图" if self.evidence_view_btn.isChecked() else "运行证据视图")

    def _fit_selected_view(self):
        if self.stage_workbench.isHidden():
            self.spatial_canvas.focus_overview()
        else:
            self.stage_workbench.view.fit_flow()

    def set_stage_pending(self, records):
        self.stage_workbench.set_pending(records)

    def _select_flow_stage(self, group_id):
        stage = next((stage for stage in self._snapshot.outline_stages if stage.group_id == group_id), None)
        if stage is not None:
            self._selected = ("outline_stage", stage.stage_id)
            self._rebuild_inspector()

    def _open_group_stage(self, group_id):
        stage = next((stage for stage in self._snapshot.outline_stages if stage.group_id == group_id), None)
        if stage is None:
            self.locate_group_requested.emit(group_id)
        elif not self._snapshot.running:
            self._edit_outline_stage(stage.stage_id)

    def _save_stage_brief(self, group_id, text):
        candidate = deepcopy(self._graph.project)
        group = next(group for group in candidate.groups if group.id == group_id)
        stage = next((stage for stage in candidate.meta.get("task_outline", {}).get("stages", [])
                      if stage["group_id"] == group_id), None)
        try:
            if stage is not None:
                if not text.strip():
                    raise ValueError("请填写阶段说明。")
                stage["goal"] = text.strip()
                compile_blueprint_v2_to_runtime_plan(candidate, self._graph.registry, source_path=self._source_path)
            else:
                group.ui["stage_brief"] = text.strip()
            self._commit(candidate)
        except ValueError as exc:
            self.status_banner.setText(str(exc))

    def _stage_packet(self, group_id):
        return build_stage_context_packet(self._graph.project, self._source_path,
                                          group_id=group_id, registry=self._graph.registry)

    def _export_stage_context(self, group_id):
        from automation_studio.ui_qt.dialogs.stage_ai_dialog import show_stage_context
        show_stage_context(self, self._stage_packet(group_id))

    def _request_stage_ai(self, group_id):
        self.stage_ai_requested.emit(self._stage_packet(group_id))

    def _validate_selection(self, snap: SpatialTaskSnapshot) -> None:
        kind, item_id = self._selected
        if snap.mode == "outline":
            if kind != "outline_stage" or not any(s.stage_id == item_id for s in snap.outline_stages):
                entry = next(stage for stage in snap.outline_stages if stage.entry)
                self._selected = ("outline_stage", entry.stage_id)
            return
        if snap.mode == "blank":
            if kind not in {"goal", "resources", "safety"}:
                self._selected = ("goal", "")
            return
        if snap.mode in {"partial", "legacy"}:
            if kind == "partial_anchor" and any(a.node_id == item_id for a in snap.partial_anchors):
                return
            if kind not in {"legacy_canvas", "resources", "safety"}:
                self._selected = ("legacy_canvas", "")
            return
        if kind == "task" and snap.find_task(item_id) is not None:
            return
        if kind == "nucleus":
            self._selected = ("nucleus", snap.active_phase_id)
            return
        if kind in {"goal", "resources", "safety"}:
            return
        if snap.tasks:
            self._selected = ("task", snap.tasks[0].key)
        elif snap.active_phase_id:
            self._selected = ("nucleus", snap.active_phase_id)
        else:
            self._selected = ("goal", snap.goal_node_id)

    def _rebuild_breadcrumbs(self) -> None:
        while self._breadcrumb_layout.count():
            item = self._breadcrumb_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        snap = self._snapshot
        if snap is None:
            return
        root_btn = QPushButton(snap.project_name[:18] or "任务全局", self._breadcrumb_host)
        root_btn.setObjectName("SpatialBreadcrumbBtn")
        root_btn.clicked.connect(lambda: self.spatial_canvas.focus_overview())
        self._breadcrumb_layout.addWidget(root_btn)

        lvl = self.spatial_canvas.focus_level
        fid = self.spatial_canvas.focus_id
        if lvl == "phase" and fid:
            phase = snap.find_phase(fid)
            if phase:
                self._add_crumb_sep()
                btn = QPushButton(phase.title, self._breadcrumb_host)
                btn.setObjectName("SpatialBreadcrumbBtn")
                btn.clicked.connect(lambda _c=False, p=fid: self.spatial_canvas.focus_phase(p))
                self._breadcrumb_layout.addWidget(btn)
        elif lvl == "task" and fid:
            task = snap.find_task(fid)
            if task:
                if task.phase_id:
                    phase = snap.find_phase(task.phase_id)
                    if phase:
                        self._add_crumb_sep()
                        pbtn = QPushButton(phase.title, self._breadcrumb_host)
                        pbtn.setObjectName("SpatialBreadcrumbBtn")
                        pbtn.clicked.connect(lambda _c=False, p=task.phase_id: self.spatial_canvas.focus_phase(p))
                        self._breadcrumb_layout.addWidget(pbtn)
                self._add_crumb_sep()
                tbtn = QPushButton(task.name, self._breadcrumb_host)
                tbtn.setObjectName("SpatialBreadcrumbBtn")
                tbtn.clicked.connect(lambda _c=False, k=fid: self.spatial_canvas.focus_task(k))
                self._breadcrumb_layout.addWidget(tbtn)

    def _add_crumb_sep(self) -> None:
        sep = QLabel("›", self._breadcrumb_host)
        sep.setStyleSheet("color: #526780; font-weight: 600;")
        self._breadcrumb_layout.addWidget(sep)

    def _refresh_replay_bar(self) -> None:
        snap = self._snapshot
        if snap is None:
            return
        has_steps = bool(snap.causal_steps)
        self.replay_prev_btn.setEnabled(has_steps and not snap.running)
        self.replay_play_btn.setEnabled(has_steps and not snap.running)
        self.replay_next_btn.setEnabled(has_steps and not snap.running)

        if snap.running:
            self.replay_mode_badge.setText(f"● 实时执行 · {snap.live_run_id or 'RUN'}")
            self.replay_mode_badge.setStyleSheet(
                "background: #103235; color: #5EEAD4; border: 1px solid #2DD4BF;"
                "border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
            )
            self.replay_step_label.setText(f"当前运行节点：{snap.live_node_id or '-'}（实时事实投影）")
            self.replay_exit_btn.hide()
            return

        step = self.active_replay_step
        if step is not None:
            tag = "历史回放（非实时）" if snap.battle_historical_override else "战报因果回放（非实时）"
            self.replay_mode_badge.setText(f"{tag} · {step.index + 1}/{len(snap.causal_steps)}")
            self.replay_mode_badge.setStyleSheet(
                "background: #15283E; color: #7DD3FC; border: 1px solid #38BDF8;"
                "border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
            )
            desc = f"{step.label}"
            if step.release_confirmed is True:
                desc += " · 释放已确认"
            if step.outcome:
                desc += f" · {step.outcome}"
            if step.effect_state:
                desc += f" · 效果 {step.effect_state}"
            self.replay_step_label.setText(desc)
            self.replay_exit_btn.show()
            return

        self.replay_exit_btn.hide()
        if snap.battle_bound:
            tag = "历史归档" if snap.battle_historical_override else "真实运行证据"
            self.replay_mode_badge.setText(f"{tag} · Run {snap.battle_run_id}")
            self.replay_mode_badge.setStyleSheet(
                "background: #132A24; color: #6EE7B7; border: 1px solid #34D399;"
                "border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
            )
            self.replay_step_label.setText(
                f"共 {len(snap.causal_steps)} 条正式事件 · 终态 {snap.battle_run_state or '未知'} · "
                f"效果 {snap.battle_effect_state or 'UNVERIFIED'}（点击「回放因果」逐步观察）"
            )
        else:
            self.replay_mode_badge.setText("运行证据：未知")
            self.replay_mode_badge.setStyleSheet(
                "background: #141E2B; color: #91A5BC; border: 1px solid #25364B;"
                "border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
            )
            self.replay_step_label.setText("当前蓝图版本尚无绑定 Run 证据（可运行或载入历史战报）")

    # -----------------------------------------------------------------------
    # Signal Handlers
    # -----------------------------------------------------------------------
    def _navigate_back(self) -> None:
        self.spatial_canvas.navigate_back()

    def _on_zoom_changed(self, scale: float, lod: str) -> None:
        snap = self._snapshot
        if snap is not None and snap.mode == "partial":
            prefix = "部分投影"
        elif snap is not None and snap.mode == "legacy":
            prefix = "只读保护"
        elif snap is not None and snap.mode == "blank":
            prefix = "空白蓝图"
        else:
            names = {"L1": "L1 全局", "L2": "L2 阶段", "L3": "L3 剖析"}
            prefix = names.get(lod, lod)
        self.lod_label.setText(f"{prefix} · {int(round(scale * 100))}%")

    def _on_focus_changed(self, _level: str, _target_id: str) -> None:
        self._rebuild_breadcrumbs()
        self.back_btn.setEnabled(self.spatial_canvas.can_navigate_back() or self.spatial_canvas.focus_level != "overview")

    def _on_reduced_motion_toggled(self, checked: bool) -> None:
        self._reduced_motion = bool(checked)
        self.spatial_canvas.set_reduced_motion(self._reduced_motion)
        self.reduced_motion_toggled.emit(self._reduced_motion)

    def _set_inspector_visible(self, visible: bool) -> None:
        self.inspector_frame.setVisible(bool(visible) and self.stage_workbench.isHidden())

    def _on_canvas_item_selected(self, kind: str, item_id: str) -> None:
        self._selected = (kind, item_id)
        self._rebuild_inspector()

    def _on_phase_activated(self, phase_id: str) -> None:
        if phase_id != self._focused_phase_id:
            self._focused_phase_id = phase_id
            if self._snapshot is not None:
                p = self._snapshot.find_phase(phase_id)
                self.add_task_btn.setEnabled(
                    bool(p is not None and p.is_supported_default and p.scope and p.scope != "global")
                )
        self._rebuild_breadcrumbs()

    def _on_task_double_clicked(self, task_key: str) -> None:
        """Preserve v1 helper: double-clicking drills directly into child SubBlueprint."""
        snap = self._snapshot
        if snap is None:
            return
        task = snap.find_task(task_key)
        if task is None:
            return
        if task.child_instance_id:
            self.open_subblueprint_requested.emit(task.child_instance_id)
        elif task.observer_id:
            self.locate_node_requested.emit(task.observer_id)

    # -----------------------------------------------------------------------
    # Atomic Authoring Operations (100% through TaskWorkspaceAuthoring)
    # -----------------------------------------------------------------------
    def _ensure_ready_for_edit(self) -> bool:
        if self._graph is None:
            return False
        if not self._saved:
            if not self._ensure_saved_callback():
                self.status_banner.setText("请先保存蓝图路径后再进行高层任务编辑。")
                return False
        return self._graph is not None

    def _commit(self, candidate: Any, *, focus_phase: str | None = None, select: tuple[str, str] | None = None) -> None:
        if focus_phase is not None:
            self._focused_phase_id = focus_phase
        if select is not None:
            self._selected = select
        self._commit_callback(candidate)
        self.status_banner.setText("已编译并原子写入 Blueprint v2（支持 Ctrl+Z 撤销 / Ctrl+S 保存）。")

    def _edit_outline_stage(self, stage_id="") -> None:
        graph = self._graph
        if graph is None:
            return
        dialog = TaskOutlineStageDialog(
            graph.project.meta.get("task_outline"), stage_id, self,
            materialize=lambda outline: materialize_outline_scaffold(
                graph.project, outline, graph.registry, source_path=self._source_path,
            ),
        )
        if dialog.exec():
            try:
                self._commit(dialog.candidate, select=("outline_stage", dialog.stage["stage_id"]))
            except ValueError as exc:
                self.status_banner.setText(str(exc))

    def _export_outline(self) -> None:
        graph = self._graph
        outline = graph.project.meta["task_outline"]
        kind, sid = self._selected
        try:
            whole = export_outline_ai_prompt(graph.project, outline, graph.registry)
            selected = (export_outline_ai_prompt(graph.project, outline, graph.registry, stage_id=sid)
                        if kind == "outline_stage" else None)
        except ValueError as exc:
            self.status_banner.setText(str(exc))
            return
        TaskOutlinePromptDialog(whole, selected, self).exec()

    def _import_outline(self) -> None:
        graph = self._graph
        dialog = TaskOutlineFillDialog(lambda raw: apply_outline_ai_fill(
            graph.project, raw, graph.registry, source_path=self._source_path), self)
        if dialog.exec():
            try:
                self._commit(dialog.candidate)
            except ValueError as exc:
                self.status_banner.setText(str(exc))

    def _apply_goal_name(self, name: str) -> None:
        text = str(name or "").strip()
        if not text:
            self.status_banner.setText("请输入主目标名称。")
            return
        if not self._ensure_ready_for_edit():
            return
        try:
            candidate = self._graph.set_goal(text)
            self._commit(candidate, select=("goal", ""))
        except ValueError as exc:
            self.status_banner.setText(str(exc))

    def _create_or_edit_phase(self, phase_id: str = "") -> None:
        target_phase_id = phase_id if isinstance(phase_id, str) else ""
        if not self._ensure_ready_for_edit():
            return
        result = open_phase_form_dialog(
            self._graph,
            phase_id=target_phase_id,
            parent=self,
            on_prepare=self._handle_preparation,
        )
        if result is not None:
            candidate, selected_phase = result
            try:
                self._commit(candidate, focus_phase=selected_phase, select=("nucleus", selected_phase))
            except ValueError as exc:
                self.status_banner.setText(str(exc))

    def _add_conditional_task(self) -> None:
        self._add_conditional_task_for_phase(self._focused_phase_id)

    def _add_conditional_task_for_phase(self, phase_id: str) -> None:
        if not self._ensure_ready_for_edit():
            return
        pid = phase_id or self._focused_phase_id
        if not pid:
            self.status_banner.setText("请先创建一个带定时方向默认行为的阶段。")
            return
        candidate = open_add_task_form_dialog(
            self._graph,
            pid,
            parent=self,
            on_prepare=self._handle_preparation,
        )
        if candidate is not None:
            try:
                new_key = f"watcher:{candidate.watchers[-1].id}" if candidate.watchers else ""
                self._commit(
                    candidate,
                    focus_phase=pid,
                    select=("task", new_key) if new_key else None,
                )
            except ValueError as exc:
                self.status_banner.setText(str(exc))

    def _edit_conditional_task(self, observer_id: str, task_key: str) -> None:
        if not self._ensure_ready_for_edit():
            return
        dialog = ConditionalTaskDialog(self._graph, observer_id, self)
        if dialog.exec() == dialog.DialogCode.Accepted and dialog.candidate is not None:
            try:
                self._commit(dialog.candidate, focus_phase=self._focused_phase_id, select=("task", task_key))
            except ValueError as exc:
                self.status_banner.setText(str(exc))

    def _handle_preparation(self, key: str) -> None:
        if key == "create_child":
            self.create_subblueprint_requested.emit()
        elif key == "teaching":
            self.open_panel_requested.emit("self_authoring")
        else:
            self.open_panel_requested.emit("resources")

    # -----------------------------------------------------------------------
    # Contextual Right Inspector Drawer
    # -----------------------------------------------------------------------
    def _clear_inspector(self) -> None:
        while self._inspector_layout.count():
            item = self._inspector_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _add_section(self, title: str, value: str = "") -> None:
        lbl = QLabel(title, self._inspector_host)
        lbl.setObjectName("SpatialSectionTitle")
        self._inspector_layout.addWidget(lbl)
        if value:
            val = QLabel(value, self._inspector_host)
            val.setObjectName("SpatialCardValue")
            val.setWordWrap(True)
            val.setTextFormat(Qt.PlainText)
            self._inspector_layout.addWidget(val)

    def _add_muted(self, text: str) -> QLabel:
        lbl = QLabel(text, self._inspector_host)
        lbl.setObjectName("SpatialMuted")
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.PlainText)
        self._inspector_layout.addWidget(lbl)
        return lbl

    def _add_divider(self) -> None:
        line = QFrame(self._inspector_host)
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("background: #1D2C3E; max-height: 1px; border: none;")
        self._inspector_layout.addWidget(line)

    def _rebuild_inspector(self) -> None:
        self._clear_inspector()
        snap = self._snapshot
        if snap is None:
            return

        # If actively stepping through a historical causal event, surface its exact provenance at top
        step = self.active_replay_step
        if step is not None:
            self._add_section(
                f"因果回放步骤 [{step.index + 1}/{len(snap.causal_steps)}]（历史回放）",
                step.label,
            )
            lines = [f"事件类型：{step.event}"]
            if step.node_id:
                lines.append(f"关联节点：{step.node_id}")
            if step.watcher_id:
                lines.append(f"Watcher：{step.watcher_id}")
            if step.frame_id:
                lines.append(f"观察帧：{step.frame_id}")
            if step.release_confirmed is not None:
                lines.append(f"输入释放确认：{'已确认' if step.release_confirmed else '未确认'}")
            if step.effect_state:
                lines.append(f"后验效果：{step.effect_state}")
            if step.detail:
                lines.append(f"详情：{step.detail}")
            if step.evidence_ref:
                lines.append(f"证据指针：{step.evidence_ref}")
            self._add_muted("\n".join(lines))
            self._add_divider()

        kind, item_id = self._selected

        if snap.mode == "outline":
            stage = next(s for s in snap.outline_stages if s.stage_id == item_id)
            self._add_section("大纲步骤", stage.title)
            self._add_muted(stage.goal)
            edit = QPushButton("编辑大纲步骤", self._inspector_host)
            edit.setEnabled(not snap.running)
            edit.clicked.connect(lambda: self._edit_outline_stage(stage.stage_id))
            locate = QPushButton("在节点画布定位分组 ↗", self._inspector_host)
            locate.clicked.connect(lambda: self.locate_group_requested.emit(stage.group_id))
            self._inspector_layout.addWidget(edit)
            self._inspector_layout.addWidget(locate)
            self._inspector_layout.addStretch(1)
            return

        if snap.mode in {"partial", "legacy"} and kind not in {"resources", "safety"}:
            if kind == "partial_anchor":
                anchor = next((a for a in snap.partial_anchors if a.node_id == item_id), None)
                if anchor is not None:
                    self._add_section("已识别的正式锚点（只读投影）", anchor.title)
                    self._add_muted(f"类型：{anchor.kind}\n标识：{anchor.node_id}\n说明：{anchor.subtitle}")
                    loc = QPushButton("在节点画布定位该节点 ↗", self._inspector_host)
                    loc.setObjectName("SpatialPrimaryBtn")
                    loc.clicked.connect(lambda: self.locate_node_requested.emit(anchor.node_id))
                    self._inspector_layout.addWidget(loc)
                    if anchor.kind == "subblueprint":
                        sub = QPushButton("直接进入该子蓝图 ↗", self._inspector_host)
                        sub.clicked.connect(lambda: self.open_subblueprint_requested.emit(anchor.node_id))
                        self._inspector_layout.addWidget(sub)
                    self._add_divider()

            title = "部分结构投影 · 旧版复杂蓝图" if snap.mode == "partial" else "自定义节点蓝图 · 只读保护"
            self._add_section(title, snap.project_name)
            self._add_muted(
                f"原图包含 {snap.node_count} 个正式节点、{snap.edge_count} 条连线、{snap.instance_count} 个子蓝图实例。\n"
                "所有原图执行逻辑完整保留；空间视图不会自动猜想或迁移复杂旧图的阶段划分。"
            )
            btn = QPushButton(f"进入节点画布查看全部 {snap.node_count} 节点 ↗", self._inspector_host)
            btn.setObjectName("SpatialPrimaryBtn")
            btn.clicked.connect(self.switch_to_canvas_requested)
            self._inspector_layout.addWidget(btn)
            if snap.mode == "partial":
                h3_btn = QPushButton("保留原图，逐步用 H3 新建阶段…", self._inspector_host)
                h3_btn.clicked.connect(lambda: self._create_or_edit_phase(""))
                self._inspector_layout.addWidget(h3_btn)
            self._inspector_layout.addStretch(1)
            return

        if kind == "goal" or snap.mode == "blank":
            self._add_section("主目标 · ACTIVE GOAL")
            goal_edit = QLineEdit(snap.goal_name, self._inspector_host)
            goal_edit.setObjectName("SpatialGoalNameInput")
            goal_edit.setPlaceholderText("例如：持续刷深渊 / 窗口状态巡检")
            self._inspector_layout.addWidget(goal_edit)

            apply_btn = QPushButton("唤醒并应用主目标" if snap.mode == "blank" else "应用主目标", self._inspector_host)
            apply_btn.setObjectName("SpatialPrimaryBtn")
            apply_btn.clicked.connect(lambda: self._apply_goal_name(goal_edit.text()))
            self._inspector_layout.addWidget(apply_btn)

            self._add_muted("主目标以正式 task.goal 节点保存在 Blueprint v2 中，不创建第二任务存储。")
            if snap.goal_node_id:
                loc_btn = QPushButton("在节点画布定位主目标", self._inspector_host)
                loc_btn.clicked.connect(lambda: self.locate_node_requested.emit(snap.goal_node_id))
                self._inspector_layout.addWidget(loc_btn)
            self._add_divider()
            self._add_preparation_shortcuts()
            self._inspector_layout.addStretch(1)
            return

        if kind == "nucleus":
            phase = snap.find_phase(item_id) or snap.find_phase(snap.active_phase_id)
            if phase is None:
                self._add_section("阶段核心", "等待建立阶段")
                self._add_muted("新建阶段时可基于已有控制与输出资源自动生成标准定时方向默认行为。")
                btn = QPushButton("+ 新建首个阶段…", self._inspector_host)
                btn.setObjectName("SpatialPrimaryBtn")
                btn.clicked.connect(lambda: self._create_or_edit_phase(""))
                self._inspector_layout.addWidget(btn)
                self._inspector_layout.addStretch(1)
                return

            self._add_section("阶段细胞核 · DEFAULT BEHAVIOR", phase.title)
            if phase.is_supported_default:
                mode_label = "双击并长按 (double_tap_hold)" if phase.action_mode == "double_tap_hold" else "普通长按 (hold)"
                exec_label = "自然到期后连续执行 (continuous)" if phase.default_execution_mode == "continuous" else "单次周期 (once)"
                self._add_muted(
                    f"默认行为：定时方向保持 · {mode_label}（方向「{phase.direction}」，持续 {phase.hold_ms} ms）\n"
                    f"执行模式：{exec_label}\n"
                    f"阶段作用域：{phase.scope or '未显式声明'}\n"
                    f"安全状态：{'已授权实机输入' if (phase.allow_real_input and not phase.dry_run_only) else '演练模式 (dry_run_only=True)'}"
                )
            else:
                self._add_muted("该阶段未绑定可直接映射的定时方向默认行为。可在节点画布中定位并编辑。")

            if snap.battle_bound and phase.battle_switches:
                self._add_muted(f"真实战报（Run {snap.battle_run_id}）：可追溯切入本阶段 {phase.battle_switches} 次")

            focus_btn = QPushButton("聚焦深入本阶段细胞腔", self._inspector_host)
            focus_btn.clicked.connect(lambda _c=False, p=phase.phase_id: self.spatial_canvas.focus_phase(p))
            self._inspector_layout.addWidget(focus_btn)

            if phase.is_supported_default and phase.scope and phase.scope != "global":
                add_btn = QPushButton("+ 在本阶段生长条件任务…", self._inspector_host)
                add_btn.setObjectName("SpatialPrimaryBtn")
                add_btn.clicked.connect(lambda _c=False, p=phase.phase_id: self._add_conditional_task_for_phase(p))
                self._inspector_layout.addWidget(add_btn)

            if phase.is_supported_default:
                edit_btn = QPushButton("编辑阶段名称与默认行为…", self._inspector_host)
                edit_btn.clicked.connect(lambda _c=False, p=phase.phase_id: self._create_or_edit_phase(p))
                self._inspector_layout.addWidget(edit_btn)

            loc_btn = QPushButton("在节点画布定位阶段节点", self._inspector_host)
            loc_btn.clicked.connect(lambda _c=False, p=phase.phase_id: self.locate_node_requested.emit(p))
            self._inspector_layout.addWidget(loc_btn)
            self._add_divider()
            self._add_preparation_shortcuts()
            self._inspector_layout.addStretch(1)
            return

        if kind == "task":
            task = snap.find_task(item_id)
            if task is None:
                self._inspector_layout.addStretch(1)
                return
            self._add_section("条件任务器官 · CONDITIONAL TASK", task.name)
            if task.kind == "watched":
                self._add_muted(
                    f"① 感知来源：{task.observer_label}（{task.observer_kind} · {task.observer_resource_summary}）\n"
                    f"② 触发交接：采样 {task.interval_ms} ms · 连续新帧 ×{task.stable_hits} · 冷却 {task.cooldown_ms} ms · 优先级 {task.priority}\n"
                    f"③ 执行技能：{task.child_label}\n"
                    f"④ 验证与去向：{'切入阶段「' + task.target_phase_title + '」' if task.target_phase_title else '按原输入契约恢复默认行为'} · 失败出口「{task.failure_exit_label}」"
                )
            else:
                self._add_muted(
                    f"感知来源：{task.observer_label}（流程到达时判断）\n执行技能：{task.child_label}"
                )
            if task.check_label:
                self._add_muted(f"后验判断节点：{task.check_label}")

            zoom_btn = QPushButton("深入器官内部剖析（L3 语义缩放）", self._inspector_host)
            zoom_btn.clicked.connect(lambda _c=False, k=task.key: self.spatial_canvas.focus_task(k))
            self._inspector_layout.addWidget(zoom_btn)

            self._add_divider()
            self._add_section("真实运行战报 · L3 EVIDENCE")
            if task.battle:
                b = task.battle
                acc = b["accepted"] if b["accepted"] is not None else "未记录"
                lines = [
                    f"Run：{b['run_id']}",
                    f"已接纳交接：{acc}",
                    f"确认释放输入：{b['released']} 次",
                    f"确认返回：{b['returned']} 次（获准恢复 {b['resumed']} 次）",
                ]
                if b["effect"]:
                    lines.append(f"最近可追溯效果：{b['effect']}")
                self._add_muted("\n".join(lines))
            else:
                self._add_muted("当前蓝图版本尚无匹配运行证据（状态未知）。")

            self._add_divider()
            if task.child_instance_id:
                child_btn = QPushButton("进入子蓝图编辑内部动作 ↗", self._inspector_host)
                child_btn.setObjectName("SpatialPrimaryBtn")
                child_btn.clicked.connect(lambda _c=False, cid=task.child_instance_id: self.open_subblueprint_requested.emit(cid))
                self._inspector_layout.addWidget(child_btn)

            edit_btn = QPushButton("编辑触发条件与验证…", self._inspector_host)
            edit_btn.clicked.connect(lambda _c=False, oid=task.observer_id, k=task.key: self._edit_conditional_task(oid, k))
            self._inspector_layout.addWidget(edit_btn)

            loc_btn = QPushButton("在节点画布定位观察节点", self._inspector_host)
            loc_btn.clicked.connect(lambda _c=False, oid=task.observer_id: self.locate_node_requested.emit(oid))
            self._inspector_layout.addWidget(loc_btn)
            self._inspector_layout.addStretch(1)
            return

        if kind == "resources":
            self._add_section("资源与感知底座 · RESOURCES")
            rows = []
            for r in snap.resources:
                mark = "就绪" if r.count > 0 else ("缺失" if r.required else "可选")
                rows.append(f"• {r.label}：{r.count} 项（{mark}）")
            self._add_muted("\n".join(rows))
            btn = QPushButton("打开资源面板", self._inspector_host)
            btn.setObjectName("SpatialPrimaryBtn")
            btn.clicked.connect(lambda: self.open_panel_requested.emit("resources"))
            self._inspector_layout.addWidget(btn)
            self._inspector_layout.addStretch(1)
            return

        # Safety & Evidence Inspector
        self._add_section("安全终态与真实战报 · SAFETY & RECEIPT")
        if snap.battle_bound:
            rel_txt = "已确认释放" if snap.battle_input_release is True else (
                "释放未确认" if snap.battle_input_release is False else "未知"
            )
            lines = [
                f"Run ID：{snap.battle_run_id}（{'历史归档' if snap.battle_historical_override else '当前版本匹配'}）",
                f"终态：{snap.battle_run_state or '未知'}",
                f"输入释放：{rel_txt}",
                f"后验效果：{snap.battle_effect_state or 'UNVERIFIED'}",
                f"累计交接：{snap.battle_total_handoffs} · 释放 {snap.battle_total_releases} · 恢复 {snap.battle_total_resumes}",
            ]
            if snap.battle_error:
                lines.append(f"停止/失败原因：{snap.battle_error}")
            if snap.battle_provenance_warning:
                lines.append(snap.battle_provenance_warning)
            self._add_muted("\n".join(lines))
        else:
            self._add_muted("当前蓝图版本尚未产生绑定 Run 证据（状态未知）。\n所有异常、预算耗尽与人工停止均走唯一 Runner 终态输入释放并出具回执。")
        dbg_btn = QPushButton("打开调试中心查看完整战报", self._inspector_host)
        dbg_btn.setObjectName("SpatialPrimaryBtn")
        dbg_btn.clicked.connect(lambda: self.open_panel_requested.emit("runtime_debug"))
        self._inspector_layout.addWidget(dbg_btn)

    def _add_preparation_shortcuts(self) -> None:
        self._add_section("准备能力与资产")
        for label, key in (
            ("打开资源面板（模板 / 颜色 / 通道）", "resources"),
            ("创建新子蓝图模块…", "create_child"),
            ("打开教学面板（录制与审核能力）", "teaching"),
        ):
            btn = QPushButton(label, self._inspector_host)
            btn.clicked.connect(lambda _checked=False, k=key: self._handle_preparation(k))
            self._inspector_layout.addWidget(btn)


__all__ = [
    "CausalStepProjection",
    "LivingCellSpatialCanvas",
    "PartialAnchorItem",
    "PhaseOrganelle",
    "ResourcePodItem",
    "SpatialTaskSnapshot",
    "TaskOrganelle",
    "TaskSpatialWorkspace",
    "build_spatial_task_snapshot",
]
