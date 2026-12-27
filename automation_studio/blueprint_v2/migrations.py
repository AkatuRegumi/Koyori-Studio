from __future__ import annotations

from .models import BlueprintV2Project


def normalize_v41585_strict_port_ui_params(project: BlueprintV2Project) -> int:
    """Clean known V4.15.8.3/8.4 UI-generated stale params.

    This does not relax strict PortSpec validation.  It only removes a known
    invalid UI residue: target_mode written onto pure ActionTarget consumers
    input.click_target / input.move_to_target.  Those nodes already consume
    data/action_target through their target input and do not declare target_mode.
    """
    removed = 0
    for node in list(getattr(project, "nodes", []) or []):
        if str(getattr(node, "spec", "")) in {"input.click_target", "input.move_to_target"}:
            params = getattr(node, "params", {}) or {}
            if "target_mode" in params:
                params.pop("target_mode", None)
                removed += 1
    return removed


def normalize_multitemplate_priority_to_binding_options(project: BlueprintV2Project) -> int:
    """Migrate historical template-reference priority into consuming bindings.

    Older resource.template_image reference nodes carried one contextual
    ``priority`` param.  The product contract now owns MultiTemplate candidate
    ordering on each templates edge/binding instead.  Preserve old behavior by
    copying the historical value only onto outgoing templates bindings that do
    not already have an explicit binding priority, then remove the stale node
    param so current strict NodeSpec validation has one authority.
    """

    changed = 0
    edges = list(getattr(project, "edges", []) or [])
    for node in list(getattr(project, "nodes", []) or []):
        if str(getattr(node, "spec", "") or "") != "resource.template_image":
            continue
        params = getattr(node, "params", {}) or {}
        if "priority" not in params:
            continue
        raw_priority = params.pop("priority", 0)
        changed += 1
        try:
            priority = int(round(float(raw_priority)))
        except (TypeError, ValueError):
            priority = 0
        for edge in edges:
            if not bool(getattr(edge, "enabled", True)):
                continue
            if str(getattr(edge, "src_node", "") or "") != str(getattr(node, "id", "") or ""):
                continue
            if str(getattr(edge, "src_port", "") or "") != "template":
                continue
            if str(getattr(edge, "dst_port", "") or "") != "templates":
                continue
            if str(getattr(edge, "kind", "") or "") not in {"resource", "data"}:
                continue
            options = dict(getattr(edge, "binding_options", {}) or {})
            if "priority" in options:
                continue
            options["priority"] = priority
            edge.binding_options = options
            changed += 1
    return changed
