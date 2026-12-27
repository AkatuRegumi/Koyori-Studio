from __future__ import annotations

from pathlib import Path


def test_local_torture_bat_exposes_profiles_seed_and_safe_qt_modes() -> None:
    root = Path(__file__).resolve().parents[1]
    bat = (root / "scripts" / "local_torture_test.bat").read_text(encoding="utf-8", errors="replace")
    wrapper = (root / "scripts" / "local_torture_test_keep_open.bat").read_text(encoding="utf-8", errors="replace")

    for marker in ("quick", "full", "soak", "ui", "runtime", "fault", "smoke"):
        assert marker in bat
    assert "--require-qt" in bat
    assert "--no-qt" in bat
    assert "--seed" in bat
    assert "--check --print" in bat
    assert "runs\\latest\\torture" in bat
    assert "local_torture_test.bat" in wrapper
    assert "pause >nul" in wrapper
    assert "chcp 65001" in bat.lower()
    assert "chcp 65001" in wrapper.lower()
    assert 'set "PYTHONUTF8=1"' in bat
    assert 'set "PYTHONIOENCODING=utf-8"' in bat


def test_every_non_ascii_root_batch_switches_to_utf8_before_unicode_text() -> None:
    root = Path(__file__).resolve().parents[1]
    for path in sorted(root.glob("*.bat")):
        raw = path.read_bytes()
        first_non_ascii = next((index for index, value in enumerate(raw) if value >= 0x80), None)
        if first_non_ascii is None:
            continue
        prefix = raw[:first_non_ascii].decode("ascii", errors="strict").lower()
        assert "chcp 65001" in prefix, f"{path.name} prints Unicode before switching cmd.exe to UTF-8"
        raw.decode("utf-8", errors="strict")
