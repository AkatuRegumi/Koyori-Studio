from __future__ import annotations

"""Formal Saved Blueprint authoring for Layer 5 training capture sources.

This module is data/workbench-side authoring only.  It creates ordinary Saved
Blueprint v2 documents that are later compiled by the standard compiler and
materialized by the existing capture product path.  It never carries a live
HWND/PID into the saved definition and never owns Runner/input authority.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.capture_source_registry import CAPTURE_SOURCE_SCHEMA, WINDOW_BINDING_SCHEMA
from automation_studio.io_transport_resources import CAPTURE_TRANSPORT_SCHEMA

TRAINING_CAPTURE_SOURCE_AUTHORING_SCHEMA = "training_capture_source_authoring_v0_1"
TRAINING_WINDOW_CAPTURE_CONTRACT = (
    "selected_visible_window_stable_windowbinding_saved_blueprint_v2_"
    "window_client_wgc_cpu_preview_no_hwnd_no_pid_no_fallback_no_runner_no_input_v0_1"
)
TRAINING_WINDOW_CAPTURE_PROVIDER_ID = "wgc_window"
TRAINING_WINDOW_CAPTURE_COORDINATE_SPACE = "window_client"


@dataclass(frozen=True, slots=True)
class TrainingWindowCaptureSelection:
    title: str
    window_class: str = ""
    process_executable: str = ""

    def validate(self) -> None:
        if not str(self.title or "").strip():
            raise ValueError("training window capture selection requires a visible window title")

    @classmethod
    def from_window_info(cls, info: Any) -> "TrainingWindowCaptureSelection":
        selection = cls(
            title=str(getattr(info, "title", "") or ""),
            window_class=str(getattr(info, "class_name", "") or ""),
            process_executable=str(getattr(info, "process_executable", "") or ""),
        )
        selection.validate()
        return selection

    def stable_fingerprint(self) -> str:
        payload = {
            "title": str(self.title or ""),
            "window_class": str(self.window_class or ""),
            "process_executable": str(self.process_executable or ""),
        }
        digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        return digest[:16]


@dataclass(frozen=True, slots=True)
class TrainingWindowCaptureBlueprintResult:
    path: Path
    selection_fingerprint: str
    provider_id: str = TRAINING_WINDOW_CAPTURE_PROVIDER_ID
    source_kind: str = "window_client"
    coordinate_space: str = TRAINING_WINDOW_CAPTURE_COORDINATE_SPACE
    schema: str = TRAINING_CAPTURE_SOURCE_AUTHORING_SCHEMA
    contract: str = TRAINING_WINDOW_CAPTURE_CONTRACT


def _node(node_id: str, spec: str, title: str, x: float, y: float, params: dict[str, Any] | None = None) -> BlueprintV2Node:
    return BlueprintV2Node(
        id=node_id,
        spec=spec,
        title=title,
        position=Position(float(x), float(y)),
        params=dict(params or {}),
    )


def _edge(edge_id: str, kind: str, src_node: str, src_port: str, dst_node: str, dst_port: str) -> BlueprintV2Edge:
    return BlueprintV2Edge(
        id=edge_id,
        kind=kind,
        src_node=src_node,
        src_port=src_port,
        dst_node=dst_node,
        dst_port=dst_port,
    )


def build_training_window_capture_blueprint(selection: TrainingWindowCaptureSelection) -> BlueprintV2Project:
    """Build one ordinary window-client WGC training capture Saved Blueprint.

    ``wgc_window`` is intentionally used instead of ``native_wgc_gpu_surface``:
    the Layer 5C labeling surface requires bounded CPU RGB preview bytes, while
    the sealed native WGC GPU provider contract explicitly forbids CPU readback.
    This is an explicit provider choice, never a fallback.
    """

    selection.validate()
    fingerprint = selection.stable_fingerprint()
    binding_domain_id = f"window_binding:koyori_training_{fingerprint}"
    source_domain_id = f"capture_source:koyori_training_{fingerprint}"
    transport_domain_id = f"capture_transport:koyori_training_wgc_{fingerprint}"

    nodes = [
        _node("start", "core.start", "Start", 0, 0),
        _node("window_binding_ref", "resource.window_binding", "Training Target Window", 0, 150, {"resource_id": "training_window_binding"}),
        _node("capture_source_ref", "resource.capture_source", "Training Window CaptureSource", 220, 150, {"resource_id": "training_capture_source"}),
        _node("capture_transport_ref", "resource.capture_transport", "Training WGC CaptureTransport", 440, 150, {"resource_id": "training_capture_transport"}),
        _node(
            "scene",
            "orchestrator.scene_state_source",
            "Training Window Frame Probe",
            260,
            0,
            {
                "source_id": "koyori_training_window_scene",
                "required_fresh": True,
                "capture_source_id": "",
                "observer_profile_id": "",
                "evidence_resolution_profile_id": "",
                "evidence_fusion_profile_id": "",
                "temporal_scene_profile_id": "",
                "perception_profile": {
                    "schema_version": "unified_perception_profile_v0_2",
                    "source_id": "koyori_training_window_client",
                    "coordinate_space": TRAINING_WINDOW_CAPTURE_COORDINATE_SPACE,
                    "frame_max_age_ms": 5000,
                    "event_ttl_ms": 5000,
                    "state_ttl_ms": 5000,
                    "target_loss_tolerance_frames": 0,
                    "minimum_confidence": 0.0,
                    "observers": [],
                    "diagnostics": {"telemetry": {"enabled": False}},
                    "observation_mode": "frame_probe_only",
                },
                "evidence_resolution_profile": {},
                "evidence_fusion_profile": {},
                "temporal_scene_profile": {},
            },
        ),
        _node("done", "core.log", "Training Window Capture Probe Complete", 520, -60, {"message": "Training window capture probe complete"}),
        _node("failed", "core.log", "Training Window Capture Probe Failed", 520, 80, {"message": "Training window capture probe failed closed"}),
    ]
    edges = [
        _edge("e_start_scene", "exec", "start", "success", "scene", "exec_in"),
        _edge("e_scene_done", "exec", "scene", "success", "done", "exec_in"),
        _edge("e_scene_failed", "exec", "scene", "failure", "failed", "exec_in"),
        _edge("r_capture_source", "resource", "capture_source_ref", "capture_source", "scene", "capture_source"),
        _edge("r_capture_transport", "resource", "capture_transport_ref", "capture_transport", "scene", "capture_transport"),
    ]
    resources = [
        BlueprintV2Resource(
            id="training_window_binding",
            resource_type="window_binding",
            name="Koyori Training Selected Window Binding",
            value={
                "schema": WINDOW_BINDING_SCHEMA,
                "binding_id": binding_domain_id,
                "title_match": {"mode": "exact", "value": str(selection.title).strip()},
                "window_class": str(selection.window_class or ""),
                "process_executable": str(selection.process_executable or ""),
                "selected_window_role": "primary",
                "ambiguity_policy": "fail_closed",
                "resource_revision": "rev-0001",
            },
            note="Stable saved identity only; no HWND/PID/live geometry is persisted.",
        ),
        BlueprintV2Resource(
            id="training_capture_source",
            resource_type="capture_source",
            name="Koyori Training Window Client CaptureSource",
            value={
                "schema": CAPTURE_SOURCE_SCHEMA,
                "source_id": source_domain_id,
                "source_kind": "window_client",
                "window_binding_id": binding_domain_id,
                "coordinate_space": TRAINING_WINDOW_CAPTURE_COORDINATE_SPACE,
                "roi": {"unit": "normalized", "x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
                "resource_revision": "rev-0001",
            },
            note="Backend-neutral selected window-client source for training preview.",
        ),
        BlueprintV2Resource(
            id="training_capture_transport",
            resource_type="capture_transport",
            name="Koyori Training Explicit WGC Window Transport",
            value={
                "schema": CAPTURE_TRANSPORT_SCHEMA,
                "transport_id": transport_domain_id,
                "provider_id": TRAINING_WINDOW_CAPTURE_PROVIDER_ID,
                "enabled": True,
                "allow_real_capture": True,
                "fallback_policy": "none",
                "settings": {
                    "schema_version": "explicit_wgc_window_capture_profile_v0_1",
                    "cursor_capture": False,
                    "draw_border": False,
                    "first_frame_timeout_ms": 5000,
                    "max_frame_wait_ms": 250,
                    "require_fresh_frame": True,
                },
                "resource_revision": "rev-0001",
            },
            note="Explicit CPU-RGB WGC preview transport. Native GPU WGC is not silently read back or used as fallback.",
        ),
    ]

    return BlueprintV2Project(
        schema="blueprint_v2",
        schema_version=1,
        name=f"Koyori Training Live Window Capture {fingerprint}",
        entry_node="start",
        settings={
            "real_input": False,
            "dry_run": True,
            "run_timeout_ms": 30000,
            "description": "Read-only selected window-client WGC capture source for Layer 5C labeling. No Runner/input authority.",
        },
        nodes=nodes,
        edges=edges,
        resources=resources,
        groups=[],
        watchers=[],
        meta={
            "safety_domain": "training_workbench_data_only",
            "training_live_capture_source": True,
            "capture_backend": TRAINING_WINDOW_CAPTURE_PROVIDER_ID,
            "capture_source_kind": "window_client",
            "coordinate_space": TRAINING_WINDOW_CAPTURE_COORDINATE_SPACE,
            "window_binding_saved_identity_only": True,
            "saved_hwnd": False,
            "saved_pid": False,
            "real_input": False,
            "runner_hotpath_changed": False,
            "frame_probe_only": True,
            "training_workbench_runner_authority": False,
            "training_workbench_input_authority": False,
            "training_capture_authoring_contract": TRAINING_WINDOW_CAPTURE_CONTRACT,
        },
    )


def author_training_window_capture_blueprint(
    selection: TrainingWindowCaptureSelection,
    output_path: str | Path,
) -> TrainingWindowCaptureBlueprintResult:
    selection.validate()
    path = Path(output_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    project = build_training_window_capture_blueprint(selection)
    save_blueprint_v2(project, path)
    return TrainingWindowCaptureBlueprintResult(
        path=path,
        selection_fingerprint=selection.stable_fingerprint(),
    )


__all__ = [
    "TRAINING_CAPTURE_SOURCE_AUTHORING_SCHEMA",
    "TRAINING_WINDOW_CAPTURE_CONTRACT",
    "TRAINING_WINDOW_CAPTURE_PROVIDER_ID",
    "TRAINING_WINDOW_CAPTURE_COORDINATE_SPACE",
    "TrainingWindowCaptureSelection",
    "TrainingWindowCaptureBlueprintResult",
    "build_training_window_capture_blueprint",
    "author_training_window_capture_blueprint",
]
