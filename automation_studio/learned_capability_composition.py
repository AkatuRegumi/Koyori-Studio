"""Author a normal Saved Blueprint from approved, exact Library revisions."""
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from automation_studio.blueprint_execution_budget import saved_run_timeout_ms
from automation_studio.blueprint_live_patch import preview_new_blueprint, save_new_blueprint_bundle
from automation_studio.blueprint_runtime_product import compile_blueprint_product
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project
from automation_studio.blueprint_v2.models import Position
from automation_studio.capability_recovery import (
    RECOVERY_BUDGET, RECOVERY_CLOSURE, RECOVERY_COUNTER, RECOVERY_ENTRY, RECOVERY_EXHAUSTED, RETRY_EXHAUSTED,
)
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation, plan_canonical_parent_instance_creation,
)
from automation_studio.capture_source_registry import resolve_execution_scope
from automation_studio.learned_capability_dependency_closure import (
    build_learned_capability_dependency_closure, materialize_dependency_closure,
    verify_materialized_dependency_closure,
)
from automation_studio.learned_capability_manifest import (
    load_learned_capability_manifest, validate_manifest_blueprint_integrity,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
from automation_studio.learned_capability_semantic_contract import (
    normalize_verified_scene_state_effect, project_learned_capability_semantics,
)
from automation_studio.nodes import default_registry
from automation_studio.project_capability_authoring import derive_instance_capability_import
from automation_studio.supervised_desktop_io import MAX_SUPERVISED_ACTIONS, inspect_bound_supervised_policy


def approved_capability_rows(state):
    return {
        (row["capability_id"], row["revision"]): row
        for row in state["entries"] if row["admission_state"] == "approved"
    }


def has_sequence_interface(manifest):
    return all(
        any(port.port_id == name and port.edge_kind == port.port_type == "exec" for port in ports)
        for name, ports in (("invoke", manifest.typed_inputs), ("completed", manifest.typed_outputs))
    )


_SCALARS = {"string": (str,), "str": (str,), "text": (str,), "bool": (bool,), "boolean": (bool,),
            "int": (int,), "integer": (int,), "float": (float, int), "number": (float, int)}


def _input_gaps(manifest, values):
    ports = {p.port_id: p for p in manifest.typed_inputs if p.edge_kind != "exec"}
    if not isinstance(values, dict) or values.keys() - ports.keys():
        raise ValueError("COMPOSED_INPUT_UNDECLARED")
    for key, value in values.items():
        port = ports[key]
        if (port.edge_kind != "data" or port.multiple or type(value) not in _SCALARS.get(port.port_type, ())
                or (isinstance(value, str) and len(value) > 512)
                or (type(value) in (int, float) and not -1_000_000 <= value <= 1_000_000)):
            raise ValueError(f"COMPOSED_SCALAR_INPUT_INVALID: {key}")
    return [key for key, port in ports.items() if port.required and key not in values]


def _step_values(row):
    if not isinstance(row, dict) or row.keys() - {"repeat_count", "wait_ms", "inputs"}:
        raise ValueError("COMPOSED_STEP_PARAMETERS_INVALID")
    count, wait = row.get("repeat_count", 1), row.get("wait_ms", 0)
    if type(count) is not int or not 1 <= count <= 10:
        raise ValueError("COMPOSED_STEP_REPEAT_COUNT_INVALID")
    if type(wait) is not int or not 0 <= wait <= 30_000:
        raise ValueError("COMPOSED_STEP_WAIT_INVALID")
    return count, wait, row.get("inputs", {})


def inspect_reuse_asset(repository, row):
    """Static facts only. Actual execution still requires the bound window and live admission."""
    from automation_studio.atomic_input_product import _atomic_keypress_nodes

    entry = LearnedCapabilityRegistryEntry.from_dict(row)
    path = repository.resolve_blueprint_path(entry)
    manifest = load_learned_capability_manifest(repository.root / entry.manifest_relative_path)
    project = validate_manifest_blueprint_integrity(manifest, path)
    semantics = project_learned_capability_semantics(manifest)
    if not project.entry_node and project.blueprint_interface:
        return project, semantics, False
    plan = compile_blueprint_product(project, source_path=path, registry=default_registry()).plan
    keys = _atomic_keypress_nodes(plan)
    missing = len(keys) == 1 and not keys[0].params.get("compiled_output_transport")
    return project, semantics, missing


def _client_region(values):
    if len(values) != 4 or any(type(v) is not int for v in values) or min(values[:2]) < 0 or min(values[2:]) <= 0:
        raise ValueError("区域格式为 x,y,width,height")
    return dict(zip(("x", "y", "width", "height"), values))


def propose_window_click(repository, row, target, store, *, title, effect_path, prerequisite="", region=None,
                         button_region=None):
    """Re-author a single desktop visual-click lesson for a window trial. No evidence transfers."""
    from dataclasses import replace
    from uuid import uuid4
    from automation_studio.blueprint_v2 import BlueprintV2Resource
    from automation_studio.computer_use_action import bind_desktop_replay_interface
    from automation_studio.learned_capability_semantic_contract import normalize_scene_state_predicate

    target = Path(target).resolve()
    if target.exists() or target.is_relative_to(repository.root.resolve()) or not target.name.endswith(".blueprint_v2.json"):
        raise ValueError("请选择库外未占用的 .blueprint_v2.json 路径")
    if not title.strip():
        raise ValueError("请输入精确窗口标题")
    source, closure = repository.resolve_blueprint_bundle(LearnedCapabilityRegistryEntry.from_dict(row))
    manifest = load_learned_capability_manifest(repository.root / row["manifest_relative_path"])
    project = validate_manifest_blueprint_integrity(manifest, source)
    active = [n for n in project.nodes if not n.spec.startswith("resource.")]
    probes = [n for n in active if n.spec in {"vision.wait_template_match", "vision.template_match", "vision.yolo_detect"}]
    scenes = [n for n in active if n.spec == "orchestrator.scene_state_source"]
    targets = [n for n in active if n.spec in {"target.from_scene_state", "target.from_recognition"}]
    clicks = [n for n in active if n.spec == "input.click_target"]
    verifiers = [n for n in active if n.spec == "perception.verify_action_effect"]
    passive = {
        "core.start", "core.log", "core.wait", "core.fail", "core.end",
        "perception.await_fresh_observation",
        "data.literal", "desktop.resolve_target", "desktop.admit_target_binding", "desktop.consume_target_binding",
    }
    extra_active = [
        n for n in active
        if n not in probes and n not in scenes and n not in targets and n not in clicks and n not in verifiers
        and n.spec not in passive
    ]
    if (not closure or len(project.project_capability_exports) != 1 or project.subblueprint_instances
            or len(probes) != 1 or len(targets) != 1 or len(clicks) != 1 or len(verifiers) != 1
            or len(scenes) != 1 or extra_active):
        raise ValueError("仅支持带效果断言的单次识别点击教学")
    probe, scene, target_node, click_node, verifier_node = probes[0], scenes[0], targets[0], clicks[0], verifiers[0]
    export_meta = project.project_capability_exports[0].metadata or {}
    goal = (export_meta.get("computer_use_review_goal")
            or project.project_capability_exports[0].description
            or project.name)
    if not goal or project.settings.get("execution_scope") not in {"DISPLAY", "DESKTOP"}:
        raise ValueError("请选择原始桌面教学能力")
    # Screen ROIs cannot be reinterpreted as client coordinates.
    profile = scene.params["perception_profile"]
    profile["coordinate_space"] = "window_client"
    observer_list = list(profile.get("observers") or [])
    observers = {o["observer_id"]: o for o in observer_list if isinstance(o, dict) and o.get("observer_id")}
    verifier = verifier_node.params
    verifier_path = str(verifier.get("scene_path", "") or "")
    button = observers.get("replay_button") or next(
        (o for o in observer_list if isinstance(o, dict) and (o.get("output") or {}).get("kind") == "entity_position"),
        None,
    )
    effect = observers.get("replay_effect") or next(
        (
            o for o in observer_list
            if isinstance(o, dict) and o is not button and (
                (o.get("output") or {}).get("scene_path") in {verifier_path, verifier_path.removesuffix(".value")}
            )
        ),
        None,
    )
    if effect is None or (target_node.spec == "target.from_scene_state" and button is None):
        raise ValueError("仅支持带效果断言的单次识别点击教学")
    if button is not None:
        button["params"].pop("search_region_space", None)
        button["params"]["reject_ambiguous"] = True
        if button_region:
            button["params"]["search_region"] = _client_region(button_region)
    ocr = effect["observer_type"] == "ocr_text"
    if ocr and not region:
        raise ValueError("OCR 需要重新指定窗口客户区内的识别区域")
    params = effect["params"]
    params.pop("search_region_space", None)
    params.pop("search_region", None)
    if region:
        params["region" if ocr else "search_region"] = _client_region(region)
    effect["output"]["scene_path"] = effect_path
    verifier["scene_path"] = effect_path + (".value" if ocr else "")
    normalize_scene_state_predicate(dict(scene_path=verifier["scene_path"], operator="eq", expected=verifier["expected_value"]))
    preconditions = []
    if prerequisite:
        preconditions.append(dict(kind="scene_state_predicate", scene_path=prerequisite,
                                  operator="eq", expected=True, require_fresh=True))
        normalize_scene_state_predicate(preconditions[0])
    if probe.spec in {"vision.wait_template_match", "vision.template_match"}:
        probe.params.update(active_target_client=False, require_unique=True, coordinate_space="window_client")
    target_node.params.update(max_issue_source_frame_age_ms=1500)
    by_type = {r.resource_type: r for r in project.resources}
    capture_res = by_type.get("capture_source")
    transport_res = by_type.get("capture_transport")
    output_res = by_type.get("output_transport")
    policy_res = by_type.get("supervised_desktop_io_policy")
    if not all((capture_res, transport_res, output_res, policy_res)):
        raise ValueError("缺少转换所需的窗口捕获、输出或监督策略资源")
    capture_res.value.pop("monitor_index", None)
    capture_res.value.update(source_kind="window_client", target_role="primary", coordinate_space="window_client")
    transport_res.value.update(provider_id="wgc_window", transport_id="practice.window")
    output_res.value["backend_id"] = "bound_foreground_pyautogui"
    policy_res.value.pop("monitor_index", None)
    policy_res.value.update(capture_scope="window", window_binding_id="window", allowed_actions=["mouse_click"],
                            allowed_coordinate_spaces=["window_client"], max_actions=1, max_action_burst=1)
    project.resources = [r for r in project.resources if r.id != "window"]
    project.resources.append(BlueprintV2Resource("window", "window_binding", "Window", {
        "schema": "window_binding_resource_v0_1", "binding_id": "window",
        "title_match": {"mode": "exact", "value": title}}))
    declared_resource_ids = {r.id for r in project.resources}
    resource_node_ids = {
        n.id for n in project.nodes
        if n.spec.startswith("resource.") and (n.params.get("resource_id") in declared_resource_ids or n.id in declared_resource_ids)
    }
    entry_id = project.entry_node or "start"
    core_ids = {probe.id, scene.id, target_node.id, click_node.id, verifier_node.id, entry_id, "done"} | resource_node_ids
    project.nodes = [n for n in project.nodes if n.id in core_ids and n.id != "window"]
    project.nodes.append(BlueprintV2Node("window", "resource.window_binding", params={"resource_id": "window"}))
    kept = project.node_map()
    project.edges = [e for e in project.edges if e.src_node in kept and e.dst_node in kept]
    if not any(e.kind == "exec" and e.src_node == entry_id and e.dst_node == probe.id for e in project.edges):
        project.edges.append(BlueprintV2Edge("begin", "exec", entry_id, "success", probe.id, "exec_in"))
    if button_region:
        panel_region = _client_region(button_region)
        project.nodes = [n for n in project.nodes if n.id != "panel"]
        project.edges = [e for e in project.edges if not (e.dst_node == probe.id and e.dst_port == "region")]
        project.nodes.append(BlueprintV2Node("panel", "resource.region", params={
            **panel_region, "space": "window_client"}))
        project.edges.append(BlueprintV2Edge("panel", "resource", "panel", "region", probe.id, "region"))
    project.settings.update(execution_scope="WINDOW", dry_run=True, real_input=False)
    project.project_capability_exports = []
    identifier = uuid4().hex
    export = bind_desktop_replay_interface(project, "window.click." + identifier)
    project.project_capability_exports = [replace(export, display_name=project.name, description=goal,
        metadata={"computer_use_review_goal": goal, "window_visual_goal": True, "preconditions": preconditions,
                  "side_effect_policy": "SEND_INPUT"})]
    assets = {}
    for resource in project.resources:
        if resource.resource_type == "template_image":
            relative = f"replay_templates/{identifier}_{len(assets):03d}.png"
            assets[relative] = (source.parent / resource.value["path"]).read_bytes()
            resource.value["path"] = relative
    verify_materialized_dependency_closure(source, closure)
    preview = preview_new_blueprint(project.to_dict(), source_path=target)
    if not preview["ok"]:
        raise ValueError(str(preview["issues"]))
    return store.create_proposal(target, [], preview, proposal_kind="new_blueprint", source="home:window_click",
        title=project.name, reason=f"来自 {row['entry_key']} · {title} · 前置 {prerequisite or '无'} · 效果 {effect_path}。需重新实跑验效与审批。",
        step_evidence=[dict(step=1, action="窗口识别点击", verified=False, qualification="author_proposed")],
        composition_assets=assets)


def propose_environment_observation_blueprint(
    target,
    store,
    *,
    name: str,
    window_title: str,
    signals,
    reward_terms=(),
    done_predicates=(),
    asset_root=None,
    source: str = "mcp:rl_env_spec",
):
    """Author a reviewable window-scoped Observation + Reward/Done Blueprint from a compact declarative spec."""
    from uuid import uuid4
    from automation_studio.blueprint_v2 import BlueprintV2Resource
    from automation_studio.learned_capability_semantic_contract import normalize_scene_state_predicate

    target = Path(target).resolve()
    if target.exists() or not target.name.casefold().endswith(".blueprint_v2.json"):
        raise ValueError("请选择尚不存在的 .blueprint_v2.json 目标路径")
    clean_name = str(name or "").strip() or target.name.removesuffix(".blueprint_v2.json")
    clean_title = str(window_title or "").strip()
    if not clean_title:
        raise ValueError("必须指定精确的窗口标题 (window_title)")
    if not isinstance(signals, (list, tuple)) or not (1 <= len(signals) <= 32):
        raise ValueError("signals 必须包含 1 到 32 个观测信号定义")

    project = BlueprintV2Project(clean_name, "start")
    project.settings.update(execution_scope="WINDOW", dry_run=True, real_input=False)
    project.resources.extend([
        BlueprintV2Resource("window", "window_binding", "Window", {
            "schema": "window_binding_resource_v0_1",
            "binding_id": "window",
            "title_match": {"mode": "exact", "value": clean_title},
        }),
        BlueprintV2Resource("capture", "capture_source", "Capture", {
            "schema": "capture_source_resource_v0_1",
            "source_id": "rl_env.window_client",
            "source_kind": "window_client",
            "target_role": "primary",
            "coordinate_space": "window_client",
            "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1},
        }),
        BlueprintV2Resource("capture_transport", "capture_transport", "Capture Transport", {
            "schema": "capture_transport_resource_v0_1",
            "provider_id": "wgc_window",
            "transport_id": "rl_env.window",
            "enabled": True,
            "allow_real_capture": True,
            "fallback_policy": "none",
        }),
    ])
    project.nodes.extend([
        BlueprintV2Node("start", "core.start", position=Position(0, 0)),
        BlueprintV2Node("window", "resource.window_binding", params={"resource_id": "window"}, position=Position(0, -180)),
        BlueprintV2Node("capture", "resource.capture_source", params={"resource_id": "capture"}, position=Position(220, -180)),
        BlueprintV2Node("capture_transport", "resource.capture_transport", params={"resource_id": "capture_transport"}, position=Position(440, -180)),
    ])

    observers = []
    assets = {}
    signal_paths = []
    seen_obs_ids = set()
    identifier = uuid4().hex[:10]
    root_dir = Path(asset_root).resolve() if asset_root is not None else None

    for idx, raw in enumerate(signals, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"signals[{idx - 1}] 必须是对象")
        obs_id = str(raw.get("id") or f"signal_{idx:02d}").strip()
        if not obs_id or obs_id in seen_obs_ids:
            raise ValueError(f"信号 id 重复或为空: {obs_id}")
        seen_obs_ids.add(obs_id)
        kind = str(raw.get("kind", "") or "").strip().lower()
        scene_path = str(raw.get("scene_path", "") or "").strip()
        if not scene_path:
            raise ValueError(f"信号 {obs_id} 缺少 scene_path")
        normalize_scene_state_predicate({"scene_path": scene_path, "operator": "eq", "expected": True})
        signal_paths.append(scene_path)

        if kind == "rgb_ratio":
            region = raw.get("region")
            if not isinstance(region, (list, tuple)) or len(region) != 4:
                raise ValueError(f"rgb_ratio 信号 {obs_id} 需要 [x, y, width, height] 区域")
            rgb = raw.get("target_rgb")
            if not isinstance(rgb, (list, tuple)) or len(rgb) != 3 or any(type(c) is not int or not 0 <= c <= 255 for c in rgb):
                raise ValueError(f"rgb_ratio 信号 {obs_id} 需要合法的 target_rgb=[r, g, b]")
            tol = int(raw.get("tolerance", 24))
            if not 0 <= tol <= 255:
                raise ValueError(f"rgb_ratio 信号 {obs_id} tolerance 越界")
            observers.append({
                "observer_id": obs_id,
                "observer_type": "rgb_region_coverage",
                "params": {"sample_region": _client_region(list(region)), "target_rgb": list(rgb), "tolerance": tol},
                "output": {"kind": "scalar_measurement", "scene_path": scene_path},
            })
        elif kind == "ocr_text":
            region = raw.get("region")
            if not isinstance(region, (list, tuple)) or len(region) != 4:
                raise ValueError(f"ocr_text 信号 {obs_id} 需要 [x, y, width, height] 区域")
            params = {
                "region": _client_region(list(region)),
                "backend_id": str(raw.get("backend_id") or "rapidocr"),
                "languages": str(raw.get("languages") or "eng+chi_sim"),
                "match_mode": str(raw.get("match_mode") or "always"),
            }
            if raw.get("expected_text"):
                params["expected_text"] = str(raw["expected_text"])
            observers.append({
                "observer_id": obs_id,
                "observer_type": "ocr_text",
                "params": params,
                "output": {"kind": "text_observation", "scene_path": scene_path},
            })
        elif kind == "template_present":
            tpl_raw = str(raw.get("template_path", "") or "").strip()
            if not tpl_raw:
                raise ValueError(f"template_present 信号 {obs_id} 缺少 template_path")
            tpl_path = Path(tpl_raw)
            if not tpl_path.is_absolute() and root_dir is not None:
                tpl_path = (root_dir / tpl_path).resolve()
            else:
                tpl_path = tpl_path.resolve()
            if root_dir is not None and not tpl_path.is_relative_to(root_dir):
                raise ValueError(f"模板路径超出允许目录: {tpl_raw}")
            if not tpl_path.is_file():
                raise ValueError(f"模板文件不存在: {tpl_raw}")
            res_id = f"tpl_{idx:02d}"
            rel_locator = f"env_templates/{identifier}_{idx:02d}{tpl_path.suffix.lower() or '.png'}"
            assets[rel_locator] = tpl_path.read_bytes()
            threshold = float(raw.get("minimum_similarity", 0.92))
            if not 0.5 <= threshold <= 1.0:
                raise ValueError(f"template_present 信号 {obs_id} minimum_similarity 须在 0.5..1.0")
            project.resources.append(BlueprintV2Resource(res_id, "template_image", obs_id, {
                "path": rel_locator, "threshold": threshold,
            }))
            obs_params = {"template_resource_id": res_id, "minimum_similarity": threshold}
            if raw.get("region") is not None:
                obs_params["search_region"] = _client_region(list(raw["region"]))
            observers.append({
                "observer_id": obs_id,
                "observer_type": "rgb_patch_template",
                "params": obs_params,
                "output": {"kind": "presence_flag", "scene_path": scene_path},
            })
        else:
            raise ValueError(f"不支持的观测信号类型: {kind}（支持 rgb_ratio / ocr_text / template_present）")

    clean_rewards = []
    for raw_term in reward_terms or ():
        if not isinstance(raw_term, dict) or not str(raw_term.get("scene_path", "") or "").strip():
            raise ValueError("reward_terms 每项必须包含 scene_path")
        weight = raw_term.get("weight", 1.0)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not (-10.0 <= float(weight) <= 10.0):
            raise ValueError("reward_terms weight 须为 [-10, 10] 数值")
        has_rule = any(k in raw_term for k in ("direction", "equals", "not_equals"))
        if not has_rule:
            raise ValueError("reward_terms 每项须声明 direction / equals / not_equals 之一")
        clean_rewards.append(dict(raw_term))

    clean_done = []
    for raw_pred in done_predicates or ():
        if not isinstance(raw_pred, dict) or not str(raw_pred.get("scene_path", "") or "").strip():
            raise ValueError("done_predicates 每项必须包含 scene_path")
        op = str(raw_pred.get("operator", "eq") or "eq").strip().lower()
        if op not in {"eq", "ne", "gt", "gte", "lt", "lte"}:
            raise ValueError(f"done_predicates operator 不受支持: {op}")
        clean_done.append({"scene_path": str(raw_pred["scene_path"]).strip(), "operator": op, "expected": raw_pred.get("expected")})

    project.nodes.append(BlueprintV2Node(
        "observe_env",
        "orchestrator.scene_state_source",
        params={"perception_profile": {"coordinate_space": "window_client", "observers": observers}},
        position=Position(320, 0),
    ))
    project.nodes.append(BlueprintV2Node(
        "done", "core.log", params={"message": f"Environment observation {clean_name} completed"}, position=Position(640, 0)
    ))
    project.edges.extend([
        BlueprintV2Edge("start_to_observe", "exec", "start", "success", "observe_env", "exec_in"),
        BlueprintV2Edge("observe_to_done", "exec", "observe_env", "success", "done", "exec_in"),
        BlueprintV2Edge("bind_capture", "resource", "capture", "capture_source", "observe_env", "capture_source"),
        BlueprintV2Edge("bind_transport", "resource", "capture_transport", "capture_transport", "observe_env", "capture_transport"),
    ])
    project.meta["rl_environment_contract"] = {
        "schema": "rl_environment_observation_contract_v0_1",
        "window_title": clean_title,
        "signal_paths": signal_paths,
        "reward_terms": clean_rewards,
        "done_predicates": clean_done,
        "execution_authority": False,
    }
    preview = preview_new_blueprint(project.to_dict(), source_path=target)
    if not preview["ok"]:
        raise ValueError("; ".join(f"{i['code']}: {i['message']}" for i in preview["issues"]))
    return store.create_proposal(
        target, [], preview,
        proposal_kind="new_blueprint",
        source=source,
        title=clean_name,
        reason=f"环境观测与奖励规范 · 窗口 {clean_title} · {len(observers)} 信号 / {len(clean_rewards)} 奖励项 / {len(clean_done)} 终局条件。须人工审阅后保存。",
        step_evidence=[{"step": 1, "action": f"声明 {len(observers)} 个观测信号", "verified": False, "qualification": "author_proposed"}],
        composition_assets=assets,
    )


def propose_output_revision(repository, row, target, backend_id, store):
    from automation_studio.gameplay_io_profiles import GameplayIOProfileService

    target = Path(target).resolve()
    if target.exists() or not target.name.endswith(".blueprint_v2.json"):
        raise ValueError("请选择尚不存在的 .blueprint_v2.json 文件")
    project, _, missing = inspect_reuse_asset(repository, row)
    if not missing or len(project.nodes) != 1 or project.resources or project.edges or project.subblueprint_instances:
        raise ValueError("仅支持缺少输出资源的独立单键资产")
    if target.is_relative_to(repository.root.resolve()):
        raise ValueError("请选择能力库以外的修订路径")
    service = GameplayIOProfileService(project_root=target.parent, node_registry=default_registry())
    draft, _ = service.prepare_output_variant(project, backend_id=backend_id)
    draft.settings.update(dry_run=True, real_input=False)
    preview = preview_new_blueprint(draft.to_dict(), source_path=target)
    if not preview["ok"]:
        raise ValueError("\n".join(i["message"] for i in preview["issues"]))
    return store.create_proposal(
        target, [], preview, proposal_kind="new_blueprint", source="home:output_revision",
        title=draft.name, reason=f"修订 {row['capability_id']} @ {row['revision']} · {backend_id}。需重新实跑验效与审批。",
        step_evidence=[dict(step=1, action="补齐输出资源", verified=False, qualification="author_proposed")],
    )


def resolve_goal_request(text, repository, *, permitted_ids=None):
    """Resolve a named outcome, leaving all provider and prerequisite selection to SC3."""
    text = text.strip().rstrip("。！？!?").strip()
    if text in {"到达目的地", "到达终点", "reach_destination"}:
        return dict(goal_intent="reach_destination", composition_family="navigation",
                    goal_predicate={"kind": "observed_horizontal_destination"})
    entries = repository.synchronize(persist=False)["entries"]
    if permitted_ids is not None:
        entries = [row for row in entries if row["capability_id"] in permitted_ids]
    cue = re.sub(r"^(?:请帮我|帮我|请)\s*", "", text)
    entry = repository.match_approved_trigger(cue, entries, include_intent=True)
    if entry is None:
        raise ValueError("未找到唯一的已批准能力。请指定能力名称或补充目标条件。")
    return goal_from_entry(entry)


def goal_from_entry(entry):
    predicate = normalize_verified_scene_state_effect(entry.effect_signature)
    family = entry.applicability.get("composition_family", entry.intent_family)
    return dict(goal_intent=entry.intent_family, composition_family=family,
                goal_predicate=predicate.to_dict())


def draft_capability_plan(text, repository):
    """Read exact cues and declared interfaces only. Never choose between conflicting revisions."""
    if not text.strip() or len(text) > 1000:
        raise ValueError("计划请输入 1 至 1000 个字符")
    parts = re.split(r"\s*(?:[，,、；;。\n]|然后|接着|最后|再执行|再)+\s*", text.strip())
    entries = repository.synchronize(persist=False)["entries"]
    steps = []
    for part in filter(None, parts):
        cue = re.sub(r"^(?:请帮我|帮我|请)?(?:先|执行)?\s*", "", part).strip()
        wait = re.search(r"(?:等待|等)\s*(\d+)\s*(毫秒|秒)$", cue)
        delay = 0
        if wait:
            delay = int(wait[1]) * (1000 if wait[2] == "秒" else 1)
            cue = cue[:wait.start()].strip()
        times = re.search(r"(?:重复|做)?\s*(\d+|[一二两三四五六七八九十])\s*(?:次|遍|轮)$", cue)
        count = 1
        if times:
            count = int(times[1]) if times[1].isdigit() else "一二三四五六七八九十".index(times[1].replace("两", "二")) + 1
            cue = cue[:times.start()].strip()
        cue, _, args = cue.partition(" ")
        values = {}
        for token in args.split():
            key, sep, value = token.partition("=")
            if not sep:
                cue += " " + token
                continue
            try:
                values[key] = json.loads(value)
            except json.JSONDecodeError:
                values[key] = value
        entry = repository.match_approved_trigger(cue, entries) if cue else None
        step = {"request": part, "repeat_count": count, "wait_ms": delay, "inputs": values, "missing": []}
        steps.append(step)
        if entry is None:
            step["missing"] = ["尚未学会或无法唯一匹配"]
            continue
        manifest = load_learned_capability_manifest(repository.root / entry.manifest_relative_path)
        step.update(capability_id=entry.capability_id, revision=entry.revision, display_name=entry.display_name,
                    applicability=entry.applicability, description=entry.description,
                    typed_inputs=[p.to_dict() for p in manifest.typed_inputs if p.edge_kind != "exec"],
                    typed_outputs=[p.to_dict() for p in manifest.typed_outputs if p.edge_kind != "exec"])
        if not has_sequence_interface(manifest):
            step["missing"].append("缺少组合接口")
        try:
            _step_values({"repeat_count": count, "wait_ms": delay})
            step["missing"].extend(_input_gaps(manifest, values))
        except ValueError as exc:
            step["missing"].append(str(exc))
    return {"steps": steps, "ready": bool(steps) and not any(s["missing"] for s in steps)}


def propose_capability_plan(target, draft, repository, store):
    if not draft["ready"]:
        raise ValueError("计划仍有待补项")
    steps = draft["steps"]
    preview, assets = prepare_composed_blueprint(
        target, [(s["capability_id"], s["revision"]) for s in steps], "", repository,
        step_parameters=[{k: s[k] for k in ("repeat_count", "wait_ms", "inputs")} for s in steps],
    )
    if not preview["ok"]:
        raise ValueError("\n".join(i["message"] for i in preview["issues"]))
    return store.create_proposal(
        target, [], preview, title=preview["candidate"].name, source="home:plan",
        proposal_kind="new_blueprint", composition_assets=assets,
        step_evidence=[{"step": n, "action": s["display_name"], "revision": s["revision"],
                        "verified": False, "qualification": "author_proposed"} for n, s in enumerate(steps, 1)],
    )


def _recovery_options(count, step_recovery, max_recovery_attempts):
    if type(max_recovery_attempts) is not int or not 0 <= max_recovery_attempts <= 5:
        raise ValueError("COMPOSED_RECOVERY_BUDGET_INVALID")
    rows = [{} for _ in range(count)] if step_recovery is None else step_recovery
    if len(rows) != count:
        raise ValueError("COMPOSED_STEP_RECOVERY_COUNT_MISMATCH")
    options = []
    for row in rows:
        retries, wait = row.get("max_retries", 0), row.get("retry_wait_ms", 0)
        if type(retries) is not int or not 0 <= retries <= 3:
            raise ValueError("COMPOSED_STEP_MAX_RETRIES_INVALID")
        if type(wait) is not int or not 0 <= wait <= 10_000:
            raise ValueError("COMPOSED_STEP_RETRY_WAIT_INVALID")
        recovery = row.get("recovery_capability_id", ""), row.get("recovery_revision", "")
        if any(type(value) is not str for value in recovery) or bool(recovery[0]) != bool(recovery[1]):
            raise ValueError("COMPOSED_RECOVERY_CAPABILITY_IDENTITY_REQUIRED")
        if any(recovery) and not retries:
            raise ValueError("COMPOSED_RECOVERY_REQUIRES_RETRIES")
        options.append((retries, wait, recovery if all(recovery) else None))
    if bool(max_recovery_attempts) != any(retries for retries, _, _ in options):
        raise ValueError("COMPOSED_RECOVERY_BUDGET_REQUIRED" if not max_recovery_attempts
                         else "COMPOSED_RECOVERY_STEPS_REQUIRED")
    return options


def _refill_ms(policy):
    return (round(1000 * min(policy.max_actions, policy.max_action_burst) / policy.max_actions_per_second)
            if policy is not None else 0)


def _add_recovery_route(project, ordinal, *, retries, delay_ms, recovery_id, refill_ms, budget):
    """Author the two counters and ordinary exec edges of one opt-in route."""
    step = f"step_{ordinal}"
    read, compare, branch, gate, count = (f"{step}_{suffix}" for suffix in (
        "read_recovery_count", "compare_recovery_budget", "check_recovery_budget", "retry_limit", "count_recovery",
    ))
    x = ordinal * 320

    def add(node_id, spec, title, y, **params):
        project.nodes.append(BlueprintV2Node(node_id, spec, title=title, params=params, position=Position(x, y)))

    def link(source, port, destination, dest_port="exec_in"):
        project.edges.append(BlueprintV2Edge(f"{source}_{port}_recovery", "exec", source, port,
                                              destination, dest_port))

    add(read, "variable.get", "读取恢复次数", 320, name=RECOVERY_COUNTER)
    add(compare, "logic.compare", "比较本次运行恢复预算", 470, operator="<", right=str(budget))
    project.edges.append(BlueprintV2Edge(f"{read}_value", "data", read, "value", compare, "left_value"))
    add(branch, "logic.branch", "还有恢复额度", 620)
    project.edges.append(BlueprintV2Edge(f"{compare}_result", "data", compare, "result", branch, "condition"))
    add(gate, "orchestrator.bounded_cycle_gate", "检查本步骤重试上限", 770,
        max_cycles=retries, max_dispatches=MAX_SUPERVISED_ACTIONS)
    add(count, "variable.add", "计入一次恢复", 920, name=RECOVERY_COUNTER)
    link(read, "success", compare)
    link(compare, "success", branch)
    link(branch, "true", gate)
    link(branch, "false", "recovery_budget_exhausted")
    link(gate, "completed", "recovery_step_exhausted")
    link(gate, "continue", count)
    source, port = count, "success"
    if delay_ms:
        wait = f"{step}_retry_wait"
        add(wait, "core.wait", "等待页面恢复", 1070, seconds=delay_ms / 1000)
        link(source, port, wait)
        source = wait
    if recovery_id:
        link(source, port, recovery_id, "invoke")
        source, port = recovery_id, "completed"
        if refill_ms:
            wait = f"{step}_recovery_rate_wait"
            add(wait, "core.wait", "恢复后等待输入速率额度", 1370, seconds=refill_ms / 1000)
            link(source, port, wait)
            source, port = wait, "success"
    link(source, port, step, "invoke")
    return read


def prepare_composed_blueprint(
    target, capabilities, display_name, repository, *, repeat_count=1, round_wait_ms=0,
    step_recovery=None, max_recovery_attempts=0, inspect_candidate=None, step_parameters=None,
):
    if type(repeat_count) is not int or not 1 <= repeat_count <= 100:
        raise ValueError("COMPOSED_REPEAT_COUNT_INVALID: repeat_count must be an integer in 1..100")
    if type(round_wait_ms) is not int or not 0 <= round_wait_ms <= 30_000:
        raise ValueError("COMPOSED_ROUND_WAIT_INVALID: round_wait_ms must be an integer in 0..30000")
    target = Path(target).resolve()
    if not target.name.casefold().endswith(".blueprint_v2.json"):
        raise ValueError("COMPOSED_BLUEPRINT_FILE_REQUIRED")
    if target.exists():
        raise ValueError("NEW_BLUEPRINT_TARGET_EXISTS")
    if not capabilities or (len(capabilities) < 2 and step_parameters is None):
        raise ValueError("COMPOSED_BLUEPRINT_REQUIRES_TWO_CAPABILITIES")
    options = _recovery_options(len(capabilities), step_recovery, max_recovery_attempts)
    if step_parameters is None:
        step_parameters = [{} for _ in capabilities]
    if len(step_parameters) != len(capabilities):
        raise ValueError("COMPOSED_STEP_PARAMETER_COUNT_MISMATCH")
    expanded = []
    for identity, recovery, params in zip(capabilities, options, step_parameters):
        count, wait, inputs = _step_values(params)
        expanded.extend([(identity, recovery, wait, inputs)] * count)
    capabilities = [item[0] for item in expanded]

    state = repository.synchronize(persist=False)
    indexed = approved_capability_rows(state)
    memberships = {
        (row["capability_id"], row["learned_capability_revision"]): row
        for row in repository.library_repository.peek_metadata()["entries"]
    }
    namespace = sha256(json.dumps([target.name, capabilities], ensure_ascii=False).encode()).hexdigest()[:16]
    project = BlueprintV2Project(display_name.strip() or target.name.removesuffix(".blueprint_v2.json"), "start")
    project.nodes.append(BlueprintV2Node("start", "core.start"))
    registry = default_registry()
    scopes, timeout = set(), 0
    explicit_scope = True
    previous, previous_port = "start", "success"
    previous_policy = None
    policies, recovery_costs, recovery_routes = [], [], []

    with TemporaryDirectory(prefix="koyori-compose-") as directory:
        parent = Path(directory).resolve() / target.name
        assets = {}
        snapshots = {}

        def snapshot_capability(ordinal, identity, *, recovery):
            nonlocal explicit_scope
            identity = tuple(identity)
            row = indexed.get(identity)
            if row is None:
                raise ValueError("COMPOSED_CAPABILITY_NOT_APPROVED")
            entry = LearnedCapabilityRegistryEntry.from_dict(row)
            source = repository.resolve_exact_entry(
                entry, expected_registry_revision=state["registry_revision"], expected_root=repository.root,
                persist=False,
            )
            manifest = load_learned_capability_manifest(repository.root / entry.manifest_relative_path)
            child = validate_manifest_blueprint_integrity(manifest, source)
            if not has_sequence_interface(manifest):
                raise ValueError(f"COMPOSED_CAPABILITY_INTERFACE_REQUIRED: {entry.display_name}")
            scope = resolve_execution_scope(child.settings)
            scopes.add(scope)
            explicit_scope &= "execution_scope" in child.settings
            if child.settings.get("real_perception"):
                project.settings["real_perception"] = True

            # Preserve child bytes and relative locators inside each exact snapshot.
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", entry.capability_id)[:42]
            short_rev = sha256(entry.revision.encode()).hexdigest()[:10]
            prefix = f"{ordinal:02d}_recovery" if recovery else f"{ordinal:02d}"
            copy = parent.parent / "composed_capabilities" / namespace / f"{prefix}_{slug}_{short_rev}" / source.name
            copy.parent.mkdir(parents=True)
            closure = repository.load_verified_dependency_closure(memberships[identity], source)
            if closure is None:
                closure = build_learned_capability_dependency_closure(source)
                if closure["dependencies"]:
                    raise ValueError("COMPOSED_CAPABILITY_DEPENDENCIES_NOT_PINNED")
            if closure["root_blueprint_sha256"] != entry.blueprint_sha256:
                raise ValueError("COMPOSED_CAPABILITY_BLUEPRINT_CHANGED")
            materialize_dependency_closure(source, copy, closure)
            copy.write_bytes(source.read_bytes())
            verify_materialized_dependency_closure(copy, closure)
            for path in [copy, *(copy.parent / dep["relative_locator"] for dep in closure["dependencies"])]:
                assets[path.relative_to(parent.parent).as_posix()] = path.read_bytes()

            binding = inspect_bound_supervised_policy(
                compile_blueprint_product(child, source_path=copy, registry=registry).plan,
            )
            policy = binding[0] if binding is not None else None
            if policy is not None:
                policies.append(policy)
            return copy, entry.display_name, policy, saved_run_timeout_ms(child.settings) or 15_000, closure, manifest

        def add_capability(ordinal, identity, instance_id, *, recovery=False):
            identity = tuple(identity)
            if identity not in snapshots:
                snapshots[identity] = snapshot_capability(ordinal, identity, recovery=recovery)
            copy, label, policy, duration, closure, manifest = snapshots[identity]
            plan = plan_canonical_parent_instance_creation(
                project, parent_path=parent, child_path=copy, registry=registry,
                instance_id=instance_id, display_name=label,
                position=Position(ordinal * 320, 1220 if recovery else 0),
            )
            instance = apply_canonical_parent_instance_creation(project, plan)
            imported = derive_instance_capability_import(
                project, parent, instance_id=instance.instance_id, import_id=f"import.{instance_id}",
            )
            if recovery or expanded[ordinal - 1][1][0]:
                imported.metadata[RECOVERY_CLOSURE] = closure
            project.project_capability_imports.append(imported)
            return imported, policy, duration

        for ordinal, (identity, (retries, retry_wait, recovery), wait_ms, inputs) in enumerate(expanded, 1):
            step = f"step_{ordinal}"
            imported, policy, duration = add_capability(ordinal, identity, step)
            if missing := _input_gaps(snapshots[tuple(identity)][-1], inputs):
                raise ValueError(f"COMPOSED_INPUT_REQUIRED: {', '.join(missing)}")
            for index, (port, value) in enumerate(sorted(inputs.items())):
                literal = f"{step}_input_{index}"
                project.nodes.append(BlueprintV2Node(literal, "data.literal", params={"value": value},
                                                     position=Position(ordinal * 320, -220 * (index + 1))))
                project.edges.extend([
                    BlueprintV2Edge(f"before_{literal}", "exec", previous, previous_port, literal, "exec_in"),
                    BlueprintV2Edge(f"bind_{literal}", "data", literal, "value", step, port),
                ])
                previous, previous_port = literal, "success"
            timeout += duration
            if policy is not None:
                if previous_policy is not None:
                    # Refill only what the preceding capability could spend.
                    seconds = min(previous_policy.max_actions, previous_policy.max_action_burst) / (
                        previous_policy.max_actions_per_second
                    )
                    wait = f"rate_wait_{ordinal}"
                    project.nodes.append(BlueprintV2Node(
                        wait, "core.wait", params={"seconds": seconds},
                        position=Position(ordinal * 320 - 160, 180),
                    ))
                    project.edges.append(BlueprintV2Edge(
                        f"before_{wait}", "exec", previous, previous_port, wait, "exec_in",
                    ))
                    previous, previous_port = wait, "success"
                    timeout += round(seconds * 1000)
                previous_policy = policy

            project.edges.append(BlueprintV2Edge(
                f"next_{ordinal}", "exec", previous, previous_port, step, "invoke",
            ))
            previous, previous_port = step, "completed"
            if wait_ms and ordinal < len(capabilities):
                wait = f"step_wait_{ordinal}"
                project.nodes.append(BlueprintV2Node(wait, "core.wait", params={"seconds": wait_ms / 1000},
                                                     position=Position(ordinal * 320, 380)))
                project.edges.append(BlueprintV2Edge(f"before_{wait}", "exec", step, "completed", wait, "exec_in"))
                previous, previous_port = wait, "success"
                timeout += wait_ms
            if retries:
                recovery_id, recovery_rate_wait, recovery_duration = "", 0, 0
                if recovery:
                    recovery_id = f"recovery_{ordinal}"
                    _, recovery_policy, recovery_duration = add_capability(ordinal, recovery, recovery_id, recovery=True)
                    recovery_rate_wait = _refill_ms(recovery_policy)
                delay = max(retry_wait, _refill_ms(policy))
                recovery_routes.append((imported, ordinal, retries, delay, recovery_id, recovery_rate_wait))
                recovery_costs.append(duration + delay + recovery_duration + recovery_rate_wait)

        if len(scopes) != 1:
            raise ValueError("COMPOSED_CAPABILITY_EXECUTION_SCOPE_MISMATCH")
        # Legacy WINDOW documents may omit capture declarations entirely.
        scope = scopes.pop()
        if scope != "WINDOW" or explicit_scope:
            project.settings["execution_scope"] = scope
        if repeat_count > 1:
            # The first round enters directly. The gate bounds only the returns,
            # so the delay runs between rounds and never after the final one.
            gate = "repeat_round"
            project.nodes.append(BlueprintV2Node(
                gate, "orchestrator.bounded_cycle_gate",
                params={"max_cycles": repeat_count - 1, "max_dispatches": MAX_SUPERVISED_ACTIONS},
                position=Position((len(capabilities) + 1) * 320, 180),
            ))
            project.edges.append(BlueprintV2Edge("round_end", "exec", previous, previous_port, gate, "exec_in"))
            previous, previous_port = gate, "completed"
            # The last step and the first step share the same Run rate limiter.
            refill_ms = 0 if previous_policy is None else round(
                1000 * min(previous_policy.max_actions, previous_policy.max_action_burst)
                / previous_policy.max_actions_per_second
            )
            delay_ms = max(round_wait_ms, refill_ms)
            loop_from, loop_port = gate, "continue"
            for wait, milliseconds, y in (
                ("round_wait", round_wait_ms, 400),
                ("round_rate_wait", delay_ms - round_wait_ms, 590),
            ):
                if not milliseconds:
                    continue
                project.nodes.append(BlueprintV2Node(
                    wait, "core.wait", params={"seconds": milliseconds / 1000},
                    position=Position(320, y),
                ))
                project.edges.append(BlueprintV2Edge(
                    f"before_{wait}", "exec", loop_from, loop_port, wait, "exec_in",
                ))
                loop_from, loop_port = wait, "success"
            first = "step_1_input_0" if expanded[0][3] else "step_1"
            project.edges.append(BlueprintV2Edge("next_round", "exec", loop_from, loop_port, first,
                                                 "exec_in" if expanded[0][3] else "invoke"))
            timeout = timeout * repeat_count + delay_ms * (repeat_count - 1)
        if recovery_costs:
            if policies and any(policy != policies[0] for policy in policies):
                raise ValueError("COMPOSED_RECOVERY_POLICY_MISMATCH")
            project.settings[RECOVERY_BUDGET] = max_recovery_attempts
            timeout += max(recovery_costs) * max_recovery_attempts
            for suffix, reason, title in (
                ("budget", RECOVERY_EXHAUSTED, "恢复预算耗尽"),
                ("step", RETRY_EXHAUSTED, "步骤重试次数耗尽"),
            ):
                project.nodes.append(BlueprintV2Node(
                    f"recovery_{suffix}_exhausted", "core.fail", title=title, params={"reason": reason},
                    position=Position((len(capabilities) + 1) * 320, 470 if suffix == "budget" else 620),
                ))
            for imported, ordinal, retries, delay, recovery_id, refill_ms in recovery_routes:
                imported.metadata[RECOVERY_ENTRY] = _add_recovery_route(
                    project, ordinal, retries=retries, delay_ms=delay,
                    recovery_id=recovery_id, refill_ms=refill_ms, budget=max_recovery_attempts,
                )
        project.settings["run_timeout_ms"] = timeout
        project.nodes.append(BlueprintV2Node(
            "done", "core.log", params={"message": "Capability sequence completed"},
            position=Position((len(capabilities) + 1) * 320, 0),
        ))
        project.edges.append(BlueprintV2Edge("sequence_done", "exec", previous, previous_port, "done", "exec_in"))
        payload = project.to_dict()
        if inspect_candidate is not None:
            inspect_candidate(parent, payload)
        return preview_new_blueprint(payload, source_path=parent, registry=registry), assets


def save_composed_blueprint(target, capabilities, display_name, repository, *, repeat_count=1, round_wait_ms=0,
                            step_recovery=None, max_recovery_attempts=0, step_parameters=None):
    target = Path(target).resolve()
    preview, assets = prepare_composed_blueprint(
        target, capabilities, display_name, repository, repeat_count=repeat_count, round_wait_ms=round_wait_ms,
        step_recovery=step_recovery, max_recovery_attempts=max_recovery_attempts,
        step_parameters=step_parameters,
    )
    if not preview["ok"]:
        raise ValueError("\n".join(f"{item['code']}: {item['message']}" for item in preview["issues"]))
    with ExitStack() as rollback:
        save_new_blueprint_bundle(
            target, preview["candidate"].to_dict(), preview["candidate_sha256"], assets, rollback,
            validate_staged=True,
        )
        rollback.pop_all()
    return target
