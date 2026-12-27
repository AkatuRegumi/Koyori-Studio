from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.product_window_target_binding import (
    ProductWindowTargetAuthority,
    STATUS_BOUND_RESOLVED,
    STATUS_UNBOUND,
)
from automation_studio.resident_local_control import (
    CONTROL_WINDOW_TARGET_BIND_PROFILE,
    CONTROL_WINDOW_TARGET_BIND_SELECTED,
    CONTROL_WINDOW_TARGET_PROFILES,
    CONTROL_WINDOW_TARGET_RERESOLVE,
    CONTROL_WINDOW_TARGET_SNAPSHOT,
    CONTROL_WINDOW_TARGET_UNBIND,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    ResidentLocalControlServer,
)
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository

ROOT = Path(__file__).resolve().parents[1]


class _MutableWindowService:
    def __init__(self, windows: list[WindowInfo]) -> None:
        self.windows = list(windows)

    def list_windows(self, *, exclude_hwnds=None, include_noise: bool = False) -> list[WindowInfo]:
        del include_noise
        excluded = {int(value) for value in (exclude_hwnds or [])}
        return [item for item in self.windows if int(item.hwnd) not in excluded]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return next((item for item in self.windows if int(item.hwnd) == int(hwnd)), None)


class _FakeHost:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.snapshot_payload = {
            "status": STATUS_UNBOUND,
            "active_profile_id": "",
            "binding_generation": 0,
            "window_generation": 0,
            "reason": "no active product window target",
            "last_rebind_reason": "",
            "active_profile": {},
            "runtime_lease": {},
        }

    def window_target_snapshot(self) -> dict[str, Any]:
        self.calls.append(("snapshot", {}))
        return dict(self.snapshot_payload)

    def window_target_profiles(self) -> list[dict[str, Any]]:
        self.calls.append(("profiles", {}))
        return [{"profile_id": "window.target:a", "display_name": "App A"}]

    def bind_window_target_hwnd(self, hwnd: int, *, profile_id: str = "", display_name: str = "") -> dict[str, Any]:
        self.calls.append(("bind_selected", {"hwnd": hwnd, "profile_id": profile_id, "display_name": display_name}))
        return {"status": STATUS_BOUND_RESOLVED, "active_profile_id": profile_id or "window.target:auto", "runtime_lease": {"runtime_hwnd": hwnd}}

    def bind_window_target_profile(self, profile_id: str) -> dict[str, Any]:
        self.calls.append(("bind_profile", profile_id))
        return {"status": STATUS_BOUND_RESOLVED, "active_profile_id": profile_id}

    def reresolve_window_target(self, *, reason: str = "explicit_reresolve") -> dict[str, Any]:
        self.calls.append(("reresolve", reason))
        return {"status": STATUS_BOUND_RESOLVED, "last_rebind_reason": reason}

    def unbind_window_target(self, *, reason: str = "explicit_unbind") -> dict[str, Any]:
        self.calls.append(("unbind", reason))
        return {"status": STATUS_UNBOUND, "last_rebind_reason": reason}


class _FakeClient:
    calls: list[tuple[str, dict[str, Any]]] = []

    def __init__(self, *_args, **_kwargs) -> None:
        self.timeout_s = 0.35

    def request(self, operation: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        data = dict(payload or {})
        self.calls.append((operation, data))
        result: dict[str, Any] = {"operation": operation, "payload": data}
        if operation == CONTROL_WINDOW_TARGET_PROFILES:
            result = {"count": 1, "profiles": [{"profile_id": "window.target:a"}]}
        return {"ok": True, "result": result}


def _window(hwnd: int = 501, *, pid: int = 5501) -> WindowInfo:
    return WindowInfo(
        hwnd=hwnd,
        title="WB5 App A",
        rect=RectInfo(20, 30, 660, 510),
        client_rect=RectInfo(28, 61, 652, 502),
        class_name="WB5AppWindow",
        dpi=144,
        process_id=pid,
        process_executable=r"C:\Apps\WB5App.exe",
    )


def test_wb5_explicit_hwnd_selection_creates_durable_profile_without_persisting_runtime_identity(tmp_path: Path) -> None:
    target = _window()
    service = _MutableWindowService([target])
    path = tmp_path / "profiles.json"
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(path),
        now_ms=lambda: 30_000,
    )

    first = authority.bind_selected_hwnd(target.hwnd)
    assert first.status == STATUS_BOUND_RESOLVED
    assert first.runtime_lease["runtime_hwnd"] == target.hwnd
    profile_id = first.active_profile_id
    assert profile_id.startswith("window.target:")

    persisted = json.loads(path.read_text(encoding="utf-8"))
    text = json.dumps(persisted, sort_keys=True).lower()
    for forbidden in ("hwnd", "pid", "process_id", "client_rect", "window_rect", "dpi", "binding_generation", "window_generation"):
        assert forbidden not in text

    # Re-selecting an equivalent current instance produces the same durable profile id,
    # while the runtime lease is allowed to move to a new HWND/PID.
    replacement = _window(777, pid=5777)
    service.windows = [replacement]
    second = authority.bind_selected_hwnd(replacement.hwnd)
    assert second.status == STATUS_BOUND_RESOLVED
    assert second.active_profile_id == profile_id
    assert second.runtime_lease["runtime_hwnd"] == 777
    assert second.window_generation > first.window_generation


def test_wb5_local_control_exposes_typed_window_target_client_operations_only(tmp_path: Path) -> None:
    required = {
        CONTROL_WINDOW_TARGET_SNAPSHOT,
        CONTROL_WINDOW_TARGET_PROFILES,
        CONTROL_WINDOW_TARGET_BIND_SELECTED,
        CONTROL_WINDOW_TARGET_BIND_PROFILE,
        CONTROL_WINDOW_TARGET_RERESOLVE,
        CONTROL_WINDOW_TARGET_UNBIND,
    }
    assert required.issubset(RESIDENT_LOCAL_CONTROL_OPERATIONS)

    host = _FakeHost()
    server = ResidentLocalControlServer(
        host,  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
    )

    assert server._dispatch(CONTROL_WINDOW_TARGET_SNAPSHOT, {})["status"] == STATUS_UNBOUND
    assert server._dispatch(CONTROL_WINDOW_TARGET_PROFILES, {})["count"] == 1
    bound = server._dispatch(
        CONTROL_WINDOW_TARGET_BIND_SELECTED,
        {"hwnd": 501, "profile_id": "", "display_name": "App A"},
    )
    assert bound["runtime_lease"]["runtime_hwnd"] == 501
    assert server._dispatch(CONTROL_WINDOW_TARGET_BIND_PROFILE, {"profile_id": "window.target:a"})["active_profile_id"] == "window.target:a"
    assert server._dispatch(CONTROL_WINDOW_TARGET_RERESOLVE, {})["status"] == STATUS_BOUND_RESOLVED
    assert server._dispatch(CONTROL_WINDOW_TARGET_UNBIND, {})["status"] == STATUS_UNBOUND

    assert host.calls == [
        ("snapshot", {}),
        ("profiles", {}),
        ("bind_selected", {"hwnd": 501, "profile_id": "", "display_name": "App A"}),
        ("bind_profile", "window.target:a"),
        ("reresolve", "explicit_ui_reresolve"),
        ("unbind", "explicit_ui_unbind"),
    ]

    with pytest.raises(ValueError):
        server._dispatch(CONTROL_WINDOW_TARGET_BIND_SELECTED, {"hwnd": 501, "runtime_pid": 99})


def test_wb5_desktop_shell_controller_is_a_typed_client_not_window_authority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import automation_studio.koyori_desktop_shell_controller as module

    _FakeClient.calls = []
    monkeypatch.setattr(module, "ResidentLocalControlClient", _FakeClient)
    controller = KoyoriDesktopShellController(project_root=ROOT, state_dir=tmp_path)

    controller.window_target_status()
    assert controller.window_target_profiles() == [{"profile_id": "window.target:a"}]
    controller.bind_window_target_selected(hwnd=501, display_name="App A")
    controller.bind_window_target_profile("window.target:a")
    controller.reresolve_window_target()
    controller.unbind_window_target()

    assert [item[0] for item in _FakeClient.calls] == [
        CONTROL_WINDOW_TARGET_SNAPSHOT,
        CONTROL_WINDOW_TARGET_PROFILES,
        CONTROL_WINDOW_TARGET_BIND_SELECTED,
        CONTROL_WINDOW_TARGET_BIND_PROFILE,
        CONTROL_WINDOW_TARGET_RERESOLVE,
        CONTROL_WINDOW_TARGET_UNBIND,
    ]
    assert _FakeClient.calls[2][1] == {"hwnd": 501, "profile_id": "", "display_name": "App A"}

    source = (ROOT / "automation_studio" / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
    assert "ProductWindowTargetAuthority(" not in source
    assert "WindowTargetProfileRepository(" not in source
    assert "RuntimePlan(" not in source


def test_wb5_detachable_shell_projects_required_product_target_status_and_actions_without_owning_a_lease() -> None:
    path = ROOT / "automation_studio" / "koyori_desktop_shell.py"
    source = path.read_text(encoding="utf-8")
    for visible in (
        "Product Window Target · 产品级窗口绑定",
        "绑定目标窗口…",
        "解除绑定",
        "重新解析窗口",
        "查看窗口状态详情",
        "Runtime HWND",
        "Generations",
        "Last Rebind",
    ):
        assert visible in source
    for controller_call in (
        "controller.window_target_status()",
        "controller.bind_window_target_selected(",
        "controller.unbind_window_target()",
        "controller.reresolve_window_target()",
    ):
        assert controller_call in source

    tree = ast.parse(source)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert "automation_studio.product_window_target_binding" not in imported
    assert "automation_studio.window_target_profile_repository" not in imported
    assert "ResolvedRuntimeWindowLease" not in source
    assert "ProductWindowTargetAuthority(" not in source


def test_wb5_legacy_mainwindow_bind_window_surface_is_migrated_to_resident_client_with_preview_mirror_only() -> None:
    source = (ROOT / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    # The historical preview cache may remain for compatibility, but the visible
    # Bind Window action now mutates only through authenticated Resident control.
    assert "self.bound_window: WindowInfo | None" in source
    assert "self.window_target_product_client = KoyoriDesktopShellController(" in source
    assert "self.window_target_product_client.bind_window_target_selected(" in source
    assert "self.window_target_product_client.unbind_window_target()" in source
    assert "self.window_target_product_client.reresolve_window_target()" in source
    assert "self.window_target_product_client.window_target_status()" in source
    assert "Legacy preview mirror only" in source
    assert "未创建 Qt fallback binding" in source
    assert "ProductWindowTargetAuthority(" not in source
    assert "WindowTargetProfileRepository(" not in source
    assert "ResolvedRuntimeWindowLease" not in source
