from __future__ import annotations

from pathlib import Path

from automation_studio.product_window_target_binding import (
    ProductWindowTargetAuthority,
    STATUS_BOUND_RESOLVED,
)
from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository

ROOT = Path(__file__).resolve().parents[1]


def _untitled(hwnd: int = 701, *, pid: int = 7701) -> WindowInfo:
    return WindowInfo(
        hwnd=hwnd,
        title="",
        rect=RectInfo(20, 20, 700, 520),
        client_rect=RectInfo(28, 52, 692, 512),
        class_name="ExampleUntitledProductWindow",
        dpi=96,
        process_id=pid,
        process_executable=r"C:\\Apps\\example-host.exe",
    )


class _MutableWindowService:
    def __init__(self, windows: list[WindowInfo]) -> None:
        self.windows = list(windows)

    def list_windows(self, *, exclude_hwnds=None, include_noise: bool = False) -> list[WindowInfo]:
        del include_noise
        excluded = {int(value) for value in (exclude_hwnds or [])}
        return [item for item in self.windows if int(item.hwnd) not in excluded]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return next((item for item in self.windows if int(item.hwnd) == int(hwnd)), None)


def test_include_noise_candidate_semantics_keep_visible_untitled_windows_without_weakening_normal_list(monkeypatch) -> None:
    service = WindowService()
    target = _untitled()

    # The normal app list remains conservative: titleless surfaces are hidden.
    assert service._enumerated_window_candidate_allowed(target.hwnd, target, include_noise=False) is False

    # Explicit troubleshooting/product selection must retain the same visible,
    # usable top-level target even though it has no title.
    assert service._enumerated_window_candidate_allowed(target.hwnd, target, include_noise=True) is True

    titled = WindowInfo(**{**target.__dict__, "title": "Normal App"})
    monkeypatch.setattr(service, "_is_bindable_window_win32", lambda hwnd, info: hwnd == titled.hwnd and info is titled)
    assert service._enumerated_window_candidate_allowed(titled.hwnd, titled, include_noise=False) is True


def test_product_authority_can_bind_and_reresolve_explicitly_selected_untitled_window(tmp_path: Path) -> None:
    target = _untitled()
    service = _MutableWindowService([target])
    authority = ProductWindowTargetAuthority(
        window_service=service,  # type: ignore[arg-type]
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"),
        now_ms=lambda: 42_000,
    )

    first = authority.bind_selected_hwnd(target.hwnd, display_name="Untitled Product Target")
    assert first.status == STATUS_BOUND_RESOLVED
    assert first.runtime_lease["runtime_hwnd"] == target.hwnd
    assert first.active_profile["title_identity"] == {"mode": "any", "value": "", "aliases": []}
    assert first.active_profile["application_identity"]["window_class"] == target.class_name
    assert first.active_profile["application_identity"]["process_executable"].endswith("example-host.exe")

    # Re-resolution is driven by the durable class/executable identity, never by
    # whichever window happens to be foreground.
    again = authority.resolve_active(reason="titleless_selection_regression")
    assert again.status == STATUS_BOUND_RESOLVED
    assert again.runtime_lease["runtime_hwnd"] == target.hwnd
    assert again.active_profile_id == first.active_profile_id


def test_product_target_surfaces_expose_titleless_troubleshooting_and_recent_foreground_selection_without_new_authority() -> None:
    window_source = (ROOT / "automation_studio" / "services" / "window_service.py").read_text(encoding="utf-8")
    assert "self._enumerated_window_candidate_allowed(" in window_source
    assert "if title_length <= 0:" not in window_source
    assert "visible untitled top-level windows" in window_source

    shell_source = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    assert "controller.foreground_context(refresh=True)" in shell_source
    assert "selected = choose_product_window(" in shell_source
    assert "recent_hwnd=recent_hwnd" in shell_source
    assert "controller.bind_window_target_selected(" in shell_source
    assert "ProductWindowTargetAuthority(" not in shell_source
    assert "ResolvedRuntimeWindowLease" not in shell_source

    main_source = (ROOT / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    assert "include_noise=True" in main_source
    assert "全部窗口 / 排障模式" in main_source
