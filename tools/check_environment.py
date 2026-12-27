from __future__ import annotations

from automation_studio.services.environment_check import run_environment_check


def main() -> int:
    result = run_environment_check()
    print(result.to_text())
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
