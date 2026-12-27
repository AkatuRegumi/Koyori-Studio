from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
    from automation_studio.services.window_service import WindowInfo

CAPTURE_SOURCE_RESOURCE_TYPE = "capture_source"
WINDOW_BINDING_RESOURCE_TYPE = "window_binding"
CAPTURE_SOURCE_SCHEMA = "capture_source_resource_v0_1"
WINDOW_BINDING_SCHEMA = "window_binding_resource_v0_1"
EXECUTION_SCOPE_SOURCE_KINDS = {
    "WINDOW": "window_client",
    "DISPLAY": "display",
    "DESKTOP": "virtual_desktop",
}
SUPPORTED_CAPTURE_SOURCE_KINDS = set(EXECUTION_SCOPE_SOURCE_KINDS.values())
SUPPORTED_CAPTURE_BACKENDS_BY_SOURCE = {
    "window_client": {"mss_window_client", "wgc_window", "native_wgc_gpu_surface"},
    "display": {"mss_virtual_desktop", "native_dxgi_gpu_surface"},
    "virtual_desktop": {"mss_virtual_desktop", "native_dxgi_gpu_surface"},
}

CAPTURE_SOURCE_NOT_FOUND = "CAPTURE_SOURCE_NOT_FOUND"
CAPTURE_SOURCE_KIND_UNSUPPORTED = "CAPTURE_SOURCE_KIND_UNSUPPORTED"
WINDOW_BINDING_NOT_FOUND = "WINDOW_BINDING_NOT_FOUND"
WINDOW_TARGET_NOT_FOUND = "WINDOW_TARGET_NOT_FOUND"
WINDOW_TARGET_AMBIGUOUS = "WINDOW_TARGET_AMBIGUOUS"
WINDOW_IDENTITY_MISMATCH = "WINDOW_IDENTITY_MISMATCH"
CAPTURE_BACKEND_NOT_SUPPORTED_FOR_SOURCE = "CAPTURE_BACKEND_NOT_SUPPORTED_FOR_SOURCE"
CAPTURE_ROI_INVALID = "CAPTURE_ROI_INVALID"
CAPTURE_SOURCE_SCHEMA_INVALID = "CAPTURE_SOURCE_SCHEMA_INVALID"
CAPTURE_SOURCE_TARGET_ROLE_UNSUPPORTED = "CAPTURE_SOURCE_TARGET_ROLE_UNSUPPORTED"
DUPLICATE_CAPTURE_SOURCE_ID = "DUPLICATE_CAPTURE_SOURCE_ID"
DUPLICATE_WINDOW_BINDING_ID = "DUPLICATE_WINDOW_BINDING_ID"


class CaptureSourceContractError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


def resolve_execution_scope(settings: Mapping[str, Any]) -> str:
    scope = str(settings.get("execution_scope", "WINDOW")).strip().upper()
    if scope not in EXECUTION_SCOPE_SOURCE_KINDS:
        raise CaptureSourceContractError(
            "EXECUTION_SCOPE_INVALID", "execution_scope must be WINDOW, DISPLAY or DESKTOP"
        )
    return scope


def _mapping(value: Any, *, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, f"{field_name} must be an object")
    return {str(key): item for key, item in value.items()}


@dataclass(frozen=True)
class NormalizedRoi:
    x: float = 0.0
    y: float = 0.0
    width: float = 1.0
    height: float = 1.0

    @classmethod
    def from_value(cls, value: Mapping[str, Any] | None) -> "NormalizedRoi":
        data = dict(value or {})
        unit = str(data.get("unit", "normalized") or "normalized")
        if unit != "normalized":
            raise CaptureSourceContractError(CAPTURE_ROI_INVALID, "ROI unit must be 'normalized'")
        try:
            roi = cls(
                x=float(data.get("x", 0.0)),
                y=float(data.get("y", 0.0)),
                width=float(data.get("width", 1.0)),
                height=float(data.get("height", 1.0)),
            )
        except (TypeError, ValueError) as exc:
            raise CaptureSourceContractError(CAPTURE_ROI_INVALID, f"ROI values must be numeric: {exc}") from exc
        roi.validate()
        return roi

    def validate(self) -> None:
        values = (self.x, self.y, self.width, self.height)
        if any(value != value or value in (float("inf"), float("-inf")) for value in values):
            raise CaptureSourceContractError(CAPTURE_ROI_INVALID, "ROI values must be finite")
        if self.x < 0.0 or self.y < 0.0 or self.width <= 0.0 or self.height <= 0.0:
            raise CaptureSourceContractError(CAPTURE_ROI_INVALID, "ROI x/y must be >=0 and width/height must be >0")
        if self.x + self.width > 1.0 + 1e-9 or self.y + self.height > 1.0 + 1e-9:
            raise CaptureSourceContractError(CAPTURE_ROI_INVALID, "normalized ROI must stay within [0,1]")

    def to_dict(self) -> dict[str, Any]:
        return {"unit": "normalized", "x": self.x, "y": self.y, "width": self.width, "height": self.height}

    def pixel_rect(self, width: int, height: int) -> tuple[int, int, int, int]:
        if width <= 0 or height <= 0:
            raise CaptureSourceContractError(CAPTURE_ROI_INVALID, "source frame dimensions must be positive")
        left = max(0, min(width - 1, int(round(self.x * width))))
        top = max(0, min(height - 1, int(round(self.y * height))))
        right = max(left + 1, min(width, int(round((self.x + self.width) * width))))
        bottom = max(top + 1, min(height, int(round((self.y + self.height) * height))))
        return left, top, right - left, bottom - top


@dataclass(frozen=True)
class WindowBindingResource:
    binding_id: str
    title_mode: str
    title_value: str
    window_class: str = ""
    process_executable: str = ""
    selected_window_role: str = "primary"
    ambiguity_policy: str = "fail_closed"
    resource_revision: str = "rev-0001"
    schema: str = WINDOW_BINDING_SCHEMA
    source_resource_id: str = ""

    @classmethod
    def from_blueprint_resource(cls, resource: "BlueprintV2Resource") -> "WindowBindingResource":
        if resource.resource_type != WINDOW_BINDING_RESOURCE_TYPE:
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, f"resource {resource.id!r} is not window_binding")
        data = _mapping(resource.value, field_name=f"resource {resource.id}.value")
        if str(data.get("schema", "") or "") != WINDOW_BINDING_SCHEMA:
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, f"window binding {resource.id!r} schema invalid")
        forbidden_saved_runtime_fields = {"hwnd", "pid", "client_rect", "window_rect", "dpi", "live_hwnd"}
        present = forbidden_saved_runtime_fields.intersection(data)
        if present:
            raise CaptureSourceContractError(
                CAPTURE_SOURCE_SCHEMA_INVALID,
                "saved WindowBinding cannot persist runtime identity fields: " + ", ".join(sorted(present)),
            )
        binding_id = str(data.get("binding_id", resource.id) or resource.id).strip()
        title = _mapping(data.get("title_match", {}), field_name="window_binding.title_match")
        mode = str(title.get("mode", "exact") or "exact")
        value = str(title.get("value", "") or "")
        if not binding_id or mode not in {"exact", "contains", "prefix", "suffix"} or not value:
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, "WindowBinding requires binding_id and title_match")
        ambiguity = str(data.get("ambiguity_policy", "fail_closed") or "fail_closed")
        if ambiguity != "fail_closed":
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, "WindowBinding ambiguity_policy must be fail_closed")
        return cls(
            binding_id=binding_id,
            title_mode=mode,
            title_value=value,
            window_class=str(data.get("window_class", "") or ""),
            process_executable=str(data.get("process_executable", "") or ""),
            selected_window_role=str(data.get("selected_window_role", "primary") or "primary"),
            ambiguity_policy=ambiguity,
            resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
            source_resource_id=resource.id,
        )

    def to_compiled_dict(self) -> dict[str, Any]:
        return {
            "binding_id": self.binding_id,
            "title_match": {"mode": self.title_mode, "value": self.title_value},
            "window_class": self.window_class,
            "process_executable": self.process_executable,
            "selected_window_role": self.selected_window_role,
            "ambiguity_policy": self.ambiguity_policy,
            "resource_revision": self.resource_revision,
        }


@dataclass(frozen=True)
class CaptureSourceResource:
    source_id: str
    source_kind: str
    window_binding_id: str
    target_role: str
    coordinate_space: str
    normalized_roi: NormalizedRoi
    resource_revision: str = "rev-0001"
    schema: str = CAPTURE_SOURCE_SCHEMA
    source_resource_id: str = ""
    monitor_index: int | None = None

    @classmethod
    def from_blueprint_resource(cls, resource: "BlueprintV2Resource") -> "CaptureSourceResource":
        if resource.resource_type != CAPTURE_SOURCE_RESOURCE_TYPE:
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, f"resource {resource.id!r} is not capture_source")
        data = _mapping(resource.value, field_name=f"resource {resource.id}.value")
        if str(data.get("schema", "") or "") != CAPTURE_SOURCE_SCHEMA:
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, f"capture source {resource.id!r} schema invalid")
        source_id = str(data.get("source_id", resource.id) or resource.id).strip()
        kind = str(data.get("source_kind", "") or "").strip()
        if kind not in SUPPORTED_CAPTURE_SOURCE_KINDS:
            raise CaptureSourceContractError(CAPTURE_SOURCE_KIND_UNSUPPORTED, f"source_kind {kind!r} is not supported")
        binding_id = str(data.get("window_binding_id", "") or "").strip()
        target_role = str(data.get("target_role", "") or "").strip()
        if kind == "window_client":
            if bool(binding_id) == bool(target_role):
                raise CaptureSourceContractError(
                    CAPTURE_SOURCE_SCHEMA_INVALID,
                    "window_client CaptureSource requires exactly one of legacy window_binding_id or product target_role",
                )
            if target_role and target_role != "primary":
                raise CaptureSourceContractError(
                    CAPTURE_SOURCE_TARGET_ROLE_UNSUPPORTED,
                    f"unsupported product target_role {target_role!r}; WB2 admits only 'primary'",
                )
        if kind != "window_client" and (binding_id or target_role):
            raise CaptureSourceContractError(
                CAPTURE_SOURCE_SCHEMA_INVALID,
                f"{kind} CaptureSource must not declare window_binding_id or target_role",
            )
        monitor_index = data.get("monitor_index")
        if kind == "display" and (type(monitor_index) is not int or monitor_index < 1):
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, "display requires monitor_index >= 1")
        if kind != "display" and monitor_index is not None:
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, "monitor_index belongs to a display source")
        default_space = "window_client" if kind == "window_client" else "screen"
        coordinate_space = str(data.get("coordinate_space", default_space) or default_space)
        expected_space = "window_client" if kind == "window_client" else "screen"
        if coordinate_space != expected_space:
            raise CaptureSourceContractError(
                CAPTURE_SOURCE_SCHEMA_INVALID,
                f"{kind} CaptureSource requires coordinate_space={expected_space}",
            )
        if not source_id:
            raise CaptureSourceContractError(CAPTURE_SOURCE_SCHEMA_INVALID, "CaptureSource source_id is required")
        return cls(
            source_id=source_id,
            source_kind=kind,
            window_binding_id=binding_id,
            target_role=target_role,
            coordinate_space=coordinate_space,
            normalized_roi=NormalizedRoi.from_value(data.get("roi")),
            resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
            source_resource_id=resource.id,
            monitor_index=monitor_index,
        )

    def to_compiled_dict(self) -> dict[str, Any]:
        payload = {
            "source_id": self.source_id,
            "source_kind": self.source_kind,
            "window_binding_id": self.window_binding_id,
            "coordinate_space": self.coordinate_space,
            "normalized_roi": self.normalized_roi.to_dict(),
            "resource_revision": self.resource_revision,
        }
        if self.target_role:
            payload["target_role"] = self.target_role
        if self.monitor_index is not None:
            payload["monitor_index"] = self.monitor_index
        return payload


@dataclass
class CaptureSourceRegistry:
    sources: dict[str, CaptureSourceResource] = field(default_factory=dict)
    window_bindings: dict[str, WindowBindingResource] = field(default_factory=dict)

    @classmethod
    def from_project(cls, project: "BlueprintV2Project") -> "CaptureSourceRegistry":
        registry = cls()
        for resource in project.resources:
            if resource.resource_type == CAPTURE_SOURCE_RESOURCE_TYPE:
                source = CaptureSourceResource.from_blueprint_resource(resource)
                if source.source_id in registry.sources:
                    raise CaptureSourceContractError(DUPLICATE_CAPTURE_SOURCE_ID, f"duplicate source_id {source.source_id!r}")
                registry.sources[source.source_id] = source
                registry.sources.setdefault(resource.id, source)
            elif resource.resource_type == WINDOW_BINDING_RESOURCE_TYPE:
                binding = WindowBindingResource.from_blueprint_resource(resource)
                if binding.binding_id in registry.window_bindings:
                    raise CaptureSourceContractError(DUPLICATE_WINDOW_BINDING_ID, f"duplicate binding_id {binding.binding_id!r}")
                registry.window_bindings[binding.binding_id] = binding
                registry.window_bindings.setdefault(resource.id, binding)
        return registry

    def resolve_source(self, source_id: str) -> CaptureSourceResource:
        source = self.sources.get(str(source_id or "").strip())
        if source is None:
            raise CaptureSourceContractError(CAPTURE_SOURCE_NOT_FOUND, f"capture_source_id {source_id!r} was not found")
        return source

    def resolve_window_binding(self, binding_id: str) -> WindowBindingResource:
        binding = self.window_bindings.get(str(binding_id or "").strip())
        if binding is None:
            raise CaptureSourceContractError(WINDOW_BINDING_NOT_FOUND, f"window_binding_id {binding_id!r} was not found")
        return binding

    def compile_binding(self, *, capture_source_id: str, backend_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        source = self.resolve_source(capture_source_id)
        if backend_id not in SUPPORTED_CAPTURE_BACKENDS_BY_SOURCE.get(source.source_kind, set()):
            raise CaptureSourceContractError(
                CAPTURE_BACKEND_NOT_SUPPORTED_FOR_SOURCE,
                f"backend_id {backend_id!r} is not supported for source_kind {source.source_kind!r}",
            )
        if source.source_kind != "window_client":
            return source.to_compiled_dict(), {}
        if source.target_role:
            return source.to_compiled_dict(), {}
        binding = self.resolve_window_binding(source.window_binding_id)
        return source.to_compiled_dict(), binding.to_compiled_dict()


def validate_project_capture_source_bindings(project: "BlueprintV2Project") -> list[str]:
    errors: list[str] = []
    try:
        registry = CaptureSourceRegistry.from_project(project)
    except CaptureSourceContractError as exc:
        return [str(exc)]
    for resource in project.resources:
        if resource.resource_type not in {"input_execution_policy", "supervised_desktop_io_policy"}:
            continue
        binding_id = str(resource.value.get("window_binding_id", "") or "").strip()
        if binding_id:
            try:
                binding = registry.resolve_window_binding(binding_id)
                if binding.binding_id != binding_id:
                    raise CaptureSourceContractError(WINDOW_BINDING_NOT_FOUND, f"expected binding_id {binding_id!r}")
            except CaptureSourceContractError as exc:
                errors.append(f"{exc}: policy {resource.id!r}")
    for node in project.nodes:
        if node.spec != "orchestrator.scene_state_source":
            continue
        source_id = str(node.params.get("capture_source_id", "") or "").strip()
        if not source_id:
            continue
        profile = dict(node.params.get("perception_profile", {}) or {})
        observer_profile_id = str(node.params.get("observer_profile_id", "") or "").strip()
        if observer_profile_id:
            from automation_studio.model_resource_registry import (
                ModelResourceRegistry,
                resolve_observer_profile_resource,
            )
            try:
                resolved_profile = resolve_observer_profile_resource(
                    project,
                    observer_profile_id,
                    registry=ModelResourceRegistry.from_project(project),
                )
                profile = resolved_profile.profile.to_dict()
            except Exception as exc:
                errors.append(str(exc))
                continue
        backend = dict(profile.get("capture_backend", {}) or {})
        try:
            from automation_studio.io_transport_resources import resolve_capture_transport_for_node

            transport = resolve_capture_transport_for_node(
                project,
                node_id=node.id,
                legacy_capture_backend=backend,
            )
            source, _binding = registry.compile_binding(
                capture_source_id=source_id,
                backend_id=transport.provider_id,
            )
            coordinate_space = str(profile.get("observation_coordinate_space") or profile.get("coordinate_space", ""))
            if coordinate_space != source["coordinate_space"]:
                raise CaptureSourceContractError(
                    CAPTURE_SOURCE_SCHEMA_INVALID,
                    "perception_profile.coordinate_space must match CaptureSource coordinate_space",
                )
        except CaptureSourceContractError as exc:
            errors.append(str(exc))
    return errors


def _title_matches(title: str, *, mode: str, value: str) -> bool:
    left = str(title or "").casefold()
    right = str(value or "").casefold()
    if mode == "exact":
        return left == right
    if mode == "contains":
        return right in left
    if mode == "prefix":
        return left.startswith(right)
    if mode == "suffix":
        return left.endswith(right)
    return False


def resolve_window_target(window_service: Any, compiled_binding: Mapping[str, Any]) -> "WindowInfo":
    binding = dict(compiled_binding or {})
    title_match = _mapping(binding.get("title_match", {}), field_name="compiled_window_binding.title_match")
    mode = str(title_match.get("mode", "exact") or "exact")
    value = str(title_match.get("value", "") or "")
    expected_class = str(binding.get("window_class", "") or "")
    expected_executable = str(binding.get("process_executable", "") or "")
    windows = list(window_service.list_windows(include_noise=True))
    title_candidates = [item for item in windows if _title_matches(getattr(item, "title", ""), mode=mode, value=value)]
    if not title_candidates:
        raise CaptureSourceContractError(WINDOW_TARGET_NOT_FOUND, f"no window matched title rule {mode}:{value}")

    def identity_ok(item: Any) -> bool:
        if expected_class and str(getattr(item, "class_name", "") or "").casefold() != expected_class.casefold():
            return False
        if expected_executable:
            actual = str(getattr(item, "process_executable", "") or "")
            if actual.casefold() != expected_executable.casefold() and actual.rsplit("\\", 1)[-1].casefold() != expected_executable.rsplit("\\", 1)[-1].casefold():
                return False
        return True

    matches = [item for item in title_candidates if identity_ok(item)]
    if not matches:
        raise CaptureSourceContractError(WINDOW_IDENTITY_MISMATCH, "title matched but stable window identity fields did not")
    if len(matches) != 1:
        raise CaptureSourceContractError(WINDOW_TARGET_AMBIGUOUS, f"stable WindowBinding matched {len(matches)} windows")
    info = matches[0]
    client_rect = getattr(info, "client_rect", None)
    if client_rect is None or int(getattr(client_rect, "width", 0)) <= 0 or int(getattr(client_rect, "height", 0)) <= 0:
        raise CaptureSourceContractError(WINDOW_IDENTITY_MISMATCH, "resolved target has no usable live client geometry")
    return info


__all__ = [name for name in globals() if name.isupper()] + [
    "CaptureSourceContractError",
    "NormalizedRoi",
    "WindowBindingResource",
    "CaptureSourceResource",
    "CaptureSourceRegistry",
    "validate_project_capture_source_bindings",
    "resolve_window_target",
]
