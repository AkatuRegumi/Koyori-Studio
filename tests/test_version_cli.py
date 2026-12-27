from __future__ import annotations

from automation_studio.app_version import APP_VERSION
from main import build_parser


def test_version_cli_prints_app_version(capsys) -> None:
    args = build_parser().parse_args(["version"])
    assert args.func(args) == 0
    assert capsys.readouterr().out.strip() == APP_VERSION
