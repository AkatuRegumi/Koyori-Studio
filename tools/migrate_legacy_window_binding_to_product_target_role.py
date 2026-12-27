from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.window_target_blueprint_migration import (
    WindowTargetBlueprintMigrationError,
    analyze_legacy_window_binding_migration,
    migrate_legacy_window_binding_to_product_target_role,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Explicitly migrate one legacy Blueprint WindowBinding to product target_role=primary."
    )
    parser.add_argument("--source", required=True)
    parser.add_argument("--binding-resource-id", required=True)
    parser.add_argument("--target-role", default="primary", choices=("primary",))
    parser.add_argument("--output", default="")
    parser.add_argument("--in-place", action="store_true")
    parser.add_argument("--analyze-only", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    source = Path(args.source).resolve()
    project = load_blueprint_v2(source)
    try:
        plan = analyze_legacy_window_binding_migration(
            project,
            binding_resource_id=args.binding_resource_id,
            target_role=args.target_role,
        )
        print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
        if args.analyze_only:
            return 0 if plan.can_apply else 2
        if not args.in_place and not args.output:
            print("[ERROR] migration requires --output or explicit --in-place", file=sys.stderr)
            return 2
        output = source if args.in_place else Path(args.output).resolve()
        result = migrate_legacy_window_binding_to_product_target_role(
            project,
            binding_resource_id=args.binding_resource_id,
            target_role=args.target_role,
        )
        save_blueprint_v2(result.project, output)
        print(f"[OK] migrated Blueprint written to: {output}")
        return 0
    except WindowTargetBlueprintMigrationError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
