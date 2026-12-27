from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

SPATIAL_DISPLAY_PREFERENCES_CONTRACT = (
    "reduced_motion_bounded_runtime_animation_and_coalesced_spatial_repaint_v0_1"
)


@dataclass(frozen=True)
class SpatialDisplayPreferences:
    reduced_motion: bool = False
    runtime_animation_interval_ms: int = 220
    overlay_coalesce_ms: int = 80
    status_coalesce_ms: int = 80
    hud_refresh_coalesce_ms: int = 60
    max_animated_runtime_paths: int = 8
    max_materialized_projects: int = 40
    max_materialized_modules: int = 120
    max_editing_relations: int = 120
    max_runtime_paths: int = 80
    max_aggregate_items: int = 4
    culling_margin_ratio: float = 0.35
    materialization_coalesce_ms: int = 48

    def normalized(self) -> "SpatialDisplayPreferences":
        return replace(
            self,
            runtime_animation_interval_ms=max(120, min(1000, int(self.runtime_animation_interval_ms))),
            overlay_coalesce_ms=max(16, min(500, int(self.overlay_coalesce_ms))),
            status_coalesce_ms=max(16, min(500, int(self.status_coalesce_ms))),
            hud_refresh_coalesce_ms=max(16, min(500, int(self.hud_refresh_coalesce_ms))),
            max_animated_runtime_paths=max(0, min(32, int(self.max_animated_runtime_paths))),
            max_materialized_projects=max(
                8, min(160, int(self.max_materialized_projects))
            ),
            max_materialized_modules=max(
                24, min(600, int(self.max_materialized_modules))
            ),
            max_editing_relations=max(
                16, min(600, int(self.max_editing_relations))
            ),
            max_runtime_paths=max(16, min(400, int(self.max_runtime_paths))),
            max_aggregate_items=max(0, min(8, int(self.max_aggregate_items))),
            culling_margin_ratio=max(
                0.0, min(2.0, float(self.culling_margin_ratio))
            ),
            materialization_coalesce_ms=max(
                16, min(500, int(self.materialization_coalesce_ms))
            ),
        )


class SpatialDisplayPreferenceStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (Path.cwd() / "config" / "spatial_display_preferences.json")

    def load(self) -> SpatialDisplayPreferences:
        if not self.path.exists():
            return SpatialDisplayPreferences()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                allowed = {
                    key: payload[key]
                    for key in asdict(SpatialDisplayPreferences())
                    if key in payload
                }
                return SpatialDisplayPreferences(**allowed).normalized()
        except Exception:
            pass
        return SpatialDisplayPreferences()

    def save(self, preferences: SpatialDisplayPreferences) -> None:
        preferences = preferences.normalized()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(asdict(preferences), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


__all__ = [
    "SPATIAL_DISPLAY_PREFERENCES_CONTRACT",
    "SpatialDisplayPreferences",
    "SpatialDisplayPreferenceStore",
]
