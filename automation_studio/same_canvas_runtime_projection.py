from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping

from automation_studio.product_run_viewmodel import ProductRunViewModel

RUNTIME_DECORATION_IDLE = "idle"
RUNTIME_DECORATION_ACTIVE = "active"
RUNTIME_DECORATION_VISITED = "visited"
RUNTIME_DECORATION_WAITING = "waiting"
RUNTIME_DECORATION_SUCCEEDED = "succeeded"
RUNTIME_DECORATION_FAILED = "failed"
RUNTIME_DECORATION_CANCELLED = "cancelled"
RUNTIME_DECORATION_BLOCKED = "blocked"
RUNTIME_DECORATION_STALE = "stale"

_FAILURE_TOKENS = ("fail", "error", "invalid", "timeout", "refused", "rejected")
_CANCEL_TOKENS = ("cancel", "stop", "preempt")
_BLOCKED_TOKENS = ("blocked", "unavailable", "missing input", "waiting for input")
_STALE_TOKENS = ("stale", "generation mismatch", "expired")


def _thaw(value: Any) -> Any:
    if isinstance(value, tuple):
        if value and all(isinstance(item, tuple) and len(item) == 2 for item in value):
            return {str(key): _thaw(item) for key, item in value}
        return [_thaw(item) for item in value]
    return value


def _attributes(entry: Any) -> dict[str, Any]:
    return {str(key): _thaw(value) for key, value in tuple(getattr(entry, "attributes", ()) or ())}


def _event_state(entry: Any) -> str:
    event = str(getattr(entry, "event", "") or "").lower()
    state = str(getattr(entry, "state", "") or "").lower()
    outcome = str(getattr(entry, "outcome", "") or "").lower()
    detail = str(getattr(entry, "detail", "") or "").lower()
    category = str(getattr(entry, "category", "") or "").lower()
    probe = " ".join((event, state, outcome, detail, category))
    if any(token in probe for token in _FAILURE_TOKENS):
        return RUNTIME_DECORATION_FAILED
    if any(token in probe for token in _CANCEL_TOKENS):
        return RUNTIME_DECORATION_CANCELLED
    if any(token in probe for token in _STALE_TOKENS):
        return RUNTIME_DECORATION_STALE
    if any(token in probe for token in _BLOCKED_TOKENS):
        return RUNTIME_DECORATION_BLOCKED
    if event in {"node_wait", "wait_started", "wait_tick"} or state == "waiting":
        return RUNTIME_DECORATION_WAITING
    if event == "node_enter" or state in {"running", "active"}:
        return RUNTIME_DECORATION_ACTIVE
    if event in {"node_exit", "node_completed", "state_assert", "state_transition", "detection_event"}:
        return RUNTIME_DECORATION_VISITED
    return RUNTIME_DECORATION_VISITED


def _hierarchical_identity(entry: Any) -> tuple[str, str, str, str]:
    return _identity(str(getattr(entry, "node_id", "") or ""), _attributes(entry))


def _identity(runtime_node_id: str, attrs: Mapping[str, Any]) -> tuple[str, str, str, str]:
    provenance = attrs.get("provenance")
    if not isinstance(provenance, Mapping):
        provenance = {}
    instance_path = str(
        attrs.get("instance_path")
        or provenance.get("instance_path")
        or ""
    )
    source_node_id = str(
        attrs.get("source_node_id")
        or provenance.get("source_node_id")
        or ""
    )
    definition_document_id = str(
        attrs.get("definition_document_id")
        or provenance.get("definition_document_id")
        or ""
    )
    if instance_path and source_node_id:
        hierarchical_id = f"{instance_path}/{source_node_id}"
    elif runtime_node_id:
        hierarchical_id = runtime_node_id
    else:
        hierarchical_id = ""
    return hierarchical_id, instance_path, source_node_id, definition_document_id


def _instance_prefixes(hierarchical_id: str, source_node_id: str) -> tuple[str, ...]:
    if not hierarchical_id or not source_node_id:
        return ()
    suffix = "/" + source_node_id
    if not hierarchical_id.endswith(suffix):
        return ()
    instance_path = hierarchical_id[: -len(suffix)]
    if not instance_path:
        return ()
    parts = [part for part in instance_path.split("/") if part]
    return tuple("/".join(parts[:index]) for index in range(1, len(parts) + 1))


def _badge(state: str) -> str:
    return {
        RUNTIME_DECORATION_ACTIVE: "▶ active",
        RUNTIME_DECORATION_VISITED: "✓ visited",
        RUNTIME_DECORATION_WAITING: "… waiting",
        RUNTIME_DECORATION_SUCCEEDED: "✓ succeeded",
        RUNTIME_DECORATION_FAILED: "◇ 本节点未成功",
        "fatal": "✕ 关键故障",
        "port_failure": "✕ 输入端口异常",
        "route_terminated": "◇ 路由中断",
        RUNTIME_DECORATION_CANCELLED: "■ cancelled",
        RUNTIME_DECORATION_BLOCKED: "◇ blocked",
        RUNTIME_DECORATION_STALE: "△ stale",
    }.get(state, "")


def _merge_state(previous: str, next_state: str) -> str:
    rank = {
        RUNTIME_DECORATION_IDLE: 0,
        RUNTIME_DECORATION_VISITED: 1,
        RUNTIME_DECORATION_SUCCEEDED: 2,
        RUNTIME_DECORATION_WAITING: 3,
        RUNTIME_DECORATION_ACTIVE: 4,
        RUNTIME_DECORATION_BLOCKED: 5,
        RUNTIME_DECORATION_STALE: 6,
        RUNTIME_DECORATION_CANCELLED: 7,
        RUNTIME_DECORATION_FAILED: 8,
    }
    return next_state if rank.get(next_state, 0) >= rank.get(previous, 0) else previous


@dataclass(frozen=True)
class RuntimeObjectDecoration:
    hierarchical_id: str
    state: str
    badge: str
    detail: str = ""
    instance_path: str = ""
    source_node_id: str = ""
    definition_document_id: str = ""
    source_sequence: int = 0
    fault_port: str = ""
    fault_direction: str = ""
    fault_kind: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "hierarchical_id": self.hierarchical_id,
            "state": self.state,
            "badge": self.badge,
            "detail": self.detail,
            "instance_path": self.instance_path,
            "source_node_id": self.source_node_id,
            "definition_document_id": self.definition_document_id,
            "source_sequence": self.source_sequence,
            "fault_port": self.fault_port,
            "fault_direction": self.fault_direction,
            "fault_kind": self.fault_kind,
        }


@dataclass(frozen=True)
class RuntimeEdgeDecoration:
    source_hierarchical_id: str
    target_hierarchical_id: str
    state: str
    edge_id: str = ""
    source_port: str = ""
    target_port: str = ""

    @property
    def route_key(self) -> str:
        return f"{self.source_hierarchical_id}->{self.target_hierarchical_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_hierarchical_id": self.source_hierarchical_id,
            "target_hierarchical_id": self.target_hierarchical_id,
            "state": self.state,
            "edge_id": self.edge_id,
            "source_port": self.source_port,
            "target_port": self.target_port,
        }


@dataclass(frozen=True)
class SameCanvasRuntimeProjection:
    schema: str
    contract: str
    run_id: str
    lifecycle_state: str
    revision: int
    terminal: bool
    object_decorations: tuple[RuntimeObjectDecoration, ...] = ()
    instance_decorations: tuple[RuntimeObjectDecoration, ...] = ()
    edge_decorations: tuple[RuntimeEdgeDecoration, ...] = ()
    fault_origin_hierarchical_id: str = ""
    active_hierarchical_id: str = ""
    result_summary: tuple[tuple[str, Any], ...] = ()
    receipt_summary: tuple[tuple[str, Any], ...] = ()
    critical_failure: tuple[tuple[str, Any], ...] = ()

    @property
    def object_map(self) -> dict[str, RuntimeObjectDecoration]:
        return {item.hierarchical_id: item for item in self.object_decorations}

    @property
    def instance_map(self) -> dict[str, RuntimeObjectDecoration]:
        return {item.hierarchical_id: item for item in self.instance_decorations}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "run_id": self.run_id,
            "lifecycle_state": self.lifecycle_state,
            "revision": self.revision,
            "terminal": self.terminal,
            "objects": [item.to_dict() for item in self.object_decorations],
            "instances": [item.to_dict() for item in self.instance_decorations],
            "edges": [item.to_dict() for item in self.edge_decorations],
            "fault_origin_hierarchical_id": self.fault_origin_hierarchical_id,
            "active_hierarchical_id": self.active_hierarchical_id,
            "result_summary": {key: _thaw(value) for key, value in self.result_summary},
            "receipt_summary": {key: _thaw(value) for key, value in self.receipt_summary},
            "critical_failure": dict(self.critical_failure),
        }


SAME_CANVAS_RUNTIME_PROJECTION_SCHEMA = "same_canvas_runtime_projection_v0_1"
SAME_CANVAS_RUNTIME_PROJECTION_CONTRACT = (
    "canonical_product_run_viewmodel_hierarchical_provenance_readonly_projection_"
    "onto_existing_root_instance_and_child_graph_objects_without_second_runtime_graph_v0_1"
)


def project_critical_failure(view: ProductRunViewModel) -> dict[str, Any]:
    """Read canonical terminal causality, never infer a cause from visit order.

    Only typed Runner facts or explicit terminal events establish causality.
    A generic failure_provenance can merely describe the last
    visited object (for example max_steps), so it alone is not a causal claim.
    """
    receipt = {k: _thaw(v) for k, v in view.receipt_summary}
    result = {k: _thaw(v) for k, v in view.result_summary}
    info = {"run_id": view.run_id, "terminal_state": str(receipt.get("run_state", view.lifecycle_state)),
        "reason": str(receipt.get("error") or result.get("error") or view.terminal_reason),
        "hierarchical_id": "", "node_id": "", "instance_path": "", "definition_document_id": "",
        "status": "UNRESOLVED", "kind": "UNRESOLVED", "evidence_ref": f"canonical_runs/{view.run_id}/"}
    control = receipt.get("terminal_control") or {}
    if (not view.terminal or view.lifecycle_state != "FAILED"
            or receipt.get("run_state") in {"stopped", "cancelled"}
            or control.get("stop_requested") or control.get("cancel_requested")):
        return {**info, "status": "NOT_FATAL"}
    if (receipt.get("run_id") != view.run_id or result.get("run_id", view.run_id) != view.run_id
            or receipt.get("phase") not in {"finished", "product_execution"}
            or receipt.get("runner_started") is not True or receipt.get("unique_runner") is not True):
        return info
    provenance = receipt.get("failure_provenance") or {}
    if provenance.get("phase") in {"terminal_finalization", "terminal_cleanup"}: return info
    if (provenance.get("runner_owned") is True and provenance.get("reason") == info["reason"]
            and provenance.get("kind") in {"NODE_FAILURE", "PORT_INPUT_FAILURE", "EDGE_DATA_FAILURE", "ROUTE_TERMINATED"}
            and provenance.get("node_id")):
        identity, path, source, definition = _identity(provenance["node_id"], provenance)
        return {**info, **provenance, "status": "CONFIRMED", "hierarchical_id": identity,
            "node_id": source or provenance["node_id"], "instance_path": path, "definition_document_id": definition,
            "evidence_ref": info["evidence_ref"] + "#result.failure_provenance"}
    entries = tuple(e for e in view.run_trace.entries if _attributes(e).get('run_id', view.run_id) == view.run_id)
    explicit = next((e for e in reversed(entries) if e.event == "explicit_terminal_failure"
        and _attributes(e).get("runner_owned") is True), None)
    cause = str(provenance.get("cause_node_id", ""))
    target = None
    if explicit is not None:
        target = next((e for e in reversed(entries) if e.node_id == cause), None) if cause else explicit
    if target is None: return info
    identity, path, source, definition = _hierarchical_identity(target)
    return {**info, "status": "CONFIRMED", "kind": "NODE_FAILURE", "hierarchical_id": identity,
        "node_id": source or target.node_id, "instance_path": path, "definition_document_id": definition,
        "evidence_ref": info["evidence_ref"] + f"#trace.sequence={target.sequence}"}


def format_critical_failure(info: Mapping[str, Any], source_status: str) -> str:
    """Compact presentation of recorded facts; absent fields stay unknown."""
    def recorded(key: str) -> str:
        return str(info.get(key) or "未记录")
    title = {"PORT_INPUT_FAILURE": "目标数据输入异常", "EDGE_DATA_FAILURE": "数据连接输入异常",
        "NODE_FAILURE": "节点执行故障", "ROUTE_TERMINATED": "控制流路由中断"}.get(info["kind"], "无法确认故障归属")
    relation = {"UNCONNECTED": "无数据连线", "UPSTREAM_NOT_PROVIDED": "上游声明端口数据未提供（不代表上游执行故障）",
        "INVALID_VALUE": "已确认绑定值不符合契约", "AMBIGUOUS": "来源未确认：多个候选绑定"}.get(info.get("binding_status"), "未记录")
    dispatch = "本次动作未派发" if info.get("dispatch_state") == "NOT_ISSUED" else "动作派发：未记录"
    guidance = "；请核对上游目标生成与数据连接" if info["kind"] in {"PORT_INPUT_FAILURE", "EDGE_DATA_FAILURE"} else ""
    return (f"{title} · {info['kind']} · Run {info['run_id']} · {source_status}\n"
        f"节点 {recorded('hierarchical_id')} · 名称 {recorded('node_name')} · Source Port {recorded('source_port')} → Target Port {recorded('target_port')}\n"
        f"Edge {recorded('edge_id')} · 绑定 {recorded('binding_edge_id')} · {relation}\n"
        f"期望 {recorded('expected_type')} / 实际 {recorded('actual_type')} · 实际读取端口 {recorded('resolved_output_port')} · {dispatch}\n"
        f"原始错误：{info['reason']}{guidance}\n{info['evidence_ref']}")


def describe_debug_outcome(view: ProductRunViewModel) -> dict[str, str]:
    """Chinese presentation of existing receipts, never new failure attribution."""
    from automation_studio.action_effect_verification import terminal_receipt_truth
    receipt = {k: _thaw(v) for k, v in view.receipt_summary}
    info = project_critical_failure(view)
    effect = terminal_receipt_truth(receipt)["effect_state"]
    state = str(receipt.get("run_state") or view.lifecycle_state).lower()
    summary = {"completed": "流程已正常结束", "succeeded": "流程已正常结束",
        "cancelled": "运行已取消", "stopped": "运行已停止", "paused": "运行已暂停",
        "timed_out": "运行已超时", "timeout": "运行已超时"}.get(state,
        "运行已终止" if view.terminal else "运行正在准备或执行")
    data = {"conclusion": summary, "effect": {"VERIFIED": "实际效果已验证", "REJECTED": "实际效果未达到目标"}.get(effect, "实际效果未确认"),
        "title": "本次没有已确认的致命故障", "location": "", "reason": "", "suggestion": "", "dispatch": ""}
    if receipt.get("runner_started") is False:
        data.update(conclusion="运行未开始，配置或准入检查未通过", title="运行前检查未通过",
            reason="尚未进入蓝图执行，不能归因到运行中的节点。", suggestion="请展开技术详情，检查配置、资源与准入信息。")
        provenance = receipt.get("failure_provenance") or {}
        if provenance.get("typed_error_code") is True:
            mapping = {"CANONICAL_OCR_REGION_REQUIRED": ("OCR 缺少识别区域", "请在相关 OCR 节点配置明确、有界的区域资源。"),
                "CANONICAL_SUBBLUEPRINT_INSTANCE_REQUIRED_INPUT_UNBOUND": ("子蓝图必需输入未绑定", "请检查子蓝图实例的必需输入配置。")}
            if provenance.get("error_code") in mapping:
                data["title"], data["suggestion"] = mapping[provenance["error_code"]]
        return data
    if info["status"] == "CONFIRMED":
        data["conclusion"] = "运行因未处理故障而终止"
        port = info.get("target_port") or (info.get("source_port") if info["kind"] == "ROUTE_TERMINATED" else "")
        data["location"] = info["hierarchical_id"] + ("." + port if port else "")
        if info["kind"] in {"PORT_INPUT_FAILURE", "EDGE_DATA_FAILURE"}:
            data.update(title="目标输入缺少有效数据", reason="需要有效的目标数据，本次输入未满足契约。", suggestion="请检查上游目标生成节点及数据连接。")
            if info.get("expected_type") == "ActionTarget":
                data["title"] = {"click_target": "点击目标缺少有效输入", "move_to_target": "移动目标缺少有效输入"}.get(info.get("node_op"), "目标输入缺少有效数据")
                data["reason"] = "需要 ActionTarget，但本次未提供有效目标数据。"
            relation = {"UNCONNECTED": "目标端口没有数据连接。", "UPSTREAM_NOT_PROVIDED": "已连接的上游声明端口未提供数据；这不代表上游节点执行错误。",
                "INVALID_VALUE": "实际收到的数据不符合目标输入契约。", "AMBIGUOUS": "有多个候选来源，无法确认具体故障连线。"}.get(info.get("binding_status"), "")
            data["reason"] += relation
        elif info["kind"] == "ROUTE_TERMINATED":
            data.update(title="未成功结果缺少后续处理", reason="节点产生了未成功结果，但该输出没有合法后继路由。", suggestion="请检查该输出端口的失败或超时处理分支。")
        else:
            data.update(title="节点执行未能完成", reason="正式执行证据已确认该节点导致运行终止。", suggestion="请检查该节点配置；具体原因见技术详情。")
        data["dispatch"] = "本次动作未派发。" if info.get("dispatch_state") == "NOT_ISSUED" else "动作是否派发：未记录。"
    elif info["status"] == "UNRESOLVED":
        data.update(title="无法确认具体故障位置", reason="现有证据不足以归属到具体节点、端口或连线。", suggestion="请查看技术详情和原始运行报告。")
    elif state in {"completed", "succeeded"}:
        local_failures = [e for e in view.run_trace.entries if e.event == "node_exit"
            and _attributes(e).get("outcome", e.outcome) in {"failure", "timeout"}
            and _attributes(e).get("run_id", view.run_id) == view.run_id]
        if local_failures:
            data.update(title="节点曾未成功，流程已继续并正常结束", reason="本次有局部未成功记录，不是未处理的致命运行故障。", suggestion="可在时间线查看后续分支；流程完成不代表实际目标已达成。")
    return data


def build_same_canvas_runtime_projection(view: ProductRunViewModel) -> SameCanvasRuntimeProjection:
    object_states: dict[str, RuntimeObjectDecoration] = {}
    instance_states: dict[str, RuntimeObjectDecoration] = {}
    ordered_nodes: list[str] = []
    critical = project_critical_failure(view)
    fault_origin = critical["hierarchical_id"] if critical["status"] == "CONFIRMED" else ""
    active_id = ""

    for entry in tuple(view.run_trace.entries or ()):
        if _attributes(entry).get('run_id', view.run_id) != view.run_id:
            continue
        hierarchical_id, instance_path, source_node_id, definition_document_id = _hierarchical_identity(entry)
        if not hierarchical_id:
            continue
        state = _event_state(entry)
        detail = str(getattr(entry, "detail", "") or "")
        if state == RUNTIME_DECORATION_ACTIVE and active_id and active_id != hierarchical_id:
            prior_active = object_states.get(active_id)
            if prior_active is not None and prior_active.state == RUNTIME_DECORATION_ACTIVE:
                object_states[active_id] = RuntimeObjectDecoration(
                    hierarchical_id=prior_active.hierarchical_id,
                    state=RUNTIME_DECORATION_VISITED,
                    badge=_badge(RUNTIME_DECORATION_VISITED),
                    detail=prior_active.detail,
                    instance_path=prior_active.instance_path,
                    source_node_id=prior_active.source_node_id,
                    definition_document_id=prior_active.definition_document_id,
                    source_sequence=prior_active.source_sequence,
                )
                for prefix in _instance_prefixes(active_id, prior_active.source_node_id):
                    prior_instance = instance_states.get(prefix)
                    if prior_instance is not None and prior_instance.state == RUNTIME_DECORATION_ACTIVE:
                        instance_states[prefix] = RuntimeObjectDecoration(
                            hierarchical_id=prefix,
                            state=RUNTIME_DECORATION_VISITED,
                            badge=_badge(RUNTIME_DECORATION_VISITED),
                            detail=prior_instance.detail,
                            instance_path=prefix,
                            definition_document_id=prior_instance.definition_document_id,
                            source_sequence=prior_instance.source_sequence,
                        )
        previous = object_states.get(hierarchical_id)
        if state == RUNTIME_DECORATION_VISITED and previous is not None and previous.state in {
            RUNTIME_DECORATION_ACTIVE, RUNTIME_DECORATION_WAITING
        }:
            merged = RUNTIME_DECORATION_VISITED
        else:
            merged = _merge_state(previous.state if previous else RUNTIME_DECORATION_IDLE, state)
        object_states[hierarchical_id] = RuntimeObjectDecoration(
            hierarchical_id=hierarchical_id,
            state=merged,
            badge=_badge(merged),
            detail=detail,
            instance_path=instance_path,
            source_node_id=source_node_id,
            definition_document_id=definition_document_id,
            source_sequence=int(getattr(entry, "sequence", 0) or 0),
        )
        if not ordered_nodes or ordered_nodes[-1] != hierarchical_id:
            ordered_nodes.append(hierarchical_id)
        if state == RUNTIME_DECORATION_ACTIVE:
            active_id = hierarchical_id
        for prefix in _instance_prefixes(hierarchical_id, source_node_id):
            prior = instance_states.get(prefix)
            if prior is not None and prior.state in {
                RUNTIME_DECORATION_FAILED,
                RUNTIME_DECORATION_CANCELLED,
                RUNTIME_DECORATION_STALE,
            } and state not in {
                RUNTIME_DECORATION_FAILED,
                RUNTIME_DECORATION_CANCELLED,
                RUNTIME_DECORATION_STALE,
            }:
                merged_instance = prior.state
            else:
                merged_instance = state
            instance_states[prefix] = RuntimeObjectDecoration(
                hierarchical_id=prefix,
                state=merged_instance,
                badge=_badge(merged_instance),
                detail=detail,
                instance_path=prefix,
                source_node_id="",
                definition_document_id=definition_document_id,
                source_sequence=int(getattr(entry, "sequence", 0) or 0),
            )

    lifecycle = str(view.lifecycle_state or "").lower()
    if view.terminal and (fault_origin or (ordered_nodes and lifecycle in {"succeeded", "cancelled"})):
        terminal_id = fault_origin or ordered_nodes[-1]
        terminal_state = (
            RUNTIME_DECORATION_SUCCEEDED
            if lifecycle == "succeeded"
            else RUNTIME_DECORATION_CANCELLED
            if lifecycle == "cancelled"
            else ("port_failure" if critical["kind"] in {"PORT_INPUT_FAILURE", "EDGE_DATA_FAILURE"}
                  else "route_terminated" if critical["kind"] == "ROUTE_TERMINATED" else "fatal")
        )
        current = object_states.get(terminal_id)
        if current is None and fault_origin:
            current = RuntimeObjectDecoration(fault_origin, terminal_state, _badge(terminal_state),
                critical["reason"], critical["instance_path"], critical["node_id"], critical["definition_document_id"])
        if current is not None:
            object_states[terminal_id] = RuntimeObjectDecoration(
                hierarchical_id=current.hierarchical_id,
                state=terminal_state,
                badge=_badge(terminal_state),
                detail=str(view.terminal_reason or current.detail),
                instance_path=current.instance_path,
                source_node_id=current.source_node_id,
                definition_document_id=current.definition_document_id,
                source_sequence=current.source_sequence,
                fault_port=str(critical.get("target_port") or critical.get("source_port") or "") if fault_origin else "",
                fault_direction="input" if critical.get("target_port") else "output" if critical.get("source_port") else "",
                fault_kind=critical["kind"] if fault_origin else "",
            )
        if terminal_id and "/" in terminal_id:
            parts = terminal_id.split("/")[:-1]
            for index in range(1, len(parts) + 1):
                prefix = "/".join(parts[:index])
                current_instance = instance_states.get(prefix)
                if current_instance is not None:
                    instance_states[prefix] = RuntimeObjectDecoration(
                        hierarchical_id=prefix,
                        state=terminal_state,
                        badge=_badge(terminal_state),
                        detail=str(view.terminal_reason or current_instance.detail),
                        instance_path=prefix,
                        definition_document_id=current_instance.definition_document_id,
                        source_sequence=current_instance.source_sequence,
                    )

    edges: list[RuntimeEdgeDecoration] = []
    seen_routes: set[str] = set()
    for source, target in zip(ordered_nodes, ordered_nodes[1:]):
        target_state = object_states.get(target)
        state = target_state.state if target_state is not None else RUNTIME_DECORATION_VISITED
        if state in {"fatal", "port_failure", "route_terminated", RUNTIME_DECORATION_FAILED}:
            state = RUNTIME_DECORATION_VISITED  # Visit order does not identify a failed Edge/Port.
        exact = RuntimeEdgeDecoration(source, target, state)
        if exact.route_key not in seen_routes:
            edges.append(exact)
            seen_routes.add(exact.route_key)
        source_owner = source.split("/", 1)[0] if "/" in source else source
        target_owner = target.split("/", 1)[0] if "/" in target else target
        if source_owner != target_owner:
            aggregate = RuntimeEdgeDecoration(source_owner, target_owner, state)
            if aggregate.route_key not in seen_routes:
                edges.append(aggregate)
                seen_routes.add(aggregate.route_key)

    if critical["status"] == "CONFIRMED" and critical["kind"] == "EDGE_DATA_FAILURE":
        source = str(critical["source_node"])
        binding_provenance = critical.get("binding_provenance") or {}
        edges.append(RuntimeEdgeDecoration(source, fault_origin, "fatal",
            str(binding_provenance.get("source_edge_id") or critical["edge_id"]),
            critical["source_port"], critical["target_port"]))
    if view.terminal:
        active_id = ""
        for decorations in (object_states, instance_states):
            for key, decoration in decorations.items():
                if decoration.state == RUNTIME_DECORATION_ACTIVE:
                    decorations[key] = replace(decoration, state=RUNTIME_DECORATION_VISITED, badge=_badge(RUNTIME_DECORATION_VISITED))
    return SameCanvasRuntimeProjection(
        schema=SAME_CANVAS_RUNTIME_PROJECTION_SCHEMA,
        contract=SAME_CANVAS_RUNTIME_PROJECTION_CONTRACT,
        run_id=str(view.run_id or ""),
        lifecycle_state=str(view.lifecycle_state or ""),
        revision=int(view.revision or 0),
        terminal=bool(view.terminal),
        object_decorations=tuple(object_states[key] for key in sorted(object_states)),
        instance_decorations=tuple(instance_states[key] for key in sorted(instance_states)),
        edge_decorations=tuple(edges),
        fault_origin_hierarchical_id=fault_origin,
        active_hierarchical_id=active_id,
        result_summary=tuple(view.result_summary or ()),
        receipt_summary=tuple(view.receipt_summary or ()),
        critical_failure=tuple(critical.items()),
    )


__all__ = [
    "SAME_CANVAS_RUNTIME_PROJECTION_SCHEMA",
    "SAME_CANVAS_RUNTIME_PROJECTION_CONTRACT",
    "RuntimeObjectDecoration",
    "RuntimeEdgeDecoration",
    "SameCanvasRuntimeProjection",
    "build_same_canvas_runtime_projection",
]
