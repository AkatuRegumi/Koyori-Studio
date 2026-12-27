"""Local projections, recorded replay and review-only proposals for the Koyori MCP server."""
from __future__ import annotations

from base64 import b64encode
from collections import Counter
from collections.abc import Mapping
import heapq
import json
import os
from pathlib import Path
import re
import sys
from threading import Lock
from time import monotonic, time
from uuid import uuid4

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.activity_ledger import QUERY_LINEAGE, file_sha256
from automation_studio.blueprint_live_patch import (
    BlueprintPatchProposalStore, build_stage_context_packet, canonical_blueprint_sha256,
    preview_blueprint_patch, preview_new_blueprint, preview_outline_stage_fill_patch, public_blueprint_fields,
)
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.brain_provider_host import BrainProviderRegistry
from automation_studio.brain_task_session import TERMINAL_STATES
from automation_studio.canonical_application_run_service import CanonicalApplicationAdmissionError
from automation_studio.computer_use_action import ComputerUseRejection
from automation_studio.computer_use_brain_loop import ComputerUseBrainLoop
from automation_studio.external_computer_use_grant import (
    load_active_external_computer_use_grant, resolve_grant_policy,
)
from automation_studio.external_integration_host import create_default_bounded_external_integration_host
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.learned_behavior_library import read_bounded_metadata_file
from automation_studio.learned_capability_composition import (
    draft_capability_plan, prepare_composed_blueprint, resolve_goal_request,
)
from automation_studio.learned_capability_manifest import load_learned_capability_manifest
from automation_studio.learned_capability_registry import create_default_learned_capability_registry_repository
from automation_studio.l2_replay_variant_comparison import compare_replay_variants
from automation_studio.recognition_repair import (
    analyze_recognition_repair, read_recognition_repair_source, recognition_repair_operations,
)
from automation_studio.replay_capture_provider import verify_blueprint_replay, write_replay_report
from automation_studio.resident_local_control import (
    CONTROL_ACTIVITY_LEDGER_QUERY, CONTROL_ACTIVITY_LEDGER_RECENT, CONTROL_ACTIVITY_LEDGER_STATUS,
    CONTROL_COGNITION_BELIEF_EVALUATE, CONTROL_COGNITION_SEMANTIC_COMPOSITION, CONTROL_HEALTH,
    CONTROL_PRACTICE_EPISODE_QUERY, CONTROL_PRACTICE_PERMISSION_PROFILES,
    CONTROL_PRACTICE_SESSION_CANCEL, CONTROL_PRACTICE_SESSION_START, CONTROL_PRACTICE_SESSION_STATUS,
    CONTROL_RUN_COMMAND, CONTROL_RUN_SNAPSHOT, CONTROL_SAFETY_STATUS,
    CONTROL_SUBMIT_SAVED_BLUEPRINT, CONTROL_WINDOW_TARGET_SNAPSHOT, ResidentLocalControlClient,
)
from automation_studio.practice_control_center import (
    build_practice_goal_spec, build_practice_session_request_from_profile,
)
from automation_studio.resident_product_process import default_resident_state_dir
from automation_studio.resource_manager import PATH_KEYS, _is_probably_path, _walk_values
from automation_studio.run_reports import (
    cached_canonical_run_summary, read_canonical_run_evidence, read_canonical_run_summary, resolve_canonical_run_evidence_path,
)
from automation_studio.run_health_summary import (
    NAVIGATION_NODES, public_task_progress, run_health_from_counts, summarize_canonical_run,
)
from automation_studio.run_storage_settings import resolve_canonical_run_output_dir, resolve_runs_root
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.runtime_plan.recognition_flight_recorder import public_recognition_health
from automation_studio.structured_state_provider import MEMORY_OBSERVER_TYPE, OBSERVER_TYPE
from provider_workers.computer_use_protocol import ACTION_FIELDS, PROPOSAL_SCHEMA


_ROOT = Path(__file__).resolve().parents[1]
_BLUEPRINT_SUFFIX = ".blueprint_v2.json"
_FRAME_EXTENSIONS = {".png", ".jpg", ".jpeg"}
_REPLAY_TIME_MS = 30_000
_REPLAY_MAX_STEPS = 2_000
_REPORT_MAX_BYTES = 24 * 1024 * 1024
_CLEANUP_FIELDS = ("cleanup_complete", "terminal_input_release_confirmed")


class KoyoriMcpGatewayError(ValueError):
    def __init__(self, code: str, **details):
        super().__init__(code)
        self.code = code
        self.details = details


class _ReplayDeadline:
    def __init__(self):
        self.end = monotonic() + _REPLAY_TIME_MS / 1000

    def is_set(self):
        return monotonic() >= self.end


def _limit(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise KoyoriMcpGatewayError("MCP_LIMIT_OUT_OF_RANGE")
    return value


def _fields(value, *keys):
    return {key: value[key] for key in keys if key in value}


def _visible(path):
    return not path.name.startswith((".", "~")) and not path.name.endswith((".tmp", ".bak"))


def _process_elevated() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _identifier(value):
    """Report identifier, never free-form logs, arguments or error bodies."""
    return value if isinstance(value, str) and re.fullmatch(r"[\w.:/-]{1,200}", value) else ""


def koyori_mcp_server_client_config(project_root: str | Path = _ROOT) -> dict:
    root = Path(project_root).resolve()
    return {"mcpServers": {"koyori": {
        "command": sys.executable, "args": [
            "-u", str(root / "integration_workers" / "koyori_mcp_server.py"), "--project-root", str(root),
        ], "cwd": str(root),
    }}}


class KoyoriMcpGateway:
    """An external request can choose among local evidence, not grant itself authority."""

    def __init__(self, project_root=_ROOT, *, runs_root=None, project_home_store=None,
                 external_integration_host=None, brain_provider_registry_path=None,
                 resident_client_factory=None, allowed_roots=(), resident_state_dir=None,
                 computer_use_application=None, computer_use_capture=None,
                 computer_use_windows=None, computer_use_services=None,
                 computer_use_activity_factory=None):
        self.project_root = Path(project_root).resolve()
        self._runs_root = Path(runs_root).resolve() if runs_root is not None else None
        self.examples_root = self._project_directory("examples")
        self.allowed_roots = tuple(Path(root).resolve() for root in allowed_roots)
        resident_state = (Path(resident_state_dir).expanduser().resolve()
                          if resident_state_dir is not None else default_resident_state_dir(cwd=self.project_root))
        self.resident_state_dir = resident_state
        self.patch_store = BlueprintPatchProposalStore(resident_state)
        self.project_home_store = project_home_store or KoyoriProjectHomeStore(resident_state)
        self.external_integration_host = external_integration_host
        self.brain_provider_registry_path = (
            Path(brain_provider_registry_path) if brain_provider_registry_path is not None
            else self.project_root / "config" / "resident_brain_provider_registry.json"
        )
        self.resident_client_factory = resident_client_factory or (
            lambda: ResidentLocalControlClient(resident_state, timeout_s=1)
        )
        self._cu_application = computer_use_application
        self._cu_capture = computer_use_capture
        self._cu_windows = computer_use_windows
        self._cu_services = computer_use_services
        self._cu_activity_factory = computer_use_activity_factory
        self._cu_lock = Lock()
        self._cu_loop: ComputerUseBrainLoop | None = None
        self._cu_last_session: ComputerUseBrainLoop | None = None
        self._cu_grant_id: str = ""

    def close(self) -> None:
        with self._cu_lock:
            loop, self._cu_loop, self._cu_grant_id = self._cu_loop, None, ""
            self._cu_last_session = None
        if loop is not None:
            loop.close()

    @property
    def runs_root(self) -> Path:
        return self._runs_root or resolve_runs_root(self._project_directory("runs"))

    def _project_directory(self, name):
        path = (self.project_root / name).resolve()
        if not path.is_relative_to(self.project_root):
            raise KoyoriMcpGatewayError("MCP_PATH_OUTSIDE_ALLOWED_ROOTS")
        return path

    def _roots(self, entries):
        roots = {self.examples_root: "examples", self.runs_root: "runs"}
        for entry in entries:
            roots.setdefault(Path(entry.manifest_path).parent, f"project:{entry.project_id}")
        for index, path in enumerate(self.allowed_roots, 1):
            roots.setdefault(path, f"allowed:{index}")
        return roots

    def _root_summary(self, roots):
        return [
            {"label": label, "relative_path": root.relative_to(self.project_root).as_posix()
             if root.is_relative_to(self.project_root) else None}
            for root, label in roots.items()
        ]

    def _path(self, raw, roots, *, base=None):
        candidate = Path(raw)
        if not (str(candidate).startswith(("\\\\", "//")) or (candidate.drive and not candidate.is_absolute())
                or (base is None and ".." in candidate.parts)):
            path = (Path(base or self.project_root) / candidate).resolve()
            if any(path.is_relative_to(root) for root in roots):
                return path
        raise KoyoriMcpGatewayError(
            "MCP_PATH_OUTSIDE_ALLOWED_ROOTS", allowed_roots=self._root_summary(roots),
            hint="Choose a path under an allowed root. Relative paths are workspace-relative.",
        )

    def _entries(self):
        return self.project_home_store.load(read_only=True).entries[:self.project_home_store.recent_limit]

    def _blueprint_files(self, root, roots):
        for directory, subdirs, files in os.walk(root):
            parent = Path(directory)
            subdirs[:] = sorted(name for name in subdirs if _visible(parent / name)
                                and (parent / name).resolve() == parent / name)
            for name in sorted(files):
                path = parent / name
                if name.casefold().endswith(_BLUEPRINT_SUFFIX) and _visible(path):
                    if path.resolve().is_relative_to(root) and path.is_file():
                        yield {"path": str(path), "name": name[:-len(_BLUEPRINT_SUFFIX)], "root": roots[root]}

    def _inspect_blueprint_scope(self, blueprint, roots, *, replay=False, candidate=None):
        if not blueprint.name.casefold().endswith(_BLUEPRINT_SUFFIX) or (candidate is None and not blueprint.is_file()):
            raise KoyoriMcpGatewayError("MCP_BLUEPRINT_FILE_REQUIRED")
        pending, visited = [blueprint], set()
        while pending:
            source = pending.pop()
            if source in visited:
                continue
            visited.add(source)
            if source != blueprint and not source.is_file():
                raise KoyoriMcpGatewayError("MCP_BLUEPRINT_FILE_REQUIRED")
            project = candidate if source == blueprint and candidate is not None else load_blueprint_v2(source)
            if source == blueprint:
                root_project = project
            data = project if isinstance(project, dict) else project.to_dict()
            for _, key, value in _walk_values(data):
                if replay and key == "observer_type" and value in {MEMORY_OBSERVER_TYPE, OBSERVER_TYPE}:
                    raise KoyoriMcpGatewayError("MCP_REPLAY_LIVE_OBSERVER_FORBIDDEN")
                if value and (key in {"path", "relative_path"} or
                              ((key in PATH_KEYS or key.endswith("_path")) and _is_probably_path(value))):
                    self._path(value, roots, base=source.parent)
            refs = data.get("subblueprints", [])
            if isinstance(refs, list):
                for ref in refs:
                    if isinstance(ref, dict) and isinstance(ref.get("path"), str) and ref["path"]:
                        pending.append(self._path(ref["path"], roots, base=source.parent))
        return root_project

    def koyori_authoring_guide(self, topic: str = "all") -> dict[str, object]:
        """Read the authoring guide for all, layers, export_effect, task_flow, composition, visual_aim or goal_planning."""
        from automation_studio.nodes import default_registry

        if topic not in {"all", "layers", "export_effect", "task_flow", "composition", "visual_aim", "goal_planning"}:
            raise KoyoriMcpGatewayError("MCP_AUTHORING_GUIDE_TOPIC_INVALID")
        guide: dict[str, object] = {
            "ok": True, "real_input": False, "topic": topic,
            "review": {
                "new_and_composed": "新蓝图与组合提案须在 Koyori Home 人工确认后保存。",
                "patch": "从 Koyori Home 审阅已有蓝图补丁，再交给 Blueprint Studio 人工合入并保存。",
                "publish": "能力入库须经实际运行获得 VERIFIED 效果结论，再由用户人工批准。",
                "run_status": "execution_completed 表示执行正常完成。效果结论请单独读取 effect_verdict。",
            },
        }
        export_tool = self.koyori_export_computer_use_blueprint.__name__
        catalog_tool = self.koyori_query_authoring_catalog.__name__
        composition_tools = [
            self.koyori_query_learned_capabilities.__name__,
            self.koyori_propose_composed_blueprint.__name__,
            self.koyori_propose_blueprint_patch.__name__,
        ]
        if topic in {"all", "layers"}:
            guide["layers"] = [
                {"level": "L1", "purpose": "授权探索与识别驱动导出", "topic": "export_effect", "tools": [
                    self.koyori_computer_use_status.__name__, self.koyori_computer_use_start.__name__,
                    self.koyori_computer_use_observe.__name__, self.koyori_computer_use_act.__name__,
                    self.koyori_computer_use_stop.__name__, export_tool,
                ]},
                {"level": "L2", "purpose": "用已注册节点编排任务、监测、识别与效果验证",
                 "topic": "task_flow", "tools": [catalog_tool]},
                {"level": "L3", "purpose": "按精确版本发现并组合已批准能力，按需提交补丁",
                 "topic": "composition", "tools": composition_tools},
                {"level": "L4", "purpose": "以目标驱动方式复用自主规划、信念侦察、环境观测定义与受监督逐步执行（无需逐帧截图指挥）",
                 "topic": "goal_planning", "tools": [
                     self.koyori_plan_autonomous_goal.__name__,
                     self.koyori_evaluate_belief_scouting.__name__,
                     self.koyori_propose_observation_environment.__name__,
                     self.koyori_query_practice_permissions.__name__,
                     self.koyori_start_supervised_goal.__name__,
                     self.koyori_get_practice_status.__name__,
                     self.koyori_stop_practice_session.__name__,
                 ]},
            ]
        if topic in {"all", "export_effect"}:
            guide["export_effect"] = {
                "tool": export_tool,
                "arguments": {
                    "target_blueprint_path": "examples/replay.blueprint_v2.json",
                    "targeting_mode": "recognition", "template_threshold": 0.95, "step_settle_ms": 250,
                },
                "effect_verification_examples": [
                    {"kind": "template_present", "template_path": "examples/effect.png"},
                    {"kind": "template_absent", "template_path": "examples/effect.png"},
                    {"kind": "ocr_text", "region": {"x": 0, "y": 0, "width": 160, "height": 40},
                     "expected_text": "Ready"},
                ],
                "usage": "可择一填入 effect_verification，在最后一次键盘操作或识别点击后验证效果。"
                         "模板使用已存在的相对 PNG 路径。OCR 区域使用采集帧内像素。",
            }
        if topic in {"all", "task_flow"}:
            from automation_studio.blueprint_v2 import (
                BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource,
            )

            input_example = BlueprintV2Project(
                name="Bounded desktop input", entry_node="start",
                nodes=[
                    BlueprintV2Node("start", "core.start"),
                    BlueprintV2Node("keyboard", "input.hotkey", params={"keys": "w+shift", "hold_ms": 120}),
                    BlueprintV2Node("mouse", "input.mouse_move_relative", params={"dx": 120, "dy": -40, "steps": 4}),
                    BlueprintV2Node("output", "resource.output_transport", params={"resource_id": "output"}),
                ],
                edges=[
                    BlueprintV2Edge("start_keyboard", "exec", "start", "success", "keyboard", "exec_in"),
                    BlueprintV2Edge("keyboard_mouse", "exec", "keyboard", "success", "mouse", "exec_in"),
                    BlueprintV2Edge("output_keyboard", "resource", "output", "output_transport", "keyboard", "output_transport"),
                    BlueprintV2Edge("output_mouse", "resource", "output", "output_transport", "mouse", "output_transport"),
                ],
                resources=[BlueprintV2Resource("output", "output_transport", "Dry Run", {
                    "schema": "output_transport_resource_v0_1", "transport_id": "authoring.example.output",
                    "backend_id": "dry_run", "enabled": True, "fallback_policy": "none", "settings": {},
                })],
            )
            guide["task_flow"] = {
                "catalog_tool": catalog_tool,
                "input_blueprint_example": input_example.to_dict(),
                "usage": "将节点写入 Saved Blueprint v2，经正式校验、编译与 Runner 执行。"
                         "用目录工具查询参数和端口详情。",
                "nodes": [
                    {"spec_id": spec.spec_id, "parameter_names": [param.name for param in spec.params]}
                    for spec in default_registry().authoring_all()
                    if spec.spec_id.startswith(("task.", "watcher.", "vision."))
                    or spec.spec_id == "perception.verify_action_effect"
                ],
            }
        if topic in {"all", "composition"}:
            guide["composition"] = {
                "tools": composition_tools,
                "optional_arguments": {
                    "repeat_count": {"default": 1, "min": 1, "max": 100},
                    "round_wait_ms": {"default": 0, "min": 0, "max": 30000},
                    "max_recovery_attempts": {"default": 0, "min": 0, "max": 5},
                },
                "optional_step_arguments": {
                    "repeat_count": {"default": 1, "min": 1, "max": 10},
                    "wait_ms": {"default": 0, "min": 0, "max": 30000},
                    "inputs": "仅可绑定能力清单声明的数据标量，按端口 ID 传值",
                    "max_retries": {"default": 0, "min": 0, "max": 3},
                    "retry_wait_ms": {"default": 0, "min": 0, "max": 10000},
                    "recovery_capability_id": "已批准的精确能力 ID，须与 recovery_revision 一起指定",
                    "recovery_revision": "恢复能力的精确 revision",
                },
                "usage": "从查询结果选取精确的 capability_id 与 revision，按执行顺序传给组合工具的 capabilities。"
                         "重复轮数大于 1 时，轮间等待只发生在两轮之间。"
                         "恢复需设置全程预算与至少一个步骤的重试次数，仅处理实测识别未命中或等待超时。"
                         "对保存后的组合蓝图可另提 Typed Patch。",
            }
        if topic in {"all", "visual_aim"}:
            from automation_studio.visual_aim import MAX_VISUAL_AIM_MOVES, build_visual_aim_blueprint

            guide["visual_aim"] = {
                "blueprint_payload": build_visual_aim_blueprint().to_dict(),
                "max_steps": {"default": 12, "min": 1, "max": MAX_VISUAL_AIM_MOVES},
                "usage": "准备相对路径 target.png 和正式窗口绑定，骨架默认干跑。每次移动后重新采集，"
                         "门控最多 12 次相对移动，最后一次移动后仍可观测是否已对准。"
                         "YOLO 可用同一 result 端口替换模板识别。真机须按正式输入策略独立准入。",
                "after_alignment": "如需继续按键，在 aligned 的 true 分支接 input.hotkey，"
                                   "按授权配置 keys 和 20–2000 ms 的 hold_ms。",
            }
        if topic in {"all", "goal_planning"}:
            guide["goal_planning"] = {
                "workflow": [
                    "1. 调用 koyori_plan_autonomous_goal 只读查询目标的可行自主路线、缺失场景事实或语义导航候选（零输入）。",
                    "2. 调用 koyori_query_practice_permissions 读取本地已提交且有效的 PP1 授权档案（外部无权创建或修改 PP1）。",
                    "3. 如需执行，经本地外部接管授权后调用 koyori_start_supervised_goal，将目标交给 Resident AP1 与唯一 Runner。",
                    "4. 调用 koyori_get_practice_status 轮询进度、效果证据与终态；需要时调用 koyori_stop_practice_session 停止。",
                ],
                "navigation_goal_example": {
                    "kind": "semantic_navigation_target",
                    "target_role": "portal",
                    "selection_rule": "nearest_to_player",
                    "avoid_roles": ["obstacle", "hazard"],
                    "stop_radius_px": 24,
                    "arrival_effect_predicate": {
                        "scene_path": "facts.portal_reached", "operator": "eq", "expected": True,
                    },
                },
                "authority_boundary": "规划与状态查询恒为只读（execution_authority=False）。"
                                      "执行仍受本地外部授权、PP1 档案、窗口身份、唯一 Runner 与终态释键约束。",
            }
        return guide

    def koyori_query_authoring_catalog(self, query: str = "", kind: str = "all",
                                       blueprint_path: str = "", limit: int = 40) -> dict[str, object]:
        """Search active NodeSpecs, backends, project resources and visual anchors, with a limit per category.

        kind: all, nodes, input_backends, output_backends, capture_backends, observers, resources, anchors.
        """
        from automation_studio.capture_transport_authoring import CaptureTransportAuthoringCatalog
        from automation_studio.evidence_resolution import BBOX_ANCHORS
        from automation_studio.input_backend_registry import default_input_backend_descriptor_registry
        from automation_studio.nodes import default_registry
        from automation_studio.unified_perception import ObserverRuntimeRegistry

        limit = _limit(limit, 100)
        if len(query) > 512:
            raise KoyoriMcpGatewayError("MCP_QUERY_TOO_LONG")
        kinds = {"nodes", "input_backends", "output_backends", "capture_backends", "observers", "resources", "anchors"}
        if kind != "all" and kind not in kinds:
            raise KoyoriMcpGatewayError("MCP_AUTHORING_KIND_INVALID")
        entries = self._entries()
        roots = self._roots(entries)
        path = self._path(blueprint_path, roots) if blueprint_path else None
        project = self._inspect_blueprint_scope(path, roots) if path is not None else None
        terms = query.casefold().split()
        result = {"ok": True, "real_input": False}

        def include(name, rows):
            result[name] = [row for row in rows if all(
                term in json.dumps(row, ensure_ascii=False).casefold() for term in terms
            )][:limit]

        if kind in {"all", "nodes"}:
            include("nodes", ({
                "spec": spec.spec_id, "name": spec.label, "category": spec.category,
                "params": [_fields(param.to_dict(), "name", "param_type", "required", "choices", "min_value", "max_value")
                           for param in spec.params],
                "ports": [_fields(port.to_dict(), "name", "direction", "port_type", "layer", "required")
                          for port in (*spec.inputs, *spec.outputs) if port.authoring_visible],
            } for spec in default_registry().authoring_all()))
        if kind in {"all", "input_backends", "output_backends"}:
            registry = default_input_backend_descriptor_registry()
            name = kind if kind != "all" else "input_backends"
            include(name, (_fields(registry.require(backend).to_dict(), "backend_id", "label", "supported_actions",
                                   "capabilities", "actuation_target_scope", "managed_transport_settings")
                           for backend in registry.ids()))
            if kind == "all":
                result["output_backends"] = result["input_backends"]
        if kind in {"all", "capture_backends"}:
            include("capture_backends", (_fields(provider, "provider_id", "label", "source_kinds", "coordinate_spaces")
                                         for provider in CaptureTransportAuthoringCatalog().snapshot()["providers"]))
        if kind in {"all", "observers"}:
            include("observers", ({"observer_type": observer} for observer in ObserverRuntimeRegistry().supported_types))
        if kind in {"all", "resources", "anchors"}:
            resources = self._authoring_resources(project, path, roots) if project is not None else []
            if path is not None:
                resources.extend(self._project_authoring_assets(path, roots, entries))
            if kind != "anchors":
                include("resources", resources)
            if kind != "resources":
                include("anchors", [{"anchor": anchor} for anchor in sorted(BBOX_ANCHORS)] +
                        [row for row in resources if row["resource_type"] in {"visual_anchor", "visual_exemplar"}
                         or "anchor" in row])
        return result

    def _project_authoring_assets(self, path, roots, entries):
        from automation_studio.koyori_project_asset_index import KoyoriProjectAssetIndexStore
        from automation_studio.koyori_project_manifest import load_koyori_project_manifest

        entry = max((entry for entry in entries if path.is_relative_to(Path(entry.manifest_path).parent)),
                    key=lambda item: len(Path(item.manifest_path).parts), default=None)
        if entry is None:
            return []
        manifest = load_koyori_project_manifest(self._path(entry.manifest_path, roots))
        store = KoyoriProjectAssetIndexStore(manifest)
        self._path(store.path, roots)
        if not store.path.is_file():
            return []
        reusable = {"region", "template_image", "observer_profile", "observation_profile",
                    "scene_entity", "visual_anchor", "visual_exemplar"}
        rows = []
        for asset in store.load(read_only=True).index.assets:
            if asset.asset_kind not in reusable:
                continue
            row = {"resource_id": asset.asset_id, "resource_type": asset.asset_kind, "name": asset.display_name[:120],
                   "project_id": entry.project_id}
            if asset.locator.relative_path:
                self._path(asset.locator.relative_path, roots, base=manifest.project_root)
                row["asset_ref"] = {"root": f"project:{entry.project_id}", "relative_path": asset.locator.relative_path}
            rows.append(row)
        return rows

    def _authoring_resources(self, project, path, roots):
        fields = {
            "region": ("x", "y", "width", "height", "unit", "space", "coordinate_space"),
            "template_image": ("threshold", "width", "height", "match_mode"),
            "observer_profile": ("coordinate_space",),
            "observation_profile": ("coordinate_space",),
            "capture_source": ("source_kind", "coordinate_space", "roi", "monitor_index"),
            "scene_entity": ("entity_role", "source_kind", "template_resource_id", "anchor", "offset_x", "offset_y"),
            "visual_anchor": ("kind", "region_id", "template_resource_id", "anchor"),
        }
        declared = {item.id: (item.resource_type, item.name, item.value) for item in project.resources}
        for node in project.nodes:
            if node.spec.startswith("resource."):
                declared.setdefault(node.id, (node.spec.removeprefix("resource."), node.title, node.params))
            if node.spec == "orchestrator.scene_state_source" and "perception_profile" in node.params:
                declared.setdefault(node.id, ("observer_profile", node.title, node.params["perception_profile"]))
        rows = []
        for resource_id, (resource_type, name, value) in declared.items():
            if resource_type not in fields or not isinstance(value, Mapping):
                continue
            row = {"resource_id": resource_id, "resource_type": resource_type, "name": name[:120]}
            row.update({key: item for key, item in _fields(value, *fields[resource_type]).items()
                        if isinstance(item, (bool, int, float, str))})
            if resource_type == "capture_source" and isinstance(value.get("roi"), Mapping):
                row["roi"] = {key: item for key, item in _fields(
                    value["roi"], "x", "y", "width", "height", "unit",
                ).items() if isinstance(item, (int, float, str))}
            if resource_type in {"observer_profile", "observation_profile"}:
                observers = value.get("observers", [])
                if isinstance(observers, list):
                    row["observers"] = [
                        {"observer_id": _identifier(observer.get("observer_id")),
                         "observer_type": _identifier(observer.get("observer_type")),
                         "enabled": observer.get("enabled", True) is True}
                        for observer in observers[:100] if isinstance(observer, Mapping)
                    ]
            if resource_type == "template_image" and value.get("path"):
                target = self._path(value["path"], roots, base=path.parent)
                root = max((root for root in roots if target.is_relative_to(root)), key=lambda root: len(root.parts))
                row["asset_ref"] = {"root": roots[root], "relative_path": target.relative_to(root).as_posix()}
            rows.append(row)
        return rows

    def _queue_new_blueprint(self, target_blueprint_path, payload, *, title, reason, source, evidence=None,
                             template_assets=None):
        roots = self._roots(self._entries())
        target = self._path(target_blueprint_path, roots)
        if not target.name.casefold().endswith(_BLUEPRINT_SUFFIX):
            raise KoyoriMcpGatewayError("MCP_BLUEPRINT_FILE_REQUIRED")
        if target.exists():
            raise KoyoriMcpGatewayError("NEW_BLUEPRINT_TARGET_EXISTS")
        preview = preview_new_blueprint(
            payload, source_path=target, inspect_candidate=lambda data: self._inspect_blueprint_scope(
                target, roots, candidate=data,
            ),
        )
        if not preview["ok"]:
            return {"ok": False, "real_input": False, "issues": [
                _fields(item, "severity", "code", "node_id", "phase", "field", "port", "message")
                for item in preview["issues"][:30]
            ]}
        candidate = preview["candidate"]
        if evidence is None:
            evidence = [{"step": step, "node_id": node.id, "action": node.spec,
                         "verified": False, "qualification": "author_proposed"}
                        for step, node in enumerate((node for node in candidate.nodes
                                                     if not node.spec.startswith("resource.")), 1)]
        record = self.patch_store.create_proposal(
            target, [], preview, title=title[:120] or candidate.name, reason=reason[:500], source=source[:80],
            proposal_kind="new_blueprint", step_evidence=evidence, template_assets=template_assets,
        )
        return {"ok": True, "real_input": False, "status": record["status"],
                "proposal_id": record["proposal_id"], "step_evidence": evidence[:100],
                "step_count": len(evidence), "candidate_sha256": record["candidate_sha256"]}

    def koyori_propose_new_blueprint(self, target_blueprint_path: str, blueprint_payload: dict,
                                     title: str = "", reason: str = "", source: str = "mcp") -> dict[str, object]:
        """Validate a draft and queue it for local review and exclusive creation."""
        return self._queue_new_blueprint(target_blueprint_path, blueprint_payload, title=title, reason=reason, source=source)

    def koyori_draft_capability_plan(self, text: str) -> dict[str, object]:
        """Read-only exact capability plan. Example: 先整理两次，然后归档. No save or execution."""
        draft = draft_capability_plan(text, create_default_learned_capability_registry_repository())
        return {"ok": True, "real_input": False, **public_blueprint_fields(draft)}

    def koyori_propose_composed_blueprint(self, target_blueprint_path: str, capabilities: list[dict],
                                         display_name: str = "", reason: str = "",
                                         repeat_count: int = 1, round_wait_ms: int = 0,
                                         max_recovery_attempts: int = 0) -> dict[str, object]:
        """Queue exact revisions for review. Each step may set repeat_count (1..10),
        wait_ms (0..30000), inputs (declared scalar port values), max_retries (0..3),
        retry_wait_ms (0..10000) and the paired recovery_capability_id/recovery_revision.
        Opt in with a shared max_recovery_attempts (1..5)."""
        roots = self._roots(self._entries())
        target = self._path(target_blueprint_path, roots)
        identities, recovery = [], []
        identity_keys = {"capability_id", "revision"}
        parameter_keys = {"repeat_count", "wait_ms", "inputs"}
        recovery_keys = {"max_retries", "retry_wait_ms", "recovery_capability_id", "recovery_revision"}
        for row in capabilities:
            if (not identity_keys <= row.keys() <= identity_keys | recovery_keys | parameter_keys
                    or not all(isinstance(row[key], str) and row[key].strip() for key in identity_keys)):
                raise KoyoriMcpGatewayError("MCP_COMPOSED_CAPABILITY_IDENTITY_REQUIRED")
            identities.append((row["capability_id"], row["revision"]))
            recovery.append({key: row[key] for key in recovery_keys & row.keys()})

        def inspect(staged, payload):
            self._inspect_blueprint_scope(staged, {staged.parent: "staging"}, candidate=payload)

        try:
            preview, assets = prepare_composed_blueprint(
                target, identities, display_name[:120], create_default_learned_capability_registry_repository(),
                repeat_count=repeat_count, round_wait_ms=round_wait_ms, inspect_candidate=inspect,
                step_parameters=[{key: row[key] for key in parameter_keys & row.keys()} for row in capabilities],
                step_recovery=recovery, max_recovery_attempts=max_recovery_attempts,
            )
        except KoyoriMcpGatewayError:
            raise
        except (OSError, ValueError) as exc:
            code = str(exc).split(":", 1)[0]
            raise KoyoriMcpGatewayError(code if re.fullmatch(r"[A-Z][A-Z0-9_]+", code)
                                       else "MCP_COMPOSED_BLUEPRINT_INVALID") from exc
        if not preview["ok"]:
            return {"ok": False, "real_input": False, "issues": [
                _fields(item, "severity", "code") for item in preview["issues"][:30]
            ]}
        evidence = [
            {"step": i, "action": row["capability_id"], "capability_id": row["capability_id"],
             "revision": row["revision"], "verified": False, "qualification": "author_proposed"}
            for i, row in enumerate(capabilities, 1)
        ]
        record = self.patch_store.create_proposal(
            target, [], preview, title=preview["candidate"].name, reason=reason[:500], source="mcp:composition",
            proposal_kind="new_blueprint", step_evidence=evidence, composition_assets=assets,
        )
        return {"ok": True, "real_input": False, "status": record["status"], "proposal_id": record["proposal_id"],
                "step_count": len(evidence), "candidate_sha256": record["candidate_sha256"]}

    def koyori_export_computer_use_blueprint(self, session_id: str = "", target_blueprint_path: str = "",
                                             display_name: str = "", reason: str = "",
                                             targeting_mode: str = "recognition",
                                             effect_verification: dict | None = None,
                                             template_threshold: float = 0.95,
                                             step_settle_ms: int = 0) -> dict[str, object]:
        """Queue a replay for review. Optional effect after its last input (keyboard or recognition click).

        Use kind=template_present or template_absent with a workspace-relative template_path,
        or with both crop_rect (physical screen pixels) and the current authorized frame_id.
        Use kind=ocr_text with a region and expected_text for exact text comparison.
        Regions use capture-local pixels; template search region is optional. Set timeout_ms
        to 1..15000 (default 5000). Approval and a new live run are still required.
        Set template_threshold (0.70..0.99) for locating replay click targets.
        Set step_settle_ms (0..5000) to wait between recorded steps, in addition to explicit waits.
        """
        with self._cu_lock:
            loop = next((item for item in (self._cu_loop, self._cu_last_session)
                         if item is not None and (not session_id or item.session.session_id == session_id)), None)
        if loop is None:
            raise KoyoriMcpGatewayError("EXTERNAL_COMPUTER_USE_SESSION_NOT_FOUND")
        try:
            effect, png = self._export_effect(loop, effect_verification)
            project, evidence, assets = loop.export_verified_proposal(
                targeting_mode=targeting_mode, effect_verification=effect, effect_template_png=png,
                template_threshold=template_threshold, step_settle_ms=step_settle_ms,
            )
        except ComputerUseRejection as exc:
            raise KoyoriMcpGatewayError(str(exc)) from exc
        if display_name.strip():
            project.name = display_name.strip()[:120]
            for export in project.project_capability_exports:
                export.display_name = project.name
        return self._queue_new_blueprint(target_blueprint_path, project.to_dict(), title=project.name,
                                         reason=reason, source="external_computer_use", evidence=evidence,
                                         template_assets=assets)

    def _export_effect(self, loop, effect):
        if effect is None:
            return None, None
        if not isinstance(effect, dict):
            raise ComputerUseRejection("COMPUTER_USE_EFFECT_INVALID")
        kind = effect.get("kind")
        common = {"kind", "timeout_ms", "region"}
        if kind == "ocr_text" and effect.keys() <= common | {"expected_text"}:
            return effect, None
        if kind not in ("template_present", "template_absent"):
            raise ComputerUseRejection("COMPUTER_USE_EFFECT_KIND_OR_TEMPLATE_INVALID")
        if "template_path" in effect and effect.keys() <= common | {"template_path"}:
            from io import BytesIO
            from PIL import Image

            raw = effect["template_path"]
            if not isinstance(raw, str) or not raw or Path(raw).is_absolute():
                raise ComputerUseRejection("COMPUTER_USE_EFFECT_RELATIVE_TEMPLATE_REQUIRED")
            target = self._path(raw, self._roots(self._entries()))
            if target.suffix.lower() != ".png" or not target.is_file():
                raise ComputerUseRejection("COMPUTER_USE_TEMPLATE_PNG_REQUIRED")
            png = target.read_bytes()
            try:
                with Image.open(BytesIO(png), formats=("PNG",)) as image:
                    image.verify()
            except (OSError, SyntaxError) as exc:
                raise ComputerUseRejection("COMPUTER_USE_TEMPLATE_PNG_REQUIRED") from exc
        elif {"crop_rect", "frame_id"} <= effect.keys() <= common | {"crop_rect", "frame_id"}:
            _, grant_id = self._active_computer_use(loop.session.session_id)
            png, _, _ = loop.crop_observation_template(
                effect["frame_id"], effect["crop_rect"],
                extra_admission_check=self._grant_admission_check(grant_id, loop),
            )
        else:
            raise ComputerUseRejection("COMPUTER_USE_EFFECT_TEMPLATE_SOURCE_REQUIRED")
        return _fields(effect, *common), png

    def koyori_read_blueprint(self, blueprint_path: str) -> dict[str, object]:
        """Read the safe structure and current CAS fingerprint of a saved Blueprint v2."""
        roots = self._roots(self._entries())
        path = self._path(blueprint_path, roots)
        project = self._inspect_blueprint_scope(path, roots)
        data = project.to_dict()
        structure = {key: data[key] for key in ("name", "entry_node", "edges", "groups")}
        structure["subblueprint_instances"] = data.get("subblueprint_instances", [])
        structure["nodes"] = [
            {key: node[key] for key in ("id", "spec", "title", "position", "enabled", "params")}
            for node in data["nodes"]
        ]
        structure["resources"] = [
            {key: resource[key] for key in ("id", "resource_type", "name")}
            for resource in data["resources"]
        ]
        return {
            "ok": True, "real_input": False, "blueprint_path": str(path),
            "base_sha256": canonical_blueprint_sha256(project), **public_blueprint_fields(structure),
        }

    def koyori_propose_blueprint_patch(
        self, blueprint_path: str, base_sha256: str, operations: list[dict],
        title: str = "", reason: str = "", source: str = "mcp", scope_group_id: str | None = None,
    ) -> dict[str, object]:
        """Validate in-memory edits and queue them for manual Workbench review."""
        return self._propose_patch(blueprint_path, base_sha256, operations, title, reason, source,
                                   scope_group_id=scope_group_id)

    def koyori_read_stage_context(self, blueprint_path: str, stage_or_group_id: str) -> dict[str, object]:
        """Read one stage's authoring context with a fingerprint and a review-only MCP handoff."""
        roots = self._roots(self._entries())
        path = self._path(blueprint_path, roots)
        project = self._inspect_blueprint_scope(path, roots)
        try:
            packet = build_stage_context_packet(
                project, path, group_id=stage_or_group_id, runs_root=self.runs_root,
            )
        except ValueError as exc:
            raise KoyoriMcpGatewayError("PATCH_SCOPE_GROUP_NOT_FOUND") from exc
        return {"ok": True, "real_input": False, **packet}

    def koyori_propose_outline_stage_fill(
        self, blueprint_path: str, base_sha256: str, stage_id: str, fill_payload: dict,
        title: str = "", reason: str = "", source: str = "mcp",
    ) -> dict[str, object]:
        """Compile implementation for exactly one outline stage and queue manual review."""
        return self._propose_patch(blueprint_path, base_sha256, [], title, reason, source,
                                   stage_id=stage_id, fill_payload=fill_payload)

    def _propose_patch(self, blueprint_path, base_sha256, operations, title, reason, source, *,
                       scope_group_id=None, stage_id=None, fill_payload=None):
        roots = self._roots(self._entries())
        path = self._path(blueprint_path, roots)
        project = self._inspect_blueprint_scope(path, roots)
        current_sha256 = canonical_blueprint_sha256(project)
        if base_sha256 != current_sha256:
            return {"ok": False, "real_input": False, "error_code": "PATCH_BASE_SHA_MISMATCH",
                    "current_sha256": current_sha256,
                    "hint": "Pass the canonical base_sha256 field from koyori_read_blueprint. "
                            "current_sha256 is the current canonical hash. A raw file SHA-256 is different."}
        kind = "outline_stage_fill" if stage_id is not None else "patch_ops"
        preview = (preview_outline_stage_fill_patch(project, stage_id, fill_payload, source_path=path)
                   if stage_id is not None else
                   preview_blueprint_patch(project, operations, source_path=path, scope_group_id=scope_group_id))
        if not preview["ok"]:
            issues = [{key: value for key, value in issue.items() if key != "message"}
                      for issue in preview["issues"]]
            return {"ok": False, "real_input": False, "issues": issues}
        record = self.patch_store.create_proposal(path, operations, preview, title=title, reason=reason, source=source,
                                                  proposal_kind=kind, fill_payload=fill_payload)
        return {"ok": True, "real_input": False, "proposal_id": record["proposal_id"], "status": "pending",
                "base_sha256": base_sha256, "candidate_sha256": record["candidate_sha256"],
                "proposal_kind": kind, "scope_group_id": record["scope_group_id"],
                "scope_stage_id": record["scope_stage_id"], "diff": public_blueprint_fields(record["diff"])}

    def koyori_get_patch_status(self, proposal_id: str) -> dict[str, object]:
        """Read the Workbench review status of a queued patch."""
        if not re.fullmatch(r"[0-9a-f]{32}", proposal_id):
            raise KoyoriMcpGatewayError("PATCH_PROPOSAL_ID_INVALID")
        record = self.patch_store.get_proposal(proposal_id)
        if record is None:
            raise KoyoriMcpGatewayError("PATCH_PROPOSAL_NOT_FOUND")
        self._path(record["blueprint_path"], self._roots(self._entries()))
        result = {"ok": True, "real_input": False, "proposal_id": proposal_id, "status": record["status"],
                "proposal_kind": record.get("proposal_kind", "patch_ops"),
                "scope_group_id": record.get("scope_group_id"), "scope_stage_id": record.get("scope_stage_id"),
                "summary_lines": record["diff"]["summary_lines"], "updated_at": record["updated_at"]}
        if result["proposal_kind"] == "new_blueprint":
            result["step_evidence"] = record["step_evidence"][:100]
            result["step_count"] = len(record["step_evidence"])
        return result

    @staticmethod
    def _safety_summary(snapshot):
        if snapshot is None:
            return {"available": False, "quarantined": None, "reason": "", "blocked_run_id": "",
                    "manual_recovery_required": None}
        blocked = snapshot.get("quarantined") is True
        return {"available": True, "quarantined": blocked,
                "reason": _identifier(snapshot.get("blocked_reason") or snapshot.get("reason")),
                "blocked_run_id": _identifier(snapshot.get("blocked_run_id") or snapshot.get("run_id")),
                "manual_recovery_required": blocked}

    def _local_safety(self):
        with self._cu_lock:
            loop = self._cu_loop or self._cu_last_session
            host = loop.application if loop is not None else self._cu_application
        return self._safety_summary(host.application_safety_snapshot() if host is not None else None)

    def _resident_status(self):
        status = {"resident_reachable": False, "safety": None,
                  "safety_status": {"local": self._local_safety(), "resident": self._safety_summary(None)}}
        try:
            client = self.resident_client_factory()
            health = client.request(CONTROL_HEALTH)
        except (OSError, RuntimeError, ValueError):
            return status
        status["resident_reachable"] = health.get("ok") is True
        if status["resident_reachable"]:
            try:
                safety = client.request(CONTROL_SAFETY_STATUS)
                if safety.get("ok") is True:
                    status["safety"] = _fields(safety["result"], "quarantined", "host_state", "accepting_submissions")
                    status["safety_status"]["resident"] = self._safety_summary(safety["result"])
            except (OSError, RuntimeError, ValueError):
                pass
        return status

    def _resident_call(self, operation, payload):
        try:
            response = self.resident_client_factory().request(operation, payload)
        except (OSError, RuntimeError, ValueError) as exc:
            raise KoyoriMcpGatewayError("MCP_RESIDENT_UNAVAILABLE") from exc
        if response.get("ok") is not True:
            result = response.get("result") or {}
            error = _identifier(result.get("detail")) or _identifier(response.get("reason"))
            raise KoyoriMcpGatewayError(error or "MCP_RESIDENT_CONTROL_FAILED")
        return response["result"]

    def _resolve_mcp_goal(
        self,
        *,
        goal_text: str = "",
        goal_predicate: dict | None = None,
        goal_intent: str = "",
        composition_family: str = "",
        permitted_ids: list[str] | None = None,
    ) -> dict[str, object]:
        if goal_predicate is not None:
            if not isinstance(goal_predicate, Mapping):
                raise KoyoriMcpGatewayError("MCP_GOAL_PREDICATE_INVALID")
            intent = str(goal_intent or "").strip()
            family = str(composition_family or "").strip()
            if goal_predicate.get("kind") == "semantic_navigation_target":
                intent = intent or "reach_destination"
                family = family or "navigation"
            if not intent or not family:
                raise KoyoriMcpGatewayError("MCP_GOAL_INTENT_AND_FAMILY_REQUIRED")
            return {
                "goal_predicate": dict(goal_predicate),
                "goal_intent": intent,
                "composition_family": family,
            }
        text = str(goal_text or "").strip()
        if not text:
            raise KoyoriMcpGatewayError("MCP_GOAL_REQUIRED")
        registry = create_default_learned_capability_registry_repository()
        try:
            resolved = resolve_goal_request(
                text,
                registry,
                permitted_ids=tuple(permitted_ids) if permitted_ids is not None else None,
            )
        except ValueError as exc:
            raise KoyoriMcpGatewayError("MCP_GOAL_NOT_RESOLVED", detail=bounded_failure_summary_text(str(exc))) from exc
        return {
            "goal_predicate": dict(resolved["goal_predicate"]),
            "goal_intent": str(goal_intent or resolved["goal_intent"]).strip(),
            "composition_family": str(composition_family or resolved["composition_family"]).strip(),
        }

    @staticmethod
    def _sanitize_practice_status(raw: Mapping[str, object]) -> dict[str, object]:
        verification = raw.get("last_postcondition_verification")
        safe_verification = {}
        if isinstance(verification, Mapping):
            safe_verification = _fields(
                verification, "observed", "outcome", "reason", "source_run_id", "fresh_observation",
                "scene_path", "operator", "expected", "actual", "before_actual", "after_actual",
                "transition", "remaining_before", "remaining_after", "usable_sample_count",
                "confirmation_count", "sample_count",
            )
        return {
            "available": bool(raw.get("available", True)),
            "session_id": _identifier(raw.get("session_id")),
            "state": _identifier(raw.get("state")),
            "reason": bounded_failure_summary_text(raw.get("reason", "")),
            "terminal": bool(raw.get("terminal", False)),
            "action_count": int(raw.get("action_count", 0) or 0),
            "failure_count": int(raw.get("failure_count", 0) or 0),
            "no_op_count": int(raw.get("no_op_count", 0) or 0),
            "completion_policy": _identifier(raw.get("completion_policy")),
            "current_goal_spec_id": _identifier(raw.get("current_goal_spec_id")),
            "current_run_id": _identifier(raw.get("current_run_id")),
            "permission_profile_id": _identifier(raw.get("permission_profile_id")),
            "last_postcondition_verification": safe_verification,
        }

    def koyori_plan_autonomous_goal(
        self,
        goal_text: str = "",
        goal_predicate: dict | None = None,
        goal_intent: str = "",
        composition_family: str = "",
        side_effect_policy: str = "SEND_INPUT",
        stepwise: bool = True,
        permitted_ids: list[str] | None = None,
        observer_ids: list[str] | None = None,
    ) -> dict[str, object]:
        """Read-only autonomous goal planning over Resident's current fresh SceneState and capability library."""
        if type(stepwise) is not bool:
            raise KoyoriMcpGatewayError("MCP_STEPWISE_FLAG_INVALID")
        policy = str(side_effect_policy or "SEND_INPUT").strip().upper()
        if policy not in {"OBSERVE", "SEND_INPUT"}:
            raise KoyoriMcpGatewayError("MCP_SIDE_EFFECT_POLICY_INVALID")
        goal = self._resolve_mcp_goal(
            goal_text=goal_text,
            goal_predicate=goal_predicate,
            goal_intent=goal_intent,
            composition_family=composition_family,
            permitted_ids=permitted_ids,
        )
        payload: dict[str, object] = {
            **goal,
            "side_effect_policy": policy,
            "stepwise": stepwise,
        }
        if permitted_ids is not None:
            if not isinstance(permitted_ids, list) or len(permitted_ids) > 64 or any(not isinstance(x, str) or not x.strip() for x in permitted_ids):
                raise KoyoriMcpGatewayError("MCP_PERMITTED_IDS_INVALID")
            payload["permitted_ids"] = [x.strip() for x in permitted_ids]
        if observer_ids is not None:
            if not isinstance(observer_ids, list) or len(observer_ids) > 16 or any(not isinstance(x, str) or not x.strip() for x in observer_ids):
                raise KoyoriMcpGatewayError("MCP_OBSERVER_IDS_INVALID")
            payload["observer_ids"] = [x.strip() for x in observer_ids]
        result = self._resident_call(CONTROL_COGNITION_SEMANTIC_COMPOSITION, payload)
        summary = dict(result.get("plan_summary") or {})
        return {
            "ok": bool(result.get("ok", False)),
            "real_input": False,
            "execution_authority": False,
            "activated": bool(summary.get("activated", result.get("activated", False))),
            "reason": bounded_failure_summary_text(summary.get("reason", result.get("reason", ""))),
            "goal_already_satisfied": bool(summary.get("goal_already_satisfied", False)),
            "steps": list(summary.get("steps") or ()),
            "planned_route": list(summary.get("planned_route") or ()),
            "missing_scene_paths": list(summary.get("missing_scene_paths") or ()),
            "runtime_candidate": summary.get("runtime_candidate"),
            "target_resolution": summary.get("target_resolution"),
            "available_observers": list(summary.get("available_observers") or ()),
            "experience_summary": summary.get("experience_summary"),
        }

    def koyori_evaluate_belief_scouting(
        self,
        hypotheses: list[dict],
        scout_questions: list[dict] | None = None,
        elapsed_ms: int | None = None,
        commit_threshold: float = 0.85,
        hedge_goal_predicate: dict | None = None,
        observer_ids: list[str] | None = None,
        goal_intent: str = "",
        composition_family: str = "",
        side_effect_policy: str = "SEND_INPUT",
        permitted_ids: list[str] | None = None,
    ) -> dict[str, object]:
        """Update belief posteriors against live fresh Resident SceneState and rank active scouts (read-only)."""
        if not isinstance(hypotheses, list) or not (1 <= len(hypotheses) <= 32):
            raise KoyoriMcpGatewayError("MCP_BELIEF_HYPOTHESES_INVALID")
        payload: dict[str, object] = {
            "hypotheses": hypotheses,
            "commit_threshold": float(commit_threshold),
        }
        if scout_questions is not None:
            if not isinstance(scout_questions, list) or len(scout_questions) > 32:
                raise KoyoriMcpGatewayError("MCP_BELIEF_SCOUT_QUESTIONS_INVALID")
            payload["scout_questions"] = scout_questions
        if elapsed_ms is not None:
            if type(elapsed_ms) is not int or elapsed_ms < 0:
                raise KoyoriMcpGatewayError("MCP_BELIEF_ELAPSED_MS_INVALID")
            payload["elapsed_ms"] = elapsed_ms
        if hedge_goal_predicate is not None:
            if not isinstance(hedge_goal_predicate, dict):
                raise KoyoriMcpGatewayError("MCP_BELIEF_HEDGE_PREDICATE_INVALID")
            payload["hedge_goal_predicate"] = hedge_goal_predicate
        if observer_ids is not None:
            if not isinstance(observer_ids, list) or len(observer_ids) > 16 or any(not isinstance(x, str) or not x.strip() for x in observer_ids):
                raise KoyoriMcpGatewayError("MCP_OBSERVER_IDS_INVALID")
            payload["observer_ids"] = [x.strip() for x in observer_ids]
        if goal_intent and composition_family:
            payload["goal_intent"] = str(goal_intent).strip()
            payload["composition_family"] = str(composition_family).strip()
            payload["side_effect_policy"] = str(side_effect_policy or "SEND_INPUT").strip().upper()
            if permitted_ids is not None:
                if not isinstance(permitted_ids, list) or len(permitted_ids) > 64:
                    raise KoyoriMcpGatewayError("MCP_PERMITTED_IDS_INVALID")
                payload["permitted_ids"] = [str(x).strip() for x in permitted_ids if str(x).strip()]
        result = self._resident_call(CONTROL_COGNITION_BELIEF_EVALUATE, payload)
        return {
            "ok": bool(result.get("ok", False)),
            "real_input": False,
            "execution_authority": False,
            "posteriors": dict(result.get("posteriors") or {}),
            "eliminated_ids": list(result.get("eliminated_ids") or ()),
            "leading_hypothesis_id": str(result.get("leading_hypothesis_id", "")),
            "leading_confidence": float(result.get("leading_confidence", 0.0)),
            "entropy_bits": float(result.get("entropy_bits", 0.0)),
            "recommended_action_kind": str(result.get("recommended_action_kind", "")),
            "recommended_question_id": str(result.get("recommended_question_id", "")),
            "recommended_goal_predicate": result.get("recommended_goal_predicate"),
            "information_gains": dict(result.get("information_gains") or {}),
            "observed_facts": dict(result.get("observed_facts") or {}),
            "inferred_facts": dict(result.get("inferred_facts") or {}),
            "recommended_plan_preview": result.get("recommended_plan_preview"),
        }

    def koyori_propose_observation_environment(
        self,
        target_blueprint_path: str,
        window_title: str,
        signals: list[dict],
        name: str = "",
        reward_terms: list[dict] | None = None,
        done_predicates: list[dict] | None = None,
    ) -> dict[str, object]:
        """Propose a human-reviewable window Observation + Reward/Done Blueprint from a compact spec."""
        from automation_studio.learned_capability_composition import propose_environment_observation_blueprint

        roots = self._roots(self._entries())
        target = self._path(target_blueprint_path, roots)
        if target.exists():
            raise KoyoriMcpGatewayError("NEW_BLUEPRINT_TARGET_EXISTS")
        proposal = propose_environment_observation_blueprint(
            target,
            self.patch_store,
            name=name or target.stem,
            window_title=window_title,
            signals=signals,
            reward_terms=reward_terms or (),
            done_predicates=done_predicates or (),
            asset_root=self.project_root,
            source="mcp:rl_env_spec",
        )
        return {
            "ok": True,
            "real_input": False,
            "execution_authority": False,
            "proposal_id": str(proposal["proposal_id"]),
            "status": str(proposal["status"]),
            "proposal_kind": str(proposal["proposal_kind"]),
            "human_review_required": True,
            "signal_count": len(signals),
            "reward_term_count": len(reward_terms or ()),
            "done_predicate_count": len(done_predicates or ()),
        }

    def koyori_query_practice_permissions(self) -> dict[str, object]:
        """Read enabled, non-expired locally committed PP1 permission profiles (read-only)."""
        response = self._resident_call(CONTROL_PRACTICE_PERMISSION_PROFILES, {})
        now_ms = int(time() * 1000)
        profiles = []
        for raw in list(response.get("profiles") or ()):
            if not isinstance(raw, Mapping):
                continue
            if raw.get("enabled") is not True:
                continue
            valid_until = int(raw.get("valid_until_ms", 0) or 0)
            if valid_until and valid_until <= now_ms:
                continue
            profiles.append({
                "profile_id": _identifier(raw.get("profile_id")),
                "profile_revision": int(raw.get("profile_revision", 0) or 0),
                "content_hash": str(raw.get("content_hash", "") or ""),
                "target_profile_id": _identifier(raw.get("target_profile_id")),
                "capability_ids": list(raw.get("capability_ids") or ()),
                "allowed_side_effect_policies": list(raw.get("allowed_side_effect_policies") or ()),
                "budget": dict(raw.get("budget") or {}),
                "valid_until_ms": valid_until,
            })
        return {"ok": True, "real_input": False, "profiles": profiles}

    def koyori_start_supervised_goal(
        self,
        permission_profile_id: str,
        expected_permission_revision: int,
        expected_permission_content_hash: str,
        goal_text: str = "",
        goal_predicate: dict | None = None,
        goal_intent: str = "",
        composition_family: str = "",
        side_effect_policy: str = "SEND_INPUT",
        capability_ids: list[str] | None = None,
        stepwise: bool = True,
        observer_ids: list[str] | None = None,
        remaining_path: str = "",
        item_id_path: str = "",
        verification_window_ms: int = 0,
    ) -> dict[str, object]:
        """Hand one goal to Resident AP1 under an active local external grant and exact committed PP1 profile."""
        if type(stepwise) is not bool:
            raise KoyoriMcpGatewayError("MCP_STEPWISE_FLAG_INVALID")
        policy = str(side_effect_policy or "SEND_INPUT").strip().upper()
        if policy not in {"OBSERVE", "SEND_INPUT"}:
            raise KoyoriMcpGatewayError("MCP_SIDE_EFFECT_POLICY_INVALID")
        grant, reason = load_active_external_computer_use_grant(self.resident_state_dir)
        if grant is None:
            raise KoyoriMcpGatewayError(reason)
        if policy == "SEND_INPUT" and not grant.confirmed_real_input:
            raise KoyoriMcpGatewayError("COMPUTER_USE_REAL_INPUT_NOT_CONFIRMED")
        if self._local_safety()["quarantined"]:
            raise KoyoriMcpGatewayError("CANONICAL_APPLICATION_QUARANTINED")
        if type(expected_permission_revision) is not int or expected_permission_revision < 1:
            raise KoyoriMcpGatewayError("MCP_PERMISSION_REVISION_INVALID")
        pid = _identifier(permission_profile_id)
        chash = str(expected_permission_content_hash or "").strip()
        if not pid or not chash.startswith("sha256:"):
            raise KoyoriMcpGatewayError("MCP_PERMISSION_IDENTITY_REQUIRED")
        profiles_resp = self._resident_call(CONTROL_PRACTICE_PERMISSION_PROFILES, {})
        matched = next(
            (row for row in list(profiles_resp.get("profiles") or ())
             if isinstance(row, Mapping) and str(row.get("profile_id", "")) == pid),
            None,
        )
        if matched is None:
            raise KoyoriMcpGatewayError("PRACTICE_PERMISSION_NOT_FOUND")
        if matched.get("enabled") is not True:
            raise KoyoriMcpGatewayError("PRACTICE_PERMISSION_DISABLED")
        if (int(matched.get("profile_revision", 0) or 0) != expected_permission_revision
                or str(matched.get("content_hash", "") or "") != chash):
            raise KoyoriMcpGatewayError("PRACTICE_PERMISSION_VERSION_MISMATCH")
        allowed_caps = [str(item) for item in (matched.get("capability_ids") or ())]
        chosen_caps = capability_ids if capability_ids is not None else allowed_caps
        if not isinstance(chosen_caps, list) or not chosen_caps or any(not isinstance(x, str) or not x.strip() for x in chosen_caps):
            raise KoyoriMcpGatewayError("MCP_CAPABILITY_IDS_INVALID")
        chosen_caps = [x.strip() for x in chosen_caps]
        if not set(chosen_caps).issubset(set(allowed_caps)):
            raise KoyoriMcpGatewayError("PRACTICE_PERMISSION_CAPABILITY_OUT_OF_SCOPE")
        goal = self._resolve_mcp_goal(
            goal_text=goal_text,
            goal_predicate=goal_predicate,
            goal_intent=goal_intent,
            composition_family=composition_family,
            permitted_ids=chosen_caps,
        )
        pred = goal["goal_predicate"]
        pred_kind = str(pred.get("kind") or "").strip()
        if pred_kind == "semantic_navigation_target":
            from automation_studio.semantic_navigation_target import SemanticNavigationTargetQuery
            try:
                SemanticNavigationTargetQuery.from_dict(pred)
            except Exception as exc:
                raise KoyoriMcpGatewayError(
                    "MCP_SEMANTIC_NAVIGATION_TARGET_INVALID",
                    detail=bounded_failure_summary_text(str(exc)),
                ) from exc
        elif pred_kind != "scene_state_predicate" or not pred.get("scene_path"):
            raise KoyoriMcpGatewayError("MCP_SUPERVISED_GOAL_REQUIRES_SCENE_PREDICATE")
        verification_policy = None
        if verification_window_ms:
            if type(verification_window_ms) is not int or not 100 <= verification_window_ms <= 30_000:
                raise KoyoriMcpGatewayError("MCP_VERIFICATION_WINDOW_INVALID")
            verification_policy = {
                "verification_window_ms": verification_window_ms,
                "sample_interval_ms": min(200, max(20, verification_window_ms // 3)),
            }
        if pred_kind == "semantic_navigation_target":
            goal_spec = build_practice_goal_spec(
                goal_spec_id="mcp_goal",
                goal_predicate=pred,
                goal_intent=str(goal["goal_intent"]),
                composition_family=str(goal["composition_family"]),
                side_effect_policy=policy,
                capability_ids=chosen_caps,
                require_fresh=True,
                verification_policy=verification_policy,
            )
        else:
            goal_spec = build_practice_goal_spec(
                goal_spec_id="mcp_goal",
                scene_path=str(pred["scene_path"]),
                operator=str(pred.get("operator") or "eq"),
                expected=pred.get("expected"),
                goal_intent=str(goal["goal_intent"]),
                composition_family=str(goal["composition_family"]),
                side_effect_policy=policy,
                capability_ids=chosen_caps,
                require_fresh=True,
                verification_policy=verification_policy,
            )
        if remaining_path.strip():
            goal_spec["remaining_path"] = remaining_path.strip()
        if item_id_path.strip():
            goal_spec["item_id_path"] = item_id_path.strip()
        request = build_practice_session_request_from_profile(
            matched,
            goals=[goal_spec],
            session_name="MCP Supervised Goal",
            completion_policy="stepwise_verified_goal" if stepwise else "first_observed_success",
        )
        if observer_ids:
            if not isinstance(observer_ids, list) or len(observer_ids) > 16 or any(not isinstance(x, str) or not x.strip() for x in observer_ids):
                raise KoyoriMcpGatewayError("MCP_OBSERVER_IDS_INVALID")
            request["observer_ids"] = [x.strip() for x in observer_ids]
        result = self._resident_call(CONTROL_PRACTICE_SESSION_START, {"request": request})
        accepted = result.get("accepted") is True
        session = dict(result.get("session") or {})
        return {
            "ok": accepted,
            "accepted": accepted,
            "session_id": _identifier(session.get("session_id")),
            "state": _identifier(session.get("state")),
            "reason": bounded_failure_summary_text(result.get("reason", session.get("reason", ""))),
            "completion_policy": request["completion_policy"],
            "real_input_authorized": accepted and policy == "SEND_INPUT",
        }

    def koyori_get_practice_status(self, session_id: str = "", include_episodes: bool = False,
                                   after_seq: int | None = None) -> dict[str, object]:
        """Read AP1 status. With episodes, pass after_seq=0 then next_seq for ascending AP2 pages."""
        if type(include_episodes) is not bool:
            raise KoyoriMcpGatewayError("MCP_FLAG_INVALID")
        sid = str(session_id or "").strip()
        if sid and not _identifier(sid):
            raise KoyoriMcpGatewayError("MCP_SESSION_ID_INVALID")
        status = self._resident_call(CONTROL_PRACTICE_SESSION_STATUS, {})
        summary = self._sanitize_practice_status(status)
        out: dict[str, object] = {"ok": True, "real_input": False, **summary}
        if include_episodes:
            query_payload: dict[str, object] = {"limit": 10, "summary_only": True}
            if sid or summary["session_id"]:
                query_payload["session_id"] = sid or summary["session_id"]
            if after_seq is not None:
                query_payload["after_seq"] = after_seq
            ep_resp = self._resident_call(CONTROL_PRACTICE_EPISODE_QUERY, query_payload)
            if after_seq is not None:
                out["next_seq"] = ep_resp["next_seq"]
            safe_episodes = []
            for row in list(ep_resp.get("records") or ())[:10]:
                if not isinstance(row, Mapping):
                    continue
                canonical_run = row.get("canonical_run") if isinstance(row.get("canonical_run"), Mapping) else {}
                receipt = canonical_run.get("terminal_receipt") if isinstance(canonical_run.get("terminal_receipt"), Mapping) else {}
                cleanup = receipt.get("terminal_cleanup_receipt") if isinstance(receipt.get("terminal_cleanup_receipt"), Mapping) else {}
                post = row.get("postcondition") if isinstance(row.get("postcondition"), Mapping) else {}
                outcome = row.get("outcome") if isinstance(row.get("outcome"), Mapping) else {}
                proposal = row.get("proposal") if isinstance(row.get("proposal"), Mapping) else {}
                safe_episodes.append({
                    "attempt_sequence": int(row.get("attempt_sequence", 0) or 0),
                    "goal_spec_id": _identifier(row.get("goal_spec_id")),
                    "capability_ids": list(proposal.get("capability_ids") or ()),
                    "outcome_class": _identifier(outcome.get("class")),
                    "outcome_reason": bounded_failure_summary_text(outcome.get("reason", "")),
                    "run_id": _identifier(canonical_run.get("run_id")),
                    "terminal_input_release_confirmed": cleanup.get("terminal_input_release_confirmed"),
                    "cleanup_complete": cleanup.get("cleanup_complete"),
                    "postcondition_observed": bool(post.get("observed", False)),
                    "postcondition_fresh": bool(post.get("fresh_observation", False)),
                    "summary_only": True,
                    "complete_causal_proof": False,
                })
            out["episodes"] = safe_episodes
        return out

    def koyori_get_task_agenda_status(self) -> dict[str, object]:
        """Read the active Project's TaskPlan agenda facts (current, verified, remaining, stop reason, gaps)."""
        from automation_studio.project_task_agenda import read_active_project_task_summary
        practice_session = None
        try:
            raw_session = self._resident_call(CONTROL_PRACTICE_SESSION_STATUS, {})
            if isinstance(raw_session, Mapping) and raw_session.get("available") is not False and raw_session.get("session_id"):
                practice_session = self._sanitize_practice_status(raw_session)
        except (KoyoriMcpGatewayError, OSError, RuntimeError, ValueError):
            practice_session = None
        registry = None
        try:
            registry = create_default_learned_capability_registry_repository()
        except (OSError, ValueError):
            registry = None
        summary = read_active_project_task_summary(
            self.resident_state_dir,
            registry=registry,
            practice_session=practice_session,
        )
        return {"ok": True, "real_input": False, **summary}

    def koyori_stop_practice_session(self, session_id: str) -> dict[str, object]:
        """Request cancellation of an active AP1 practice session on Resident."""
        sid = str(session_id or "").strip()
        if not _identifier(sid):
            raise KoyoriMcpGatewayError("MCP_SESSION_ID_INVALID")
        result = self._resident_call(CONTROL_PRACTICE_SESSION_CANCEL, {"session_id": sid})
        session = dict(result.get("session") or {})
        return {
            "ok": True,
            "real_input": False,
            "accepted": bool(result.get("accepted", False)),
            **self._sanitize_practice_status(session),
        }

    def koyori_run_saved_blueprint(self, blueprint_path: str, dry_run: bool = True) -> dict[str, object]:
        """Submit an already-saved, validated Blueprint v2 to Resident under the local grant."""
        if type(dry_run) is not bool:
            raise KoyoriMcpGatewayError("EXTERNAL_TRIAL_MODE_INVALID")
        roots = self._roots(self._entries())
        path = self._path(blueprint_path, roots)
        if not path.name.casefold().endswith(_BLUEPRINT_SUFFIX) or not path.is_file():
            raise KoyoriMcpGatewayError("MCP_BLUEPRINT_FILE_REQUIRED")
        grant, reason = load_active_external_computer_use_grant(self.resident_state_dir)
        if grant is None:
            raise KoyoriMcpGatewayError(reason)
        if not dry_run and not grant.confirmed_real_input:
            raise KoyoriMcpGatewayError("COMPUTER_USE_REAL_INPUT_NOT_CONFIRMED")
        if self._local_safety()["quarantined"]:
            raise KoyoriMcpGatewayError("CANONICAL_APPLICATION_QUARANTINED")
        fingerprint = file_sha256(path)
        validation = self.koyori_validate_blueprint(str(path))
        if not validation["ok"]:
            return {"ok": False, "real_input": False, "error_code": "MCP_L1_COMPILE_FAILED",
                    "issues": validation["issues"]}
        if not dry_run and grant.monitor_index:
            policy = validation["policy"]
            if (policy["execution_scope"] == "DESKTOP" or
                    (policy["execution_scope"] == "DISPLAY" and policy["monitor_indices"] != [grant.monitor_index])):
                raise KoyoriMcpGatewayError("EXTERNAL_TRIAL_CAPTURE_SCOPE_NOT_AUTHORIZED")
        result = self._resident_call(CONTROL_SUBMIT_SAVED_BLUEPRINT, {
            "project_path": str(path), "external_trial": {
                "grant_id": grant.grant_id, "sha256": fingerprint, "dry_run": dry_run,
            },
        })
        accepted = result.get("accepted") is True
        return {"ok": accepted, "accepted": accepted, "dry_run": dry_run,
                "real_input_authorized": accepted and not dry_run, "run_id": _identifier(result.get("run_id")),
                "request_id": _identifier(result.get("request_id")), "qualification": "RESIDENT_SAVED_BLUEPRINT_TRIAL",
                "error_code": "" if accepted else (_identifier(result.get("detail")) or _identifier(result.get("reason")))}

    def koyori_get_run_status(self, run_id: str) -> dict[str, object]:
        """Read the bounded Resident projection for a run on an allowed Saved Blueprint."""
        from automation_studio.product_run_viewmodel import LIFECYCLE_SUCCEEDED, TERMINAL_LIFECYCLE_STATES

        if not _identifier(run_id):
            raise KoyoriMcpGatewayError("MCP_RUN_ID_INVALID")
        snapshot = self._resident_call(CONTROL_RUN_SNAPSHOT, {"run_id": run_id, "summary_only": True})
        if not snapshot["found"]:
            raise KoyoriMcpGatewayError("MCP_RUN_NOT_FOUND")
        run = snapshot["run"]
        self._path(run["source_blueprint_path"], self._roots(self._entries()))
        state = run.get("lifecycle_state", "")
        result = dict(run.get("result_summary") or ())
        receipt = dict(run.get("receipt_summary") or ())
        cleanup = dict(receipt.get("terminal_cleanup_receipt") or ())
        failure = dict(receipt.get("failure_provenance") or ())
        result_summary = _fields(result, "ok", "visited_count", "trace_count", "run_elapsed_ms")
        receipt_summary = {**_fields(receipt, "ok", "run_state", "unique_runner"),
                           **_fields(cleanup, *_CLEANUP_FIELDS)}
        for summary, source in ((result_summary, result), (receipt_summary, receipt)):
            if "error" in source:
                summary["error"] = bounded_failure_summary_text(source["error"])
        if failure:
            receipt_summary["failure_provenance"] = {
                key: bounded_failure_summary_text(value) for key, value in _fields(
                    failure, "node_id", "node_op", "kind", "source_port", "reason", "node_error_code", "node_detail",
                ).items()
            }
        verification = dict(receipt.get("semantic_verification") or ())
        semantic_verification = {key: bounded_failure_summary_text(value)
                                 for key, value in _fields(verification, "state", "reason", "goal_id").items()}
        return {"ok": True, "real_input": False, "run_id": run_id, "state": _identifier(state),
                "terminal": state in TERMINAL_LIFECYCLE_STATES,
                "execution_completed": state == LIFECYCLE_SUCCEEDED,
                "effect_verdict": semantic_verification.get("state") or "UNVERIFIED",
                "reason": bounded_failure_summary_text(run.get("terminal_reason")),
                "result": result_summary, "receipt": receipt_summary,
                "semantic_verification": semantic_verification,
                "task_progress": public_task_progress(receipt.get("task_progress") or run.get("task_progress")),
                "recognition_health": public_recognition_health(dict(result.get("recognition_health") or ())),
                "input_ownership": _fields(run.get("input_ownership_summary", {}), "status", "state", "clean")}

    def koyori_stop_run(self, run_id: str, command: str = "stop") -> dict[str, object]:
        """Request stop or cancel for a Resident run submitted through this bridge."""
        if command not in {"stop", "cancel"}:
            raise KoyoriMcpGatewayError("MCP_RUN_COMMAND_INVALID")
        if not re.fullmatch(r"run_mcp_[0-9a-f]{32}", run_id):
            raise KoyoriMcpGatewayError("MCP_TRIAL_RUN_REQUIRED")
        self.koyori_get_run_status(run_id)
        result = self._resident_call(CONTROL_RUN_COMMAND, {
            "run_id": run_id, "command": command, "reason": "external_blueprint_trial",
        })
        return {"ok": result.get("accepted") is True, "run_id": run_id, "command": command,
                "real_input": False, "reason": _identifier(result.get("reason"))}

    def koyori_diagnose_run_repair(self, run_id: str) -> dict[str, object]:
        """Read a canonical run archive and suggest review-only Typed Patch operations."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", run_id):
            raise KoyoriMcpGatewayError("MCP_RUN_ID_INVALID")
        archive_root = resolve_canonical_run_output_dir(self.runs_root).resolve() / "canonical_runs"
        evidence = resolve_canonical_run_evidence_path(archive_root / run_id).resolve()
        if evidence.parent != archive_root / run_id or not evidence.is_file():
            raise KoyoriMcpGatewayError("MCP_RUN_EVIDENCE_NOT_FOUND")
        try:
            run = read_canonical_run_summary(evidence, max_bytes=_REPORT_MAX_BYTES)
        except (OSError, ValueError, TypeError) as exc:
            raise KoyoriMcpGatewayError("MCP_RUN_EVIDENCE_UNREADABLE") from exc
        roots = self._roots(self._entries())
        path = self._path(run["source_blueprint_path"], roots)
        root = max((root for root in roots if path.is_relative_to(root)), key=lambda item: len(item.parts))
        diagnostics = analyze_recognition_repair(run)
        response = {"ok": True, "real_input": False, **diagnostics,
                    "blueprint_root": roots[root], "source_file": path.relative_to(root).as_posix(),
                    "next_tool": "koyori_propose_blueprint_patch"}
        if path.is_relative_to(self.project_root):
            response["blueprint_path"] = path.relative_to(self.project_root).as_posix()
        if diagnostics["suggestions"]:
            try:
                _, project = read_recognition_repair_source(run)
            except (ValueError, OSError) as exc:
                response["patch_blocked"] = bounded_failure_summary_text(str(exc))
                return response
            self._inspect_blueprint_scope(path, roots, candidate=project)
            response["base_sha256"] = canonical_blueprint_sha256(project)
            for suggestion in diagnostics["suggestions"]:
                suggestion["operations"] = recognition_repair_operations(project, suggestion)
        return response

    def koyori_query_evidence_summary(self, scope: str = "", limit: int = 20) -> dict[str, object]:
        """Read recent activity or a typed subject lineage, plus read-only Strategy Memory counts."""
        limit = _limit(limit, 100)
        if scope and not _identifier(scope):
            raise KoyoriMcpGatewayError("MCP_EVIDENCE_SCOPE_INVALID")
        operations = self._resident_call(CONTROL_ACTIVITY_LEDGER_STATUS, {"include_strategy_memory": True})
        if operations.get("available") is False:
            return {"ok": True, "real_input": False, "available": False, "records": [], "strategy_memory": {}}
        projection = (self._resident_call(CONTROL_ACTIVITY_LEDGER_QUERY, {
            "query_kind": QUERY_LINEAGE, "subject_ref": f"run:{scope}" if scope.startswith("run_") else scope,
            "limit": limit,
        }) if scope else self._resident_call(CONTROL_ACTIVITY_LEDGER_RECENT, {"limit": limit}))
        return {"ok": True, "real_input": False, "available": True, "scope": scope,
                "records": [_fields(row, "record_id", "event_type", "subject_ref", "source_refs",
                                    "parent_refs", "outcome", "occurred_at_ms")
                            for row in projection.get("records", [])[:limit]],
                "strategy_memory": operations.get("strategy_memory", {}), "strategy_memory_mutated": False}

    def koyori_status(self) -> dict[str, object]:
        """Read workspace, approved MCP catalog, vision identity and Resident status metadata."""
        entries = self._entries()
        host = self.external_integration_host or create_default_bounded_external_integration_host(project_root=self.project_root)
        providers = [
            {**_fields(provider, "provider_id", "adapter_id"), "capabilities": [
                _fields(rule, "capability_id", "external_name", "side_effect_class", "allow_invoke")
                for rule in provider["capabilities"][:100]
            ]}
            for provider in host.provider_policy_catalog()["providers"][:50]
        ]
        registry = (BrainProviderRegistry.from_file(self.brain_provider_registry_path)
                    if self.brain_provider_registry_path.is_file() else BrainProviderRegistry(()))
        return {
            "ok": True, "real_input": False, "project_root": str(self.project_root), "runs_root": str(self.runs_root),
            "allowed_roots": self._root_summary(self._roots(entries)),
            "recent_projects": [entry.to_dict() for entry in entries],
            "external_providers": providers,
            "vision_models": [{"provider_id": spec.provider_id, "model_id": spec.model_id}
                              for spec in registry.specs if "IMAGE_FRAME" in spec.supported_sensory_kinds][:100],
            **self._resident_status(),
        }

    def koyori_list_blueprints(self, limit: int = 50) -> dict[str, object]:
        """List Saved Blueprint v2 files inside the configured workspace roots."""
        limit = _limit(limit, 200)
        roots = self._roots(self._entries())
        rows, seen = [], set()
        for root in roots:
            for row in self._blueprint_files(root, roots):
                path = Path(row["path"]).resolve()
                if path not in seen:
                    seen.add(path)
                    rows.append(row)
                    if len(rows) == limit:
                        return {"ok": True, "blueprints": rows}
        return {"ok": True, "blueprints": rows}

    def koyori_validate_blueprint(self, blueprint_path: str) -> dict[str, object]:
        """Run the formal compiler and Blueprint Guard without executing a Blueprint."""
        roots = self._roots(self._entries())
        blueprint = self._path(blueprint_path, roots)
        self._inspect_blueprint_scope(blueprint, roots)
        guard = guard_blueprint_file(blueprint)
        issues = [{"severity": issue.severity, "code": issue.code} for issue in guard.issues[:30]]
        try:
            compiled = compile_saved_blueprint_product(blueprint)
        except ValueError as exc:
            diagnostics = getattr(exc, "diagnostics", ())
            issues.extend(
                {"severity": "ERROR", "code": item.code, "node_id": _identifier(item.source_node_id or item.dst_node)}
                for item in list(diagnostics)[:30 - len(issues)]
            )
            if not any(issue["severity"] == "ERROR" for issue in issues):
                issues.append({"severity": "ERROR", "code": "MCP_L1_COMPILE_FAILED"})
            return {"ok": False, "node_count": len(load_blueprint_v2(blueprint).nodes), "runtime_plan_node_count": 0,
                    "issues": issues, "policy": {}}
        return {
            "ok": guard.ok, "node_count": len(compiled.project.nodes), "runtime_plan_node_count": len(compiled.plan.nodes),
            "issues": issues,
            "policy": {"execution_scope": compiled.plan.settings.get("execution_scope", "WINDOW"),
                       "monitor_indices": sorted({
                           int(node.params["compiled_capture_source"]["monitor_index"])
                           for node in compiled.plan.nodes
                           if node.params.get("compiled_capture_source", {}).get("source_kind") == "display"
                       }),
                       "declared_real_input": compiled.project.settings.get("real_input") is True,
                       "real_input": False,
                       "io_policies": [
                           {"type": resource.resource_type,
                            **_fields(resource.value, "mode", "capture_scope", "max_actions", "allowed_actions")}
                           for resource in compiled.project.resources
                           if resource.resource_type in {"input_execution_policy", "supervised_desktop_io_policy"}
                       ][:20]},
        }

    def koyori_run_l2_replay(self, blueprint_path: str, frames_path: str, *, start: int = 0,
                             stop: int | None = None, stride: int = 1, max_steps: int | None = None,
                             variants_path: str | None = None) -> dict[str, object]:
        """Rehearse a Saved Blueprint twice on recording frames with dry-run input."""
        roots = self._roots(self._entries())
        blueprint = self._path(blueprint_path, roots)
        frames = self._path(frames_path, roots)
        variants = self._path(variants_path, roots) if variants_path is not None else None
        if variants is not None and (variants.suffix.casefold() != ".json" or not variants.is_file()):
            raise KoyoriMcpGatewayError("MCP_VARIANTS_JSON_REQUIRED")
        if (type(start) is not int or start < 0 or type(stride) is not int or stride < 1
                or (stop is not None and (type(stop) is not int or stop <= start))):
            raise KoyoriMcpGatewayError("MCP_REPLAY_FRAME_RANGE_INVALID")
        steps = _REPLAY_MAX_STEPS if max_steps is None else _limit(max_steps, _REPLAY_MAX_STEPS)
        self._inspect_blueprint_scope(blueprint, roots, replay=True)
        if frames.is_dir():
            for entry in frames.iterdir():
                if entry.suffix.casefold() in _FRAME_EXTENSIONS or entry.name == "annotation_project.json":
                    self._path(entry, roots)
        elif not (frames.is_file() and frames.suffix.casefold() == ".mp4"):
            raise KoyoriMcpGatewayError("MCP_REPLAY_SOURCE_REQUIRED")
        output = self.runs_root / f"mcp_l2_{uuid4().hex}"
        started = monotonic()
        options = dict(start=start, stop=stop, stride=stride, max_steps=steps, run_timeout_ms=_REPLAY_TIME_MS,
                       cancellation=_ReplayDeadline())
        output.mkdir(parents=True, exist_ok=False)
        if variants is None:
            report = verify_blueprint_replay(blueprint, frames, **options)
            report["elapsed_ms"] = round((monotonic() - started) * 1000)
            write_replay_report(report, output)
        else:
            config = read_bounded_metadata_file(variants)
            comparison = compare_replay_variants(blueprint, frames, config, output=output, **options)
            rows = comparison["variants"]
            baseline = rows[0] if rows else {}
            report = (read_bounded_metadata_file(output / baseline["report_file"], max_bytes=_REPORT_MAX_BYTES)
                      if "report_file" in baseline else baseline)
            report["variant_summary"] = [
                _fields(row, "id", "ok", "status", "compile_ok", "repeat_equal", "recognition_hits",
                         "frames_consumed", "first_fault_node", "dry_run_action_count",
                         "prescreen_verdict", "prescreen_reason")
                for row in rows
            ]
        return {**_fields(report, *_CLEANUP_FIELDS, "variant_summary"), "ok": bool(report.get("ok")),
                "real_input": False, "second_runner": bool(report.get("second_runner")),
                "frames_consumed": report.get("frames_consumed", 0),
                "recognition_hits": report.get("recognition_hits", 0),
                "first_fault_node": _identifier(report.get("first_fault_node")),
                "repeat_equal": bool(report.get("repeat_equal")), "minimap": report.get("minimap", {}),
                "dry_run_action_count": len(report.get("dry_run_actions", ())), "report_dir": str(output)}

    def koyori_inspect_recent_runs(self, limit: int = 5) -> dict[str, object]:
        """Read bounded cleanup, visit and navigation summaries from recent local receipts."""
        limit = _limit(limit, 50)
        candidates = []
        runs_root = self.runs_root
        for pattern, kind, name in (
            ("latest/canonical_runs/*", "canonical", ""),
            ("b1_*", "computer_use", "steps.jsonl"),
            ("b3_*", "computer_use", "steps.jsonl"),
            ("ext_cu_*", "computer_use", "steps.jsonl"),
            ("l2_*", "l2_replay", "replay_report.json"),
            ("mcp_l2_*", "l2_replay", "replay_report.json"),
        ):
            for directory in runs_root.glob(pattern):
                if not directory.resolve().is_relative_to(runs_root):
                    continue
                report = resolve_canonical_run_evidence_path(directory) if kind == "canonical" else directory / name
                if kind == "l2_replay" and not report.is_file():
                    report = directory / "comparison_report.json"
                if report.is_file() and report.resolve().is_relative_to(runs_root):
                    candidates.append((report.stat().st_mtime_ns, report, kind))
        return {"ok": True, "runs": [_run_summary(path, kind)
                                     for _, path, kind in heapq.nlargest(limit, candidates)]}

    def koyori_query_learned_capabilities(self, query: str = "", limit: int = 20) -> dict[str, object]:
        """Read the current learned capability index and public Manifest fields."""
        limit = _limit(limit, 100)
        if len(query) > 512:
            raise KoyoriMcpGatewayError("MCP_QUERY_TOO_LONG")
        repository = create_default_learned_capability_registry_repository()
        entries = [row for row in repository.synchronize(persist=False)["entries"]
                   if row["admission_state"] == "approved"]
        if not entries and not repository.path.is_file():
            return {"ok": True, "available": False, "capabilities": []}
        roots = self._roots(self._entries())
        terms = query.casefold().split()
        matches = []
        for entry in entries:
            summary = entry["description"] or entry["display_name"]
            searchable = " ".join([entry["capability_id"], entry["intent_family"], summary, *entry["semantic_tokens"]])
            if all(term in searchable.casefold() for term in terms):
                manifest = load_learned_capability_manifest(repository.root / entry["manifest_relative_path"])
                match = public_blueprint_fields({
                    **_fields(entry, "capability_id", "revision", "intent_family"),
                    **_fields(entry, "display_name", "applicability", "semantic_tags"),
                    "typed_inputs": [port.to_dict() for port in manifest.typed_inputs],
                    "typed_outputs": [port.to_dict() for port in manifest.typed_outputs],
                    "summary": summary[:320], "trust_status": entry["admission_state"],
                })
                match["side_effect_policy"] = entry["side_effect_policy"]
                if raw := entry["provenance"].get("source_blueprint_path"):
                    source = Path(raw).resolve()
                    for root in sorted(roots, key=lambda item: len(item.parts), reverse=True):
                        if source.is_relative_to(root) and not source.is_relative_to(repository.root):
                            base = self.project_root if source.is_relative_to(self.project_root) else root
                            match["source_blueprint_path"] = source.relative_to(base).as_posix()
                            if base == root:
                                match["source_blueprint_root"] = roots[root]
                            break
                matches.append(match)
                if len(matches) == limit:
                    break
        return {"ok": True, "available": True, "capabilities": matches}

    def _resident_window_target_snapshot(self) -> dict[str, object]:
        try:
            reply = self.resident_client_factory().request(CONTROL_WINDOW_TARGET_SNAPSHOT)
        except (OSError, RuntimeError, ValueError):
            return {}
        return dict(reply.get("result") or {}) if isinstance(reply, Mapping) and reply.get("ok") is True else {}

    def _grant_admission_check(self, expected_grant_id: str, loop: ComputerUseBrainLoop):
        def check():
            grant, reason = load_active_external_computer_use_grant(self.resident_state_dir)
            if grant is None:
                loop.cancel()
                raise ComputerUseRejection(reason)
            if grant.grant_id != expected_grant_id:
                loop.cancel()
                raise ComputerUseRejection("EXTERNAL_COMPUTER_USE_GRANT_SUPERSEDED")
        return check

    def _session_summary(self, loop: ComputerUseBrainLoop | None) -> dict[str, object] | None:
        if loop is None:
            return None
        return {
            "session_id": loop.session.session_id,
            "status": loop.session.status,
            "turns_used": loop.session.turns_started,
            "turns_remaining": max(0, loop.session.policy.max_turns - loop.session.turns_started),
            "human_takeover": loop.human_takeover_triggered,
            "real_input_authorized": loop.policy.confirmed_real_input,
            "pointer_mode": loop.policy.pointer_mode,
        }

    def _active_computer_use(self, session_id: str) -> tuple[ComputerUseBrainLoop, str]:
        with self._cu_lock:
            loop, grant_id = self._cu_loop, self._cu_grant_id
        if loop is None or not isinstance(session_id, str) or loop.session.session_id != session_id:
            raise KoyoriMcpGatewayError("EXTERNAL_COMPUTER_USE_SESSION_NOT_FOUND")
        return loop, grant_id

    def koyori_computer_use_status(self) -> dict[str, object]:
        """Read local user authorization, scope, safety and active External Computer Use session status."""
        grant, reason = load_active_external_computer_use_grant(self.resident_state_dir)
        now_ms = int(time() * 1000)
        with self._cu_lock:
            loop = self._cu_loop
        return {
            "ok": True,
            "real_input": False,
            "authorized": grant is not None,
            "authorization_reason": reason,
            "real_input_authorized": bool(grant.confirmed_real_input) if grant is not None else False,
            "scope": ("DISPLAY" if grant.monitor_index else "DESKTOP") if grant is not None else "",
            "monitor_index": grant.monitor_index if grant is not None else None,
            "allowed_actions": list(grant.allowed_actions) if grant is not None else [],
            "expires_in_s": max(0, (grant.expires_at_ms - now_ms) // 1000) if grant is not None else 0,
            "use_resident_bound_window": bool(grant.use_resident_bound_window) if grant is not None else False,
            "any_visible_window": bool(grant.any_visible_window) if grant is not None else False,
            "window_rules": [
                {"process": item["process"], "title_contains": item.get("title_contains", "")}
                for item in (grant.window_rules if grant is not None else ())
            ],
            "coordinate_grid_overlay": bool(grant.coordinate_grid_overlay) if grant is not None else False,
            "pointer_mode": grant.pointer_mode if grant is not None else None,
            "max_turns": grant.max_turns if grant is not None else 0,
            "process_elevated": _process_elevated(),
            "active_session": self._session_summary(loop),
            **self._resident_status(),
        }

    def koyori_computer_use_start(self, goal: str, max_turns: int | None = None) -> dict[str, object]:
        """Start one bounded External Computer Use session under the user's active local authorization grant."""
        if not isinstance(goal, str) or not goal.strip() or len(goal.strip()) > 1000:
            raise KoyoriMcpGatewayError("EXTERNAL_COMPUTER_USE_GOAL_INVALID")
        grant, reason = load_active_external_computer_use_grant(self.resident_state_dir)
        if grant is None:
            raise KoyoriMcpGatewayError(reason)
        window_snapshot = self._resident_window_target_snapshot() if grant.use_resident_bound_window else None
        try:
            policy = resolve_grant_policy(grant, resident_window_snapshot=window_snapshot)
        except ValueError as exc:
            raise KoyoriMcpGatewayError(str(exc)) from exc
        turns = grant.max_turns if max_turns is None else min(grant.max_turns, _limit(max_turns, grant.max_turns))
        stale_loop = None
        with self._cu_lock:
            if self._cu_loop is not None:
                if self._cu_loop.session.status not in TERMINAL_STATES:
                    raise KoyoriMcpGatewayError("EXTERNAL_COMPUTER_USE_SESSION_ALREADY_ACTIVE")
                stale_loop, self._cu_loop, self._cu_grant_id = self._cu_loop, None, ""
                self._cu_last_session = stale_loop
        if stale_loop is not None:
            stale_loop.close()
        loop = ComputerUseBrainLoop(
            goal=goal.strip(),
            policy=policy,
            provider_spec=None,
            output_dir=self.runs_root / f"ext_cu_{uuid4().hex[:12]}",
            max_turns=turns,
            application=self._cu_application,
            capture=self._cu_capture,
            windows=self._cu_windows,
            services=self._cu_services,
            activity_factory=self._cu_activity_factory,
        )
        safety = loop.application.application_safety_snapshot()
        if safety.get("quarantined"):
            loop.close()
            with self._cu_lock:
                self._cu_last_session = loop
            return {
                "ok": False,
                "real_input": False,
                "error_code": "CANONICAL_APPLICATION_QUARANTINED",
                "quarantined": True,
                "safety": _fields(safety, "state", "quarantined", "reason", "run_id"),
            }
        with self._cu_lock:
            self._cu_loop = loop
            self._cu_grant_id = grant.grant_id
        return {
            "ok": True,
            "real_input": False,
            "real_input_authorized": policy.confirmed_real_input,
            "process_elevated": _process_elevated(),
            "session_id": loop.session.session_id,
            "scope": policy.scope,
            "monitor_index": policy.monitor_index,
            "allowed_actions": list(policy.allowed_actions),
            "coordinate_grid_overlay": policy.coordinate_grid_overlay,
            "max_turns": turns,
            "coordinate_convention": (
                "Use point={'space':'normalized','x':...,'y':...} with each axis in [0,1) in the current view_region "
                "(matches the 0.1..0.9 grid overlay), or physical screen pixels inside capture_region."
            ),
        }

    def koyori_computer_use_observe(
        self,
        session_id: str,
        include_image: bool = True,
        max_image_dimension: int = 1280,
        coordinate_grid: bool | None = None,
        image_format: str = "jpeg",
        crop_window_ref: str = "",
        crop_rect: dict[str, int] | None = None,
    ) -> dict[str, object]:
        """Capture a fresh screenshot, window list, and frame_id for the active External Computer Use session.

        Set crop_window_ref to an eligible window's client area or crop_rect to
        {'x','y','width','height'} in physical screen pixels. Use one crop selector.
        Normalized action coordinates refer to the returned view_region for this frame_id.
        """
        loop, grant_id = self._active_computer_use(session_id)
        try:
            payload, image_bytes, mime_type = loop.observe_external(
                coordinate_grid=coordinate_grid,
                max_image_dimension=max_image_dimension,
                image_format=image_format,
                crop_window_ref=crop_window_ref,
                crop_rect=crop_rect,
                extra_admission_check=self._grant_admission_check(grant_id, loop),
            )
        except (ComputerUseRejection, CanonicalApplicationAdmissionError) as exc:
            safety = loop.application.application_safety_snapshot()
            return {
                "ok": False,
                "real_input": False,
                "error_code": str(exc),
                "session_id": session_id,
                "quarantined": bool(safety.get("quarantined")),
                "human_takeover": loop.human_takeover_triggered,
                "session_status": loop.session.status,
            }
        result: dict[str, object] = {"ok": True, "real_input": False, **payload}
        if include_image:
            result["_mcp_image"] = self._computer_use_image(image_bytes, mime_type)
        return result

    @staticmethod
    def _computer_use_image(image_bytes, mime_type):
        return {"data_base64": b64encode(image_bytes).decode("ascii"), "mime_type": mime_type}

    def koyori_crop_observation_template(
        self, session_id: str, frame_id: str, rect: dict[str, int], target_path: str,
    ) -> dict[str, object]:
        """Save a PNG crop of the current authorized original frame. Rect uses physical screen pixels."""
        loop, grant_id = self._active_computer_use(session_id)
        roots = self._roots(self._entries())
        target = self._path(target_path, roots)
        if target.suffix.lower() != ".png":
            raise KoyoriMcpGatewayError("COMPUTER_USE_TEMPLATE_PNG_REQUIRED")
        check = self._grant_admission_check(grant_id, loop)
        try:
            data, width, height = loop.crop_observation_template(frame_id, rect, extra_admission_check=check)
            check()
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)
        except FileExistsError as exc:
            raise KoyoriMcpGatewayError("COMPUTER_USE_TEMPLATE_TARGET_EXISTS") from exc
        except ComputerUseRejection as exc:
            raise KoyoriMcpGatewayError(str(exc)) from exc
        root = max((root for root in roots if target.is_relative_to(root)), key=lambda path: len(path.parts))
        return {"ok": True, "real_input": False, "root": roots[root],
                "relative_path": target.relative_to(root).as_posix(), "width": width, "height": height}

    def koyori_computer_use_act(
        self,
        session_id: str,
        frame_id: str,
        action: str,
        window_ref: str = "",
        point: dict[str, object] | None = None,
        start: dict[str, object] | None = None,
        end: dict[str, object] | None = None,
        duration_ms: int | None = None,
        clicks: int | None = None,
        keys: list[str] | None = None,
        text: str | None = None,
        region: dict[str, int] | None = None,
        expected_text: str | None = None,
        observe_after_ms: int | None = None,
        include_image: bool = True,
        max_image_dimension: int = 1280,
        coordinate_grid: bool | None = None,
        image_format: str = "jpeg",
        crop_window_ref: str = "",
        crop_rect: dict[str, int] | None = None,
        key: str | None = None,
        hold_ms: int | None = None,
        dx: int | None = None,
        dy: int | None = None,
        steps: int | None = None,
        step_interval_ms: int | None = None,
    ) -> dict[str, object]:
        """Execute one typed Computer Use desktop action against the current frame_id through Koyori's unique Runner.

        Supported actions (when permitted by the user's active grant):
        - focus_window: requires window_ref
        - click / double_click / right_click: requires point={'space':'normalized'|'screen','x':...,'y':...}
        - drag: requires start, end, duration_ms (20..1000)
        - scroll: requires point, clicks (-5..5, non-zero)
        - key_press: requires key and hold_ms (20..2000)
        - hotkey: requires keys (2..4 keys), optional hold_ms (0 or 20..2000)
        - mouse_move_relative: requires dx, dy (-2000..2000, nonzero vector), optional steps (1..20)
          and step_interval_ms (0..100)
        - key_sequence: requires keys (1..12 keys, e.g. ['w', 'space', 'enter'])
        - type_text: requires text (printable string, <=256 chars)
        - ocr_read: optional region={'x','y','width','height'} in screen pixels, optional expected_text
        - wait: requires duration_ms (1..3000) and empty window_ref

        Set observe_after_ms (0..3000) to request one fresh post_observation after success.
        Its image and crop options are the same as koyori_computer_use_observe.
        """
        loop, grant_id = self._active_computer_use(session_id)
        if not isinstance(action, str) or action not in ACTION_FIELDS:
            return {
                "ok": False,
                "real_input": False,
                "effect_verified": False,
                "error_code": "COMPUTER_USE_ACTION_NOT_ALLOWED",
                "session_id": session_id,
            }
        optional_values = {
            "point": point,
            "start": start,
            "end": end,
            "duration_ms": duration_ms,
            "clicks": clicks,
            "keys": keys,
            "key": key,
            "hold_ms": hold_ms,
            "dx": dx,
            "dy": dy,
            "steps": steps,
            "step_interval_ms": step_interval_ms,
            "text": text,
            "region": region,
            "expected_text": expected_text,
        }
        proposal: dict[str, object] = {
            "schema": PROPOSAL_SCHEMA,
            "action": action,
            "frame_id": frame_id,
            "window_ref": window_ref,
        }
        for field in ACTION_FIELDS[action]:
            if field in optional_values and (optional_values[field] is not None or action == "ocr_read"):
                proposal[field] = optional_values[field]
        try:
            receipt = loop.act_external(
                proposal,
                extra_admission_check=self._grant_admission_check(grant_id, loop),
                observe_after_ms=observe_after_ms,
                observation_options={
                    "max_image_dimension": max_image_dimension,
                    "coordinate_grid": coordinate_grid,
                    "image_format": image_format,
                    "crop_window_ref": crop_window_ref,
                    "crop_rect": crop_rect,
                },
            )
        except (ComputerUseRejection, CanonicalApplicationAdmissionError) as exc:
            safety = loop.application.application_safety_snapshot()
            return {
                "ok": False,
                "real_input": False,
                "error_code": str(exc),
                "session_id": session_id,
                "effect_verified": False,
                "quarantined": bool(safety.get("quarantined")),
                "human_takeover": loop.human_takeover_triggered,
                "session_status": loop.session.status,
            }
        result = {
            **receipt,
            "effect_verified": False,
            "real_input": action not in {"wait", "ocr_read"} and bool(receipt.get("ok")),
        }
        error = str(result.get("error_code", ""))
        if "PRIVILEGE_LEVEL_MISMATCH" in error or "EXECUTION_SCOPE_POINTER_PLACEMENT_UIPI_DENIED" in error:
            result["process_elevated"] = _process_elevated()
            result["permission_hint"] = (
                "Windows 拒绝了输入。若目标以管理员身份运行，请以管理员身份重新启动外部 MCP 客户端，"
                "使其启动的 MCP 服务与目标窗口权限匹配。"
            )
        post = result.pop("_post_observation", None)
        if post is not None:
            payload, image_bytes, mime_type = post
            result["post_observation"] = payload
            if include_image:
                result["_mcp_image"] = self._computer_use_image(image_bytes, mime_type)
        return result

    def koyori_computer_use_stop(self, session_id: str = "", reason: str = "external_stop") -> dict[str, object]:
        """Stop the active External Computer Use session and release task ownership and input hooks."""
        with self._cu_lock:
            loop = self._cu_loop
            if session_id and (loop is None or loop.session.session_id != session_id):
                raise KoyoriMcpGatewayError("EXTERNAL_COMPUTER_USE_SESSION_NOT_FOUND")
            self._cu_loop, self._cu_grant_id = None, ""
        if loop is None:
            return {"ok": True, "real_input": False, "stopped": False, "session_id": "", "reason": str(reason)[:120]}
        stopped_id = loop.session.session_id
        takeover = loop.human_takeover_triggered
        loop.close()
        with self._cu_lock:
            self._cu_last_session = loop
        return {
            "ok": True,
            "real_input": False,
            "stopped": True,
            "session_id": stopped_id,
            "reason": str(reason)[:120],
            "human_takeover": takeover,
            "ownership_clean": loop.application.physical_hid_input_ownership.clean,
        }


def _run_summary(path, kind):
    row = {"run_id": path.parent.name, "kind": kind, "ok": None, "run_state": "",
           "elapsed_ms": None, "cleanup_complete": None, "terminal_input_release_confirmed": None,
           "node_visits": {}, "navigation_branches": {}}
    try:
        if kind == "computer_use":
            if path.stat().st_size > _REPORT_MAX_BYTES:
                raise KoyoriMcpGatewayError("MCP_RUN_REPORT_TOO_LARGE")
            with path.open(encoding="utf-8") as stream:
                steps = [json.loads(line) for line in stream if line.strip()]
            if steps:
                actions = [step for step in steps if "ok" in step]
                last = actions[-1] if actions else {}
                _project_run_facts(row, last)
                row["run_state"] = _identifier(last.get("status"))
                row["node_visits"] = dict(Counter(
                    _identifier(step["action_kind"]) for step in actions if step.get("action_kind")
                ).most_common(12))
            return {**row, **run_health_from_counts(row, {})}
        if kind == "canonical":
            cached = cached_canonical_run_summary(path)
            if cached is not None:
                _project_run_facts(row, cached)
                row.update(run_state=_identifier(cached["run_state"]), elapsed_ms=cached["elapsed_ms"],
                           node_visits={_identifier(k): v for k, v in cached["node_visits"].items() if _identifier(k)},
                           task_progress=public_task_progress(cached["task_progress"]),
                           recognition_health=public_recognition_health(cached["recognition_health"]))
                return {**row, **cached["health_summary"]}
            report = read_canonical_run_evidence(path, max_bytes=_REPORT_MAX_BYTES, expand_shared=False)
            receipt = report.get("receipt") or {}
            evidence = report.get("result") or {}
            _project_run_facts(row, {**receipt, **receipt.get("terminal_cleanup_receipt", {})})
            row["run_state"] = _identifier(receipt.get("run_state"))
            duration = evidence.get("run_elapsed_ms")
            row["elapsed_ms"] = duration if type(duration) is int and duration >= 0 else None
            trace = evidence.get("trace", ())
            visits = evidence.get("visited", ()) or [item.get("node_id") for item in trace]
            row["node_visits"] = dict(Counter(filter(None, map(_identifier, visits))).most_common(12))
            row["recognition_health"] = public_recognition_health(evidence.get("recognition_health") or {})
            row["task_progress"] = public_task_progress(receipt.get("task_progress"))
            return {**row, **summarize_canonical_run(receipt, evidence)}
        else:
            report = read_bounded_metadata_file(path, max_bytes=_REPORT_MAX_BYTES)
            evidence = report.get("variants", [{}])[0] if report.get("variants") else report
            _project_run_facts(row, evidence)
            row["run_state"] = ("completed" if evidence.get("ok") else "cancelled" if report.get("cancelled") else "failed")
            visits = evidence.get("node_visits", ())
            branches = [(node, "", outcome) for event, node, outcome in evidence.get("branch_trace", ()) if event == "node_exit"]
        row["node_visits"] = dict(Counter(filter(None, map(_identifier, visits))).most_common(12))
        branch_counts = {}
        for node, op, outcome in branches:
            label = node if node in NAVIGATION_NODES else None
            if label and (tag := _identifier(outcome)):
                branch_counts.setdefault(label, Counter())[tag] += 1
        row["navigation_branches"] = {label: dict(counts.most_common(12)) for label, counts in branch_counts.items()}
    except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError):
        row.update(run_state="report_unavailable")
    return {**row, **run_health_from_counts(row, row["navigation_branches"])}


def _project_run_facts(row, evidence):
    for key in ("ok", *_CLEANUP_FIELDS):
        if type(evidence.get(key)) is bool:
            row[key] = evidence[key]
    duration = evidence.get("elapsed_ms")
    if type(duration) is int and duration >= 0:
        row["elapsed_ms"] = duration
