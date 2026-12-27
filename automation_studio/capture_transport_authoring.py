from __future__ import annotations

"""Read-only authoring projection for explicit CaptureTransport resources.

The runtime provider registry remains the technical capability truth.  This
module adds only human-facing labels and compatibility descriptions for the
normal Saved Blueprint resource editor.  It never opens a capture session,
selects a provider automatically, or introduces fallback semantics.
"""

from dataclasses import asdict, dataclass
from typing import Any

from automation_studio.io_transport_resources import CaptureProviderRegistry


CAPTURE_TRANSPORT_AUTHORING_SCHEMA = "capture_transport_authoring_catalog_v0_1"
CAPTURE_TRANSPORT_AUTHORING_CONTRACT = (
    "explicit_capturetransport_authoring_projection_host_registry_truth_"
    "manual_provider_selection_no_auto_select_no_fallback_no_capture_authority_v0_1"
)

_PROVIDER_LABELS = {
    "native_wgc_gpu_surface": "WGC GPU 窗口捕获（低拷贝 / 游戏窗口优先）",
    "wgc_window": "WGC 窗口捕获（兼容 CPU 帧路径）",
    "mss_window_client": "MSS 窗口客户区（可见桌面调试 / fallback 路线）",
    "native_dxgi_gpu_surface": "DXGI GPU 桌面捕获（整个输出 / 全屏场景）",
    "mss_virtual_desktop": "MSS 虚拟桌面（CPU 调试 / fallback 路线）",
}

_PROVIDER_NOTES = {
    "native_wgc_gpu_surface": (
        "面向 window_client；使用现有 Native WGC GPU Surface Host。"
        "适合已绑定 Product Window Target 的游戏窗口；不做整帧 CPU readback。"
    ),
    "wgc_window": (
        "面向 window_client；使用现有 WGC Window Provider。"
        "保持显式窗口捕获，不会自动回退到 MSS。"
    ),
    "mss_window_client": (
        "面向 window_client；按窗口客户区几何从桌面抓取。"
        "窗口被遮挡时有可见性风险，主要用于兼容与调试。"
    ),
    "native_dxgi_gpu_surface": (
        "面向 virtual_desktop；使用现有 Native DXGI Output Duplication GPU Surface Host。"
        "它抓整个显示输出，不等同于绑定窗口捕获。"
    ),
    "mss_virtual_desktop": (
        "面向 virtual_desktop；CPU 桌面截图路径。"
        "它不会因为 Product Window Target 已绑定而自动切换为窗口捕获。"
    ),
}

_PROVIDER_ORDER = (
    "native_wgc_gpu_surface",
    "wgc_window",
    "mss_window_client",
    "native_dxgi_gpu_surface",
    "mss_virtual_desktop",
)


@dataclass(frozen=True)
class CaptureTransportProviderAuthoringDescriptor:
    provider_id: str
    label: str
    note: str
    source_kinds: tuple[str, ...]
    coordinate_spaces: tuple[str, ...]
    requires_window: bool

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["source_kinds"] = list(self.source_kinds)
        payload["coordinate_spaces"] = list(self.coordinate_spaces)
        return payload


class CaptureTransportAuthoringCatalog:
    """Human-facing projection of the existing host capture provider registry."""

    def __init__(self, registry: CaptureProviderRegistry | None = None) -> None:
        self.registry = registry or CaptureProviderRegistry.default()
        available = {
            str(item.get("provider_id", "") or ""): dict(item)
            for item in self.registry.available()
        }
        descriptors: dict[str, CaptureTransportProviderAuthoringDescriptor] = {}
        for provider_id, raw in available.items():
            descriptors[provider_id] = CaptureTransportProviderAuthoringDescriptor(
                provider_id=provider_id,
                label=_PROVIDER_LABELS.get(provider_id, provider_id),
                note=_PROVIDER_NOTES.get(provider_id, "当前 Host 已注册此 Capture Provider。"),
                source_kinds=tuple(str(item) for item in raw.get("source_kinds", []) or []),
                coordinate_spaces=tuple(str(item) for item in raw.get("coordinate_spaces", []) or []),
                requires_window=bool(raw.get("requires_window", False)),
            )
        self._providers = descriptors

    def provider_ids(self) -> tuple[str, ...]:
        ordered = [item for item in _PROVIDER_ORDER if item in self._providers]
        ordered.extend(sorted(set(self._providers) - set(ordered)))
        return tuple(ordered)

    def provider(self, provider_id: str) -> CaptureTransportProviderAuthoringDescriptor | None:
        return self._providers.get(str(provider_id or "").strip())

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": CAPTURE_TRANSPORT_AUTHORING_SCHEMA,
            "contract": CAPTURE_TRANSPORT_AUTHORING_CONTRACT,
            "providers": [
                self._providers[item].to_dict()
                for item in self.provider_ids()
            ],
            "boundaries": {
                "host_registry_is_capability_truth": True,
                "manual_provider_selection_required": True,
                "automatic_provider_selection": False,
                "silent_fallback": False,
                "capture_session_opened": False,
                "runner_authority": False,
                "runtime_plan_authority": False,
            },
        }


__all__ = [
    "CAPTURE_TRANSPORT_AUTHORING_CONTRACT",
    "CAPTURE_TRANSPORT_AUTHORING_SCHEMA",
    "CaptureTransportAuthoringCatalog",
    "CaptureTransportProviderAuthoringDescriptor",
]
