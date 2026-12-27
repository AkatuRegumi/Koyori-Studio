from __future__ import annotations

import argparse

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.cli.command_registry import register_bootstrap_commands


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_VERSION} clean modular core")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_bootstrap_commands(sub)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
