from __future__ import annotations

"""Canonical authoring for one reusable visual-target click module.

The helper materializes only ordinary Blueprint v2 resources, resource nodes,
RuntimePlan-compatible nodes and one canonical SubBlueprintInstance.  It never
adds a purpose-specific runtime operation, Qt-side execution path or second
Runner.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from typing import Any

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_authoring_contract import validate_blueprint_definition_document
from automation_studio.canonical_parent_instance_authoring import (
    CanonicalParentInstanceCreationPlan,
    apply_canonical_parent_instance_creation,
    plan_canonical_parent_instance_creation,
)
from automation_studio.capture_source_registry import CAPTURE_SOURCE_SCHEMA, WINDOW_BINDING_SCHEMA
from automation_studio.evidence_fusion import EVIDENCE_FUSION_PROFILE_SCHEMA
from automation_studio.evidence_resolution import EVIDENCE_RESOLUTION_PROFILE_SCHEMA
from automation_studio.io_transport_resources import CAPTURE_TRANSPORT_SCHEMA, OUTPUT_TRANSPORT_SCHEMA
from automation_studio.nodes import NodeRegistry
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
)
from automation_studio.temporal_scene_state import TEMPORAL_SCENE_STATE_PROFILE_SCHEMA

_OBSERVER_PROFILE_SCHEMA_V2 = "unified_perception_profile_v0_2"

VISUAL_TARGET_CLICK_MODULE_CONTRACT = (
    "canonical_visual_target_click_composite_saved_child_standard_resources_unique_runner_v0_1"
)
_STABLE_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class VisualTargetClickModuleRequest:
    module_id: str
    display_name: str = "视觉目标点击循环"
    title_match_mode: str = "contains"
    title_match_value: str = ""
    window_class: str = ""
    process_executable: str = ""
    target_rgb: tuple[int, int, int] = (110, 190, 235)
    tolerance: int = 12
    min_pixels: int = 48
    multi_instance: bool = True
    component_min_pixels: int = 48
    component_max_instances: int = 64
    click_count: int = 30
    max_cycles: int = 5000
    max_elapsed_ms: int = 120000
    wait_seconds: float = 0.005
    capture_provider_id: str = "native_wgc_gpu_surface"
    capture_host_executable: str = (
        "native/capture_host_wgc_gpu/bin/Release/automation_capture_host_wgc_gpu.exe"
    )
    output_backend_id: str = "bound_foreground_pyautogui"
    coordinate_space: str = "window_client"

    def validate(self) -> None:
        if not _STABLE_ID_RE.fullmatch(str(self.module_id or "")):
            raise ValueError(
                "module_id must start with an ASCII letter or underscore and contain only "
                "ASCII letters, digits and underscores"
            )
        if self.title_match_mode not in {"exact", "contains", "prefix", "suffix"}:
            raise ValueError(f"unsupported title_match_mode: {self.title_match_mode!r}")
        if not str(self.title_match_value or "").strip():
            raise ValueError("title_match_value is required")
        if not str(self.process_executable or "").strip() and not str(self.window_class or "").strip():
            raise ValueError("at least process_executable or window_class is required")
        if len(self.target_rgb) != 3 or any(int(item) < 0 or int(item) > 255 for item in self.target_rgb):
            raise ValueError("target_rgb must contain three values in range 0..255")
        if not 0 <= int(self.tolerance) <= 255:
            raise ValueError("tolerance must be in range 0..255")
        if int(self.min_pixels) < 1 or int(self.component_min_pixels) < 1:
            raise ValueError("pixel thresholds must be positive")
        if int(self.component_max_instances) < 1:
            raise ValueError("component_max_instances must be positive")
        if int(self.click_count) < 1:
            raise ValueError("click_count must be positive")
        if int(self.max_cycles) < int(self.click_count):
            raise ValueError("max_cycles must be at least click_count")
        if int(self.max_elapsed_ms) < 100:
            raise ValueError("max_elapsed_ms must be at least 100")
        if not 0.0 <= float(self.wait_seconds) <= 10.0:
            raise ValueError("wait_seconds must be in range 0..10")


@dataclass(frozen=True, slots=True)
class VisualTargetClickModuleCreationResult:
    child_path: Path
    child_project: BlueprintV2Project
    parent_plan: CanonicalParentInstanceCreationPlan


def _node(node_id: str, spec: str, title: str, x: float, y: float, params: dict[str, Any] | None = None) -> BlueprintV2Node:
    return BlueprintV2Node(
        id=node_id,
        spec=spec,
        title=title,
        position=Position(float(x), float(y)),
        params=deepcopy(params or {}),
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


def _revision(request: VisualTargetClickModuleRequest) -> str:
    payload = {
        "contract": VISUAL_TARGET_CLICK_MODULE_CONTRACT,
        "module_id": request.module_id,
        "ports": [("exec_in", "input", "exec", "exec"), ("success", "output", "exec", "exec")],
    }
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def build_visual_target_click_child_project(request: VisualTargetClickModuleRequest) -> BlueprintV2Project:
    request.validate()
    prefix = request.module_id
    binding_domain_id = f"window_binding:{prefix}"
    source_domain_id = f"capture_source:{prefix}"
    capture_transport_domain_id = f"capture_transport:{prefix}"
    output_transport_domain_id = f"output_transport:{prefix}"
    observer_profile_domain_id = f"observer_profile:{prefix}"
    resolution_profile_domain_id = f"evidence_resolution:{prefix}"
    fusion_profile_domain_id = f"evidence_fusion:{prefix}"
    policy_domain_id = f"supervised_policy:{prefix}"

    nodes = [
        _node("gate", "orchestrator.bounded_cycle_gate", "有界目标点击循环", 0, 0, {
            "max_cycles": int(request.max_cycles),
            "max_elapsed_ms": int(request.max_elapsed_ms),
            "max_dispatches": int(request.click_count),
            "complete_on_dispatch_budget": True,
        }),
        _node("scene", "orchestrator.scene_state_source", "观察视觉目标", 260, 0, {
            "source_id": f"{prefix}:scene",
            "required_fresh": True,
            "capture_source_id": "",
            "observer_profile_id": "",
            "evidence_resolution_profile_id": "",
            "evidence_fusion_profile_id": "",
            "temporal_scene_profile_id": "",
            "perception_profile": {},
            "evidence_resolution_profile": {},
            "evidence_fusion_profile": {},
            "temporal_scene_profile": {},
        }),
        _node("target", "target.from_scene_state", "读取新鲜目标中心", 540, 0, {
            "navigation_path": "navigation.target_position",
            "require_visible": True,
            "require_fresh": True,
            "offset_x": 0,
            "offset_y": 0,
        }),
        _node("click", "input.mouse_click", "点击目标", 820, 0, {
            "target_mode": "connected_action_target",
            "button": "left",
        }),
        _node("wait", "core.wait", "等待下一帧", 1080, 0, {"seconds": float(request.wait_seconds)}),
        _node("done", "core.log", "模块完成", 1340, -80, {
            "message": f"{request.display_name} completed after {int(request.click_count)} verified clicks"
        }),
        _node("failed", "core.fail", "模块失败", 1340, 120, {
            "reason": "VISUAL_TARGET_CLICK_MODULE_FAILED_CLOSED"
        }),
        _node("window_resource", "resource.window_binding", "目标窗口", 0, 340, {"resource_id": "window_binding"}),
        _node("capture_source_resource", "resource.capture_source", "窗口截图源", 220, 340, {"resource_id": "capture_source"}),
        _node("capture_transport_resource", "resource.capture_transport", "截图传输", 440, 340, {"resource_id": "capture_transport"}),
        _node("observer_profile_resource", "resource.observer_profile", "目标观察器", 660, 340, {"resource_id": "observer_profile"}),
        _node("resolution_profile_resource", "resource.evidence_resolution_profile", "证据解析", 880, 340, {"resource_id": "resolution_profile"}),
        _node("fusion_profile_resource", "resource.evidence_fusion_profile", "证据融合", 1100, 340, {"resource_id": "fusion_profile"}),
        _node("temporal_profile_resource", "resource.temporal_scene_profile", "时序状态", 1320, 340, {"resource_id": "temporal_profile"}),
        _node("output_transport_resource", "resource.output_transport", "输出传输", 820, 560, {"resource_id": "output_transport"}),
        _node("policy_resource", "resource.supervised_desktop_io_policy", "监督输入策略", 1040, 560, {"resource_id": "policy"}),
    ]

    edges = [
        _edge("e_gate_scene", "exec", "gate", "continue", "scene", "exec_in"),
        _edge("e_gate_done", "exec", "gate", "completed", "done", "exec_in"),
        _edge("e_gate_failed", "exec", "gate", "failure", "failed", "exec_in"),
        _edge("e_scene_target", "exec", "scene", "success", "target", "exec_in"),
        _edge("e_scene_failed", "exec", "scene", "failure", "failed", "exec_in"),
        _edge("d_scene_target", "data", "scene", "scene_state", "target", "scene_state"),
        _edge("e_target_click", "exec", "target", "success", "click", "exec_in"),
        _edge("e_target_wait", "exec", "target", "failure", "wait", "exec_in"),
        _edge("d_target_click", "data", "target", "target", "click", "target"),
        _edge("e_click_wait", "exec", "click", "success", "wait", "exec_in"),
        _edge("e_click_failed", "exec", "click", "failure", "failed", "exec_in"),
        _edge("e_wait_gate", "exec", "wait", "success", "gate", "exec_in"),
        _edge("e_wait_failed", "exec", "wait", "failure", "failed", "exec_in"),
        _edge("r_capture_source", "resource", "capture_source_resource", "capture_source", "scene", "capture_source"),
        _edge("r_capture_transport", "resource", "capture_transport_resource", "capture_transport", "scene", "capture_transport"),
        _edge("r_observer_profile", "resource", "observer_profile_resource", "observer_profile", "scene", "observer_profile"),
        _edge("r_resolution_profile", "resource", "resolution_profile_resource", "evidence_resolution_profile", "scene", "evidence_resolution_profile"),
        _edge("r_fusion_profile", "resource", "fusion_profile_resource", "evidence_fusion_profile", "scene", "evidence_fusion_profile"),
        _edge("r_temporal_profile", "resource", "temporal_profile_resource", "temporal_scene_profile", "scene", "temporal_scene_profile"),
        _edge("r_output", "resource", "output_transport_resource", "output_transport", "click", "output_transport"),
        _edge("r_policy", "resource", "policy_resource", "supervised_desktop_io_policy", "click", "supervised_desktop_io_policy"),
    ]

    resources = [
        BlueprintV2Resource(
            id="window_binding",
            resource_type="window_binding",
            name="目标窗口绑定",
            value={
                "schema": WINDOW_BINDING_SCHEMA,
                "binding_id": binding_domain_id,
                "title_match": {
                    "mode": request.title_match_mode,
                    "value": str(request.title_match_value).strip(),
                },
                "window_class": str(request.window_class or ""),
                "process_executable": str(request.process_executable or ""),
                "selected_window_role": "primary",
                "ambiguity_policy": "fail_closed",
                "resource_revision": "rev-0001",
            },
        ),
        BlueprintV2Resource(
            id="capture_source",
            resource_type="capture_source",
            name="目标窗口截图源",
            value={
                "schema": CAPTURE_SOURCE_SCHEMA,
                "source_id": source_domain_id,
                "source_kind": "window_client",
                "coordinate_space": request.coordinate_space,
                "roi": {"unit": "normalized", "x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
                "resource_revision": "rev-0001",
                "window_binding_id": binding_domain_id,
            },
        ),
        BlueprintV2Resource(
            id="capture_transport",
            resource_type="capture_transport",
            name="目标截图传输",
            value={
                "schema": CAPTURE_TRANSPORT_SCHEMA,
                "transport_id": capture_transport_domain_id,
                "provider_id": request.capture_provider_id,
                "enabled": True,
                "allow_real_capture": True,
                "fallback_policy": "none",
                "settings": {
                    "schema_version": "native_wgc_gpu_surface_profile_v0_1",
                    "host_executable": request.capture_host_executable,
                    "first_frame_timeout_ms": 5000,
                    "max_frame_wait_ms": 120,
                    "command_timeout_ms": 6500,
                    "surface_ttl_ms": 5000,
                    "cursor_capture": False,
                    "draw_border": False,
                    "max_host_surfaces": 4,
                    "require_gpu_only": True,
                } if request.capture_provider_id == "native_wgc_gpu_surface" else {},
                "resource_revision": "rev-0001",
            },
        ),
        BlueprintV2Resource(
            id="observer_profile",
            resource_type="observer_profile",
            name="目标观察器配置",
            value={
                "schema_version": _OBSERVER_PROFILE_SCHEMA_V2,
                "profile_id": observer_profile_domain_id,
                "source_id": f"{prefix}:observer",
                "coordinate_space": request.coordinate_space,
                "frame_max_age_ms": 1000,
                "event_ttl_ms": 1000,
                "state_ttl_ms": 1000,
                "target_loss_tolerance_frames": 0,
                "minimum_confidence": 0.35,
                "observation_mode": "observer_scene",
                "observer_evaluation_mode": "all",
                "observers": [{
                    "observer_id": "visual_target",
                    "observer_type": "rgb_color_region",
                    "enabled": True,
                    "params": {
                        "target_rgb": [int(item) for item in request.target_rgb],
                        "tolerance": int(request.tolerance),
                        "min_pixels": int(request.min_pixels),
                        "multi_instance": bool(request.multi_instance),
                        "component_connectivity": 8,
                        "component_min_pixels": int(request.component_min_pixels),
                        "component_max_instances": int(request.component_max_instances),
                        "component_density_threshold": 0.55,
                        "component_max_queries": 96,
                        "component_max_depth": 10,
                        "component_merge_gap_px": 1,
                    },
                    "output": {
                        "kind": "entity_position",
                        "entity_role": "target",
                        "entity_id": f"{prefix}:visual_target",
                    },
                }],
                "diagnostics": {},
                "capture_backend": {},
                "scope": {},
                "model_binding": {},
            },
        ),
        BlueprintV2Resource(
            id="resolution_profile",
            resource_type="evidence_resolution_profile",
            name="目标证据解析配置",
            value={
                "schema_version": EVIDENCE_RESOLUTION_PROFILE_SCHEMA,
                "profile_id": resolution_profile_domain_id,
                "required_coordinate_space": request.coordinate_space,
                "max_evidence_age_ms": 1000,
                "minimum_confidence": 0.35,
                "low_confidence_status": "held",
                "required_scope": "perception",
                "required_source_type": "observer",
                "require_frame_match": True,
                "require_generation_match": True,
            },
        ),
        BlueprintV2Resource(
            id="fusion_profile",
            resource_type="evidence_fusion_profile",
            name="目标证据融合配置",
            value={
                "schema_version": EVIDENCE_FUSION_PROFILE_SCHEMA,
                "profile_id": fusion_profile_domain_id,
                "observer_id_priorities": {"visual_target": 10},
                "observer_type_priorities": {"rgb_color_region": 10},
                "default_priority": 0,
                "position_merge_distance_px": 12.0,
                "position_conflict_mode": "held",
                "scalar_merge_tolerance": 0.02,
                "scalar_conflict_mode": "held",
                "presence_conflict_mode": "priority_winner",
            },
        ),
        BlueprintV2Resource(
            id="temporal_profile",
            resource_type="temporal_scene_profile",
            name="目标时序配置",
            value={
                "schema_version": TEMPORAL_SCENE_STATE_PROFILE_SCHEMA,
                "enabled": False,
                "association_distance_px": 48.0,
                "replacement_distance_px": 160.0,
                "loss_tolerance_frames": 0,
                "max_retained_age_ms": 750,
                "allow_spatial_reassociation": True,
                "reset_on_source_identity_change": True,
                "selection_policy": "sticky_confidence_continuity",
            },
        ),
        BlueprintV2Resource(
            id="output_transport",
            resource_type="output_transport",
            name="目标点击输出传输",
            value={
                "schema": OUTPUT_TRANSPORT_SCHEMA,
                "transport_id": output_transport_domain_id,
                "backend_id": request.output_backend_id,
                "enabled": True,
                "fallback_policy": "none",
                "settings": {},
                "resource_revision": "rev-0001",
            },
        ),
        BlueprintV2Resource(
            id="policy",
            resource_type="supervised_desktop_io_policy",
            name="目标点击监督策略",
            value={
                "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
                "policy_id": policy_domain_id,
                "mode": SUPERVISED_DESKTOP_REAL_MODE,
                "capture_scope": "window",
                "window_binding_id": binding_domain_id,
                "monitor_index": 0,
                "allowed_actions": ["mouse_click"],
                "allowed_coordinate_spaces": [request.coordinate_space],
                "max_actions": int(request.click_count),
                "max_total_duration_ms": int(request.max_elapsed_ms),
                "max_target_age_ms": 1000,
                "require_fresh_action_target": True,
                "require_operator_presence": True,
                "require_emergency_stop": True,
                "allow_human_takeover": True,
                "resource_revision": "rev-0001",
                "max_actions_per_second": 20,
                "max_action_burst": 1,
            },
        ),
    ]

    interface = BlueprintInterfaceDefinition(
        interface_id=f"{prefix}_visual_target_click_interface",
        definition_document_id=f"definition.visual_target_click.{prefix}",
        revision_or_hash=_revision(request),
        description=(
            "Reusable visual target click loop. Internals are normal Blueprint v2 nodes and first-class resources."
        ),
        ports=[
            BlueprintInterfacePort(
                interface_port_id="exec_in",
                display_name="开始",
                direction="input",
                edge_kind="exec",
                port_type="exec",
                required=True,
            ),
            BlueprintInterfacePort(
                interface_port_id="success",
                display_name="完成",
                direction="output",
                edge_kind="exec",
                port_type="exec",
                required=False,
            ),
        ],
        bindings=[
            BlueprintInterfaceBinding("exec_in", "gate", "exec_in"),
            BlueprintInterfaceBinding("success", "done", "success"),
        ],
    )
    return BlueprintV2Project(
        name=str(request.display_name or request.module_id),
        entry_node="gate",
        nodes=nodes,
        edges=edges,
        resources=resources,
        blueprint_interface=interface,
        settings={"max_steps": max(5000, int(request.max_cycles) * 4), "dry_run": False, "real_input": True},
        meta={
            "authoring_contract": VISUAL_TARGET_CLICK_MODULE_CONTRACT,
            "composite_module_kind": "visual_target_click_loop",
            "no_purpose_specific_runtime": True,
            "no_hardcoded_action_coordinates": True,
            "first_class_scene_profile_resources": True,
        },
    )


def create_visual_target_click_module(
    parent_project: BlueprintV2Project,
    *,
    parent_path: str | Path,
    registry: NodeRegistry,
    request: VisualTargetClickModuleRequest,
    position: Position | None = None,
) -> VisualTargetClickModuleCreationResult:
    """Create a saved canonical child and return a validated parent mutation plan.

    Parent mutation is intentionally deferred.  The caller can open one undo
    transaction and apply ``result.parent_plan`` only after this function has
    completed successfully.
    """

    request.validate()
    parent_file = Path(parent_path).resolve(strict=False)
    if not parent_file.name:
        raise ValueError("a saved parent Blueprint path is required")
    child_dir = parent_file.parent / "modules"
    child_path = child_dir / f"{request.module_id}.blueprint_v2.json"
    if child_path.exists():
        raise FileExistsError(f"module definition already exists: {child_path}")

    child = build_visual_target_click_child_project(request)
    validate_blueprint_definition_document(child, registry, source_path=child_path).require_ok()

    child_dir.mkdir(parents=True, exist_ok=True)
    temp_path = child_path.with_name(f".{child_path.name}.tmp")
    try:
        save_blueprint_v2(child, temp_path)
        reloaded = load_blueprint_v2(temp_path)
        validate_blueprint_definition_document(reloaded, registry, source_path=temp_path).require_ok()
        os.replace(temp_path, child_path)
        plan = plan_canonical_parent_instance_creation(
            parent_project,
            parent_path=parent_file,
            child_path=child_path,
            registry=registry,
            reference_id=request.module_id,
            instance_id=f"{request.module_id}_instance",
            display_name=request.display_name,
            position=deepcopy(position or Position()),
        )
        candidate = deepcopy(parent_project)
        apply_canonical_parent_instance_creation(candidate, plan)
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        if child_path.exists():
            child_path.unlink()
        raise

    return VisualTargetClickModuleCreationResult(
        child_path=child_path,
        child_project=child,
        parent_plan=plan,
    )


__all__ = [
    "VISUAL_TARGET_CLICK_MODULE_CONTRACT",
    "VisualTargetClickModuleRequest",
    "VisualTargetClickModuleCreationResult",
    "build_visual_target_click_child_project",
    "create_visual_target_click_module",
]
