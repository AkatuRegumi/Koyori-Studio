from __future__ import annotations

import inspect
import json
from pathlib import Path

from tools import product_window_target_binding_wb7_real_product_validation as wb7


class _FakePopen:
    def __init__(self, pid: int = 11111) -> None:
        self.pid = pid
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.terminated = True
        self.returncode = -9


def test_spawn_host_uses_fixture_ready_handshake_not_launcher_pid(monkeypatch, tmp_path: Path) -> None:
    fake = _FakePopen(pid=11111)

    def fake_popen(args, **kwargs):
        ready_index = args.index("--ready-file") + 1
        ready_file = Path(args[ready_index])
        ready_file.write_text(
            json.dumps(
                {
                    "ok": True,
                    "kind": "A",
                    "hwnd": 22222,
                    "pid": 33333,
                    "title": wb7.A_TITLE,
                }
            ),
            encoding="utf-8",
        )
        return fake

    monkeypatch.setattr(wb7.subprocess, "Popen", fake_popen)
    host = wb7._spawn_host("A", ready_dir=tmp_path, timeout_s=1.0)

    assert host.process is fake
    assert host.process.pid == 11111
    assert host.runtime_pid == 33333
    assert host.hwnd == 22222
    assert host.title == wb7.A_TITLE


def test_fixture_host_declares_pointer_sized_defwindowproc_signature() -> None:
    source = inspect.getsource(wb7._fixture_host)
    assert "user32.DefWindowProcW.argtypes" in source
    assert "user32.DefWindowProcW.restype = ctypes.c_ssize_t" in source
    assert "user32.CreateWindowExW.restype = wintypes.HWND" in source


def test_fixture_layout_keeps_windows_apart_on_common_desktop_sizes() -> None:
    for width, height in [(1920, 1080), (2560, 1440), (1366, 768), (1280, 720)]:
        layout = wb7._fixture_window_layout(width, height)
        ax, ay, aw, ah = layout["A"]
        bx, by, bw, bh = layout["B"]
        assert aw >= 320 and ah >= 220
        assert bw >= 320 and bh >= 220
        assert ax >= 0 and ay >= 0
        assert bx >= 0 and by >= 0
        assert ax + aw <= width and ay + ah <= height
        assert bx + bw <= width and by + bh <= height
        assert (ax + aw <= bx) or (bx + bw <= ax) or (ay + ah <= by) or (by + bh <= ay)


def test_wb7_foreground_stage_explicitly_guards_mss_fixture_occlusion() -> None:
    source = inspect.getsource(wb7.run_real_validation)
    assert 'fixture_windows_non_overlapping' in source
    assert 'WB7_FIXTURE_WINDOWS_OVERLAP' in source
    assert 'mss_occlusion_semantics' in source
