from __future__ import annotations

from pathlib import Path

CLI_OWNED_SOURCE_RELATIVE_PATHS = (
    "main.py",
    "automation_studio/cli/product_commands.py",
    "automation_studio/cli/authoring_commands.py",
    "automation_studio/cli/diagnostic_commands.py",
    "automation_studio/cli/diagnostic_reporting_commands.py",
)


def read_cli_owned_source(root: str | Path = ".") -> str:
    """Return the semantic CLI source surface, independent of file placement.

    Historical release contracts may assert that a command, flag, handler marker,
    or acknowledgement phrase remains represented by the CLI. They must not bind
    that capability fact to the root main.py file after responsibility extraction.
    """
    root_path = Path(root)
    chunks: list[str] = []
    for relative in CLI_OWNED_SOURCE_RELATIVE_PATHS:
        path = root_path / relative
        if path.is_file():
            chunks.append(f"\n# --- CLI OWNED SOURCE: {relative} ---\n")
            chunks.append(path.read_text(encoding="utf-8", errors="ignore"))
    return "".join(chunks)


def read_cli_registration_source(root: str | Path = ".") -> str:
    root_path = Path(root)
    paths = (
        "automation_studio/cli/product_commands.py",
        "automation_studio/cli/authoring_commands.py",
        "automation_studio/cli/diagnostic_commands.py",
        "automation_studio/cli/diagnostic_reporting_commands.py",
    )
    return "\n".join(
        (root_path / relative).read_text(encoding="utf-8", errors="ignore")
        for relative in paths
        if (root_path / relative).is_file()
    )


__all__ = [
    "CLI_OWNED_SOURCE_RELATIVE_PATHS",
    "read_cli_owned_source",
    "read_cli_registration_source",
]

_DIRECT_MAIN_READ_PATTERNS = (
    "Path('main.py').read_text",
    'Path("main.py").read_text',
    '(root / "main.py").read_text',
    "(root / 'main.py').read_text",
    '(ROOT / "main.py").read_text',
    "(ROOT / 'main.py').read_text",
)
_INTENTIONAL_MAIN_LOCATION_TESTS: set[str] = set()


def build_cli_source_contract_report(root: str | Path = ".") -> dict[str, object]:
    root_path = Path(root)
    direct_reads: list[str] = []
    for path in sorted((root_path / "tests").glob("test_*.py")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if any(pattern in text for pattern in _DIRECT_MAIN_READ_PATTERNS):
            direct_reads.append(path.relative_to(root_path).as_posix())
    unexpected = sorted(set(direct_reads) - _INTENTIONAL_MAIN_LOCATION_TESTS)
    missing_intentional = sorted(_INTENTIONAL_MAIN_LOCATION_TESTS - set(direct_reads))
    errors: list[str] = []
    errors.extend(f"UNEXPECTED_DIRECT_MAIN_SOURCE_CONTRACT:{item}" for item in unexpected)
    # Intentional tests may evolve away from the root file later; that is not an
    # error. The allowlist is a maximum, not a required permanent debt set.
    return {
        "schema": "cli_owned_source_contract_report_v0_1",
        "ok": not errors,
        "direct_main_source_read_count": len(direct_reads),
        "unexpected_direct_main_source_reads": unexpected,
        "intentional_direct_main_source_reads": sorted(set(direct_reads) & _INTENTIONAL_MAIN_LOCATION_TESTS),
        "allowlisted_location_tests_not_using_direct_read": missing_intentional,
        "errors": errors,
        "source_location_is_not_capability_truth": True,
    }


__all__.append("build_cli_source_contract_report")
