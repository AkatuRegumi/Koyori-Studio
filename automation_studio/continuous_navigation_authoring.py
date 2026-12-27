"""Normal Saved Blueprint authoring for bounded horizontal navigation trials.

Reuses the selected observation's exact resource graph and relative artifacts.
Does not configure Resident, approve a model, arm input, capture or run anything.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Mapping
import os
import math
import tempfile
from uuid import uuid4

from automation_studio.blueprint_v2 import (
    BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, BlueprintV2Resource,
    load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.formal_resource_authoring import default_formal_resource_value
from automation_studio.temporal_scene_state import TemporalSceneStateProfile
from automation_studio.model_resource_review_product import inspect_model_resource_review_context
from automation_studio.unified_perception import UnifiedPerceptionProfile, ObserverOutputProfile
from automation_studio.project_editing_identity import materialize_project_editing_identity
from automation_studio.game_control_profile import ControlBinding, SemanticControlAction
from automation_studio.controller_product import _validate_authorable_verified_action_params


TRAINING_FREE_TEMPLATE_MAX_DIMENSION = 64
_NAVIGATION_ROLE_LABELS = {'player': '玩家', 'target': '导航目标', 'context': '本场景视觉特征'}


def _connect(project, source, port, destination, socket="exec_in", kind="exec"):
    project.edges.append(BlueprintV2Edge(
        f"goal_{source}_{port}_{destination}_{socket}", kind, source, port, destination, socket,
    ))


def _goal_node(project, name, spec, **params):
    x = max(n.position.x for n in project.nodes) + 440
    node = BlueprintV2Node(name, spec, params=params, position=Position(x, 0))
    project.nodes.append(node)
    return name


def bind_navigation_goal(inventory, candidate):
    """Bind the SA1 candidate to a single-destination decision stack.

    Input is a resource/data wiring diagram. Only the user-reviewed saved result
    can enter the run service. No execution edges or absolute waypoints are needed.
    """
    project = deepcopy(inventory)
    project.settings.update(dry_run=True, real_input=False)
    wiring = [edge for edge in project.edges if edge.kind == "exec"]

    def unique(spec):
        matches = [node for node in project.nodes if node.enabled and node.spec == spec]
        if len(matches) != 1:
            raise ValueError(f"NAVIGATION_SINGLE_BINDING_REQUIRED:{spec}")
        return matches[0]

    gate = unique("orchestrator.bounded_cycle_gate").id
    observe = unique("orchestrator.scene_state_source")
    encounter = unique("orchestrator.encounter_state_reducer").id
    stack = unique("orchestrator.contextual_decision_profile_stack").id
    arbiter = unique("orchestrator.intent_arbiter").id
    admit = unique("orchestrator.intent_dispatch_admission").id
    move = unique(candidate["spec_id"])
    action = unique("controller.bounded_verified_action_task").id
    if wiring:
        [failed] = [e.dst_node for e in wiring if e.enabled and e.src_node == gate and e.src_port == "failure"]
    else:
        failed = unique("core.fail").id
    if project.node_map()[failed].spec != "core.fail":
        raise ValueError("NAVIGATION_EXPECT_TERMINAL_FAILURE")
    done = unique("core.log").id
    route_id = unique("resource.route_profile").params["resource_id"]
    [route] = [r.value for r in project.resources if r.id == route_id]
    [destination] = route["routes"]
    [point] = destination["waypoints"]
    if route["coordinate_space"] != candidate["coordinate_space"]:
        raise ValueError("NAVIGATION_COORDINATE_SPACE_MISMATCH")
    y = candidate["target_y"]
    if y is None:
        raise ValueError("NAVIGATION_TARGET_Y_REQUIRED")
    params = candidate["params"]
    goal_pred = candidate.get("goal_predicate") or {}
    explicit_2d_goal = str(goal_pred.get("operator") or "") in {"within_radius_2d", "euclidean_within_radius_2d"}
    is_2d = params.get("movement_plane") == "xy" or bool(candidate.get("selected_target")) or explicit_2d_goal
    point.update(x=candidate["target_x"], y=y, arrival_radius_px=params["stop_radius"])
    move.params.update(params, target_mode="scene_path" if is_2d else "action_target")
    # Recheck the observed destination before dispatch. The live arbiter owns
    # preemption and exact-issue revalidation throughout the controller hold.
    previous, port = observe.id, "success"
    if wiring:
        # Splice only the two checkpoints. Never discard custom admission or stop edges.
        for src, dst in ((observe.id, encounter), (move.id, done)):
            [link] = [e for e in wiring if e.enabled and e.src_node == src and e.src_port == "success" and e.dst_node == dst]
            project.edges.remove(link)
    for axis in ("x", "y"):
        check = _goal_node(project, "goal_target_" + axis, "logic.scene_state_path_condition",
                           path="navigation.target_position." + axis, operator="==", expected=point[axis])
        _connect(project, observe.id, "scene_state", check, "scene_state", "data")
        _connect(project, previous, port, check)
        _connect(project, check, "false", failed)
        _connect(project, check, "failure", failed)
        previous, port = check, "true"
    _connect(project, previous, port, encounter)
    after = _goal_node(project, "goal_after", observe.spec, **deepcopy(observe.params))
    effect = candidate.get("arrival_effect_predicate")
    _op_map = {
        "eq": "==",
        "ne": "!=",
        "gt": ">",
        "gte": ">=",
        "lt": "<",
        "lte": "<=",
        "within_radius_2d": "within_radius_2d",
        "euclidean_within_radius_2d": "within_radius_2d",
    }
    if effect:
        op = effect["operator"]
        if op == "truthy":
            check_op, check_expected = "==", True
        elif op == "falsy":
            check_op, check_expected = "==", False
        else:
            check_op, check_expected = _op_map[op], deepcopy(effect["expected"])
        check = _goal_node(project, "goal_reached", "logic.scene_state_path_condition",
                           path=effect["scene_path"], expected=check_expected, operator=check_op)
        _connect(project, after, "scene_state", check, "scene_state", "data")
        _connect(project, move.id, "success", after)
        _connect(project, after, "success", check)
        _connect(project, after, "failure", failed)
        _connect(project, check, "true", done)
        _connect(project, check, "false", failed)
        _connect(project, check, "failure", failed)
    elif is_2d:
        if explicit_2d_goal and isinstance(goal_pred.get("expected"), Mapping):
            check_path = str(goal_pred.get("scene_path") or "player.position")
            check_expected = deepcopy(dict(goal_pred["expected"]))
        else:
            radius = float(params["stop_radius"])
            tx, ty = float(candidate["target_x"]), float(y)
            check_path = "player.position"
            check_expected = {"x": tx, "y": ty, "radius": radius}
        check = _goal_node(
            project,
            "goal_reached",
            "logic.scene_state_path_condition",
            path=check_path,
            operator="within_radius_2d",
            expected=check_expected,
        )
        _connect(project, after, "scene_state", check, "scene_state", "data")
        _connect(project, move.id, "success", after)
        _connect(project, after, "success", check)
        _connect(project, after, "failure", failed)
        _connect(project, check, "true", done)
        _connect(project, check, "false", failed)
        _connect(project, check, "failure", failed)
    else:
        goal = candidate["goal_predicate"]
        check = _goal_node(project, "goal_reached", "logic.scene_state_path_condition",
                           path=goal["scene_path"], expected=goal["expected"],
                           operator=_op_map[goal["operator"]])
        _connect(project, after, "scene_state", check, "scene_state", "data")
        _connect(project, move.id, "success", after)
        _connect(project, after, "success", check)
        _connect(project, after, "failure", failed)
        _connect(project, check, "true", done)
        _connect(project, check, "false", failed)
        _connect(project, check, "failure", failed)
    if wiring:
        return project
    for src, exits in (
        (project.entry_node, {"success": gate}),
        (gate, {"continue": observe.id, "completed": failed, "failure": failed}),
        (observe.id, {"failure": failed}),
        (encounter, {"success": stack, "failure": failed}),
        (stack, {"success": arbiter, "failure": failed}),
        (arbiter, {"selected": admit, "kept_active": admit, "no_candidate": failed, "failure": failed}),
        (admit, {"admitted": move.id, "semantic_admitted": action, "rejected": failed, "failure": failed}),
        (move.id, {"cancelled": gate, "failure": failed, "timeout": failed}),
        (action, {"success": gate, "cancelled": gate, "failure": failed, "timeout": failed}),
    ):
        for port, dst in exits.items():
            _connect(project, src, port, dst)
    return project


def navigation_goal_roles(inventory, text):
    """Ground a collection goal in the selected inventory's entity names."""
    import re

    text = text.strip()
    goal = re.fullmatch(r"(?:到达终点|到达目的地)并(?:收集|拾取)(?:所有|全部)?(.+)", text)
    if not goal:
        return {r.strip() for r in text.replace("，", ",").split(",") if r.strip()}
    noun = goal[1]
    roles = {r.value["entity_role"] for r in inventory.resources if r.resource_type == "scene_entity"
             and noun in (r.value["entity_role"], r.name, r.name.removeprefix("可拾取"))}
    if len(roles) != 1:
        raise ValueError(f"无法唯一识别「{noun}」，请确认对应的场景实体。")
    return roles


def _navigation_hypothesis(inventory, roles, archive, directory):
    from automation_studio.blueprint_live_patch import canonical_blueprint_sha256
    from automation_studio.blueprint_v2.serializer import parse_blueprint_v2

    receipt, result = archive["receipt"], archive["result"]
    cleanup = receipt["terminal_cleanup_receipt"]
    if (not result or receipt["run_state"] != "failed" or not receipt["unique_runner"]
            or receipt["terminal_control"]["cancel_requested"] or receipt["terminal_control"]["stop_requested"]
            or not cleanup["cleanup_complete"] or not cleanup["terminal_input_release_confirmed"]
            or result["run_id"] != receipt["run_id"] or archive["run_id"] != receipt["run_id"]):
        raise ValueError("仅分析已完成清理和释键的失败运行。")
    # Reconstruct the original goal. An unrelated scene cannot supply prerequisites.
    source = Path(receipt["source_blueprint_path"]).resolve()
    initial = compose_observed_goal_loop(inventory, required_roles=roles)
    if (source.parent != directory or not source.name.endswith(".blueprint_v2.json")
            or "sha256:" + sha256(source.read_bytes()).hexdigest() != receipt["source_blueprint_sha256"]
            or canonical_blueprint_sha256(load_blueprint_v2(source)) !=
            canonical_blueprint_sha256(parse_blueprint_v2(initial.to_dict()))):
        raise ValueError("失败运行与所选模板或目标不一致。")
    outputs = result["data_outputs"]
    scene = outputs["goal_scan"]["scene_state"]
    if scene.get("fresh") is not True or outputs["goal_choice"]["value"] != "advance":
        raise ValueError("缺少前进决策时的新鲜观测，请检查失败节点。")
    counts = scene["entity_counts"]
    choices = {n.params["target_entity_role"] for n in inventory.nodes
               if n.enabled and n.spec == "controller.continuous_move_to_task"
               and n.params.get("require_entity_evidence") and n.params.get("target_entity_role")
               and counts.get(n.params["target_entity_role"], 0) > 0} - roles
    if len(choices) != 1:
        raise ValueError("无法确定前置条件，请确认可见实体的作用：" + ("、".join(sorted(choices)) or "无匹配能力"))
    return choices.pop()


def propose_navigation_goal(template_path, store, *, candidate=None, required_roles=(), goal_text="", failure=None,
                            suggest_prerequisite=False):
    from automation_studio.blueprint_live_patch import preview_new_blueprint

    inventory = load_blueprint_v2(template_path)
    if candidate:
        project = bind_navigation_goal(inventory, candidate)
        goal = candidate["goal_predicate"]
        evidence = {"action": candidate["spec_id"], "source_scene_ref": candidate["source_scene_ref"]}
    else:
        if goal_text:
            required_roles = navigation_goal_roles(inventory, goal_text)
        hypothesis = ""
        if suggest_prerequisite and required_roles:
            incoming = {e.dst_node for e in inventory.edges if e.enabled and e.kind == "exec"}
            available = {n.params["target_entity_role"] for n in inventory.nodes
                         if n.enabled and n.id not in incoming and n.spec == "controller.continuous_move_to_task"
                         and n.params.get("require_entity_evidence") and n.params.get("target_entity_role")}
            others = available - set(required_roles)
            if len(others) > 1:
                raise ValueError("存在多个可能的辅助能力，请先确认前置条件：" + "、".join(sorted(others)))
            if others:
                hypothesis = others.pop()
                required_roles = set(required_roles) | {hypothesis}
        if failure is not None:
            extra = _navigation_hypothesis(inventory, set(required_roles), failure, Path(template_path).resolve().parent)
            required_roles = set(required_roles) | {extra}
        project = compose_observed_goal_loop(inventory, required_roles=required_roles)
        goal = "处理可见实体后继续导航：" + "、".join(sorted(required_roles))
        evidence = {"action": goal}
        if hypothesis:
            goal += f"。另有独立能力 {hypothesis}，提议可见时处理。此前置关系未经验证，请核对动作。"
            evidence["hypothesis_role"] = hypothesis
        if failure is not None:
            evidence.update(run_id=failure["receipt"]["run_id"], hypothesis_role=extra)
            goal += f"。前进失败前可见 {extra}，假设需要先处理，因果尚未验证。来源 {evidence['run_id']}"
    target = Path(template_path).with_name(f"navigation_{uuid4().hex[:12]}.blueprint_v2.json")
    preview = preview_new_blueprint(project.to_dict(), source_path=target)
    if not preview["ok"]:
        raise ValueError(str(preview["issues"]))
    return store.create_proposal(
        target, [], preview, proposal_kind="new_blueprint", title="场景目标导航",
        source="home:semantic_reuse", reason=f"需复核窗口、资源与目标 {goal}",
        step_evidence=[{"step": 1, "verified": False, "qualification": "author_proposed", **evidence}],
    )


def compose_observed_goal_loop(inventory, *, required_roles):
    """Compile unordered visible-entity obligations into a fresh-scene decision loop.

    Discover unconnected approach → interaction → optional settle skills. Travel is
    eligible only on explicit zero counts for every required role. A missing
    observation never proves absence. The arbiter alone chooses the next skill.
    """
    from automation_studio.behavior_profile import DEFAULT_BEHAVIOR_PROFILE

    project = deepcopy(inventory)
    nodes = project.node_map()
    project.settings.update(dry_run=True, real_input=False)
    incoming, exits = set(), {}
    for edge in project.edges:
        if edge.enabled and edge.kind == "exec":
            incoming.add(edge.dst_node)
            exits.setdefault((edge.src_node, edge.src_port), []).append(edge.dst_node)

    def entry_for(spec, role=None):
        matches = [n.id for n in nodes.values() if n.enabled and n.spec == spec and n.id not in incoming
                   and (role is None or (n.params.get("target_entity_role") == role
                                        and n.params.get("require_entity_evidence")))]
        if len(matches) != 1:
            raise ValueError(f"需要唯一独立入口：{role or spec}（找到 {len(matches)} 个）")
        return matches[0]

    if not required_roles:
        raise ValueError("请指定需要处理的实体角色")
    [gate] = [n.id for n in nodes.values() if n.enabled and n.spec == "orchestrator.bounded_cycle_gate"
              and (n.id, "continue") not in exits]
    travel_entry = entry_for("vision.minimap_grid_route")
    failed = _goal_node(project, "goal_unresolved", "core.fail", reason="OBSERVED_GOAL_UNRESOLVED")
    scan = _goal_node(project, "goal_scan", "orchestrator.scene_state_source",
                      required_fresh=True, require_strictly_newer_on_reentry=True)
    rules, zero, entries = [], [], {}
    for role in sorted(set(required_roles)):
        entry = entry_for("controller.continuous_move_to_task", role)
        [action] = exits.get((entry, "success"), [])
        success_exit = action
        if (action, "success") in exits:
            [success_exit] = exits[action, "success"]
            if nodes[success_exit].spec != "core.wait" or (success_exit, "success") in exits:
                raise ValueError(f"需要独立的交互能力出口：{role}")
        path = "entity_counts." + role
        intent = "resolve." + role
        rules.append({"rule_id": intent, "conditions": [{"path": path, "operator": "gt", "value": 0}],
                      "candidate": {"intent_kind": intent, "priority": 10}})
        zero.append({"path": path, "operator": "eq", "value": 0})
        entries[intent] = entry
        barrier = _goal_node(project, "goal_after_" + role, "perception.await_fresh_observation")
        _connect(project, action, "action_receipt", barrier, "action_receipt", "data")
        _connect(project, scan, "scene_state", barrier, "reference_scene_state", "data")
        _connect(project, success_exit, "success", barrier)
        _connect(project, barrier, "success", gate)
        _connect(project, barrier, "timeout", failed)
        _connect(project, barrier, "failure", failed)
    rules.append({"rule_id": "advance", "conditions": zero,
                  "candidate": {"intent_kind": "advance", "priority": 10}})
    entries["advance"] = travel_entry
    profile = dict(DEFAULT_BEHAVIOR_PROFILE, profile_id="observed_goals", candidate_rules=rules)
    project.resources.append(BlueprintV2Resource("observed_goals", "behavior_profile", "当前目标", profile))
    resource = _goal_node(project, "goal_profile", "resource.behavior_profile", resource_id="observed_goals")
    evaluate = _goal_node(project, "goal_options", "orchestrator.behavior_profile")
    arbiter = _goal_node(project, "goal_select", "orchestrator.intent_arbiter")
    choice = _goal_node(project, "goal_choice", "data.object_get", path="intent_kind")
    _connect(project, resource, "behavior_profile", evaluate, "behavior_profile", "resource")
    _connect(project, gate, "continue", scan)
    _connect(project, scan, "success", evaluate)
    _connect(project, evaluate, "success", arbiter)
    for dst in (evaluate, arbiter):
        _connect(project, scan, "scene_state", dst, "scene_state", "data")
    for output in ("candidates", "scene_fresh"):
        _connect(project, evaluate, output, arbiter, output, "data")
    for port in ("selected", "kept_active"):
        _connect(project, arbiter, port, choice)
    _connect(project, arbiter, "no_candidate", failed)
    _connect(project, arbiter, "active_intent", choice, "value", "data")
    for node in (scan, evaluate, arbiter, choice):
        _connect(project, node, "failure", failed)
    # Lower the selected intent to standard typed edges, independent of list order.
    previous, port = choice, "success"
    for index, (intent, destination) in enumerate(entries.items()):
        compare = _goal_node(project, f"goal_match_{index}", "logic.compare",
                             right=intent, operator="==", value_type="string")
        branch = _goal_node(project, f"goal_branch_{index}", "logic.branch")
        _connect(project, previous, port, compare)
        _connect(project, choice, "value", compare, "left_value", "data")
        _connect(project, compare, "success", branch)
        _connect(project, compare, "failure", failed)
        _connect(project, compare, "result", branch, "condition", "data")
        _connect(project, branch, "true", destination)
        previous, port = branch, "false"
    _connect(project, previous, port, failed)
    return project


class NavigationAuthoringError(ValueError):
    """Retain the failed authoring stage and exception type, even for empty errors."""
    def __init__(self, stage, cause):
        self.stage = str(stage)
        self.cause_type = type(cause).__name__
        detail = str(cause).strip() or '异常未提供说明'
        super().__init__(f'NAVIGATION_AUTHORING_FAILED [{self.stage} / {self.cause_type}]: {detail}')


def format_navigation_authoring_error(exc, *, stage):
    return str(exc) if isinstance(exc, NavigationAuthoringError) else str(NavigationAuthoringError(stage, exc))


def prepare_training_free_navigation_regions(*, frozen_frame, selections, current_visual_projection):
    """Validate native-pixel geometry for all supplied roles before copying pixels.

    The GUI can inspect partial selections; publishing separately requires all
    three roles. Use the same formal lineage validator as Canvas authoring.
    """
    from automation_studio.gameplay_canvas_authoring_ingress import prepare_frozen_region_candidate
    if set(selections) - set(_NAVIGATION_ROLE_LABELS):
        raise ValueError('NAVIGATION_SELECTION_ROLE_INVALID')
    candidates = {}
    oversized = []
    for role, label in _NAVIGATION_ROLE_LABELS.items():
        if role not in selections:
            continue
        candidate = prepare_frozen_region_candidate(view_state='FROZEN', automatic_freeze=False,
            interaction=selections[role], frozen_visual_projection=frozen_frame.projection,
            current_visual_projection=current_visual_projection)
        _, _, width, height = candidate.frame_local_rect
        if width > TRAINING_FREE_TEMPLATE_MAX_DIMENSION or height > TRAINING_FREE_TEMPLATE_MAX_DIMENSION:
            oversized.append(f'{label}({role}) {width}×{height} 原始像素')
        candidates[role] = candidate
    if oversized:
        raise ValueError('CANVAS_AUTHORING_TEMPLATE_TOO_LARGE: ' + '；'.join(oversized)
                         + f'；每个选区上限 {TRAINING_FREE_TEMPLATE_MAX_DIMENSION}×{TRAINING_FREE_TEMPLATE_MAX_DIMENSION}，请缩小选区。')
    return candidates


def _navigation_observer_profile_resource(project, node, compiled_node):
    # RuntimeInputBinding.resource_id denotes the RuntimeResource producer, not
    # a BlueprintV2Resource ID. Resolve the saved edge/node via the SAME formal
    # resolver used by the canonical compiler instead of comparing those IDs.
    from automation_studio.io_transport_resources import bound_project_resource
    resource = bound_project_resource(project, node_id=node.id, port_name='observer_profile',
                                      expected_resource_type='observer_profile')
    if resource is not None:
        return resource
    # Existing saved definitions can select a profile by domain ID without an
    # explicit resource edge. Preserve that formal selection rather than writing
    # an inline profile that the compiler would override with the old resource.
    profile_id = str(compiled_node.params.get('observer_profile_id', '') or '')
    if not profile_id:
        return None
    matches = [r for r in project.resources if r.resource_type == 'observer_profile'
               and profile_id in {r.id, str(r.value.get('profile_id') or r.id)}]
    if len(matches) != 1:
        raise ValueError(f'NAVIGATION_OBSERVER_PROFILE_RESOURCE_NOT_UNIQUE: matched={len(matches)}')
    return matches[0]


def inspect_navigation_observation(source_path):
    path = Path(source_path).resolve(strict=True)
    project = load_blueprint_v2(path)
    compiled = compile_saved_blueprint_product(path)
    nodes = [n for n in project.nodes if n.enabled and n.spec == 'orchestrator.scene_state_source']
    if len(nodes) != 1 or project.subblueprints or project.subblueprint_instances:
        raise ValueError('NAVIGATION_SELECT_ONE_STANDALONE_OBSERVATION')
    node = nodes[0]
    params = compiled.plan.node_map()[node.id].params
    profile = UnifiedPerceptionProfile.from_dict(params['perception_profile'])
    roles = {role: [o.observer_id for o in profile.observers
                   if o.enabled and o.output.kind == 'entity_position' and o.entity_role == role]
             for role in ('player', 'target')}
    missing = [role for role, values in roles.items() if len(values) != 1]
    models=[]
    for resource in project.resources:
        if resource.resource_type != 'model_resource':continue
        model=inspect_model_resource_review_context(path,model_resource_id=resource.value.get('model_resource_id',''))
        if model['approval_status']!='approved':
            raise ValueError('NAVIGATION_APPROVED_MODEL_REQUIRED')
        models.append({k:model[k] for k in ('model_resource_id','resource_revision','artifact_sha256','artifact_path')})
    return {'source_path': path, 'source_sha256': sha256(path.read_bytes()).hexdigest(),
            'project': project, 'node': node, 'profile': profile, 'roles': roles,
            'models':models,
            'missing_or_ambiguous_roles': missing,
            'qualification': 'DECLARATION_ONLY_NOT_LIVE_POSITION_PROOF',
            'input_authority': False}


def _positioned_navigation_profile(profile, position_options):
    """Configure the existing per-observer output projection on a new copy."""
    profile = deepcopy(profile)
    for role, options in dict(position_options or {}).items():
        if role not in {'player', 'target'} or set(options) - {'position_anchor', 'position_offset_x', 'position_offset_y'}:
            raise ValueError('NAVIGATION_POSITION_OPTIONS_UNSUPPORTED')
        observers = [o for o in profile['observers'] if o.get('enabled', True)
                     and o['output']['kind'] == 'entity_position' and o['output']['entity_role'] == role]
        if len(observers) != 1:
            raise ValueError('NAVIGATION_POSITION_OBSERVER_NOT_UNIQUE:' + role)
        output = dict(observers[0]['output'], **options)
        observers[0]['output'] = ObserverOutputProfile.from_dict(output).to_dict()
    return profile


def create_continuous_navigation_trials(source_path, *, name='Horizontal Navigation',
                                        input_template_path=None, left_key='left', right_key='right', stop_radius=18.0,
                                        output_transport_resource_id=None, require_preview_context=False,
                                        movement_scope='qualified_scene', movement_plane='horizontal',
                                        up_key='w', down_key='s', after_arrival_action=None,
                                        position_options=None, reacquire_timeout_ms=0):
    """Publish two new, non-armed files beside the selected saved observation.

    Keeping the directory is deliberate: approved local artifact paths cannot
    traverse outside it. We neither copy a user's model nor silently rebase its
    approval/admission sidecars. Existing resource and model revisions survive.
    Optional after_arrival_action specifies semantic_action, key and an existing
    verification_path. It verifies an observed change, not an already-true state.
    """
    # These are existing Controller scopes, not alternate navigation authorities.
    # Keep the original scene-qualified default. A caller must explicitly choose
    # image-plane horizontal alignment; it cannot claim room/world navigation.
    if movement_scope not in {'qualified_scene', 'window_relative_horizontal', 'window_relative_xy'}:
        raise ValueError('NAVIGATION_MOVEMENT_SCOPE_UNSUPPORTED')
    if movement_plane not in {'horizontal', 'xy'}:
        raise ValueError('NAVIGATION_MOVEMENT_PLANE_UNSUPPORTED')
    if movement_scope == 'window_relative_xy' and movement_plane != 'xy':
        raise ValueError('NAVIGATION_MOVEMENT_SCOPE_PLANE_MISMATCH')
    action_params = None
    action_binding = None
    if after_arrival_action is not None:
        # Compose the existing single-action Controller, not a new task runtime.
        config = dict(after_arrival_action)
        if set(config) - {'semantic_action', 'key', 'verification_path', 'verification_operator', 'verification_expected', 'verification_scope'}:
            raise ValueError('NAVIGATION_ACTION_OPTIONS_UNSUPPORTED')
        if config.get('verification_scope', 'scene') != 'scene':
            raise ValueError('NAVIGATION_FIXED_ACTION_BOUND_TARGET_UNSUPPORTED: use the existing admitted-request target binding path')
        action_binding = ControlBinding(SemanticControlAction.parse(config['semantic_action']),
            'keyboard', config['key'], action_mode='press', release_policy='after_press')
        action_params = {
            'semantic_action': action_binding.semantic_action.value,
            'verification_path': config['verification_path'],
            'verification_operator': config.get('verification_operator', 'changed'),
            'verification_expected': config.get('verification_expected', True),
            'retry_policy': 'single_attempt', 'max_attempts': 1,
            'required_newer_scene': True, 'max_duration_ms': 3000,
            'press_ms': 60,
        }
        _validate_authorable_verified_action_params(action_params)
        from automation_studio.semantic_action_executor import VerificationSpec
        VerificationSpec.from_value(dict(path=action_params['verification_path'],
            operator=action_params['verification_operator'],expected=action_params['verification_expected'],scope='scene'))
    require_scene_context = movement_scope == 'qualified_scene'
    info = inspect_navigation_observation(source_path)
    path = info['source_path']; source = info['project']
    if not str(left_key).strip() or not str(right_key).strip() or left_key == right_key:
        raise ValueError('NAVIGATION_DISTINCT_DIRECTION_BINDINGS_REQUIRED')
    direction_keys = {'move_left': left_key, 'move_right': right_key}
    if movement_plane == 'xy':
        direction_keys.update(move_up=up_key, move_down=down_key)
        normalized = [str(k).strip().lower() for k in direction_keys.values()]
        if any(not k for k in normalized) or len(set(normalized)) != 4:
            raise ValueError('NAVIGATION_DISTINCT_DIRECTION_BINDINGS_REQUIRED')
    if not math.isfinite(float(stop_radius)) or not 0 <= float(stop_radius) <= 10000:
        raise ValueError('NAVIGATION_STOP_RADIUS_INVALID')
    allowed_types = {'capture_source', 'capture_transport', 'observer_profile', 'model_resource',
                     'temporal_scene_profile', 'evidence_resolution_profile', 'evidence_fusion_profile',
                     'scene_context_classifier_profile', 'window_binding'}
    resources = [deepcopy(r) for r in source.resources if r.resource_type in allowed_types]
    observation = deepcopy(info['node']); observation.id = 'observe'
    observation.params['required_fresh'] = True
    observation.params['require_strictly_newer_on_reentry'] = True
    resource_nodes = [deepcopy(n) for n in source.nodes if n.spec.startswith('resource.')
                      and any(r.id == n.params.get('resource_id') for r in resources)]
    if any(n.id in {'start','observe','check','sample_gate','wait','done','failed','move','cancelled','timeout',
                    'after_arrival','action_failed'} for n in resource_nodes):
        raise ValueError('NAVIGATION_SOURCE_RESOURCE_NODE_ID_COLLISION')
    original_source_id = info['node'].id
    resource_edges = []
    for edge in source.edges:
        if edge.enabled and edge.kind == 'resource' and edge.dst_node == original_source_id:
            copy = deepcopy(edge); copy.dst_node = 'observe'; resource_edges.append(copy)
    # Add Temporal only to the new files, never change the selected definition.
    compiled_source = compile_saved_blueprint_product(path).plan.node_map()[original_source_id]
    if position_options:
        profile = _positioned_navigation_profile(info['profile'].to_dict(), position_options)
        resource = _navigation_observer_profile_resource(source, info['node'], compiled_source)
        if resource is None:
            observation.params['perception_profile'] = profile
        else:
            next(r for r in resources if r.id == resource.id).value = profile
    if not TemporalSceneStateProfile.from_dict(compiled_source.params.get('temporal_scene_profile')).enabled:
        value = default_formal_resource_value('temporal_scene_profile', 'navigation_temporal')
        value.update(enabled=True, loss_tolerance_frames=0, reset_on_source_identity_change=True)
        resources.append(BlueprintV2Resource('navigation_temporal', 'temporal_scene_profile', value=value))
        resource_nodes.append(BlueprintV2Node('navigation_temporal_resource','resource.temporal_scene_profile',params={'resource_id':'navigation_temporal'}))
        resource_edges.append(BlueprintV2Edge('navigation_temporal_edge','resource','navigation_temporal_resource','temporal_scene_profile','observe','temporal_scene_profile'))

    def common(label):
        project = BlueprintV2Project(name=label,entry_node='start',resources=deepcopy(resources),
            nodes=[BlueprintV2Node('start','core.start'),deepcopy(observation),*deepcopy(resource_nodes),
                   BlueprintV2Node('check','logic.scene_state_path_condition',params={
                       'path':('navigation.context_control_readiness.ok' if require_preview_context else 'navigation.control_readiness.ok'),
                       'operator':'==','expected':True,'require_fresh':True}),
                   BlueprintV2Node('done','core.log',params={'message':'Navigation evidence gate completed; inspect SceneState and receipts. This is not a live-input qualification.'}),
                   BlueprintV2Node('failed','core.fail',params={'reason':'NAVIGATION_POSITION_EVIDENCE_NOT_READY — inspect navigation.control_readiness; no automatic retry.'})],
            edges=[*deepcopy(resource_edges),BlueprintV2Edge('scene_check','data','observe','scene_state','check','scene_state')],
            settings={'max_steps':200,'dry_run':True,'real_input':False,'real_perception':True,
                      'supervised_broad_desktop':False,'run_timeout_ms':30000},
            meta={'purpose':'bounded_navigation_trial' if movement_plane=='xy' else 'bounded_horizontal_navigation_trial','input_armed':False,
                  'movement_plane':movement_plane,
                  'movement_scope':movement_scope,
                  'observation_source_sha256':info['source_sha256'],
                  'declaration_gaps':list(info['missing_or_ambiguous_roles']),
                  'real_position_calibration':'PENDING','live_moveto':'PENDING',
                  'coordinate_contract':'same-frame window-client pixel separation; no 2D/world pathfinding',
                  'model_approval_unchanged':True})
        materialize_project_editing_identity(project)
        return project

    def edge(p, src, port, dst):
        p.edges.append(BlueprintV2Edge(f'e{len(p.edges)}','exec',src,port,dst,'exec_in'))

    readonly = common(str(name)+' — Read-only position evidence')
    # real_perception requests the existing read-only product path; dry_run
    # remains the input mode bit. Structural self_check is a separate request.
    readonly.nodes += [BlueprintV2Node('sample_gate','orchestrator.bounded_cycle_gate',params={
        'max_cycles':20,'max_elapsed_ms':25000,'max_dispatches':0,'complete_on_dispatch_budget':False}),
        BlueprintV2Node('wait','core.wait',params={'seconds':0.2})]
    for a,b,c in [('start','success','sample_gate'),('sample_gate','continue','observe'),
                  ('sample_gate','completed','done'),('sample_gate','failure','failed'),
                  ('observe','success','check'),('observe','failure','failed'),
                  ('check','true','wait'),('check','false','failed'),('check','failure','failed'),
                  ('wait','success','sample_gate'),('wait','failure','failed')]:edge(readonly,a,b,c)

    movement = common(str(name)+' — Continuous MoveTo NOT ARMED')
    # Exactly one policy family. Import only explicitly selected template input
    # resources; do not copy its graph, watchers, actions or all OutputTransports.
    template_hash = ''
    if input_template_path is not None:
        template_path = Path(input_template_path).resolve(strict=True)
        template_hash = sha256(template_path.read_bytes()).hexdigest()
        template = load_blueprint_v2(template_path)
        policies = [r for r in template.resources if r.resource_type in {'supervised_desktop_io_policy','input_execution_policy'}]
        transports = [r for r in template.resources if r.resource_type == 'output_transport']
        if output_transport_resource_id is not None:
            transports=[r for r in transports if r.id==output_transport_resource_id]
        if len(policies)!=1 or policies[0].resource_type!='supervised_desktop_io_policy':
            raise ValueError('NAVIGATION_SELECT_ONE_SUPERVISED_POLICY_FAMILY')
        if len(transports)!=1:
            raise ValueError('NAVIGATION_OUTPUT_SELECTION_REQUIRED: multiple per-consumer transports are legal; explicitly choose this controller output')
        policy, output = deepcopy(policies[0]), deepcopy(transports[0])
        if not {'key_down','key_up'} <= set(policy.value.get('allowed_actions',[])):
            raise ValueError('NAVIGATION_TEMPLATE_DOES_NOT_ALLOW_HOLD_RELEASE')
    else:
        policy = BlueprintV2Resource('navigation_policy','supervised_desktop_io_policy',value=
            default_formal_resource_value('supervised_desktop_io_policy','navigation_policy'))
        policy.value.update(allowed_actions=['key_down','key_up'],max_actions=64,max_total_duration_ms=15000,
                            require_operator_presence=True,require_emergency_stop=True)
        output = BlueprintV2Resource('navigation_output','output_transport',value=
            default_formal_resource_value('output_transport','navigation_output'))
        output.value['backend_id']='dry_run'
        output.name='未选择真实输出（仅 dry_run）'
    if action_params is not None and 'key_press' not in policy.value['allowed_actions']:
        # Only the newly authored, NOT ARMED copy includes the explicitly chosen
        # action primitive. Runtime policy/session authorization is still separate.
        policy.value['allowed_actions'].append('key_press')
    # Modern primary WindowTarget is resolved by the existing Host lease in both
    # Capture and Input. Do not invent a disconnected legacy title matcher.
    binding = None
    capture_bindings = [r for r in resources if r.resource_type=='window_binding']
    legacy_id = str(policy.value.get('window_binding_id','') or '')
    if legacy_id:
        matches=[r for r in capture_bindings if r.value.get('binding_id')==legacy_id]
        if len(matches)!=1:
            raise ValueError('NAVIGATION_TEMPLATE_WINDOW_REQUIRES_EXPLICIT_SOURCE_BINDING')
        binding=deepcopy(matches[0])
    controls = default_formal_resource_value('game_control_profile','navigation_controls')
    controls['bindings'] = [dict(b,binding=direction_keys[b['semantic_action']],
                                 simultaneous_allowed=movement_plane=='xy') for b in controls['bindings']
                            if b['semantic_action'] in direction_keys]
    if action_binding is not None:
        controls['bindings'].append(action_binding.to_dict())
    imported = [policy,output,BlueprintV2Resource('navigation_controls','game_control_profile',value=controls)]
    if binding is not None:imported.append(binding)
    existing={r.id:r for r in movement.resources}
    for r in imported:
        if r.id in existing and existing[r.id]!=r:raise ValueError('NAVIGATION_RESOURCE_ID_CONFLICT:'+r.id)
        if r.id not in existing:movement.resources.append(r)
    movement.nodes += [BlueprintV2Node('move','controller.continuous_move_to_task',params={
        'movement_plane':movement_plane,
        'axis_deadzone':min(6.0,float(stop_radius)/math.sqrt(2)),
        'require_entity_evidence':True,'require_scene_context':require_scene_context,'max_ticks':12,'max_duration_ms':12000,
        'stop_radius':float(stop_radius),'pulse_ms':70,'arrival_confirmation_frames':2,'recovery_policy':{'enabled':False}}),
        BlueprintV2Node('cancelled','core.fail',params={'reason':'NAVIGATION_CANCELLED — inspect input cleanup receipt'}),
        BlueprintV2Node('timeout','core.fail',params={'reason':'NAVIGATION_TIMEOUT — inspect input cleanup receipt'})]
    next(n for n in movement.nodes if n.id == 'move').params['reacquire_timeout_ms'] = reacquire_timeout_ms
    for r in imported:
        existing_nodes=[n for n in movement.nodes if n.spec=='resource.'+r.resource_type and n.params.get('resource_id')==r.id]
        if len(existing_nodes)>1:raise ValueError('NAVIGATION_RESOURCE_PRODUCER_AMBIGUOUS:'+r.id)
        node_id=existing_nodes[0].id if existing_nodes else 'control_resource_'+r.resource_type
        if not existing_nodes:movement.nodes.append(BlueprintV2Node(node_id,'resource.'+r.resource_type,params={'resource_id':r.id}))
        movement.edges.append(BlueprintV2Edge('bind_'+r.resource_type,'resource',node_id,r.resource_type,'move',r.resource_type))
    for a,b,c in [('start','success','observe'),('observe','success','check'),('observe','failure','failed'),
                  ('check','true','move'),('check','false','failed'),('check','failure','failed'),
                  ('move','success','done'),('move','failure','failed'),('move','cancelled','cancelled'),('move','timeout','timeout')]:edge(movement,a,b,c)
    if action_params is not None:
        movement.nodes += [
            BlueprintV2Node('after_arrival','controller.bounded_verified_action_task',params=action_params),
            BlueprintV2Node('action_failed','core.fail',params={
                'reason':'POST_ARRIVAL_ACTION_FAILED — inspect after_arrival.controller_result and atomic receipt for dispatch versus verification failure'}),
        ]
        next(e for e in movement.edges if e.kind=='exec' and e.src_node=='move' and e.src_port=='success').dst_node='after_arrival'
        for port,dst in [('success','done'),('failure','action_failed'),('cancelled','cancelled'),('timeout','timeout')]:
            edge(movement,'after_arrival',port,dst)
        for binding_edge in list(movement.edges):
            if binding_edge.kind=='resource' and binding_edge.dst_node=='move':
                copy=deepcopy(binding_edge);copy.id += '_action';copy.dst_node='after_arrival'
                movement.edges.append(copy)
        next(n for n in movement.nodes if n.id=='done').params['message']=(
            'MoveTo and configured action Controller finished. Inspect fresh effect verdict, '
            'atomic_action_count and terminal input release; precheck_already_satisfied is not an executed action.')
    movement.meta['input_template_sha256']=template_hash
    token=uuid4().hex[:12]
    targets=[path.parent/f'navigation_readonly_{token}.blueprint_v2.json',
             path.parent/f'navigation_moveto_NOT_ARMED_{token}.blueprint_v2.json']
    owned={}
    try:
        with tempfile.TemporaryDirectory(prefix='.navigation-preview-',dir=path.parent) as td:
            prepared=[]
            for project,target in zip([readonly,movement],targets):
                # Compiler needs the real directory for relative artifacts. Save
                # serialization in temp first, then exclusive-publish our own file.
                temp=Path(td)/target.name;save_blueprint_v2(project,temp)
                raw=temp.read_bytes()
                if sha256(path.read_bytes()).hexdigest()!=info['source_sha256']:
                    raise ValueError('NAVIGATION_OBSERVATION_CHANGED')
                if input_template_path is not None and sha256(template_path.read_bytes()).hexdigest()!=template_hash:
                    raise ValueError('NAVIGATION_INPUT_TEMPLATE_CHANGED')
                # Same no-clobber hard-link publication as SubBlueprint Authoring.
                with temp.open('r+b') as stream:os.fsync(stream.fileno())
                os.link(temp,target)
                owned[target]=sha256(raw).hexdigest()
                try:
                    compiled=compile_saved_blueprint_product(target)
                except Exception as exc:
                    raise NavigationAuthoringError('compile_readonly' if project is readonly else 'compile_movement',exc) from exc
                prepared.append({'path':str(target),'nodes':len(compiled.plan.nodes),
                                 'formal_compile':'PASS','input_armed':False})
            if sha256(path.read_bytes()).hexdigest()!=info['source_sha256']:
                raise ValueError('NAVIGATION_OBSERVATION_CHANGED')
            if input_template_path is not None and sha256(template_path.read_bytes()).hexdigest()!=template_hash:
                raise ValueError('NAVIGATION_INPUT_TEMPLATE_CHANGED')
            # Reuse the original review integrity proof after compilation too;
            # model/session materialization still requires normal Health/Admission.
            current=inspect_navigation_observation(path)
            if current['models']!=info['models']:
                raise ValueError('NAVIGATION_MODEL_DEPENDENCY_CHANGED')
        return {'readonly':prepared[0],'movement':prepared[1],
                'declaration_gaps':info['missing_or_ambiguous_roles'],'source_sha256':info['source_sha256'],
                'live_position_proof':'PENDING','live_moveto':'PENDING'}
    except Exception:
        for target,digest in owned.items():
            if digest and target.is_file() and sha256(target.read_bytes()).hexdigest()==digest:
                target.unlink()
        raise


def create_training_free_navigation_trials(source_path, *, frozen_frame, selections,
                                          current_visual_projection, human_confirmed,
                                          methods=None, position_options=None, **trial_options):
    """Author new resources from replaced-role and context frozen selections.

    Delegates pixels/lineage to existing Canvas ingress and templates/colors to
    existing Observer/Classifier. Selections initialize a detector, never a live
    position or an input grant. Original source/models are not edited.
    """
    stage='confirmation'
    try:
        from automation_studio.gameplay_canvas_authoring_ingress import (
            extract_rgb_patch_from_frozen_frame,
        )
        from automation_studio.scene_context_classifier import SceneContextClassifierProfile
        import json
        if human_confirmed is not True:
            raise ValueError('NAVIGATION_EXPLICIT_AUTHOR_CONFIRMATION_REQUIRED')
        methods = dict(methods or {})
        if set(methods) - {'player', 'target', 'context'} or any(
                method not in ({'template'} if role == 'context' else {'template', 'color', 'yolo'})
                for role, method in methods.items()):
            raise ValueError('NAVIGATION_METHOD_UNSUPPORTED')
        replaced_roles = {role for role in ('player', 'target') if methods.get(role, 'template') != 'yolo'}
        required = replaced_roles | {'context'}
        if set(selections) != required:
            raise ValueError('NAVIGATION_SELECT_REPLACED_ROLES_AND_VISUAL_CONTEXT:' + ','.join(sorted(required)))
        stage='inspect_source'
        info=inspect_navigation_observation(source_path);source=info['source_path']
        p=deepcopy(info['project'])
        nodes=[n for n in p.nodes if n.id==info['node'].id]
        if len(nodes)!=1:raise ValueError('NAVIGATION_OBSERVATION_NODE_NOT_UNIQUE')
        node=nodes[0]
        stage='observer_profile_binding'
        compiled=compile_saved_blueprint_product(source).plan.node_map()[node.id]
        profile_resource=_navigation_observer_profile_resource(p,node,compiled)
        stage='selection_preflight'
        candidates=prepare_training_free_navigation_regions(frozen_frame=frozen_frame,selections=selections,
            current_visual_projection=current_visual_projection)
        profile=info['profile'].to_dict()
        for role in {'player', 'target'} - replaced_roles:
            observers = [o for o in info['profile'].observers if o.enabled and
                         o.output.kind == 'entity_position' and o.entity_role == role]
            if len(observers) != 1 or observers[0].observer_type != 'yolo_detect':
                raise ValueError('NAVIGATION_EXISTING_YOLO_NOT_UNIQUE:' + role)
        # A capture-only source is a legitimate initialization image, but its new
        # independent variant must actually evaluate the authored observers.
        profile.update(observation_mode='observer_scene',observer_evaluation_mode='all')
        # Independent training-free variant; retain unrelated observations, remove
        # only the two replaced roles and their now-unused model bindings.
        retained=[o for o in profile['observers'] if not (
            o.get('output',{}).get('kind')=='entity_position'
            and o.get('output',{}).get('entity_role') in replaced_roles)]
        reserved={'navigation_' + role for role in required}
        if reserved.intersection(o.get('observer_id') for o in retained):
            raise ValueError('NAVIGATION_OBSERVER_ID_CONFLICT')
        patches={}
        for role in ('player','target','context'):
            if role not in required:continue
            stage='extract_'+role
            candidate=candidates[role]
            pixels=extract_rgb_patch_from_frozen_frame(candidate,frame_buffer=frozen_frame.buffer,
                frame_width=frozen_frame.width,frame_height=frozen_frame.height,frame_stride=frozen_frame.stride,
                pixel_format=frozen_frame.pixel_format,max_dimension=TRAINING_FREE_TEMPLATE_MAX_DIMENSION)
            flat=[tuple(pixel) for row in pixels for pixel in row]
            if len(set(flat)) < 3 and (role=='context' or methods.get(role,'template')=='template'):
                raise ValueError('NAVIGATION_PATCH_NOT_DISTINCTIVE:'+role)
            patches[role]=pixels
            output=({'kind':'presence_flag','scene_path':'facts.navigation_visual_context'} if role=='context' else
                    {'kind':'entity_position','entity_id':'navigation_'+role,'entity_role':role})
            params={'template_rgb':pixels,'minimum_similarity':0.98,'anchor_tolerance':24,'reject_ambiguous':True}
            kind='rgb_patch_template'
            if methods.get(role)=='color' and role!='context':
                kind='rgb_color_region'
                from collections import Counter
                color,count=Counter(flat).most_common(1)[0]
                params={'target_rgb':list(color),'tolerance':8,'min_pixels':max(3,count//2),
                        'multi_instance':True,'component_min_pixels':max(3,count//2)}
            elif methods.get(role,'template')!='template':
                raise ValueError('NAVIGATION_METHOD_UNSUPPORTED:'+role)
            params.update(expected_content_size=[frozen_frame.width,frozen_frame.height],
                expected_capture_region=list(candidate.geometry_identity.capture_region))
            retained.append({'observer_id':'navigation_'+role,'observer_type':kind,'enabled':True,
                             'params':params,'output':output})
        if 'player' in patches and 'target' in patches and patches['player']==patches['target']:
            raise ValueError('NAVIGATION_PLAYER_TARGET_TEMPLATES_IDENTICAL')
        profile['observers']=retained
        profile = _positioned_navigation_profile(profile, position_options)
        ids={o['observer_id'] for o in retained}
        profile['model_bindings']=[b for b in profile.get('model_bindings',[]) if b['observer_id'] in ids]
        used_models={b['model_resource_id'] for b in profile['model_bindings']}
        p.resources=[r for r in p.resources if r.resource_type!='model_resource' or r.value['model_resource_id'] in used_models]
        resource_ids={r.id for r in p.resources}
        removed={n.id for n in p.nodes if n.spec.startswith('resource.') and n.params.get('resource_id') not in resource_ids}
        p.nodes=[n for n in p.nodes if n.id not in removed]
        p.edges=[e for e in p.edges if e.src_node not in removed and e.dst_node not in removed]
        stage='write_observer_profile'
        if profile_resource is not None:
            profile_resource.value=profile
        else:
            node.params['perception_profile']=profile
        digest=sha256(json.dumps(patches['context'],separators=(',',':')).encode()).hexdigest()[:16]
        stage='scene_classifier'
        classifier=SceneContextClassifierProfile.from_dict({'profile_id':'navigation_visual_context',
            'confirmation_frames':1,'max_context_age_ms':1000,'reset_on_source_identity_change':True,
            'rules':[{'rule_id':'selected_visual_feature','context':{'scene_id':'visual-feature:'+digest},
                      'all_of':[{'observer_id':'navigation_context','matched':True,'minimum_confidence':0.98}]}]})
        # Do not retain a bound classifier from another context in this new variant.
        p.edges=[e for e in p.edges if not (e.kind=='resource' and e.dst_node==node.id and e.dst_port=='scene_context_classifier_profile')]
        node.params['scene_context_classifier_profile']=classifier.to_dict()
        p.name='Training-free navigation observation'
        p.settings.update(dry_run=True,real_input=False,real_perception=True)
        p.meta.update(navigation_initialization='explicit_frozen_visual_selection',
            position_anchor='observer_output_profile_geometry_not_physical_grounding',
            visual_context_semantics='selected_feature_present_not_proof_of_unique_game_room',
            source_observation_sha256=info['source_sha256'],live_navigation='PENDING')
        stage='publish_observation'
        target=source.parent/('navigation_training_free_'+uuid4().hex[:12]+'.blueprint_v2.json')
        owned={};result=None
        try:
            with tempfile.TemporaryDirectory(prefix='.navigation-init-',dir=source.parent) as td:
                temp=Path(td)/target.name;save_blueprint_v2(p,temp)
                if sha256(source.read_bytes()).hexdigest()!=info['source_sha256']:
                    raise ValueError('NAVIGATION_OBSERVATION_CHANGED')
                with temp.open('r+b') as stream:os.fsync(stream.fileno())
                os.link(temp,target);owned[target]=sha256(target.read_bytes()).hexdigest()
            stage='compile_observation'
            compile_saved_blueprint_product(target)
            stage='create_trials'
            result=create_continuous_navigation_trials(target,require_preview_context=True,**trial_options)
            for key in ('readonly','movement'):
                f=Path(result[key]['path']);owned[f]=sha256(f.read_bytes()).hexdigest()
            if sha256(source.read_bytes()).hexdigest()!=info['source_sha256']:
                raise ValueError('NAVIGATION_OBSERVATION_CHANGED')
            return dict(result,observation={'path':str(target),'formal_compile':'PASS'},
                        initialization_only=True,unique_game_room_proven=False)
        except Exception:
            for f,h in owned.items():
                if f.is_file() and sha256(f.read_bytes()).hexdigest()==h:f.unlink()
            raise
    except NavigationAuthoringError:
        raise
    except Exception as exc:
        raise NavigationAuthoringError(stage,exc) from exc
