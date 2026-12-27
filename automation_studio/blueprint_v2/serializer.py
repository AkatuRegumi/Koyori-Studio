from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from .models import BlueprintV2Project
from .migrations import (
    normalize_multitemplate_priority_to_binding_options,
    normalize_v41585_strict_port_ui_params,
)


def load_blueprint_v2(path: str | Path) -> BlueprintV2Project:
    p = Path(path)
    if not p.exists() and isinstance(path, str) and "\\" in path:
        alt = Path(path.replace("\\", "/"))
        if alt.exists():
            p = alt
    with p.open("r", encoding="utf-8") as f:
        data: Dict[str, Any] = json.load(f)
    return parse_blueprint_v2(data)


def parse_blueprint_v2(data: Dict[str, Any]) -> BlueprintV2Project:
    project = BlueprintV2Project.from_dict(data)
    normalize_multitemplate_priority_to_binding_options(project)
    normalize_v41585_strict_port_ui_params(project)
    return project


def save_blueprint_v2(project: BlueprintV2Project, path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        json.dump(project.to_dict(), f, ensure_ascii=False, indent=2)
        f.write("\n")
