from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from automation_studio.strategy_memory_repository import (
    DurableStrategyRepository,
    default_strategy_memory_repository_path,
    migrate_strategy_memory_repository,
    resolve_strategy_memory_repository_location,
    strategy_memory_repository_path_from_root,
)

STRATEGY_MEMORY_REPOSITORY_TOOL_SCHEMA = "strategy_memory_repository_tool_v0_1"
STRATEGY_MEMORY_REPOSITORY_TOOL_CONTRACT = (
    "offline_status_and_copy_verify_relocation_maintenance_boundary_v0_1"
)


def _status(path: Path | None) -> dict:
    if path is None:
        location = resolve_strategy_memory_repository_location()
        repository = DurableStrategyRepository(location.path, location=location)
    else:
        repository = DurableStrategyRepository(path)
    loaded = repository.load()
    return {
        "schema": STRATEGY_MEMORY_REPOSITORY_TOOL_SCHEMA,
        "contract": STRATEGY_MEMORY_REPOSITORY_TOOL_CONTRACT,
        "operation": "status",
        "ok": bool(loaded.ok),
        "found": bool(loaded.found),
        "blocked": bool(loaded.blocked),
        "path": str(repository.path),
        "revision": int(loaded.state.get("revision", 0) or 0)
        if loaded.ok and loaded.found
        else 0,
        "state_hash": str(loaded.state.get("state_hash", "") or "")
        if loaded.ok and loaded.found
        else "",
        "error_code": str(loaded.error_code or ""),
        "detail": str(loaded.detail or ""),
        "location": repository.location_diagnostics(),
        "application_stopped_required_for_migration": True,
        "candidate_hot_path_disk_reads": False,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m automation_studio.strategy_memory_repository_tool"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status")
    status.add_argument("--path", default="")

    migrate = sub.add_parser("migrate")
    migrate.add_argument("--source", default="")
    target = migrate.add_mutually_exclusive_group(required=True)
    target.add_argument("--destination-root", default="")
    target.add_argument("--destination-path", default="")
    migrate.add_argument("--remove-source", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.command == "status":
        path = Path(args.path).expanduser() if str(args.path or "").strip() else None
        payload = _status(path)
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if payload["ok"] else 2

    source = (
        Path(args.source).expanduser().resolve(strict=False)
        if str(args.source or "").strip()
        else default_strategy_memory_repository_path()
    )
    if str(args.destination_root or "").strip():
        destination = strategy_memory_repository_path_from_root(args.destination_root)
        destination_mode = "application_data_root"
        destination_root = str(Path(args.destination_root).expanduser().resolve(strict=False))
    else:
        destination = Path(args.destination_path).expanduser().resolve(strict=False)
        destination_mode = "exact_path"
        destination_root = str(destination.parent)
    result = migrate_strategy_memory_repository(
        source,
        destination,
        remove_source=bool(args.remove_source),
    )
    payload = result.to_dict()
    payload.update(
        {
            "destination_mode": destination_mode,
            "destination_root": destination_root,
            "recommended_activation": (
                "set AUTOMATION_STUDIO_DATA_ROOT to destination_root"
                if destination_mode == "application_data_root"
                else "set AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH to destination_path"
            ),
        }
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "STRATEGY_MEMORY_REPOSITORY_TOOL_SCHEMA",
    "STRATEGY_MEMORY_REPOSITORY_TOOL_CONTRACT",
    "build_parser",
    "main",
]
