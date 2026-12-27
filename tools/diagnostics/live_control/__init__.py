"""Opt-in external live-control diagnostics."""

from .canonical_runtime_event_projection_collector import (
    CanonicalRuntimeEventProjectionCollector,
)
from .capture_stage_diagnostics_collector import CaptureStageDiagnosticsCollector

__all__ = [
    "CanonicalRuntimeEventProjectionCollector",
    "CaptureStageDiagnosticsCollector",
]
