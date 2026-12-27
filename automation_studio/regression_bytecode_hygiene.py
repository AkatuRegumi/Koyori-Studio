"""Targeted bytecode hygiene for release-identity imports before regression."""
from __future__ import annotations

import argparse
from pathlib import Path


def remove_app_version_bytecode(root: Path) -> list[Path]:
    package = root / "automation_studio"
    removed: list[Path] = []
    if not package.exists():
        return removed
    for path in package.rglob("app_version*.pyc"):
        if path.is_file():
            path.unlink(missing_ok=True)
            removed.append(path)
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remove stale app_version bytecode before regression.")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    removed = remove_app_version_bytecode(Path(args.root))
    print(f"[INFO] removed app_version bytecode files: {len(removed)}")
    for path in removed:
        print(f"  {path.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
