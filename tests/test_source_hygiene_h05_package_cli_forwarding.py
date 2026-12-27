from __future__ import annotations

import ast
from pathlib import Path

import main as root_main
import automation_studio.main as package_main

from automation_studio.cli.authoring_commands import (
    cmd_compile as canonical_cmd_compile,
    cmd_validate as canonical_cmd_validate,
)
from automation_studio.cli.product_commands import cmd_run as canonical_cmd_run


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_MAIN = ROOT / "automation_studio" / "main.py"


def _choices(parser):
    sub = next(
        action
        for action in parser._actions
        if action.__class__.__name__ == "_SubParsersAction"
    )
    return sub.choices


def test_package_parser_forwards_to_exact_current_canonical_surface() -> None:
    root_parser = root_main.build_parser()
    package_parser = package_main.build_parser()

    root_choices = _choices(root_parser)
    package_choices = _choices(package_parser)
    assert len(root_choices) == len(package_choices)
    assert len(root_choices) >= 1
    assert tuple(root_choices) == tuple(package_choices)

    for name in root_choices:
        assert package_choices[name].get_default("func") is root_choices[name].get_default("func")


def test_package_core_command_imports_are_forwarders_not_second_implementations() -> None:
    assert package_main.cmd_validate is canonical_cmd_validate
    assert package_main.cmd_compile is canonical_cmd_compile
    assert package_main.cmd_run is canonical_cmd_run


def test_package_main_no_longer_owns_a_hand_authored_parser_catalog() -> None:
    source = PACKAGE_MAIN.read_text(encoding="utf-8")
    tree = ast.parse(source)
    build_parser = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "build_parser"
    )
    body_source = ast.get_source_segment(source, build_parser) or ""
    assert "build_canonical_parser" in body_source
    assert ".add_parser(" not in body_source
    assert "register_bootstrap_commands" not in body_source
    assert "register_tooling_commands" not in body_source


def test_package_main_execution_entry_forwards_to_canonical_frontdoor() -> None:
    source = PACKAGE_MAIN.read_text(encoding="utf-8")
    tree = ast.parse(source)
    main_fn = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "main"
    )
    body_source = ast.get_source_segment(source, main_fn) or ""
    assert "run_canonical_cli" in body_source
    assert "parse_args" not in body_source


def test_h05_does_not_create_direct_runner_or_second_product_execution_owner() -> None:
    source = PACKAGE_MAIN.read_text(encoding="utf-8")
    build_parser_start = source.index("def build_parser() -> argparse.ArgumentParser:")
    forwarding_tail = source[build_parser_start:]
    assert "RuntimePlanRunner(" not in forwarding_tail
    assert "run_canonical_application(" not in forwarding_tail


def test_canonical_authoring_handlers_preserve_saved_source_path_contract() -> None:
    source = Path("automation_studio/cli/authoring_commands.py").read_text(encoding="utf-8")
    assert "validate_blueprint_authoring_document(" in source
    assert "source_path=args.project" in source
    assert "compile_blueprint_authoring_preview(" in source
    assert "include_legacy_subblueprint_call_plan=include_call_plan" in source


def test_historical_package_topology_check_accepts_forwarded_canonical_owner() -> None:
    from automation_studio.readonly_runtime_topology_freshness_v4258 import (
        _qt_cli_readonly_surface_case,
    )

    report = _qt_cli_readonly_surface_case()
    assert report["ok"] is True, report
    assert report["checks"]["package_cli_topology"] is True
    assert report["checks"]["registry_run_topology"] is True
    assert report["checks"]["registry_run_handler_topology"] is True
