from __future__ import annotations

from dataclasses import dataclass, field
import struct
import zlib
from types import SimpleNamespace
from typing import Any, Callable, Mapping

from automation_studio.io_transport_resources import (
    CaptureProviderRegistry,
    CaptureTransportResource,
)
from automation_studio.mss_window_capture import MSS_PROVIDER_ID
from automation_studio.wgc_window_capture import WGC_PROVIDER_ID

from automation_studio.runtime_adapters import OCRBackendRegistry, OCRImageFrame
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import (
    ScreenMssHeadlessCaptureProvider,
)
from automation_studio.runtime_plan.models import RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.ocr_runtime import (
    OCRBackendRequest,
    OCRBackendResult,
    OCRExecutor,
    OCR_RUNTIME_OP,
    build_ocr_backend_request,
)


CANONICAL_OCR_PRODUCT_SCHEMA = "canonical_ocr_product_v0_2"
CANONICAL_OCR_PRODUCT_CONTRACT = (
    "bounded_explicit_region_real_host_backend_headless_capture_product_window_target_"
    "no_qt_no_mock_no_persistent_task_unique_runner_v0_2"
)
CANONICAL_OCR_BACKEND_UNAVAILABLE = "CANONICAL_OCR_BACKEND_UNAVAILABLE"
CANONICAL_OCR_CAPTURE_UNAVAILABLE = "CANONICAL_OCR_CAPTURE_UNAVAILABLE"
CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED = "CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED"
CANONICAL_OCR_REGION_REQUIRED = "CANONICAL_OCR_REGION_REQUIRED"
CANONICAL_OCR_REGION_INVALID = "CANONICAL_OCR_REGION_INVALID"
CANONICAL_OCR_FRAME_ENCODING_FAILED = "CANONICAL_OCR_FRAME_ENCODING_FAILED"
CANONICAL_OCR_WINDOW_TARGET_REQUIRED = "CANONICAL_OCR_WINDOW_TARGET_REQUIRED"

_SCREEN_CAPTURE_ALIASES = frozenset(
    {
        "",
        "screen",
        "screen_qt",
        "screen_mss",
        "screen_mss_headless",
        "virtual_desktop",
        "mss_virtual_desktop",
    }
)
_WINDOW_CAPTURE_ALIASES = frozenset(
    {
        "window",
        "window_client",
        "wgc_window",
        "mss_window_client",
        "bound_mss",
        "bound_printwindow",
        "bound_auto",
        "bound_auto_fast",
    }
)
_MSS_WINDOW_CAPTURE_ALIASES = frozenset({"mss_window_client", "bound_mss"})


class CanonicalOCRProductAdmissionError(ValueError):
    def __init__(
        self,
        code: str,
        detail: str,
        *,
        node_id: str = "",
        backend_id: str = "",
    ) -> None:
        self.code = str(code or "CANONICAL_OCR_PRODUCT_ADMISSION_FAILED")
        self.detail = str(detail or "")
        self.node_id = str(node_id or "")
        self.backend_id = str(backend_id or "")
        suffix = []
        if self.node_id:
            suffix.append(f"node={self.node_id}")
        if self.backend_id:
            suffix.append(f"backend={self.backend_id}")
        suffix_text = f" ({', '.join(suffix)})" if suffix else ""
        super().__init__(f"{self.code}: {self.detail}{suffix_text}")


@dataclass
class CanonicalOCRProductRuntime:
    executor: OCRExecutor
    node_ids: tuple[str, ...]
    requested_backends: tuple[str, ...]
    capture_provider_id: str
    backend_manifest: dict[str, Any] = field(default_factory=dict)
    host_executor_injected: bool = False
    capture_count: int = 0
    backend_call_count: int = 0
    backend_failure_count: int = 0
    coordinate_space: str = "screen"
    window_target_authority_consumed: bool = False
    window_target_profile_id: str = ""
    owned_capture_providers: tuple[Any, ...] = field(default_factory=tuple, repr=False)
    closed: bool = False
    close_errors: list[str] = field(default_factory=list)

    def close(self, reason: str = "canonical_ocr_product_close") -> None:
        if self.closed:
            return
        self.closed = True
        seen: set[int] = set()
        for provider in self.owned_capture_providers:
            if provider is None or id(provider) in seen:
                continue
            seen.add(id(provider))
            close = getattr(provider, "close", None)
            if not callable(close):
                continue
            try:
                try:
                    close(reason)
                except TypeError:
                    close()
            except Exception as exc:
                self.close_errors.append(f"{type(exc).__name__}: {exc}")
        if self.close_errors:
            raise RuntimeError(
                "CANONICAL_OCR_CAPTURE_CLOSE_FAILED:" + "|".join(self.close_errors)
            )

    def summary(self) -> dict[str, Any]:
        return {
            "schema": CANONICAL_OCR_PRODUCT_SCHEMA,
            "contract": CANONICAL_OCR_PRODUCT_CONTRACT,
            "materialized": True,
            "node_ids": list(self.node_ids),
            "node_count": len(self.node_ids),
            "requested_backends": list(self.requested_backends),
            "capture_provider_id": self.capture_provider_id,
            "backend_manifest": dict(self.backend_manifest or {}),
            "host_executor_injected": bool(self.host_executor_injected),
            "capture_count": int(self.capture_count),
            "backend_call_count": int(self.backend_call_count),
            "backend_failure_count": int(self.backend_failure_count),
            "coordinate_space": self.coordinate_space,
            "window_target_authority_consumed": bool(
                self.window_target_authority_consumed
            ),
            "window_target_profile_id": self.window_target_profile_id,
            "owned_capture_provider_count": len(self.owned_capture_providers),
            "closed": bool(self.closed),
            "close_errors": list(self.close_errors),
            "bounded_explicit_region_required": True,
            "real_backend_required": True,
            "mock_fallback": False,
            "qt_capture_service": False,
            "qpixmap": False,
            "persistent_task": False,
            "real_input": False,
            "runner_authority": False,
            "second_runner": False,
        }


def _enabled_ocr_nodes(plan: RuntimePlan) -> tuple[RuntimeNode, ...]:
    return tuple(
        node
        for node in list(getattr(plan, "nodes", []) or [])
        if bool(getattr(node, "enabled", True))
        and str(getattr(node, "op", "") or "") == OCR_RUNTIME_OP
    )


def _normalize_coordinate_space(value: Any) -> str:
    space = str(value or "screen").strip().lower()
    return "window_client" if space == "window" else space


def _capture_source_alias(request: OCRBackendRequest) -> str:
    source = dict(request.capture_source or {})
    # Formal CaptureSource uses source_kind.  Historical passive resource nodes
    # use source/source_type/provider_id.  Prefer the formal semantic field.
    for key in ("source_kind", "source", "source_type", "provider_id"):
        value = str(source.get(key, "") or "").strip().lower()
        if value:
            return value
    return "screen"


def _region_spec(
    request: OCRBackendRequest,
    *,
    node_id: str,
) -> tuple[int, int, int, int, str]:
    region = dict(request.region or {})
    if not region:
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_REGION_REQUIRED,
            "OCR live product requires one explicit bounded region resource",
            node_id=node_id,
            backend_id=request.backend_id,
        )
    try:
        x = int(region.get("x", region.get("left", 0)) or 0)
        y = int(region.get("y", region.get("top", 0)) or 0)
        width = int(region.get("width", 0) or 0)
        height = int(region.get("height", 0) or 0)
    except Exception as exc:
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_REGION_INVALID,
            f"OCR region is not numeric: {type(exc).__name__}: {exc}",
            node_id=node_id,
            backend_id=request.backend_id,
        ) from exc
    if width <= 0 or height <= 0:
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_REGION_INVALID,
            f"OCR region must be positive, got x={x} y={y} width={width} height={height}",
            node_id=node_id,
            backend_id=request.backend_id,
        )
    coordinate_space = _normalize_coordinate_space(
        region.get("coordinate_space", "screen")
    )
    if coordinate_space not in {"screen", "window_client"}:
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED,
            (
                "canonical OCR supports bounded screen or window_client regions; "
                f"coordinate_space={coordinate_space!r}"
            ),
            node_id=node_id,
            backend_id=request.backend_id,
        )
    return x, y, width, height, coordinate_space


def _capture_mode(
    request: OCRBackendRequest,
    *,
    node_id: str,
    display_source: Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    _x, _y, _w, _h, space = _region_spec(request, node_id=node_id)
    alias = _capture_source_alias(request)
    if space == "screen":
        if (alias == "display" and display_source
                and request.capture_source.get("monitor_index") == display_source.get("monitor_index")):
            return "screen", alias
        if alias not in _SCREEN_CAPTURE_ALIASES:
            raise CanonicalOCRProductAdmissionError(
                CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED,
                (
                    "screen OCR region requires a screen/virtual_desktop capture source; "
                    f"capture_source={alias!r}"
                ),
                node_id=node_id,
                backend_id=request.backend_id,
            )
        return "screen", alias
    if alias not in _WINDOW_CAPTURE_ALIASES:
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED,
            (
                "window_client OCR region requires a window capture source; "
                f"capture_source={alias!r}. Use source='window_client' or a "
                "window provider alias."
            ),
            node_id=node_id,
            backend_id=request.backend_id,
        )
    return "window_client", alias


def _window_provider_id_for_alias(alias: str) -> str:
    return MSS_PROVIDER_ID if alias in _MSS_WINDOW_CAPTURE_ALIASES else WGC_PROVIDER_ID


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    body = kind + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(
        ">I", zlib.crc32(body) & 0xFFFFFFFF
    )


def _frame_to_rgb_rows(frame: FrameSnapshot) -> tuple[bytes, int, int]:
    width = int(frame.width or 0)
    height = int(frame.height or 0)
    if width <= 0 or height <= 0:
        raise ValueError("frame dimensions must be positive")

    fmt = str(frame.pixel_format or "").strip().lower()
    channels = {
        "bgra": 4,
        "bgra8": 4,
        "bgra32": 4,
        "rgba": 4,
        "rgba8": 4,
        "rgba32": 4,
        "bgr": 3,
        "bgr8": 3,
        "bgr24": 3,
        "rgb": 3,
        "rgb8": 3,
        "rgb24": 3,
        "gray": 1,
        "gray8": 1,
    }.get(fmt)
    if channels is None:
        raise ValueError(f"unsupported frame pixel_format={frame.pixel_format!r}")

    minimum_stride = width * channels
    stride = int(frame.bytes_per_line or minimum_stride)
    if stride < minimum_stride:
        raise ValueError(
            f"frame stride too small: stride={stride} required={minimum_stride}"
        )
    data = bytes(frame.data or b"")
    required = stride * height
    if len(data) < required:
        raise ValueError(
            f"frame payload too small: size={len(data)} required={required}"
        )

    encoded = bytearray()
    for row_index in range(height):
        row = data[row_index * stride : row_index * stride + minimum_stride]
        encoded.append(0)  # PNG filter: None
        if fmt in {"rgb", "rgb8", "rgb24"}:
            encoded.extend(row)
            continue
        if fmt in {"bgr", "bgr8", "bgr24"}:
            for offset in range(0, len(row), 3):
                b, g, r = row[offset : offset + 3]
                encoded.extend((r, g, b))
            continue
        if fmt in {"bgra", "bgra8", "bgra32"}:
            for offset in range(0, len(row), 4):
                b, g, r, _a = row[offset : offset + 4]
                encoded.extend((r, g, b))
            continue
        if fmt in {"rgba", "rgba8", "rgba32"}:
            for offset in range(0, len(row), 4):
                r, g, b, _a = row[offset : offset + 4]
                encoded.extend((r, g, b))
            continue
        # gray8
        for value in row:
            encoded.extend((value, value, value))
    return bytes(encoded), width, height


def frame_snapshot_to_png_bytes(frame: FrameSnapshot) -> bytes:
    """Encode a pure FrameSnapshot as RGB PNG without Qt/Pillow/OpenCV."""

    rows, width, height = _frame_to_rgb_rows(frame)
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        signature
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(rows))
        + _png_chunk(b"IEND", b"")
    )


def _provider_available(provider: Any) -> bool:
    probe = getattr(provider, "is_available", None)
    if callable(probe):
        try:
            return bool(probe())
        except Exception:
            return False
    return callable(getattr(provider, "capture_frame", None))


def _unwrap_capture_frame(value: Any) -> FrameSnapshot:
    if isinstance(value, FrameSnapshot):
        return value
    frame = getattr(value, "frame", None)
    ok = bool(getattr(value, "ok", frame is not None))
    captured = bool(getattr(value, "captured", frame is not None))
    synthetic_fallback = bool(getattr(value, "synthetic_fallback", False))
    if (
        not ok
        or not captured
        or synthetic_fallback
        or not isinstance(frame, FrameSnapshot)
    ):
        error = str(
            getattr(value, "error", "")
            or getattr(value, "warning", "")
            or "real bounded capture unavailable"
        )
        raise RuntimeError(error)
    return frame


def _capture_screen_region(
    provider: Any,
    *,
    region: tuple[int, int, int, int],
    frame_id: int,
) -> FrameSnapshot:
    """Capture one screen ROI, adapting only the provider call shape.

    Historical screen MSS providers accept the ROI directly.  A shared canonical
    provider may own its ROI and reject overrides; in that case the same provider
    is called without an override and the immutable frame is cropped below.
    This is not provider fallback and never creates a second producer.
    """

    try:
        value = provider.capture_frame(region=region, frame_id=frame_id)
    except ValueError:
        value = provider.capture_frame(region=None, frame_id=frame_id)
    frame = _unwrap_capture_frame(value)
    target = (*region, "screen")
    frame_region = tuple(frame.region or ())
    if (
        _normalize_coordinate_space(frame.coordinate_space) == "screen"
        and len(frame_region) >= 4
        and tuple(int(item) for item in frame_region[:4]) == tuple(region)
        and int(frame.width) == int(region[2])
        and int(frame.height) == int(region[3])
    ):
        return frame
    return _crop_frame_to_region(frame, target)


def _pixel_channels(pixel_format: str) -> int:
    fmt = str(pixel_format or "").strip().lower()
    channels = {
        "rgb": 3,
        "rgb8": 3,
        "rgb24": 3,
        "bgr": 3,
        "bgr8": 3,
        "bgr24": 3,
        "rgba": 4,
        "rgba8": 4,
        "rgba32": 4,
        "bgra": 4,
        "bgra8": 4,
        "bgra32": 4,
        "gray": 1,
        "gray8": 1,
    }.get(fmt)
    if channels is None:
        raise ValueError(f"unsupported frame pixel_format={pixel_format!r}")
    return channels


def _crop_frame_to_region(
    frame: FrameSnapshot,
    target: tuple[int, int, int, int, str],
) -> FrameSnapshot:
    x, y, width, height, target_space = target
    frame_space = _normalize_coordinate_space(frame.coordinate_space)
    if frame_space != target_space:
        raise ValueError(
            f"capture coordinate space mismatch: frame={frame_space!r} target={target_space!r}"
        )
    if frame.gpu_surface is not None and not bytes(frame.data or b""):
        raise ValueError(
            "OCR requires a CPU-readable frame; GPU-only capture needs an approved ROI readback path"
        )

    channels = _pixel_channels(frame.pixel_format)
    source_width = int(frame.width or 0)
    source_height = int(frame.height or 0)
    if source_width <= 0 or source_height <= 0:
        raise ValueError("capture frame dimensions must be positive")
    stride = int(frame.bytes_per_line or source_width * channels)
    payload = bytes(frame.data or b"")
    if len(payload) < stride * source_height:
        raise ValueError("capture frame payload is smaller than its declared stride")

    frame_region = tuple(frame.region or (0, 0, source_width, source_height))
    origin_x = int(frame_region[0]) if len(frame_region) >= 2 else 0
    origin_y = int(frame_region[1]) if len(frame_region) >= 2 else 0
    local_x = int(x) - origin_x
    local_y = int(y) - origin_y
    if (
        local_x < 0
        or local_y < 0
        or width <= 0
        or height <= 0
        or local_x + width > source_width
        or local_y + height > source_height
    ):
        raise ValueError(
            "OCR region lies outside authoritative capture frame: "
            f"region=({x},{y},{width},{height}) "
            f"frame_region=({origin_x},{origin_y},{source_width},{source_height})"
        )

    row_bytes = width * channels
    cropped = bytearray(row_bytes * height)
    dst = 0
    for row in range(local_y, local_y + height):
        start = row * stride + local_x * channels
        end = start + row_bytes
        cropped[dst : dst + row_bytes] = payload[start:end]
        dst += row_bytes

    metadata = dict(frame.metadata or {})
    metadata.update(
        {
            "canonical_ocr_bounded_crop": [x, y, width, height],
            "canonical_ocr_source_frame_region": [
                origin_x,
                origin_y,
                source_width,
                source_height,
            ],
            "canonical_ocr_crop_copy": True,
        }
    )
    return FrameSnapshot(
        width=width,
        height=height,
        pixel_format=frame.pixel_format,
        data=bytes(cropped),
        bytes_per_line=row_bytes,
        frame_id=int(frame.frame_id),
        timestamp=str(frame.timestamp or ""),
        source=str(frame.source or ""),
        provider_id=str(frame.provider_id or ""),
        coordinate_space=target_space,
        region=(x, y, width, height),
        metadata=metadata,
        captured_at_monotonic=float(frame.captured_at_monotonic or 0.0),
    )


def crop_frame_snapshot_to_region(
    frame: FrameSnapshot,
    *,
    region: tuple[int, int, int, int],
    coordinate_space: str,
) -> FrameSnapshot:
    """Return one bounded crop from an already-owned canonical frame.

    BC3 uses this adapter from UnifiedPerception so OCR can consume the exact
    FrameBus frame without recapturing pixels or creating another producer.
    The crop remains a pure immutable copy and carries no capture authority.
    """

    x, y, width, height = (int(value) for value in region)
    return _crop_frame_to_region(
        frame,
        (x, y, width, height, _normalize_coordinate_space(coordinate_space)),
    )


def _capture_window_region(
    provider: Any,
    *,
    region: tuple[int, int, int, int],
    frame_id: int,
) -> FrameSnapshot:
    frame = _unwrap_capture_frame(
        provider.capture_frame(region=None, frame_id=frame_id)
    )
    return _crop_frame_to_region(frame, (*region, "window_client"))


def _resolve_window_target(
    *,
    target_role: str,
    lease_provider: Callable[[str], Any] | None,
    lease_validator: Callable[[Any], Any] | None,
) -> tuple[Any, Any]:
    if not callable(lease_provider):
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_WINDOW_TARGET_REQUIRED,
            "window_client OCR requires Product Window Target lease authority",
        )
    lease = lease_provider(str(target_role or "primary"))
    if lease is None:
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_WINDOW_TARGET_REQUIRED,
            "Product Window Target did not return a runtime lease",
        )
    if callable(lease_validator):
        window = lease_validator(lease)
    else:
        projector = getattr(lease, "to_window_info", None)
        window = projector() if callable(projector) else None
    if window is None or not int(getattr(window, "hwnd", 0) or 0):
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_WINDOW_TARGET_REQUIRED,
            "Product Window Target lease could not be projected to a live WindowInfo",
        )
    return lease, window


def _create_window_capture_provider(
    *,
    provider_id: str,
    target_role: str,
    capture_provider_registry: CaptureProviderRegistry | None,
    window_service: Any | None,
    windows_capture_module: Any | None,
    mss_provider: Any | None,
    window_target_lease_provider: Callable[[str], Any] | None,
    window_target_lease_validator: Callable[[Any], Any] | None,
) -> tuple[Any, Any]:
    lease, window = _resolve_window_target(
        target_role=target_role,
        lease_provider=window_target_lease_provider,
        lease_validator=window_target_lease_validator,
    )
    registry = capture_provider_registry or CaptureProviderRegistry.default()
    transport = CaptureTransportResource(
        transport_id=f"canonical_ocr:{provider_id}:{target_role}",
        provider_id=provider_id,
        enabled=True,
        allow_real_capture=True,
        fallback_policy="none",
        settings={},
        resource_revision="runtime-v0_2",
        binding_source="canonical_ocr_window_client",
    )
    binding = SimpleNamespace(
        window_title=str(getattr(window, "title", "") or ""),
        window_hwnd=int(getattr(window, "hwnd", 0) or 0),
    )
    perception = {
        "capture_backend": {
            "provider_id": provider_id,
            "enabled": True,
            "allow_real_capture": True,
            "allow_fallback": False,
        },
        "coordinate_space": "window_client",
    }
    provider = registry.create(
        transport,
        perception=perception,
        binding=binding,
        source_kind="window_client",
        coordinate_space="window_client",
        window_service=window_service,
        windows_capture_module=windows_capture_module,
        mss_provider=mss_provider,
    )
    return provider, lease


def materialize_canonical_ocr_product(
    plan: RuntimePlan,
    *,
    existing_executor: OCRExecutor | None = None,
    backend_registry: OCRBackendRegistry | None = None,
    capture_provider: Any | None = None,
    capture_provider_registry: CaptureProviderRegistry | None = None,
    window_service: Any | None = None,
    windows_capture_module: Any | None = None,
    mss_provider: Any | None = None,
    window_target_lease_provider: Callable[[str], Any] | None = None,
    window_target_lease_validator: Callable[[Any], Any] | None = None,
    active_target_client: Callable[[], dict[str, Any]] | None = None,
) -> CanonicalOCRProductRuntime | None:
    """Materialize one bounded live OCR executor for the canonical product host.

    Screen and window-client regions share the same OCR service and unique Runner.
    Window-client capture consumes Product Window Target authority and a host-owned,
    Qt-free capture provider. No Blueprint/game-specific branch is introduced.
    """

    nodes = _enabled_ocr_nodes(plan)
    if not nodes:
        return None

    if existing_executor is not None:
        return CanonicalOCRProductRuntime(
            executor=existing_executor,
            node_ids=tuple(str(node.id) for node in nodes),
            requested_backends=tuple(
                str(build_ocr_backend_request(node, plan).backend_id or "auto")
                for node in nodes
            ),
            capture_provider_id="host_injected",
            backend_manifest={},
            host_executor_injected=True,
        )

    registry = backend_registry or OCRBackendRegistry()
    requests: list[tuple[RuntimeNode, OCRBackendRequest, str, str]] = []
    requested_backends: list[str] = []
    modes: set[str] = set()
    compiled_source = getattr(capture_provider, "compiled_source", {})
    display_source = compiled_source if compiled_source.get("source_kind") == "display" else None
    for node in nodes:
        request = build_ocr_backend_request(node, plan)
        if request.params.get("active_target_client"):
            if active_target_client is None or capture_provider is None:
                raise CanonicalOCRProductAdmissionError(
                    CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED,
                    "active target OCR requires a shared DISPLAY or DESKTOP CaptureSource and target consumption",
                    node_id=str(node.id),
                )
            mode, alias = "screen", "active_target_client"
        else:
            mode, alias = _capture_mode(request, node_id=str(node.id), display_source=display_source)
        adapter, status = registry.resolve(request.backend_id)
        if adapter is None or not bool(status.available):
            raise CanonicalOCRProductAdmissionError(
                CANONICAL_OCR_BACKEND_UNAVAILABLE,
                str(status.detail or "requested OCR backend is unavailable"),
                node_id=str(node.id),
                backend_id=str(request.backend_id or status.backend_id or "auto"),
            )
        requests.append((node, request, mode, alias))
        requested_backends.append(str(request.backend_id or "auto"))
        modes.add(mode)

    if len(modes) != 1:
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED,
            (
                "one canonical OCR runtime must consume one authoritative capture "
                f"coordinate space per run; requested={sorted(modes)!r}"
            ),
        )
    mode = next(iter(modes))

    owned: tuple[Any, ...] = ()
    window_lease = None
    target_role = "primary"
    if capture_provider is not None:
        provider = capture_provider
    elif mode == "screen" and mss_provider is not None:
        provider = mss_provider
    elif mode == "screen":
        provider = ScreenMssHeadlessCaptureProvider()
        owned = (provider,)
    else:
        window_aliases = {alias for _node, _request, _mode, alias in requests}
        provider_ids = {_window_provider_id_for_alias(alias) for alias in window_aliases}
        if len(provider_ids) != 1:
            raise CanonicalOCRProductAdmissionError(
                CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED,
                (
                    "window OCR nodes request conflicting capture providers: "
                    f"{sorted(provider_ids)!r}"
                ),
            )
        roles = {
            str(request.capture_source.get("target_role", "primary") or "primary")
            for _node, request, _mode, _alias in requests
        }
        if len(roles) != 1:
            raise CanonicalOCRProductAdmissionError(
                CANONICAL_OCR_WINDOW_TARGET_REQUIRED,
                f"window OCR nodes request multiple target roles: {sorted(roles)!r}",
            )
        target_role = next(iter(roles))
        provider, window_lease = _create_window_capture_provider(
            provider_id=next(iter(provider_ids)),
            target_role=target_role,
            capture_provider_registry=capture_provider_registry,
            window_service=window_service,
            windows_capture_module=windows_capture_module,
            mss_provider=mss_provider,
            window_target_lease_provider=window_target_lease_provider,
            window_target_lease_validator=window_target_lease_validator,
        )
        owned = (provider,)

    if not _provider_available(provider):
        detail = str(getattr(provider, "import_error", "") or "")
        raise CanonicalOCRProductAdmissionError(
            CANONICAL_OCR_CAPTURE_UNAVAILABLE,
            detail or "real headless OCR capture provider is unavailable",
        )

    provider_id = str(
        getattr(provider, "provider_id", "")
        or ("screen_mss_headless" if mode == "screen" else "window_capture")
    )
    runtime = CanonicalOCRProductRuntime(
        executor=lambda _request, _node, _plan: OCRBackendResult(
            ok=False,
            detail="canonical OCR executor not initialized",
        ),
        node_ids=tuple(str(node.id) for node in nodes),
        requested_backends=tuple(requested_backends),
        capture_provider_id=provider_id,
        backend_manifest=registry.manifest(),
        host_executor_injected=False,
        coordinate_space=mode,
        window_target_authority_consumed=window_lease is not None,
        window_target_profile_id=str(
            getattr(window_lease, "profile_id", "") or ""
        ),
        owned_capture_providers=owned,
    )
    frame_counter = 0
    prepared_backends: set[str] = set()

    def execute(
        request: OCRBackendRequest,
        runtime_node: RuntimeNode,
        runtime_plan: RuntimePlan,
    ) -> OCRBackendResult:
        nonlocal frame_counter
        del runtime_plan
        target_client = request.params.get("active_target_client")
        if target_client:
            request_mode, source_alias = "screen", "active_target_client"
        else:
            x, y, width, height, space = _region_spec(request, node_id=str(runtime_node.id))
            request_mode, source_alias = _capture_mode(request, node_id=str(runtime_node.id), display_source=display_source)
        if request_mode != runtime.coordinate_space:
            return OCRBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                detail=(
                    f"{CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED}: "
                    f"runtime_space={runtime.coordinate_space!r} "
                    f"request_space={request_mode!r}"
                ),
                raw={
                    "error_code": CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED,
                    "product_contract": CANONICAL_OCR_PRODUCT_CONTRACT,
                },
            )

        # Prepare model-backed OCR engines before capturing so initialization
        # latency does not age the acquired frame or desktop-handoff observation.
        backend_key = str(request.backend_id or "auto").strip().lower()
        if backend_key not in prepared_backends:
            prepared_backends.add(backend_key)
            prepared_status = registry.prepare(request.backend_id)
            if not prepared_status.available:
                runtime.backend_failure_count += 1
                return OCRBackendResult(
                    ok=False,
                    backend_id=str(prepared_status.backend_id or request.backend_id or "auto"),
                    detail=f"backend_unavailable: {prepared_status.detail}",
                    raw={
                        "error_code": "backend_unavailable",
                        "backend_status": prepared_status.to_dict(),
                        "canonical_ocr_product_schema": CANONICAL_OCR_PRODUCT_SCHEMA,
                        "canonical_ocr_product_contract": CANONICAL_OCR_PRODUCT_CONTRACT,
                    },
                )

        frame_counter += 1
        try:
            if window_lease is not None and callable(window_target_lease_validator):
                window_target_lease_validator(window_lease)
            if target_client:
                context = active_target_client()
                if not context:
                    raise ValueError("DESKTOP_HANDOFF_ACTIVE_TARGET_REQUIRED")
                x, y, width, height = map(int, context["target_handoff_client_rect"].split(","))
                if request.region:
                    local_x, local_y, crop_width, crop_height, crop_space = _region_spec(request, node_id=str(runtime_node.id))
                    if (crop_space != "window_client" or min(local_x, local_y) < 0
                            or local_x + crop_width > width or local_y + crop_height > height):
                        raise ValueError("DESKTOP_HANDOFF_OCR_REGION_OUTSIDE_CLIENT")
                    x, y, width, height = x + local_x, y + local_y, crop_width, crop_height
                space = "screen"
                frame = _unwrap_capture_frame(provider.capture_frame(region=None, frame_id=frame_counter))
                if any(frame.metadata.get(key) != value for key, value in context.items()):
                    raise ValueError("DESKTOP_HANDOFF_TARGET_CHANGED_DURING_OCR")
                frame = _crop_frame_to_region(frame, (x, y, width, height, space))
            elif space == "screen":
                frame = _capture_screen_region(
                    provider,
                    region=(x, y, width, height),
                    frame_id=frame_counter,
                )
            else:
                frame = _capture_window_region(
                    provider,
                    region=(x, y, width, height),
                    frame_id=frame_counter,
                )
            runtime.capture_count += 1
            png_bytes = frame_snapshot_to_png_bytes(frame)
        except Exception as exc:
            runtime.backend_failure_count += 1
            return OCRBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                detail=(
                    f"{CANONICAL_OCR_CAPTURE_UNAVAILABLE}: "
                    f"{type(exc).__name__}: {exc}"
                ),
                raw={
                    "error_code": CANONICAL_OCR_CAPTURE_UNAVAILABLE,
                    "product_contract": CANONICAL_OCR_PRODUCT_CONTRACT,
                    "mock_fallback": False,
                },
            )

        if not png_bytes:
            runtime.backend_failure_count += 1
            return OCRBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                detail=CANONICAL_OCR_FRAME_ENCODING_FAILED,
                raw={
                    "error_code": CANONICAL_OCR_FRAME_ENCODING_FAILED,
                    "product_contract": CANONICAL_OCR_PRODUCT_CONTRACT,
                },
            )

        frame_manifest = frame.to_manifest(include_data=False)
        image_frame = OCRImageFrame(
            png_bytes=png_bytes,
            width=width,
            height=height,
            frame_id=f"{runtime.capture_provider_id}:{frame.frame_id}",
            coordinate_space=space,
            origin_x=x,
            origin_y=y,
            source_id=str(
                request.capture_source.get("resource_id", "")
                or runtime.capture_provider_id
            ),
            source_type=source_alias or request_mode,
            capture_backend=runtime.capture_provider_id,
            captured_at=str(getattr(frame, "timestamp", "") or ""),
            metadata={
                "product_schema": CANONICAL_OCR_PRODUCT_SCHEMA,
                "product_contract": CANONICAL_OCR_PRODUCT_CONTRACT,
                "bounded_region": [x, y, width, height],
                "frame_manifest": dict(frame_manifest),
                "window_target_authority_consumed": bool(
                    runtime.window_target_authority_consumed
                ),
                "window_target_profile_id": runtime.window_target_profile_id,
                "mock_fallback": False,
                "qt_capture_service": False,
                "persistent_task": False,
            },
        )
        runtime.backend_call_count += 1
        result = registry.execute(request.backend_id, image_frame, request)
        result.raw = dict(result.raw or {})
        result.raw.update(
            {
                "canonical_ocr_product_schema": CANONICAL_OCR_PRODUCT_SCHEMA,
                "canonical_ocr_product_contract": CANONICAL_OCR_PRODUCT_CONTRACT,
                "capture_provider_id": runtime.capture_provider_id,
                "frame": image_frame.manifest(),
                "frame_manifest": dict(frame_manifest),
                "window_target_authority_consumed": bool(
                    runtime.window_target_authority_consumed
                ),
                "mock_fallback": False,
                "qt_capture_service": False,
                "persistent_task": False,
            }
        )
        if not bool(result.ok):
            runtime.backend_failure_count += 1
        return result

    runtime.executor = execute
    return runtime


__all__ = [
    "CANONICAL_OCR_PRODUCT_SCHEMA",
    "CANONICAL_OCR_PRODUCT_CONTRACT",
    "CANONICAL_OCR_BACKEND_UNAVAILABLE",
    "CANONICAL_OCR_CAPTURE_UNAVAILABLE",
    "CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED",
    "CANONICAL_OCR_REGION_REQUIRED",
    "CANONICAL_OCR_REGION_INVALID",
    "CANONICAL_OCR_FRAME_ENCODING_FAILED",
    "CANONICAL_OCR_WINDOW_TARGET_REQUIRED",
    "CanonicalOCRProductAdmissionError",
    "CanonicalOCRProductRuntime",
    "frame_snapshot_to_png_bytes",
    "crop_frame_snapshot_to_region",
    "materialize_canonical_ocr_product",
]
