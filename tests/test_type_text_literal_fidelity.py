from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.services import input_service as input_service_module
from automation_studio.services.input_service import InputRequest, InputService, _utf16_code_units

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "type_text_literal_fidelity",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _LiteralPyAutoGui:
    def __init__(self) -> None:
        self.PAUSE = 0.1
        self.FAILSAFE = False
        self.fail_safe_checks = 0
        self.write_calls: list[tuple[str, float]] = []

    def failSafeCheck(self) -> None:  # noqa: N802 - mirrors PyAutoGUI public API
        self.fail_safe_checks += 1

    def write(self, text: str, *, interval: float = 0.0) -> None:
        self.write_calls.append((str(text), float(interval)))


def _decode_utf16_units(units: list[int]) -> str:
    raw = b"".join(int(unit).to_bytes(2, "little") for unit in units)
    return raw.decode("utf-16-le", errors="surrogatepass")


@pytest.mark.parametrize(
    "text",
    [
        "abc",
        "ABC",
        "AbCdEf",
        "KOYORI_PHASE12D_OK",
        "aA_zZ-09",
        "Hello_World!",
        "A+B:C?",
        "混合Text_日本語🙂",
    ],
)
def test_utf16_literal_encoding_preserves_exact_case_punctuation_and_unicode(text: str) -> None:
    units: list[int] = []
    for character in text:
        units.extend(_utf16_code_units(character))
    assert _decode_utf16_units(units) == text


@pytest.mark.parametrize("backend_id", ["foreground_pyautogui", "bound_foreground_pyautogui"])
def test_windows_type_text_uses_exact_unicode_packets_instead_of_layout_sensitive_write(
    monkeypatch: pytest.MonkeyPatch,
    backend_id: str,
) -> None:
    text = "KOYORI_PHASE12D_OK Aa_Zz! 日本語🙂"
    fake = _LiteralPyAutoGui()
    emitted: list[int] = []

    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(input_service_module.sys, "platform", "win32")
    monkeypatch.setattr(
        input_service_module,
        "_send_windows_unicode_units",
        lambda units: emitted.extend(int(unit) for unit in units) or len(units) * 2,
    )

    service = InputService()
    backend = service._backends[backend_id]
    if backend_id == "bound_foreground_pyautogui":
        monkeypatch.setattr(backend, "_activate_window", lambda _hwnd, _metadata: (True, ""))

    result = service.execute(
        InputRequest(
            action="type_text",
            backend=backend_id,
            hwnd=424242 if backend_id == "bound_foreground_pyautogui" else None,
            metadata={
                "text": text,
                "interval_ms": 0,
                "require_foreground_activation": backend_id == "bound_foreground_pyautogui",
                "output_transport_settings": {"post_action_pause_ms": 0},
            },
        )
    )

    assert result.ok is True
    assert _decode_utf16_units(emitted) == text
    assert fake.write_calls == []
    assert fake.FAILSAFE is True
    assert fake.fail_safe_checks == len(text)
    assert fake.PAUSE == 0.1

    dispatch = result.metadata["literal_text_dispatch"]
    assert dispatch["contract"] == "type_text_exact_literal_fidelity_v0_1"
    assert dispatch["mode"] == "windows_unicode_sendinput"
    assert dispatch["exact_literal_requested"] is True
    assert dispatch["caps_lock_agnostic"] is True
    assert dispatch["keyboard_layout_agnostic"] is True
    assert dispatch["pyautogui_write_bypassed"] is True
    assert dispatch["characters_emitted"] == len(text)
    assert dispatch["utf16_code_units_emitted"] == len(emitted)
    assert dispatch["completed"] is True


def test_windows_type_text_fails_closed_if_unicode_sendinput_is_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _LiteralPyAutoGui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(input_service_module.sys, "platform", "win32")

    def fail_unicode(_units: list[int]) -> int:
        raise OSError(5, "simulated partial SendInput")

    monkeypatch.setattr(input_service_module, "_send_windows_unicode_units", fail_unicode)
    result = InputService().execute(
        InputRequest(
            action="type_text",
            backend="foreground_pyautogui",
            metadata={
                "text": "ABC",
                "interval_ms": 0,
                "output_transport_settings": {"post_action_pause_ms": 0},
            },
        )
    )

    assert result.ok is False
    assert "simulated partial SendInput" in result.error
    assert result.metadata["literal_text_dispatch"]["completed"] is False
    assert result.metadata["literal_text_dispatch"]["characters_emitted"] == 0
    assert fake.write_calls == []


def test_non_windows_type_text_retains_existing_pyautogui_compat_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _LiteralPyAutoGui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(input_service_module.sys, "platform", "linux")

    result = InputService().execute(
        InputRequest(
            action="type_text",
            backend="foreground_pyautogui",
            metadata={
                "text": "AbC_123!",
                "interval_ms": 5,
                "output_transport_settings": {"post_action_pause_ms": 0},
            },
        )
    )

    assert result.ok is True
    assert fake.write_calls == [("AbC_123!", 0.005)]
    dispatch = result.metadata["literal_text_dispatch"]
    assert dispatch["mode"] == "pyautogui_write_compat"
    assert dispatch["pyautogui_write_bypassed"] is False
    assert dispatch["characters_emitted"] == len("AbC_123!")
    assert dispatch["completed"] is True
