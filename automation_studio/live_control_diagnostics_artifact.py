from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Mapping

LIVE_CONTROL_DIAGNOSTICS_ARTIFACT_SCHEMA = "canonical_live_control_service_diagnostics_artifact_v0_1"
_DEFAULT_OUTPUT_ROOT = Path("runs/latest/live_control_timing")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
DEFAULT_DIAGNOSTIC_MAX_FILES = 64
DEFAULT_DIAGNOSTIC_MAX_TOTAL_BYTES = 64 * 1024 * 1024
DEFAULT_DIAGNOSTIC_MAX_AGE_SECONDS = 14 * 24 * 60 * 60


def _safe_run_id(run_id: str) -> str:
    value = _SAFE_NAME_RE.sub("_", str(run_id or "").strip()).strip("._")
    return value or "unknown_run"


def build_live_control_diagnostics_payload(
    *,
    run_id: str,
    service_diagnostics: Mapping[str, Any] | None,
) -> dict[str, Any]:
    from automation_studio.run_reports import share_supervised_receipt_metadata

    diagnostics, shared_receipt_metadata = share_supervised_receipt_metadata(dict(service_diagnostics or {}))
    payload: dict[str, Any] = {
        "schema": LIVE_CONTROL_DIAGNOSTICS_ARTIFACT_SCHEMA,
        "run_id": str(run_id or ""),
        "service_diagnostic_keys": sorted(str(key) for key in diagnostics),
        "service_diagnostics": diagnostics,
    }
    if shared_receipt_metadata:
        payload["shared_supervised_receipt_metadata"] = shared_receipt_metadata
    return payload


def read_live_control_diagnostics_artifact(path: str | Path) -> dict[str, Any]:
    """Read legacy and compact service diagnostics artifacts with shared receipt fields restored."""
    from automation_studio.run_reports import expand_supervised_receipt_metadata

    with Path(path).open(encoding="utf-8") as stream:
        payload = json.load(stream)
    if "shared_supervised_receipt_metadata" in payload:
        expand_supervised_receipt_metadata(
            payload.get("service_diagnostics"),
            payload.pop("shared_supervised_receipt_metadata"),
        )
    return payload


def prune_live_control_diagnostics_artifacts(
    output_root: str | Path,
    *,
    preserve: str | Path | None = None,
    max_files: int = DEFAULT_DIAGNOSTIC_MAX_FILES,
    max_total_bytes: int = DEFAULT_DIAGNOSTIC_MAX_TOTAL_BYTES,
    max_age_seconds: int = DEFAULT_DIAGNOSTIC_MAX_AGE_SECONDS,
) -> dict[str, int]:
    root = Path(output_root)
    if not root.is_dir():
        return {"removed_count": 0, "retained_count": 0, "retained_bytes": 0}
    preserved = Path(preserve).resolve(strict=False) if preserve is not None else None
    now = time.time()
    rows: list[tuple[Path, float, int]] = []
    for candidate in root.glob("*_service_diagnostics.json"):
        try:
            stat = candidate.stat()
        except OSError:
            continue
        rows.append((candidate, float(stat.st_mtime), int(stat.st_size)))
    rows.sort(key=lambda item: (item[1], item[0].name), reverse=True)
    removed = 0

    def remove(candidate: Path) -> bool:
        nonlocal removed
        if preserved is not None and candidate.resolve(strict=False) == preserved:
            return False
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            return False
        removed += 1
        return True

    if max_age_seconds > 0:
        for candidate, modified, _size in list(rows):
            if now - modified > int(max_age_seconds):
                remove(candidate)
        rows = [item for item in rows if item[0].exists()]

    max_files_i = max(1, int(max_files))
    for candidate, _modified, _size in rows[max_files_i:]:
        remove(candidate)
    rows = [item for item in rows if item[0].exists()]

    budget = max(1024, int(max_total_bytes))
    retained_bytes = 0
    retained: list[tuple[Path, float, int]] = []
    for candidate, modified, size in rows:
        is_preserved = preserved is not None and candidate.resolve(strict=False) == preserved
        if retained and retained_bytes + size > budget and not is_preserved:
            remove(candidate)
            continue
        retained.append((candidate, modified, size))
        retained_bytes += size
    return {
        "removed_count": removed,
        "retained_count": len(retained),
        "retained_bytes": retained_bytes,
    }


def write_live_control_diagnostics_artifact(
    *,
    run_id: str,
    service_diagnostics: Mapping[str, Any] | None,
    output_root: str | Path = _DEFAULT_OUTPUT_ROOT,
    retention_max_files: int = DEFAULT_DIAGNOSTIC_MAX_FILES,
    retention_max_total_bytes: int = DEFAULT_DIAGNOSTIC_MAX_TOTAL_BYTES,
    retention_max_age_seconds: int = DEFAULT_DIAGNOSTIC_MAX_AGE_SECONDS,
) -> Path:
    """Persist one terminal canonical-run diagnostic snapshot.

    This is a terminal UI/debug artifact only.  It does not participate in the
    RuntimePlan, Runner, input admission, timing telemetry or product result.
    """

    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{_safe_run_id(run_id)}_service_diagnostics.json"
    temporary = path.with_suffix(path.suffix + ".tmp")
    payload = build_live_control_diagnostics_payload(
        run_id=run_id,
        service_diagnostics=service_diagnostics,
    )
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    prune_live_control_diagnostics_artifacts(
        root,
        preserve=path,
        max_files=retention_max_files,
        max_total_bytes=retention_max_total_bytes,
        max_age_seconds=retention_max_age_seconds,
    )
    return path
