from __future__ import annotations

import argparse
from typing import Mapping, Any

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.cli.command_registry import register_bootstrap_commands


def build_canonical_parser(
    *,
    tooling_handler_namespace: Mapping[str, Any] | None = None,
) -> argparse.ArgumentParser:
    """Build the current CLI parser from the canonical command catalogs.

    Argument definitions and handler ownership remain in the registry/catalog
    modules.  Compatibility entrypoints call this helper instead of carrying a
    second hand-authored parser body.
    """

    parser = argparse.ArgumentParser(
        description=f"{APP_NAME} {APP_VERSION} clean modular core"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_bootstrap_commands(sub)
    return parser


def run_canonical_cli(argv: list[str] | None = None) -> int:
    parser = build_canonical_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


__all__ = ["build_canonical_parser", "run_canonical_cli"]
