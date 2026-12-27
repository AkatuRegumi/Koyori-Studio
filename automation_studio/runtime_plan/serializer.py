from __future__ import annotations

import json
from pathlib import Path

from .models import RuntimePlan


def save_runtime_plan(plan: RuntimePlan, path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        json.dump(plan.to_dict(), f, ensure_ascii=False, indent=2)
        f.write("\n")
