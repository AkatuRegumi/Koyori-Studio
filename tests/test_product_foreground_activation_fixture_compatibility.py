from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path

from tools import product_foreground_activation_real_validation as fg

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "product_foreground_activation_fixture_compatibility",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def test_fixture_does_not_require_optional_hcursor_wintypes_alias() -> None:
    # Some supported CPython/Windows builds expose HANDLE/HICON but not HCURSOR.
    # The self-owned validation fixture must depend only on the pointer ABI, not
    # on that optional convenience alias being present.
    assert ctypes.sizeof(fg._WIN_HCURSOR) == ctypes.sizeof(wintypes.HANDLE)
    assert ctypes.sizeof(fg._WIN_HICON) == ctypes.sizeof(wintypes.HANDLE)
    source = Path("tools/product_foreground_activation_real_validation.py").read_text(encoding="utf-8")
    assert "wintypes.HCURSOR" not in source


def test_fixture_uses_pointer_width_safe_hwnd_signatures() -> None:
    source = Path("tools/product_foreground_activation_real_validation.py").read_text(encoding="utf-8")
    required = (
        "user32.DefWindowProcW.argtypes",
        "user32.CreateWindowExW.restype = wintypes.HWND",
        "user32.ShowWindow.argtypes = [wintypes.HWND",
        "user32.BringWindowToTop.argtypes = [wintypes.HWND]",
        "user32.SetForegroundWindow.argtypes = [wintypes.HWND]",
        "user32.GetForegroundWindow.restype = wintypes.HWND",
        "user32.PostMessageW.argtypes = [wintypes.HWND",
    )
    for marker in required:
        assert marker in source


def test_real_validator_runs_fixture_compatibility_gate_before_launch() -> None:
    text = Path("scripts/run_product_foreground_activation_real_validation_keep_open.bat").read_text(
        encoding="utf-8"
    )
    gate = "test_product_foreground_activation_fixture_compatibility.py"
    launcher = "tools\\product_foreground_activation_real_validation.py"
    assert gate in text
    assert launcher in text
    assert text.index(gate) < text.index(launcher)
