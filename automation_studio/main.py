from __future__ import annotations

import argparse

from automation_studio import APP_NAME, APP_VERSION


def _install_package_cli_compatibility_forwarders() -> None:
    """Expose registry-owned CLI command handlers via automation_studio.main."""
    import importlib

    from automation_studio.cli.command_registry import bootstrap_command_specs

    for spec in bootstrap_command_specs():
        module = importlib.import_module(spec.owner_module)
        handler = getattr(module, spec.handler_name, None)
        if callable(handler):
            globals()[spec.handler_name] = handler


_install_package_cli_compatibility_forwarders()


def build_parser() -> argparse.ArgumentParser:
    """Forward parser construction to the canonical CommandRegistry frontdoor."""
    from automation_studio.cli.frontdoor import build_canonical_parser

    return build_canonical_parser()


def main() -> int:
    from automation_studio.cli.frontdoor import run_canonical_cli

    return run_canonical_cli()


if __name__ == "__main__":
    raise SystemExit(main())
