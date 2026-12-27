from __future__ import annotations

import json
from typing import Any, Mapping


PRODUCT_FAILURE_PRESENTATION_CONTRACT = (
    "typed_failure_provenance_readonly_actionable_cend_projection_v0_1"
)


def render_product_failure_diagnostics(receipt: Any) -> str:
    """Render canonical product failure provenance without inventing new facts.

    This is a read-only C-end projection. Runtime/admission authority remains
    in the canonical product/application stack.
    """

    terminal_reason = str(getattr(receipt, "terminal_reason", "") or "").strip()
    fallback_error = str(getattr(receipt, "error", "") or "").strip()
    raw_provenance = getattr(receipt, "failure_provenance", {}) or {}
    provenance = dict(raw_provenance) if isinstance(raw_provenance, Mapping) else {}

    phase = str(provenance.get("phase", "") or getattr(receipt, "phase", "") or "").strip()
    error_code = str(provenance.get("error_code", "") or "").strip()
    error_type = str(provenance.get("error_type", "") or "").strip()
    detail = str(provenance.get("error_detail", "") or "").strip()

    lines = [f"[ERROR] {terminal_reason or 'canonical_product_run_failed'}"]
    if phase:
        lines.append(f"阶段：{phase}")
    if error_code:
        lines.append(f"错误代码：{error_code}")
    elif error_type:
        lines.append(f"错误类型：{error_type}")
    if detail:
        lines.append(f"原因：{detail}")

    context = provenance.get("diagnostic_context")
    if isinstance(context, Mapping) and context:
        lines.append("诊断上下文：")
        lines.append(
            json.dumps(
                dict(context),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                default=str,
            )
        )

    if fallback_error and fallback_error not in {detail, error_code}:
        lines.append(f"原始错误：{fallback_error}")
    return "\n".join(lines)


__all__ = [
    "PRODUCT_FAILURE_PRESENTATION_CONTRACT",
    "render_product_failure_diagnostics",
]
