from __future__ import annotations

from pathlib import Path

import automation_studio.resident_local_control_cli as cli
from automation_studio.resident_local_control import CONTROL_ENDPOINT_UNAVAILABLE


ROOT = Path(__file__).resolve().parents[1]


def test_master_focused_launcher_is_ascii_crlf_after_hotfix9() -> None:
    raw = (ROOT / "scripts" / "run_koyori_desktop_shell_human_demonstration_graduation_control_suite_focused_keep_open.bat").read_bytes()
    assert raw.isascii()
    assert b"\r\n" in raw
    assert raw.replace(b"\r\n", b"").find(b"\n") == -1
    assert b"test_graduation_hotfix9_launcher_and_shutdown_fallback.py" in raw


def test_stop_launcher_requests_bounded_lifecycle_fallback_without_taskkill() -> None:
    text = (ROOT / "stop_koyori_resident.bat").read_text(encoding="utf-8")
    assert "automation_studio.resident_local_control_cli" in text
    assert "shutdown --wait --wait-timeout-s 10 --fallback-lifecycle-request" in text
    assert "taskkill" not in text.lower()


def test_shutdown_cli_falls_back_only_when_endpoint_is_unavailable(monkeypatch, tmp_path, capsys) -> None:
    def unavailable(self, operation, payload=None, *, request_id=None):
        raise RuntimeError(f"{CONTROL_ENDPOINT_UNAVAILABLE}: {self.endpoint_path}")

    requested: list[Path] = []

    monkeypatch.setattr(cli.ResidentLocalControlClient, "request", unavailable)
    monkeypatch.setattr(
        cli,
        "request_resident_shutdown",
        lambda state_dir: requested.append(Path(state_dir)) or (Path(state_dir) / "koyori_resident_shutdown.request"),
    )
    monkeypatch.setattr(
        cli,
        "wait_for_resident_stopped",
        lambda state_dir, *, timeout_s, poll_interval_s: {"process_state": cli.PROCESS_STOPPED, "process_id": 1234},
    )

    rc = cli.main([
        "--state-dir",
        str(tmp_path),
        "shutdown",
        "--wait",
        "--wait-timeout-s",
        "10",
        "--fallback-lifecycle-request",
    ])
    assert rc == 0
    assert requested == [tmp_path.resolve()]
    captured = capsys.readouterr()
    assert "lifecycle fallback" in captured.out.lower()
    assert "endpoint unavailable" in captured.err.lower()


def test_shutdown_cli_does_not_mask_real_control_rejection(monkeypatch, tmp_path, capsys) -> None:
    def rejected(self, operation, payload=None, *, request_id=None):
        raise RuntimeError("CONTROL_REJECTED: deliberate")

    monkeypatch.setattr(cli.ResidentLocalControlClient, "request", rejected)
    monkeypatch.setattr(
        cli,
        "request_resident_shutdown",
        lambda state_dir: (_ for _ in ()).throw(AssertionError("fallback must not run")),
    )

    rc = cli.main([
        "--state-dir",
        str(tmp_path),
        "shutdown",
        "--wait",
        "--fallback-lifecycle-request",
    ])
    assert rc == 3
    captured = capsys.readouterr()
    assert "CONTROL_REJECTED" in captured.err
