"""Read-only composition projection and explicit current-document resource edits.

No registry, admission or runtime authority. Shared child definitions are inspected
but never written. Policy replacement is explicit, narrowing-only, and must leave
one effective policy family; transports keep their formal per-consumer semantics.
"""
from copy import deepcopy
from dataclasses import dataclass
import json

from automation_studio.dependency_closed_blueprint_clipboard import (
    supported_resource_references, rewrite_supported_resource_references,
)
from automation_studio.formal_resource_authoring import (
    descriptor_for_resource_type, get_path, set_path, validate_project_authoring_resource_closure,
)
from automation_studio.typed_resource_composition import (
    canonicalize_typed_resource_composition, collect_hierarchical_typed_resource_composition,
    typed_resource_domain_identity,
)
from automation_studio.io_transport_resources import resolve_output_transport_for_node
from automation_studio.canonical_subblueprint_instance import validate_canonical_subblueprint_instances
from automation_studio.supervised_desktop_io import SupervisedDesktopIOPolicy, BROAD_DESKTOP_RUNTIME_OP_TO_ACTION
from automation_studio.external_bounded_input import InputExecutionPolicy

POLICIES = {"supervised_desktop_io_policy", "input_execution_policy"}


def document_fingerprint(project):
    return json.dumps(project.to_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def inspect_composition_resources(project, registry, source_path=None):
    # The clipboard collector intentionally tolerates unresolved authoring inputs.
    # A consolidation preview cannot mistake an omitted child for proof that its
    # policy does not exist. Reuse the canonical resolver, including nested errors.
    if project.subblueprint_instances:
        report = validate_canonical_subblueprint_instances(project, registry, source_path=source_path)
        failures = [i for i in report.issues
                    if i.code != "CANONICAL_SUBBLUEPRINT_INSTANCE_REQUIRED_INPUT_UNBOUND"]
        if failures:
            raise ValueError("无法确认完整组合资源；请先修复子定义：\n" + "\n".join(i.format() for i in failures))
    composition = (collect_hierarchical_typed_resource_composition(project, registry, source_path=source_path)
                   if source_path else canonicalize_typed_resource_composition(project.resources))
    rows = {r.id: r for r in composition.resources}
    rows.update({r.id: r for r in project.resources})
    dependencies = {}
    for key, resource in rows.items():
        refs = set(supported_resource_references(resource.value))
        descriptor = descriptor_for_resource_type(resource.resource_type)
        if descriptor:
            refs.update(str(get_path(resource.value, f.path, "")) for f in descriptor.fields
                        if f.editor_kind == "resource_ref" and get_path(resource.value, f.path, ""))
        dependencies[key] = sorted(refs)
    transports = {}
    for node in project.nodes:
        if registry.has(node.spec) and any(p.name == "output_transport" for p in registry.get(node.spec).inputs):
            try:
                transports[node.id] = resolve_output_transport_for_node(project, node_id=node.id).transport_id
            except Exception as exc:
                transports[node.id] = "未确认：" + str(exc)
    return {"resources": list(rows.values()), "dependencies": dependencies,
            "aliases": dict(composition.outer_alias_map), "issues": [i.message for i in composition.issues],
            "origins": dict(composition.equivalent_sources), "output_consumers": transports,
            "policy_count": sum(r.resource_type in POLICIES for r in composition.resources)}


def _rewrite(project, outer, domain, selected=None):
    def rewrite(value, identity=""):
        return rewrite_supported_resource_references(value, domain_mapping=domain,
                                                     outer_mapping=outer, identity_key=identity)
    for node in project.nodes:
        if selected is None or node.id in selected:
            node.params = rewrite(node.params)
    for resource in project.resources:
        identity, _ = typed_resource_domain_identity(resource.resource_type, resource.value)
        value = rewrite(resource.value, identity)
        descriptor = descriptor_for_resource_type(resource.resource_type)
        if descriptor:
            for field in descriptor.fields:
                if field.editor_kind == "resource_ref":
                    old = str(get_path(value, field.path, "") or "")
                    if old in domain:
                        set_path(value, field.path, domain[old])
        resource.value = value
    for instance in project.subblueprint_instances:
        if selected is not None and instance.instance_id not in selected:
            continue
        instance.parameter_overrides = rewrite(instance.parameter_overrides)
        instance.resource_overrides = {
            k: outer.get(v, domain.get(v, v)) if isinstance(v, str) else rewrite(v)
            for k, v in instance.resource_overrides.items()}
    project.settings = rewrite(project.settings)
    # Resource edges reference graph nodes. Rebinding the source resource node's
    # resource_id above preserves every edge and its exact consumer endpoint.


def _validate_closure(candidate):
    errors = validate_project_authoring_resource_closure(candidate)
    if errors:
        raise ValueError("\n".join(errors))


def reuse_equivalent_resources(project):
    result = canonicalize_typed_resource_composition(project.resources)
    if result.issues:
        raise ValueError("资源事实冲突，不能按 ID 合并：\n" + "\n".join(i.message for i in result.issues))
    candidate = deepcopy(project)
    candidate.resources = list(deepcopy(result.resources))
    _rewrite(candidate, result.outer_alias_map, {})
    _validate_closure(candidate)
    return candidate


def _safe_policy_replacement(old, new):
    if old.resource_type != new.resource_type:
        raise ValueError("不能跨输入策略族重绑定。")
    if old.resource_type == "input_execution_policy":
        source = InputExecutionPolicy.from_dict(old.value)
        target = InputExecutionPolicy.from_dict(new.value)
        if (source.window_binding_id, source.target_role) != (target.window_binding_id, target.target_role):
            raise ValueError("目标窗口身份或角色冲突。")
        if not set(target.allowed_actions).issubset(source.allowed_actions):
            raise ValueError("不能扩大语义动作许可。")
        for name in ("max_dispatches", "max_total_duration_ms", "max_press_ms"):
            if getattr(target, name) > getattr(source, name):
                raise ValueError("不能扩大输入预算：" + name)
        if source.require_foreground_activation and not target.require_foreground_activation:
            raise ValueError("不能降低原前台保护配置。")
        return
    source, target = SupervisedDesktopIOPolicy.from_dict(old.value), SupervisedDesktopIOPolicy.from_dict(new.value)
    for name in ("capture_scope", "window_binding_id", "monitor_index", "mode"):
        if getattr(source, name) != getattr(target, name):
            raise ValueError("目标窗口或捕获作用域冲突：" + name)
    for name in ("allowed_actions", "allowed_coordinate_spaces"):
        if not set(getattr(target, name)).issubset(getattr(source, name)):
            raise ValueError("不能隐式扩大策略许可：" + name)
    for name in ("max_actions", "max_total_duration_ms", "max_actions_per_second", "max_action_burst", "max_target_age_ms"):
        if getattr(target, name) > getattr(source, name):
            raise ValueError("目标策略扩大预算，须先在正式资源编辑器单独审核：" + name)
    for name in ("require_fresh_action_target", "require_operator_presence", "require_emergency_stop"):
        if getattr(source, name) and not getattr(target, name):
            raise ValueError("不能关闭既有安全要求：" + name)
    if source.allow_human_takeover and not target.allow_human_takeover:
        raise ValueError("不能撤销人工接管保护。")


def rebind_input_policy(project, *, target_id, remove_ids, selected_consumers, registry, source_path=None):
    by_id = {r.id: r for r in project.resources}
    target = by_id.get(target_id)
    if target is None or target.resource_type not in POLICIES:
        raise ValueError("请选择当前文档内有效的正式输入策略。")
    selected = set(selected_consumers)
    if not selected or not selected.issubset({n.id for n in project.nodes} | {i.instance_id for i in project.subblueprint_instances}):
        raise ValueError("消费者选择已失效。")
    outer, domain = {}, {}
    for key in remove_ids:
        old = by_id.get(key)
        if old is None or key == target_id:
            raise ValueError("源策略选择无效。")
        _safe_policy_replacement(old, target)
        old_key, old_identity = typed_resource_domain_identity(old.resource_type, old.value)
        _, new_identity = typed_resource_domain_identity(target.resource_type, target.value)
        outer[old.id] = target.id
        if old_identity:
            domain[old_identity] = new_identity
    if not outer:
        raise ValueError("没有选择需要替换的源策略。")
    affected = set(outer) | set(domain)
    changed = True
    while changed:
        changed = False
        for resource in project.resources:
            if resource.id not in affected and affected.intersection(supported_resource_references(resource.value)):
                affected.add(resource.id)
                _, identity = typed_resource_domain_identity(resource.resource_type, resource.value)
                if identity:
                    affected.add(identity)
                changed = True
    providers = set()
    for node in project.nodes:
        uses = bool(affected.intersection(supported_resource_references(node.params)))
        spec = registry.get(node.spec) if registry.has(node.spec) else None
        implicit_input = spec is not None and "input_action" in spec.capabilities
        if (uses or implicit_input) and node.id not in selected:
            raise ValueError("重绑定会影响未选择的消费者：" + node.id)
        if uses:
            providers.add(node.id)
        if target.resource_type == "supervised_desktop_io_policy" and implicit_input and node.id in selected and spec.runtime is not None:
            action = BROAD_DESKTOP_RUNTIME_OP_TO_ACTION.get(spec.runtime.op)
            if action and action not in target.value.get("allowed_actions", []):
                raise ValueError("目标策略不允许选定消费者所需动作：" + node.id + " / " + action)
    for edge in project.edges:
        if edge.enabled and edge.kind == "resource" and edge.src_node in providers and edge.dst_node not in selected:
            raise ValueError("资源连线仍服务未选择的消费者：" + edge.dst_node)
    candidate = deepcopy(project)
    _rewrite(candidate, outer, domain, selected)
    # Do not delete a policy still referenced by an unselected consumer.
    stale = set(outer) | {key for key, value in domain.items() if key != value}
    for node in candidate.nodes:
        if stale.intersection(supported_resource_references(node.params)):
            raise ValueError("仍有未选择的消费者依赖原策略：" + node.id)
    for instance in candidate.subblueprint_instances:
        values = instance.resource_overrides.values()
        if any(isinstance(v, str) and v in stale for v in values):
            raise ValueError("仍有实例资源绑定依赖原策略：" + instance.instance_id)
    candidate.resources = [r for r in candidate.resources if r.id not in outer]
    _validate_closure(candidate)
    facts = inspect_composition_resources(candidate, registry, source_path)
    if facts["issues"] or facts["policy_count"] != 1:
        raise ValueError("尚未形成唯一有效输入策略；共享子定义中的策略须通过其原文档明确整理，不能由父文档偷偷删除。\n" + "\n".join(facts["issues"]))
    # Rebinding creates editing facts only. Existing Live Admission, target lease,
    # permission and InputOwnership must still admit any later real execution.
    return candidate
