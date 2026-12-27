from __future__ import annotations

"""Human teaching → normal Blueprint draft authoring, never execution/admission.

The Dataset Store revalidates evidence; the existing draft materializer and
canonical validator/compiler own graph contracts. Natural-language explanations
are copied as evidence only. Explicit human choices supply every binding.
"""

from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_draft_authoring import (
    BlueprintDraftObjectSpec, BlueprintDraftEdgeSpec, BlueprintDraftRecipe,
    load_blueprint_draft_seed, materialize_blueprint_draft,
)
from automation_studio.canonical_authoring_contract import (
    query_blueprint_authoring_manifest, validate_blueprint_authoring_document, compile_blueprint_authoring_preview,
)
from automation_studio.capability_discovery import build_capability_catalog_snapshot, CompositionProposal, CompositionSelection
from automation_studio.game_control_profile import GameControlProfile
from automation_studio.gameplay_strategy_teaching import sequence_frames, sequence_fingerprint, frame_position
from automation_studio.gameplay_video import video_assets, read_index, media_path
from automation_studio.learned_capability_dependency_closure import build_learned_capability_dependency_closure
from automation_studio.model_resource_registry import resolve_observer_profile_resource
from automation_studio.nodes.builtin import default_registry
from automation_studio.project_editing_identity import assign_new_project_editing_identity
from automation_studio.training_dataset_project import AnnotationProjectStore

KEY = "gameplay_teaching_blueprint_candidate"
SCHEMA = "gameplay_teaching_blueprint_candidate_v1"
ROLES = ("observation", "danger_action", "result_verification")
STATE_LABELS = {
    "EVIDENCE_VALID": "教学证据有效；语义尚未完整绑定",
    "BINDINGS_MISSING": "候选缺少资源或人工绑定",
    "COMPILE_FAILED": "候选编译失败",
    "COMPILE_OK": "正式编译通过；等待实机验证（不是已验证技能）",
    "STALE": "来源或资源已变化；旧编译资格已撤销",
}


def digest(value):
    return "sha256:" + sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _dataset_location(dataset_root, blueprint_directory):
    """Existing locator supports absolute paths when Windows drives differ.

    Keep the explicitly selected Dataset in place; never copy or mutate it.
    Identity/revision/content checks still belong to AnnotationProjectStore.
    """
    try:
        return os.path.relpath(dataset_root, blueprint_directory)
    except ValueError:
        return str(Path(dataset_root).resolve())


@dataclass(frozen=True)
class TeachingCandidateBindings:
    observation_record: str = ""
    action_record: str = ""
    result_record: str = ""
    trigger_path: str = ""
    trigger_operator: str = "=="
    trigger_expected: bool | float = True
    semantic_action: str = ""
    verification_path: str = ""
    verification_operator: str = "eq"
    verification_expected: bool | float = True
    timing: str = ""
    wait_ms: int = 0
    press_ms: int = 60
    timeout_ms: int = 3000
    targetless_confirmed: bool = False
    human_confirmed: bool = False
    mechanic_id: str = ""

    def validate(self):
        if any(type(getattr(self, key)) is not str for key in (
                "observation_record", "action_record", "result_record", "trigger_path", "trigger_operator",
                "semantic_action", "verification_path", "verification_operator", "timing", "mechanic_id")):
            raise ValueError("候选绑定字段类型错误")
        for key, low, high in (("wait_ms", 0, 10000), ("press_ms", 1, 10000), ("timeout_ms", 1, 120000)):
            if type(getattr(self, key)) is not int or not low <= getattr(self, key) <= high:
                raise ValueError("候选时序预算无效：" + key)
        for key in ("targetless_confirmed", "human_confirmed"):
            if type(getattr(self, key)) is not bool: raise ValueError("候选确认字段类型错误")
        for key in ("trigger_expected", "verification_expected"):
            if type(getattr(self, key)) not in (bool, int, float): raise ValueError("请使用明确的布尔或数值期望")
        digest(asdict(self))  # rejects non-finite values


def read_evidence(dataset_root, dataset_id, sequence_id):
    store = AnnotationProjectStore(dataset_root)
    before = store.load(verify_frame_files=False)
    records = store.read_gameplay_teaching(sequence_id, expected_project_id=dataset_id)
    mechanics = store.read_gameplay_mechanics(sequence_id, expected_project_id=dataset_id)
    after = store.load(verify_frame_files=False)
    if before.project_hash != after.project_hash: raise ValueError("读取期间教学资源发生变化，请重新选择")
    frames = sequence_frames(after, sequence_id)
    video = next((a for a in video_assets(after) if a["sequence_id"] == sequence_id), None)
    rows = (read_index(media_path(store.root, video["index_path"]), frame_count=video["frame_count"],
        expected_sha256=video["index_sha256"]) if video else None)
    evidence = []
    for record in records:
        start, end = frame_position(frames, record.start_frame_id), frame_position(frames, record.end_frame_id)
        evidence.append({"record": record.to_dict(), "start_index": start, "end_index": end,
            "start_pts_us": rows[start][0] if rows else None, "end_pts_us": rows[end][0] if rows else None,
            "capture_start": rows[start][1] if rows else frames[start].extras.get("capture_sequence", {}).get("timestamp"),
            "capture_end": rows[end][1] if rows else frames[end].extras.get("capture_sequence", {}).get("timestamp"),
            # Preserve actual Store/index evidence, including original capture
            # IDs distinct from video frame addresses. Historical provenance
            # never grants live observation or input authority.
            "source_start_frame": frames[start].to_dict(), "source_end_frame": frames[end].to_dict(),
            "video_start_capture": deepcopy(rows[start]) if rows else None,
            "video_end_capture": deepcopy(rows[end]) if rows else None})
        if record.spatial_keyframes:
            evidence[-1]["spatial_source_frames"] = [{"frame": frames[frame_position(frames, key.frame_id)].to_dict(),
                "video_capture": deepcopy(rows[frame_position(frames, key.frame_id)]) if rows else None}
                for key in record.spatial_keyframes]
    evidence.sort(key=lambda item: (item["start_index"], item["end_index"], item["record"]["record_id"]))
    result = {"dataset_project_id": dataset_id, "dataset_revision": after.revision, "dataset_hash": after.project_hash,
        "sequence_id": sequence_id, "sequence_fingerprint": sequence_fingerprint(after, sequence_id),
        "video_source": video["source"] if video else None, "records": evidence}
    # Omit absent extension to preserve old saved candidate evidence identity.
    if mechanics:
        result["mechanics"] = [{"mechanic": m.to_dict(), "source_frames": [{
            "frame": frames[frame_position(frames, fid)].to_dict(),
            "video_capture": deepcopy(rows[frame_position(frames, fid)]) if rows else None}
            for fid in sorted({f.frame_id for p in m.phases for f in (p.start, p.end, *p.transition_frames)} |
                {s.frame_id for o in m.objects for s in o.samples}, key=lambda fid: frame_position(frames, fid))]}
            for m in mechanics]
    return result


def resource_choices(seed_path, registry=None):
    registry = registry or default_registry()
    seed = load_blueprint_draft_seed(seed_path, registry)
    closure = build_learned_capability_dependency_closure(seed_path)
    providers = seed.provider_map()
    choices = {"seed": seed, "closure": closure, "paths": [], "actions": [], "gaps": []}
    for kind in ("capture_source", "capture_transport", "observer_profile", "game_control_profile"):
        if kind not in providers: choices["gaps"].append("正式资源缺少：" + kind)
    if "observer_profile" in providers:
        node_id, _ = providers["observer_profile"]
        node = next(n for n in seed.project.nodes if n.id == node_id)
        profile = resolve_observer_profile_resource(seed.project, node.params.get("resource_id", "")).profile
        for observer in profile.observers:
            if not observer.enabled: continue
            output = observer.output
            # Only typed output contracts expose selectable predicates, never
            # arbitrary field names inferred from a teaching string/model.
            if output.kind in {"presence_flag", "scalar_measurement"}:
                choices["paths"].append({"path": output.scene_path + (".value" if output.kind == "scalar_measurement" else ""),
                    "label": observer.observer_id, "kind": output.kind, "observer": observer.to_dict()})
    if "game_control_profile" in providers:
        node_id, _ = providers["game_control_profile"]
        node = next(n for n in seed.project.nodes if n.id == node_id)
        resource = next(r for r in seed.project.resources if r.id == node.params.get("resource_id"))
        profile = GameControlProfile.from_dict(resource.value)
        choices["actions"] = [binding.to_dict() for binding in profile.bindings]
    return choices


def _graph_identity(project):
    value = project.to_dict()
    value["meta"] = {key: item for key, item in project.meta.items() if key != KEY}
    return digest(value)


def _invocation_entry(project):
    entry = next(n for n in project.nodes if n.id == project.entry_node)
    if entry.spec != "core.start":
        return entry.id
    successors = [e for e in project.edges if e.enabled and e.kind == "exec" and e.src_node == entry.id and e.src_port == "success"]
    if len(successors) != 1:
        raise ValueError("正式试跑入口必须保留唯一观察／等待链")
    return successors[0].dst_node


class GameplayTeachingBlueprintCandidate:
    """Disposable authoring document; persisted by normal Blueprint serializer."""
    def __init__(self, dataset_root, dataset_id, sequence_id, *, registry=None):
        self.registry = registry or default_registry()
        self.dataset_root = Path(dataset_root).resolve()
        self.evidence = read_evidence(self.dataset_root, dataset_id, sequence_id)
        if not self.evidence["records"] and not self.evidence.get("mechanics"): raise ValueError("这段录像尚无已保存教学；请先保存教学")
        self.bindings = TeachingCandidateBindings(mechanic_id=self.evidence.get("mechanics", [{}])[0].get("mechanic", {}).get("mechanic_id", ""))
        self.seed_path = None
        self.seed_identity = None
        self.project = None
        self.saved_path = None
        self.saved_sha256 = None
        self.state, self.gaps, self.compile_result = "EVIDENCE_VALID", [], None

    def select_resources(self, path):
        choices = resource_choices(path, self.registry)
        self.seed_path = Path(path).resolve()
        self.seed_identity = choices["closure"]
        self.project = None
        self.state, self.compile_result = "BINDINGS_MISSING", None
        return choices

    def revalidate(self):
        try:
            current = read_evidence(self.dataset_root, self.evidence["dataset_project_id"], self.evidence["sequence_id"])
            if current != self.evidence: raise ValueError("教学 revision、录像、Frame ID 或 PTS 已变化；请重新创建候选")
            if self.seed_path and build_learned_capability_dependency_closure(self.seed_path) != self.seed_identity:
                raise ValueError("正式资源蓝图或模型内容已变化；请重新选择并审核")
        except Exception:
            self.state, self.compile_result = "STALE", None
            raise

    def _binding_gaps(self, choices):
        b = self.bindings
        b.validate()
        gaps = list(choices["gaps"] if choices else ["Koyori 还不知道怎样识别这个危险动作；请选择正式资源蓝图"])
        if b.mechanic_id:
            from automation_studio.gameplay_mechanic_teaching import GameplayMechanicTeaching, mechanic_authoring_gaps
            selected_mechanic = next((m["mechanic"] for m in self.evidence.get("mechanics", [])
                if m["mechanic"]["mechanic_id"] == b.mechanic_id), None)
            if selected_mechanic is None: gaps.append("所选多阶段机制不存在；禁止沿用旧阶段。")
            else: gaps.extend(mechanic_authoring_gaps(GameplayMechanicTeaching.from_dict(selected_mechanic)))
        selected = []
        for kind, rid in zip(ROLES, (b.observation_record, b.action_record, b.result_record)):
            item = next((r for r in self.evidence["records"] if r["record"]["record_id"] == rid and r["record"]["kind"] == kind), None)
            if item is None: gaps.append("请选择已保存的" + {"observation": "触发", "danger_action": "动作", "result_verification": "结果"}[kind] + "教学")
            elif item["record"]["review_status"] != "human_reviewed": gaps.append("教学尚未通过人工复核：" + item["record"]["description"])
            if item is not None: selected.append(item)
        if len(selected) == 3 and not selected[0]["start_index"] <= selected[1]["start_index"] <= selected[2]["start_index"]:
            gaps.append("触发、动作、结果的源帧顺序不一致")
        paths = {p["path"] for p in choices["paths"]} if choices else set()
        if b.trigger_path not in paths: gaps.append("尚未指定能识别触发条件的正式 Observer 输出")
        if b.verification_path not in paths: gaps.append("尚未指定成功判定的可信观察条件")
        for path, expected in ((b.trigger_path, b.trigger_expected), (b.verification_path, b.verification_expected)):
            output = next((p for p in choices["paths"] if p["path"] == path), None) if choices else None
            if output and ((output["kind"] == "presence_flag") != (type(expected) is bool)):
                gaps.append("期望值必须匹配正式观察输出的布尔／数值类型")
        actions = {a["semantic_action"] for a in choices["actions"]} if choices else set()
        if b.semantic_action not in actions: gaps.append("尚未绑定建议动作的控制方式；教学文字不是按键事实")
        if not b.targetless_confirmed: gaps.append("请确认选用不需要空间坐标的语义动作；录像框选不是实时 ActionTarget")
        if b.timing not in {"immediate", "wait_reobserve"} or b.timing == "immediate" and b.wait_ms:
            gaps.append("无法从录像证明实际动作时机；请明确选择立即判断或等待后重新观察")
        if not b.human_confirmed: gaps.append("尚未人工确认条件、动作与验证的对应关系")
        return gaps

    def build(self, bindings, *, target_path, name="攻略教学技能候选"):
        self.bindings = bindings
        self.compile_result = None
        self.revalidate()
        choices = resource_choices(self.seed_path, self.registry) if self.seed_path else None
        self.gaps = self._binding_gaps(choices)
        target = Path(target_path).resolve()
        if choices and choices["closure"]["dependency_count"] and target.parent != self.seed_path.parent:
            self.gaps.append("资源含相对模型依赖；请保存至资源蓝图同目录，或先通过正式资源工具打包")
        if self.gaps:
            self.project = BlueprintV2Project(name=name, entry_node="gtw_start", nodes=[
                BlueprintV2Node("gtw_start", "core.start"), BlueprintV2Node("gtw_unresolved", "core.fail",
                    params={"reason": "GAMEPLAY_TEACHING_CANDIDATE_UNRESOLVED"})], edges=[
                BlueprintV2Edge("gtw_unresolved_edge", "exec", "gtw_start", "success", "gtw_unresolved", "exec_in")])
            assign_new_project_editing_identity(self.project)
            self.state = "BINDINGS_MISSING"
        else:
            try:
                self.project = self._materialize(bindings, target, name)
                self.state = "COMPILE_OK"
            except Exception as exc:
                self.state = "COMPILE_FAILED"
                self.gaps = [str(exc)]
                self.project = None
        if self.project is not None:
            self.project.meta[KEY] = {"schema": SCHEMA, "dataset_location": _dataset_location(self.dataset_root, target.parent),
                "evidence": deepcopy(self.evidence), "bindings": asdict(bindings),
                "seed_path": str(self.seed_path or ""), "seed_identity": deepcopy(self.seed_identity),
                "candidate_only": True, "live_verification": "PENDING", "gaps": list(self.gaps)}
            self.project.meta[KEY]["graph_sha256"] = _graph_identity(self.project)
        return self.state

    def _materialize(self, b, target, name):
        catalog = build_capability_catalog_snapshot(self.registry)
        objects = [BlueprintDraftObjectSpec.create("observe", "gtw_observe", params={"required_fresh": True,
                "require_strictly_newer_on_reentry": True}),
            BlueprintDraftObjectSpec.create("trigger", "gtw_trigger", params={"path": b.trigger_path,
                "operator": b.trigger_operator, "expected": b.trigger_expected, "require_fresh": True}, x=240),
            BlueprintDraftObjectSpec.create("action", "gtw_action", params={"semantic_action": b.semantic_action,
                "verification_path": b.verification_path, "verification_operator": b.verification_operator,
                "verification_expected": b.verification_expected, "retry_policy": "single_attempt", "max_attempts": 1,
                "max_duration_ms": b.timeout_ms, "press_ms": b.press_ms, "required_newer_scene": True}, x=480),
            BlueprintDraftObjectSpec.create("unknown", "gtw_unknown", params={"reason": "TEACHING_CONDITION_OR_EFFECT_UNKNOWN"}, y=240)]
        specs = {"observe": "orchestrator.scene_state_source", "trigger": "logic.scene_state_path_condition",
            "action": "controller.bounded_verified_action_task", "unknown": "core.fail"}
        edges = [BlueprintDraftEdgeSpec("observe_trigger", "exec", "observe", "success", "trigger", "exec_in"),
            BlueprintDraftEdgeSpec("observed_state", "data", "observe", "scene_state", "trigger", "scene_state"),
            BlueprintDraftEdgeSpec("trigger_action", "exec", "trigger", "true", "action", "exec_in")]
        for role, ports in (("observe", ("failure",)), ("trigger", ("false", "failure")), ("action", ("failure", "cancelled", "timeout"))):
            for port in ports: edges.append(BlueprintDraftEdgeSpec(f"{role}_{port}", "exec", role, port, "unknown", "exec_in"))
        entry = "observe"
        if b.timing == "wait_reobserve":
            entry = "wait"
            specs["wait"] = "core.wait"
            objects.append(BlueprintDraftObjectSpec.create("wait", "gtw_wait", params={"seconds": b.wait_ms / 1000.0}, x=-240))
            edges.append(BlueprintDraftEdgeSpec("wait_observe", "exec", "wait", "success", "observe", "exec_in"))
            edges.append(BlueprintDraftEdgeSpec("wait_failed", "exec", "wait", "failure", "unknown", "exec_in"))
        # Query the real registry and use its exact descriptors/ports/ParamSpecs.
        manifest = query_blueprint_authoring_manifest(self.registry, spec_ids=specs.values())
        if {c["spec_id"] for c in manifest["candidates"]} != set(specs.values()):
            raise ValueError("正式 NodeSpec 尚不能满足本候选；不会替换为假节点")
        selections = []
        for role, spec_id in specs.items():
            descriptor = next(d for d in catalog.descriptors if d.source_identity == spec_id)
            selections.append(CompositionSelection(role, descriptor.descriptor_id, descriptor.capability_id, descriptor.source_kind))
        proposal = CompositionProposal("gtw3.authoring", "gtw3.human_choices", "gtw3.candidate", catalog.catalog_revision,
            tuple(selections), ())
        recipe = BlueprintDraftRecipe("gtw3.recipe", name, entry, tuple(objects), tuple(edges))
        # Existing materializer rejects overwrite; preview uses a disposable
        # future path in the selected directory when editing an existing file.
        with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
            preview_path = Path(scratch) / target.name
            if self.seed_identity["dependency_count"]: preview_path = target.parent / (".gtw3-preview-" + Path(scratch).name + ".json")
            draft = materialize_blueprint_draft(proposal, catalog, recipe, self.registry,
                target_path=preview_path, seed_blueprint_path=self.seed_path)
        # Compile with the actual future document path, preserving resolution.
        self.compile_result = compile_blueprint_authoring_preview(draft.project, self.registry, source_path=target)
        return draft.project

    def compile(self, *, source_path):
        self.compile_result = None
        try:
            self.revalidate()
            if self.project is None: raise ValueError("尚未生成候选结构")
            if _graph_identity(self.project) != self.project.meta[KEY]["graph_sha256"]:
                raise ValueError("候选图已编辑；请重新审核并生成结构")
            if asdict(self.bindings) != asdict(TeachingCandidateBindings(**self.project.meta[KEY]["bindings"])):
                raise ValueError("作者化绑定已变化；请重新审核并生成结构")
            choices = resource_choices(self.seed_path, self.registry) if self.seed_path else None
            self.gaps = self._binding_gaps(choices)
            if self.project.meta[KEY]["gaps"] or self.gaps:
                self.state = "BINDINGS_MISSING"
                return self.state
        except Exception as exc:
            self.state, self.gaps = "STALE", [str(exc)]
            return self.state
        validation = validate_blueprint_authoring_document(self.project, self.registry, source_path=source_path)
        try:
            if not validation.ok: raise ValueError("; ".join(validation.errors))
            self.compile_result = compile_blueprint_authoring_preview(self.project, self.registry, source_path=source_path)
            self.state, self.gaps = "COMPILE_OK", []
        except Exception as exc: self.state, self.gaps = "COMPILE_FAILED", [str(exc)]
        return self.state

    def save(self, path):
        target = Path(path).resolve()
        self.revalidate()
        if self.project is None: raise ValueError("编译结构失败；请先修复候选")
        if (_graph_identity(self.project) != self.project.meta[KEY]["graph_sha256"]
                or asdict(self.bindings) != asdict(TeachingCandidateBindings(**self.project.meta[KEY]["bindings"]))):
            self.state, self.compile_result = "STALE", None
            raise ValueError("候选已被编辑；请重新审核并生成结构")
        if not self.project.meta[KEY]["gaps"]:
            if self.seed_identity["dependency_count"] and target.parent != self.seed_path.parent:
                raise ValueError("相对模型依赖需要同目录保存或通过正式资源工具打包")
            if self.compile(source_path=target) != "COMPILE_OK":
                raise ValueError("正式编译未通过：" + "; ".join(self.gaps))
        if target.exists() and (target != self.saved_path or "sha256:" + sha256(target.read_bytes()).hexdigest() != self.saved_sha256):
            raise ValueError("保存位置已存在或文件已被其他编辑器修改；请另存为")
        project = deepcopy(self.project)
        project.meta[KEY]["dataset_location"] = _dataset_location(self.dataset_root, target.parent)
        project.meta[KEY]["graph_sha256"] = _graph_identity(project)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".gtw3-save-", suffix=".json", dir=target.parent)
        os.close(fd)
        try:
            save_blueprint_v2(project, temp)
            reopened = load_blueprint_v2(temp)
            if reopened.to_dict() != project.to_dict(): raise ValueError("Blueprint 保存后身份不一致")
            self.revalidate()
            if target.exists() and "sha256:" + sha256(target.read_bytes()).hexdigest() != self.saved_sha256:
                raise ValueError("保存期间文件发生变化")
            with open(temp, "r+b") as handle: os.fsync(handle.fileno())
            os.replace(temp, target)
        finally: Path(temp).unlink(missing_ok=True)
        self.project, self.saved_path = project, target
        self.saved_sha256 = "sha256:" + sha256(target.read_bytes()).hexdigest()
        self.compile(source_path=target)
        return target

    def save_for_practice(self, path, *, capability_id, display_name):
        """Human-selected export of the complete graph; no input/admission authority.

        Invocation starts at the observation gate, never at the action node.
        The exact exported bytes are subsequently practiced and admitted unchanged.
        """
        from automation_studio.blueprint_v2.models import (
            BlueprintInterfaceDefinition, BlueprintInterfacePort, BlueprintInterfaceBinding,
        )
        from automation_studio.canonical_interface_authoring import canonical_interface_revision
        from automation_studio.project_capability_authoring import derive_current_capability_export
        if not self.saved_path or self.compile(source_path=self.saved_path) != "COMPILE_OK":
            raise ValueError("请先保存并重新校验完整的教学候选")
        if "sha256:" + sha256(self.saved_path.read_bytes()).hexdigest() != self.saved_sha256:
            raise ValueError("已保存蓝图发生变化，请重新打开审核")
        target = Path(path).resolve()
        if target == self.saved_path or target.exists():
            raise ValueError("请选择新的正式试跑蓝图位置；原候选不会被覆盖")
        if not capability_id or not display_name.strip():
            raise ValueError("技能名称与正式能力身份不能为空")
        project = deepcopy(self.project)
        assign_new_project_editing_identity(project)
        project.name = display_name.strip()
        # Existing opt-in environment identity contract; actual Profile is still
        # supplied by Resident. This is not a frame, recognition or permission.
        project.meta.setdefault("product_window_target_environment", {
            "schema": "product_window_target_environment_identity_v0_1",
            "target_role": "primary", "identity_basis": "active_profile_id"})
        interface = BlueprintInterfaceDefinition(
            interface_id="interface:" + digest([capability_id, project.entry_node])[7:31],
            definition_document_id="blueprint:" + digest(project.to_dict())[7:31],
            revision_or_hash="", ports=[
                BlueprintInterfacePort("invoke", "验证／调用", "input", "exec", "exec", True, False),
                BlueprintInterfacePort("completed", "后验通过", "output", "exec", "exec", False, False),
            ], bindings=[
                BlueprintInterfaceBinding("invoke", _invocation_entry(project), "exec_in"),
                BlueprintInterfaceBinding("completed", "gtw_action", "success"),
            ])
        interface.revision_or_hash = canonical_interface_revision(interface)
        project.blueprint_interface = interface
        export = derive_current_capability_export(project, capability_id=capability_id)
        export.display_name = display_name.strip()
        export.description = "人工教学候选；须正式试跑、因果后验及人工审核后入库。"
        project.project_capability_exports = [export]
        project.meta[KEY]["graph_sha256"] = _graph_identity(project)
        # Reuse save/reopen/compile, including relative dependency and overwrite rules.
        original = self.project, self.saved_path, self.saved_sha256, self.state, self.compile_result, self.gaps
        try:
            self.project, self.saved_path, self.saved_sha256 = project, None, ""
            self.save(target)
            return self.open(target, registry=self.registry)
        finally:
            self.project, self.saved_path, self.saved_sha256, self.state, self.compile_result, self.gaps = original

    def practice_facts(self, *, revalidate_graph=True):
        """Read-only facts from saved, reviewed bytes; not an execution permission."""
        if not self.saved_path or self.compile(source_path=self.saved_path) != "COMPILE_OK":
            raise ValueError("教学／资源／蓝图需重新审核编译：" + "; ".join(self.gaps))
        if "sha256:" + sha256(self.saved_path.read_bytes()).hexdigest() != self.saved_sha256:
            raise ValueError("已保存蓝图发生变化，请重新打开审核")
        if revalidate_graph:
            expected = self._materialize(self.bindings, self.saved_path, self.project.name)
            for field in ("nodes", "edges", "resources", "settings", "entry_node"):
                if self.project.to_dict()[field] != expected.to_dict()[field]:
                    raise ValueError("蓝图结构与人工教学绑定不一致；请重新生成并审核候选")
        exports = [e for e in self.project.project_capability_exports if e.enabled]
        if len(exports) != 1 or self.project.blueprint_interface is None:
            raise ValueError("请明确保存带正式能力接口的试跑蓝图")
        interface = self.project.blueprint_interface
        invoke = [b for b in interface.bindings if b.interface_port_id == "invoke"]
        completed = [b for b in interface.bindings if b.interface_port_id == "completed"]
        if (len(invoke) != 1 or invoke[0].internal_node_id != _invocation_entry(self.project)
                or invoke[0].internal_port_id != "exec_in" or len(completed) != 1
                or completed[0].internal_node_id != "gtw_action" or completed[0].internal_port_id != "success"):
            raise ValueError("技能接口必须保留观察、触发与后验链")
        choices = resource_choices(self.seed_path, self.registry)
        action = next(a for a in choices["actions"] if a["semantic_action"] == self.bindings.semantic_action)
        resources = self.project.resources
        output = [r for r in resources if r.resource_type == "output_transport"]
        policy = [r for r in resources if r.resource_type in ("input_execution_policy", "supervised_desktop_io_policy")]
        if len(output) != 1 or len(policy) != 1:
            raise ValueError("缺少唯一正式输入方式／执行预算；请在资源蓝图补齐后重新生成候选")
        return {"blueprint_path": str(self.saved_path), "blueprint_sha256": self.saved_sha256,
            "capability_id": exports[0].capability_id, "display_name": exports[0].display_name,
            "semantic_action": self.bindings.semantic_action, "physical_control": action["binding"],
            "output_backend_id": output[0].value.get("backend_id", ""), "input_policy": deepcopy(policy[0].value),
            "postcondition": {"scene_path": self.bindings.verification_path, "operator": self.bindings.verification_operator,
                "expected": self.bindings.verification_expected, "require_fresh": True, "settle_seconds": 0.0},
            "preconditions": [{"scene_path": self.bindings.trigger_path,
                "operator": {"==": "eq", "!=": "ne", ">": "gt", ">=": "gte", "<": "lt", "<=": "lte"}.get(
                    self.bindings.trigger_operator, self.bindings.trigger_operator),
                "expected": self.bindings.trigger_expected, "require_fresh": True}],
            "run_timeout_ms": min(120000, self.bindings.wait_ms + self.bindings.timeout_ms + 10000),
            "evidence": deepcopy(self.evidence)}

    @classmethod
    def open(cls, path, *, registry=None):
        source = Path(path).resolve()
        project = load_blueprint_v2(source)
        meta = project.meta.get(KEY, {})
        if meta.get("schema") != SCHEMA or meta.get("candidate_only") is not True or meta.get("live_verification") != "PENDING":
            raise ValueError("这不是正式 GTW3 教学候选")
        candidate = object.__new__(cls)
        candidate.registry = registry or default_registry()
        candidate.dataset_root = (source.parent / meta["dataset_location"]).resolve()
        candidate.evidence = deepcopy(meta["evidence"])
        candidate.bindings = TeachingCandidateBindings(**meta["bindings"])
        candidate.seed_path = Path(meta["seed_path"]) if meta["seed_path"] else None
        candidate.seed_identity = deepcopy(meta["seed_identity"])
        candidate.project, candidate.saved_path = project, source
        candidate.saved_sha256 = "sha256:" + sha256(source.read_bytes()).hexdigest()
        candidate.compile_result, candidate.gaps = None, []
        candidate.compile(source_path=source)
        return candidate
