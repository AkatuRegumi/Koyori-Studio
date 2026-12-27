"""Process lifetime matches SDK cached WinRT interfaces; no OS capture."""
import ctypes
from types import SimpleNamespace

import pytest

from automation_studio import wgc_window_capture as wgc

REGRESSION_META = {"tiers": ("focused",), "area": "capture", "serial": True,
    "parallel_safe": False, "writes": (), "source_chain": True}


@pytest.mark.parametrize("hresult", [0, -2147467259])
def test_mta_reference_owned_once_until_process_shutdown(monkeypatch, hresult):
    acquired, released, exits = [], [], []

    def increment(pointer):
        acquired.append(True)
        if hresult >= 0:
            ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0] = 12345
        return hresult

    def decrement(cookie):
        released.append(cookie.value)
        return 0

    api = SimpleNamespace(CoIncrementMTAUsage=increment, CoDecrementMTAUsage=decrement)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: api, raising=False)
    monkeypatch.setattr(wgc, "_process_mta_cookie", None)
    monkeypatch.setattr(wgc, "_process_mta_api", None)
    monkeypatch.setattr(wgc.atexit, "register", exits.append)
    if hresult < 0:
        with pytest.raises(RuntimeError, match="WGC_PROCESS_MTA_INIT_FAILED: HRESULT=0x80004005"):
            wgc._retain_process_mta()
        assert not exits and wgc._process_mta_cookie is None
    else:
        wgc._retain_process_mta()
        wgc._retain_process_mta()
        assert acquired == [True] and not released
        assert exits == [wgc._release_process_mta]
        exits[0]()
        wgc._release_process_mta()
        assert released == [12345] and wgc._process_mta_cookie is None
    assert acquired == [True]


def test_sdk_loader_retains_mta_before_any_capture(monkeypatch):
    calls = []
    monkeypatch.setattr(wgc, "_retain_process_mta", lambda: calls.append("retain"))
    module = SimpleNamespace(WindowsCapture=object())
    monkeypatch.setitem(__import__('sys').modules, "windows_capture", module)
    assert wgc.WgcWindowCaptureProvider._load_module() is module
    assert calls == ["retain"]
