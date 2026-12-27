from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict

from automation_studio.runtime_plan.models import RuntimePlan


@dataclass
class LegacyPipelineAdapterResult:
    ok: bool
    pipeline_project: Dict[str, Any] | None = None
    error: str = ""


def compile_runtime_plan_to_legacy_pipeline(plan: RuntimePlan) -> LegacyPipelineAdapterResult:
    """Placeholder boundary for future legacy backend bridge.

    V4.9.0 clean package intentionally does not include the old PipelineRunner or
    old PipelineProject model. This function exists only to mark the adapter seam
    and to prevent legacy compatibility code from leaking into Blueprint v2.
    """

    return LegacyPipelineAdapterResult(
        ok=False,
        pipeline_project=None,
        error="Legacy adapter is intentionally not implemented in V4.9.0 clean core.",
    )
