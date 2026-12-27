from __future__ import annotations

"""V4.497 Gameplay I/O profile selection and test materialization.

This module exposes the already-existing CaptureProviderRegistry and
OutputTransportAuthoringCatalog as a product-facing selection catalog for the
Real Gameplay Trial. It also materializes ordinary Saved Blueprint v2 test
documents that carry the selected I/O resource explicitly.

It does not dispatch capture or input, choose a backend automatically, mutate
LearnedCapability truth, or create another runtime. The normal compiler/Runner
remain the only execution path.
"""

from copy import deepcopy
from hashlib import sha256
import json
import importlib.util
import inspect
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Mapping
import uuid

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.semantic_observation_product_contract import (
    semantic_observation_contract_from_plan,
)
from automation_studio.canonical_authoring_contract import (
    BlueprintAuthoringCompileError,
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.io_transport_resources import CaptureProviderRegistry
from automation_studio.nodes import NodeRegistry
from automation_studio.output_transport_authoring import OutputTransportAuthoringCatalog
from automation_studio.observation_layer_composition import compose_observation_authoring_layers
from automation_studio.project_editing_identity import assign_new_project_editing_identity


GAMEPLAY_IO_PROFILE_SCHEMA = "gameplay_io_profile_selection_v0_1"
GAMEPLAY_IO_PROFILE_CONTRACT = (
    "existing_capture_provider_and_outputtransport_catalog_explicit_selection_to_normal_saved_blueprint_"
    "no_auto_backend_no_fallback_no_dispatch_no_runner_no_learning_truth_v0_1"
)

_CAPTURE_TEMPLATE_RELATIVE = "examples/koyori_primary_window_wgc_context.blueprint_v2.json"
_DESKTOP_CAPTURE_TEMPLATE_RELATIVE = "examples/koyori_resident_virtual_desktop_context.blueprint_v2.json"

_CAPTURE_LABELS = {
    "wgc_window": "WGC · 当前绑定窗口",
    "mss_window_client": "MSS · 当前绑定窗口",
    "native_wgc_gpu_surface": "Native WGC GPU · 当前绑定窗口",
    "native_dxgi_gpu_surface": "Native DXGI GPU · 虚拟桌面",
    "mss_virtual_desktop": "MSS · 虚拟桌面",
}


class GameplayIOProfileError(ValueError):
    pass


def _capture_dependency_readiness(provider_id: str) -> dict[str, str]:
    """Dependency checks only: no provider construction, capture or GPU probing."""
    if provider_id == "wgc_window":
        if not sys.platform.startswith("win"):
            return {"status":"UNAVAILABLE", "reason":"WGC_WINDOWS_REQUIRED"}
        try:
            from automation_studio.wgc_window_capture import WgcWindowCaptureProvider
            module = WgcWindowCaptureProvider._load_module()
            params = inspect.signature(module.WindowsCapture).parameters
            if "window_hwnd" not in params:
                return {"status":"UNAVAILABLE", "reason":"WGC_EXACT_HWND_SDK_REQUIRED"}
        except Exception as exc:
            return {"status":"UNAVAILABLE", "reason":"WGC_DEPENDENCY_UNAVAILABLE:" + type(exc).__name__}
        return {"status":"READY", "reason":"DEPENDENCIES_READY_CAPTURE_NOT_TESTED"}
    if provider_id in {"mss_window_client", "mss_virtual_desktop"}:
        if importlib.util.find_spec("mss") is None:
            return {"status":"UNAVAILABLE", "reason":"MSS_PACKAGE_UNAVAILABLE"}
        return {"status":"READY", "reason":"DEPENDENCIES_READY_CAPTURE_NOT_TESTED"}
    return {"status":"UNKNOWN", "reason":"RUNTIME_DEVICE_NOT_PROBED"}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _slug(value: str) -> str:
    import re

    text = re.sub(r"[^0-9A-Za-z._-]+", "_", str(value or "")).strip("._-")
    return text[:80] or "profile"


def _hash12(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:12]


def _derived_project_uid(value: Any) -> str:
    """Stable editing identity for one deterministic generated Blueprint asset."""

    return sha256(
        ("gameplay_io_derived_blueprint_v0_1\0" + _canonical_json(value)).encode("utf-8")
    ).hexdigest()[:32]


def _sha256_path(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inherit_relative_model_artifacts(
    *,
    source_blueprint_path: Path,
    target_blueprint_path: Path,
    project: Any,
) -> list[dict[str, Any]]:
    """Preserve immutable relative ModelResource sidecars across derived Blueprints.

    Gameplay I/O authoring may derive a new Saved Blueprint in a different
    directory while intentionally preserving the source resource graph. Relative
    ModelResource artifact paths are therefore part of that preserved graph and
    must remain valid in the derived Blueprint's directory as well.

    This helper copies only resources already declared by the source-derived
    Blueprint. It never searches for models, changes bindings/approval, rewrites
    descriptors, loads a model, runs inference, Capture, RuntimePlan, Runner or
    Input.
    """

    source_root = source_blueprint_path.parent.resolve(strict=False)
    target_root = target_blueprint_path.parent.resolve(strict=False)
    inherited: list[dict[str, Any]] = []

    for resource in list(getattr(project, "resources", []) or []):
        if str(getattr(resource, "resource_type", "") or "") != "model_resource":
            continue
        value = getattr(resource, "value", {})
        if not isinstance(value, Mapping):
            continue
        descriptor_raw = value.get("artifact_descriptor", {})
        if not isinstance(descriptor_raw, Mapping):
            continue
        descriptor = dict(descriptor_raw)
        relative_text = str(descriptor.get("path", "") or "").strip()
        expected_sha = str(descriptor.get("sha256", "") or "").strip().lower()
        if not relative_text:
            continue

        relative = Path(relative_text)
        # Absolute/external artifacts keep their existing meaning and need no
        # relocation. Only Blueprint-relative immutable sidecars require
        # materialization beside the derived Blueprint.
        if relative.is_absolute():
            continue
        if ".." in relative.parts:
            raise GameplayIOProfileError(
                "GAMEPLAY_DERIVED_MODEL_ARTIFACT_PATH_ESCAPE"
            )
        if not expected_sha:
            raise GameplayIOProfileError(
                "GAMEPLAY_DERIVED_MODEL_ARTIFACT_HASH_REQUIRED"
            )

        source_artifact = (source_root / relative).resolve(strict=False)
        target_artifact = (target_root / relative).resolve(strict=False)
        try:
            source_artifact.relative_to(source_root)
            target_artifact.relative_to(target_root)
        except ValueError as exc:
            raise GameplayIOProfileError(
                "GAMEPLAY_DERIVED_MODEL_ARTIFACT_PATH_ESCAPE"
            ) from exc

        if not source_artifact.is_file():
            raise GameplayIOProfileError(
                "GAMEPLAY_DERIVED_MODEL_ARTIFACT_SOURCE_MISSING:"
                + str(source_artifact)
            )
        source_sha = _sha256_path(source_artifact)
        if source_sha != expected_sha:
            raise GameplayIOProfileError(
                "GAMEPLAY_DERIVED_MODEL_ARTIFACT_SOURCE_HASH_MISMATCH:"
                + f"expected={expected_sha}; actual={source_sha}; path={source_artifact}"
            )

        if source_artifact == target_artifact:
            copied = False
        else:
            target_artifact.parent.mkdir(parents=True, exist_ok=True)
            if target_artifact.exists():
                if not target_artifact.is_file():
                    raise GameplayIOProfileError(
                        "GAMEPLAY_DERIVED_MODEL_ARTIFACT_TARGET_CONFLICT:"
                        + str(target_artifact)
                    )
                actual = _sha256_path(target_artifact)
                if actual != expected_sha:
                    raise GameplayIOProfileError(
                        "GAMEPLAY_DERIVED_MODEL_ARTIFACT_TARGET_HASH_CONFLICT:"
                        + f"expected={expected_sha}; actual={actual}; path={target_artifact}"
                    )
                copied = False
            else:
                temporary = target_artifact.with_name(
                    f".{target_artifact.name}.gameplay-derived."
                    f"{os.getpid()}.{uuid.uuid4().hex}.tmp"
                )
                try:
                    shutil.copyfile(source_artifact, temporary)
                    actual = _sha256_path(temporary)
                    if actual != expected_sha:
                        raise GameplayIOProfileError(
                            "GAMEPLAY_DERIVED_MODEL_ARTIFACT_COPY_HASH_MISMATCH:"
                            + f"expected={expected_sha}; actual={actual}"
                        )
                    os.replace(temporary, target_artifact)
                finally:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
                copied = True

        inherited.append(
            {
                "resource_id": str(getattr(resource, "id", "") or ""),
                "model_resource_id": str(value.get("model_resource_id", "") or ""),
                "resource_revision": str(value.get("resource_revision", "") or ""),
                "artifact_relative_path": relative.as_posix(),
                "artifact_sha256": expected_sha,
                "source_artifact_path": str(source_artifact),
                "target_artifact_path": str(target_artifact),
                "copied": copied,
            }
        )

    return inherited


def _compile_validated_plan(project: Any, registry: NodeRegistry, path: Path) -> Any:
    validation = validate_blueprint_authoring_document(project, registry, source_path=path)
    if not validation.ok:
        raise GameplayIOProfileError(
            "GAMEPLAY_IO_STANDARD_VALIDATION_FAILED:"
            + "; ".join(str(item) for item in validation.errors[:20])
        )
    try:
        return compile_blueprint_authoring_preview(project, registry, source_path=path)
    except BlueprintAuthoringCompileError as exc:
        raise GameplayIOProfileError(
            f"GAMEPLAY_IO_STANDARD_COMPILE_FAILED:{exc.code}:{exc}"
        ) from exc


def _compiled_plan_evidence(plan: Any) -> dict[str, Any]:
    return {
        "standard_validation_ok": True,
        "standard_compile_preview_ok": True,
        "runtime_node_count": len(list(getattr(plan, "nodes", []) or [])),
        "runtime_edge_count": len(list(getattr(plan, "edges", []) or [])),
        "capture_binding_count": int(
            dict(getattr(plan, "meta", {}) or {}).get("capture_transport_compiled_binding_count", 0) or 0
        ),
        "output_binding_count": int(
            dict(getattr(plan, "meta", {}) or {}).get("output_transport_compiled_binding_count", 0) or 0
        ),
    }


def _compiled_ok(project: Any, registry: NodeRegistry, path: Path) -> dict[str, Any]:
    return _compiled_plan_evidence(_compile_validated_plan(project, registry, path))


def _scene_resource_binding(
    project: Any,
    *,
    scene_node_id: str,
    port_name: str,
    expected_resource_type: str,
    required: bool,
) -> Any | None:
    """Resolve one explicit resource edge into one Saved Blueprint resource."""

    nodes_by_id = {
        str(getattr(node, "id", "") or ""): node
        for node in list(getattr(project, "nodes", []) or [])
    }
    resources_by_id = {
        str(getattr(resource, "id", "") or ""): resource
        for resource in list(getattr(project, "resources", []) or [])
    }
    edges = [
        edge
        for edge in list(getattr(project, "edges", []) or [])
        if bool(getattr(edge, "enabled", True))
        and str(getattr(edge, "kind", "") or "") == "resource"
        and str(getattr(edge, "dst_node", "") or "") == scene_node_id
        and str(getattr(edge, "dst_port", "") or "") == port_name
    ]
    if not edges:
        if required:
            raise GameplayIOProfileError(
                f"GAMEPLAY_OBSERVATION_{port_name.upper()}_RESOURCE_EDGE_REQUIRED"
            )
        return None
    if len(edges) != 1:
        raise GameplayIOProfileError(
            f"GAMEPLAY_OBSERVATION_{port_name.upper()}_RESOURCE_EDGE_AMBIGUOUS"
        )
    source_node = nodes_by_id.get(str(getattr(edges[0], "src_node", "") or ""))
    if source_node is None:
        raise GameplayIOProfileError(
            f"GAMEPLAY_OBSERVATION_{port_name.upper()}_RESOURCE_NODE_MISSING"
        )
    resource_id = str(
        dict(getattr(source_node, "params", {}) or {}).get("resource_id", "") or ""
    ).strip()
    resource = resources_by_id.get(resource_id)
    if resource is None:
        raise GameplayIOProfileError(
            f"GAMEPLAY_OBSERVATION_{port_name.upper()}_RESOURCE_MISSING"
        )
    if str(getattr(resource, "resource_type", "") or "") != expected_resource_type:
        raise GameplayIOProfileError(
            f"GAMEPLAY_OBSERVATION_{port_name.upper()}_RESOURCE_TYPE_MISMATCH"
        )
    return resource


class GameplayIOProfileService:
    def __init__(
        self,
        *,
        project_root: str | Path,
        node_registry: NodeRegistry,
        template_root: str | Path | None = None,
        output_transport_catalog: OutputTransportAuthoringCatalog | None = None,
        capture_provider_registry: CaptureProviderRegistry | None = None,
    ) -> None:
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.template_root = (
            Path(template_root).expanduser().resolve(strict=False)
            if template_root is not None
            else self.project_root
        )
        self.node_registry = node_registry
        self.output_transport_catalog = (
            output_transport_catalog or OutputTransportAuthoringCatalog()
        )
        self.capture_provider_registry = (
            capture_provider_registry or CaptureProviderRegistry.default()
        )

    def catalog(self) -> dict[str, Any]:
        capture = self.capture_provider_registry.available()
        output_catalog = self.output_transport_catalog
        outputs: list[dict[str, Any]] = []
        for backend_id in output_catalog.backend_ids():
            descriptor = output_catalog.backend(backend_id)
            if descriptor is None:
                continue
            payload = descriptor.to_dict()
            keyboard = (
                "key_press" in set(payload.get("supported_actions", []) or [])
                or bool(payload.get("capabilities"))
                and "keyboard" in set(payload.get("capabilities", []) or [])
            )
            # Gameplay body-key testing is a projection of generic descriptor
            # capabilities, never a handwritten backend allow-list.
            payload["body_key_test_compatible"] = bool(
                not descriptor.dry_run
                and descriptor.supports_keyboard
                and descriptor.supports_window_handle
                and descriptor.actuation_target_scope == "exact_window"
            )
            payload["default_settings"] = deepcopy(descriptor.default_settings)
            readiness_value = {
                "schema": "output_transport_resource_v0_1",
                "transport_id": f"output_transport:gameplay_catalog:{backend_id}",
                "backend_id": backend_id,
                "enabled": True,
                "fallback_policy": "none",
                "settings": deepcopy(payload["default_settings"]),
                "resource_revision": "rev-0001",
            }
            payload["readiness"] = output_catalog.preflight_transport_value(
                readiness_value
            ).to_dict()
            payload["selection_reason"] = (
                "compatible_with_exact_bound_window_key_test"
                if payload["body_key_test_compatible"]
                else "not_exposed_for_atomic_body_key_test"
            )
            payload["keyboard_hint"] = bool(keyboard)
            outputs.append(payload)

        captures: list[dict[str, Any]] = []
        for raw in capture:
            item = dict(raw)
            source_kinds = set(item.get("source_kinds", []) or [])
            coordinate_spaces = set(item.get("coordinate_spaces", []) or [])
            item["bound_window_compatible"] = bool(
                "window_client" in source_kinds
                and "window_client" in coordinate_spaces
                and bool(item.get("requires_window", False))
            )
            item["display_label"] = _CAPTURE_LABELS.get(
                str(item.get("provider_id", "") or ""),
                str(item.get("provider_id", "") or ""),
            )
            from automation_studio.capture_activity_profile import capture_pixel_source
            item["pixel_source"] = capture_pixel_source(str(item.get("provider_id", "")))
            item["readiness"] = _capture_dependency_readiness(str(item.get("provider_id", "")))
            item["cpu_visual_evidence"] = str(item.get("provider_id", "")) in {"wgc_window", "mss_window_client", "mss_virtual_desktop"}
            item["recommended_for_bound_window"] = (item["bound_window_compatible"]
                and item["pixel_source"] == "WINDOW_SURFACE" and item["cpu_visual_evidence"]
                and item["readiness"]["status"] == "READY")
            item["observation_profile_source_kinds"] = [
                kind for kind, coordinates in (("window_client", "window_client"), ("virtual_desktop", "screen"))
                if kind in source_kinds and coordinates in coordinate_spaces
            ]
            captures.append(item)

        return {
            "schema": GAMEPLAY_IO_PROFILE_SCHEMA,
            "contract": GAMEPLAY_IO_PROFILE_CONTRACT,
            "capture_providers": captures,
            "output_backends": outputs,
            "automatic_backend_selection": False,
            "silent_fallback": False,
            "dispatch_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "capture_authority": False,
        }

    def author_observation_profile(self, *, provider_id: str, source_kind: str = "window_client") -> dict[str, Any]:
        provider_id = str(provider_id or "").strip()
        catalog = self.catalog()
        match = next(
            (
                dict(item)
                for item in list(catalog["capture_providers"])
                if str(item.get("provider_id", "") or "") == provider_id
            ),
            None,
        )
        if match is None:
            raise GameplayIOProfileError("GAMEPLAY_CAPTURE_PROVIDER_NOT_FOUND")
        if source_kind not in {"window_client", "virtual_desktop"} or source_kind not in match["source_kinds"]:
            raise GameplayIOProfileError("GAMEPLAY_CAPTURE_PROVIDER_NOT_BOUND_WINDOW_COMPATIBLE")
        coordinate_space = "window_client" if source_kind == "window_client" else "screen"
        if coordinate_space not in match["coordinate_spaces"]:
            raise GameplayIOProfileError("GAMEPLAY_CAPTURE_PROVIDER_COORDINATES_UNSUPPORTED")

        # Templates are product-owned source assets. Authored outputs belong to
        # project_root, but an external Koyori Project is not expected to carry
        # the application's examples/ tree.
        template = self.template_root / (_CAPTURE_TEMPLATE_RELATIVE if source_kind == "window_client" else _DESKTOP_CAPTURE_TEMPLATE_RELATIVE)
        project = load_blueprint_v2(template)
        payload = project.to_dict()
        suffix = _slug(provider_id)
        source_resource_id = f"capture_source_gameplay_primary_{suffix}"
        source_domain_id = f"capture_source:gameplay_primary_{suffix}"
        transport_resource_id = f"capture_transport_gameplay_primary_{suffix}"
        transport_domain_id = f"capture_transport:gameplay_primary_{suffix}"

        for node in payload.get("nodes", []):
            if node.get("id") == "capture_source_resource":
                node["title"] = f"Gameplay Primary Window CaptureSource · {provider_id}"
                node["params"] = {"resource_id": source_resource_id}
                node["note"] = (
                    "Backend-neutral ProductWindowTarget primary source for the "
                    f"explicit {provider_id} transport."
                )
            elif node.get("id") == "capture_transport":
                node["title"] = f"Gameplay {provider_id} CaptureTransport"
                node["params"] = {"resource_id": transport_resource_id}
                node["note"] = "Explicit selected gameplay capture provider; no fallback."
            elif node.get("id") == "scene":
                node["title"] = f"Gameplay {provider_id} Frame Probe"
                # CaptureSource identity is compiled from the same explicit
                # resource edge used by Blueprint Workbench authoring.
                node.setdefault("params", {})["capture_source_id"] = ""
                profile = node["params"].get("perception_profile", {})
                if isinstance(profile, dict):
                    profile["source_id"] = f"gameplay_primary_{suffix}"
                    profile["coordinate_space"] = coordinate_space
            elif node.get("id") == "done":
                node.setdefault("params", {})["message"] = (
                    f"primary ProductWindowTarget {provider_id} observation complete"
                )

        resources = list(payload.get("resources", []) or [])
        replaced = False
        for resource in resources:
            if resource.get("resource_type") == "capture_source":
                resource["id"] = source_resource_id
                resource["name"] = f"Koyori Gameplay primary window · {provider_id}"
                value = resource.get("value", {})
                value = dict(value) if isinstance(value, Mapping) else {}
                value["source_id"] = source_domain_id
                value.update(source_kind=source_kind, coordinate_space=coordinate_space,
                             target_role="primary" if source_kind == "window_client" else "")
                resource["value"] = value
                resource["note"] = (
                    "Runtime target identity comes only from ProductWindowTarget "
                    "target_role=primary; no saved HWND/title/process identity."
                )
            elif resource.get("resource_type") == "capture_transport":
                resource["id"] = transport_resource_id
                resource["name"] = f"Koyori Gameplay {provider_id} transport"
                resource["value"] = {
                    "schema": "capture_transport_resource_v0_1",
                    "transport_id": transport_domain_id,
                    "provider_id": provider_id,
                    "enabled": True,
                    "allow_real_capture": True,
                    "fallback_policy": "none",
                    "settings": {},
                    "resource_revision": "rev-0001",
                }
                resource["note"] = "Explicit Gameplay Trial capture selection. No fallback."
                replaced = True
        if not replaced:
            raise GameplayIOProfileError("GAMEPLAY_CAPTURE_TEMPLATE_TRANSPORT_MISSING")

        edges = [
            item
            for item in list(payload.get("edges", []) or [])
            if item.get("id") != "r_capture_source"
            and not (
                item.get("kind") == "resource"
                and item.get("dst_node") == "scene"
                and item.get("dst_port") == "capture_source"
            )
        ]
        edges.append(
            {
                "id": "r_capture_source",
                "kind": "resource",
                "src_node": "capture_source_resource",
                "src_port": "capture_source",
                "dst_node": "scene",
                "dst_port": "capture_source",
                "enabled": True,
                "label": "",
                "note": "",
            }
        )
        payload["edges"] = edges

        payload["name"] = f"Koyori Gameplay Primary Window {provider_id}"
        payload.setdefault("meta", {})["capture_backend"] = provider_id
        payload["meta"]["gameplay_io_profile_selection"] = True
        payload["meta"]["automatic_backend_selection"] = False
        payload["meta"]["fallback"] = False
        payload["meta"]["gameplay_observation_authoring_mode"] = "quick_capture_profile"
        payload["meta"]["resource_graph_capture_parity"] = True
        if source_kind == "virtual_desktop":
            payload["meta"].pop("product_window_target_environment", None)
            payload["meta"]["product_window_target_role"] = ""

        authored = type(project).from_dict(payload)
        # A newly authored standalone Blueprint must also be registrable by the
        # existing Project asset owner; templates are not its persistent identity.
        from automation_studio.project_editing_identity import assign_new_project_editing_identity
        observation_identity = {
            "provider_id": provider_id,
            "template_sha256": "sha256:" + sha256(template.read_bytes()).hexdigest(),
            "project_identity_version": 1,
        }
        assign_new_project_editing_identity(authored, uid_factory=lambda: sha256(
            (str(self.project_root) + json.dumps(observation_identity, sort_keys=True)).encode("utf-8")
        ).hexdigest()[:32])
        out = (
            self.project_root
            / "generated_blueprints"
            / "gameplay_io"
            / "observation"
            / f"primary_window_{_slug(provider_id)}.{_hash12(observation_identity)}.blueprint_v2.json"
        ).resolve(strict=False)
        out.parent.mkdir(parents=True, exist_ok=True)
        evidence = _compiled_ok(authored, self.node_registry, out)
        if out.exists():
            if load_blueprint_v2(out).to_dict() != authored.to_dict():
                raise GameplayIOProfileError("GAMEPLAY_CAPTURE_PROFILE_EXISTING_ASSET_CHANGED")
        else:
            save_blueprint_v2(authored, out)
        return {
            "schema": GAMEPLAY_IO_PROFILE_SCHEMA,
            "contract": GAMEPLAY_IO_PROFILE_CONTRACT,
            "ok": True,
            "kind": "observation_profile",
            "provider_id": provider_id,
            "blueprint_path": out.as_posix(),
            **evidence,
            "dispatch_authority": False,
            "capture_authority": False,
            "automatic_backend_selection": False,
            "resource_graph_capture_parity": True,
            "observer_attached": False,
            "observation_mode": "frame_probe_only",
        }

    def author_meter_observation_profile(
        self,
        *,
        provider_id: str,
        measurement_key: str,
        target_rgb: list[int] | tuple[int, int, int],
        tolerance: int,
        sample_region: Mapping[str, Any],
        source_blueprint_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Add one generic RGB-coverage meter to a normal Gameplay Observation graph.

        If source_blueprint_path already carries an ObserverProfile (for example a
        reviewed YOLO profile), that exact profile is preserved and the meter observer
        is appended to its observer list. Otherwise this method reuses the normal
        capture-only quick profile and attaches one ordinary ObserverProfile resource.

        This remains authoring only: standard Blueprint validation/compiler truth,
        Resident observation, the unique Runner, and existing Capture/Input authorities
        are unchanged.
        """

        import re

        key = str(measurement_key or "").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", key):
            raise GameplayIOProfileError("GAMEPLAY_METER_MEASUREMENT_KEY_INVALID")

        if not isinstance(target_rgb, (list, tuple)) or len(target_rgb) != 3:
            raise GameplayIOProfileError("GAMEPLAY_METER_TARGET_RGB_INVALID")
        rgb: list[int] = []
        for item in target_rgb:
            if isinstance(item, bool):
                raise GameplayIOProfileError("GAMEPLAY_METER_TARGET_RGB_INVALID")
            try:
                channel = int(item)
            except (TypeError, ValueError) as exc:
                raise GameplayIOProfileError("GAMEPLAY_METER_TARGET_RGB_INVALID") from exc
            if channel < 0 or channel > 255:
                raise GameplayIOProfileError("GAMEPLAY_METER_TARGET_RGB_INVALID")
            rgb.append(channel)

        if isinstance(tolerance, bool):
            raise GameplayIOProfileError("GAMEPLAY_METER_TOLERANCE_INVALID")
        try:
            exact_tolerance = int(tolerance)
        except (TypeError, ValueError) as exc:
            raise GameplayIOProfileError("GAMEPLAY_METER_TOLERANCE_INVALID") from exc
        if exact_tolerance < 0 or exact_tolerance > 255:
            raise GameplayIOProfileError("GAMEPLAY_METER_TOLERANCE_INVALID")

        if not isinstance(sample_region, Mapping):
            raise GameplayIOProfileError("GAMEPLAY_METER_SAMPLE_REGION_INVALID")
        if set(sample_region) != {"x", "y", "width", "height"}:
            raise GameplayIOProfileError("GAMEPLAY_METER_SAMPLE_REGION_INVALID")
        region: dict[str, int] = {}
        for name in ("x", "y", "width", "height"):
            raw = sample_region.get(name)
            if isinstance(raw, bool):
                raise GameplayIOProfileError("GAMEPLAY_METER_SAMPLE_REGION_INVALID")
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise GameplayIOProfileError("GAMEPLAY_METER_SAMPLE_REGION_INVALID") from exc
            if value < 0 or value > 32768:
                raise GameplayIOProfileError("GAMEPLAY_METER_SAMPLE_REGION_INVALID")
            if name in {"width", "height"} and value < 1:
                raise GameplayIOProfileError("GAMEPLAY_METER_SAMPLE_REGION_INVALID")
            region[name] = value

        requested_provider = str(provider_id or "").strip()
        base_inspection: dict[str, Any] = {}
        if source_blueprint_path is not None and str(source_blueprint_path).strip():
            source_path = Path(source_blueprint_path).expanduser().resolve(strict=False)
            if not source_path.is_file():
                raise GameplayIOProfileError("GAMEPLAY_METER_SOURCE_OBSERVATION_BLUEPRINT_MISSING")
            base_inspection = self.inspect_observation_blueprint(
                source_blueprint_path=source_path
            )
            actual_provider = str(base_inspection.get("provider_id", "") or "").strip()
            if not actual_provider:
                raise GameplayIOProfileError("GAMEPLAY_METER_SOURCE_PROVIDER_ID_MISSING")
            if requested_provider and requested_provider != actual_provider:
                raise GameplayIOProfileError("GAMEPLAY_METER_SOURCE_PROVIDER_MISMATCH")
            exact_provider = actual_provider
        else:
            if not requested_provider:
                raise GameplayIOProfileError("GAMEPLAY_METER_PROVIDER_ID_REQUIRED")
            base = self.author_observation_profile(provider_id=requested_provider)
            source_path = Path(
                str(base.get("blueprint_path", "") or "")
            ).expanduser().resolve(strict=False)
            if not source_path.is_file():
                raise GameplayIOProfileError("GAMEPLAY_METER_BASE_OBSERVATION_BLUEPRINT_MISSING")
            base_inspection = self.inspect_observation_blueprint(
                source_blueprint_path=source_path
            )
            exact_provider = requested_provider

        project = load_blueprint_v2(source_path)
        payload = project.to_dict()
        scene_nodes = [
            item
            for item in list(payload.get("nodes", []) or [])
            if item.get("spec") == "orchestrator.scene_state_source"
            and bool(item.get("enabled", True))
        ]
        if len(scene_nodes) != 1:
            raise GameplayIOProfileError("GAMEPLAY_METER_REQUIRES_EXACTLY_ONE_SCENE_STATE_SOURCE")
        scene = scene_nodes[0]
        scene_id = str(scene.get("id", "") or "")
        if not scene_id:
            raise GameplayIOProfileError("GAMEPLAY_METER_SCENE_STATE_SOURCE_ID_MISSING")

        observer_id = f"meter_{key}"
        scene_path = f"measurements.{key}"
        meter_observer = {
            "observer_id": observer_id,
            "observer_type": "rgb_region_coverage",
            "enabled": True,
            "params": {
                "target_rgb": list(rgb),
                "tolerance": exact_tolerance,
                "sample_region": dict(region),
            },
            "output": {
                "kind": "scalar_measurement",
                "scene_path": scene_path,
                "measurement_unit": "ratio",
            },
        }

        existing_observer_profile = _scene_resource_binding(
            project,
            scene_node_id=scene_id,
            port_name="observer_profile",
            expected_resource_type="observer_profile",
            required=False,
        )
        augmented_existing_observer_profile = existing_observer_profile is not None
        preserved_observer_count = 0

        if existing_observer_profile is not None:
            resource_id = str(getattr(existing_observer_profile, "id", "") or "").strip()
            resource_payload = next(
                (
                    item
                    for item in list(payload.get("resources", []) or [])
                    if str(item.get("id", "") or "") == resource_id
                    and item.get("resource_type") == "observer_profile"
                ),
                None,
            )
            if resource_payload is None:
                raise GameplayIOProfileError("GAMEPLAY_METER_EXISTING_OBSERVER_RESOURCE_MISSING")
            observer_value_raw = resource_payload.get("value")
            if not isinstance(observer_value_raw, Mapping):
                raise GameplayIOProfileError("GAMEPLAY_METER_EXISTING_OBSERVER_VALUE_INVALID")
            observer_value = deepcopy(dict(observer_value_raw))
            if str(observer_value.get("coordinate_space", "") or "") != "window_client":
                raise GameplayIOProfileError("GAMEPLAY_METER_EXISTING_OBSERVER_COORDINATE_SPACE_MISMATCH")
            existing_observers = list(observer_value.get("observers", []) or [])
            if any(not isinstance(item, Mapping) for item in existing_observers):
                raise GameplayIOProfileError("GAMEPLAY_METER_EXISTING_OBSERVER_LIST_INVALID")

            existing_ids = {
                str(item.get("observer_id", "") or "").strip()
                for item in existing_observers
            }
            if observer_id in existing_ids:
                raise GameplayIOProfileError("GAMEPLAY_METER_OBSERVER_ID_CONFLICT")

            existing_paths = [
                str(dict(item.get("output", {}) or {}).get("scene_path", "") or "").strip()
                for item in existing_observers
                if isinstance(item.get("output"), Mapping)
            ]
            if any(
                path
                and (
                    path == scene_path
                    or path.startswith(scene_path + ".")
                    or scene_path.startswith(path + ".")
                )
                for path in existing_paths
            ):
                raise GameplayIOProfileError("GAMEPLAY_METER_SCENE_PATH_CONFLICT")

            preserved_observer_count = len(existing_observers)
            observer_value["observation_mode"] = "observer_scene"
            observer_value.setdefault("observer_evaluation_mode", "all")
            observer_value["observers"] = [
                deepcopy(dict(item)) for item in existing_observers
            ] + [meter_observer]
            resource_payload["value"] = observer_value
        else:
            resource_id = f"observer_profile_gameplay_meter_{key}"
            observer_node_id = "gameplay_meter_observer_profile"
            if any(
                str(item.get("id", "") or "") == observer_node_id
                for item in payload.get("nodes", [])
            ):
                raise GameplayIOProfileError("GAMEPLAY_METER_OBSERVER_NODE_CONFLICT")
            if any(
                str(item.get("id", "") or "") == resource_id
                for item in payload.get("resources", [])
            ):
                raise GameplayIOProfileError("GAMEPLAY_METER_OBSERVER_RESOURCE_CONFLICT")

            observer_value = {
                "schema_version": "unified_perception_profile_v0_2",
                "profile_id": resource_id,
                "source_id": f"gameplay_meter_{key}",
                "coordinate_space": "window_client",
                "frame_max_age_ms": 5000,
                "event_ttl_ms": 5000,
                "state_ttl_ms": 5000,
                "target_loss_tolerance_frames": 0,
                "minimum_confidence": 0.0,
                "observation_mode": "observer_scene",
                "observer_evaluation_mode": "all",
                "observers": [meter_observer],
                "diagnostics": {"telemetry": {"enabled": False}},
                "capture_backend": {},
                "scope": {},
                "model_binding": {},
            }
            payload.setdefault("resources", []).append(
                {
                    "id": resource_id,
                    "resource_type": "observer_profile",
                    "name": f"Gameplay Meter · {key}",
                    "value": observer_value,
                    "enabled": True,
                    "note": (
                        "Generic rgb_region_coverage scalar meter authored by Gameplay Trial. "
                        "No game-specific runtime semantics."
                    ),
                }
            )
            payload.setdefault("nodes", []).append(
                {
                    "id": observer_node_id,
                    "spec": "resource.observer_profile",
                    "title": f"Gameplay Meter Observer · {key}",
                    "position": {"x": 0.0, "y": 270.0},
                    "params": {"resource_id": resource_id},
                    "enabled": True,
                    "note": "Ordinary ObserverProfile Resource NodeSpec reference.",
                    "ui": {},
                }
            )
            payload.setdefault("edges", []).append(
                {
                    "id": "r_gameplay_meter_observer_profile",
                    "kind": "resource",
                    "src_node": observer_node_id,
                    "src_port": "observer_profile",
                    "dst_node": scene_id,
                    "dst_port": "observer_profile",
                    "enabled": True,
                    "label": "",
                    "note": "",
                }
            )

        scene["title"] = f"Gameplay {exact_provider} Meter-Augmented Observation"
        payload["name"] = f"Koyori Gameplay Meter {key} · {exact_provider}"
        meta = payload.setdefault("meta", {})
        meta["gameplay_observation_authoring_mode"] = "generic_rgb_coverage_meter"
        meta["gameplay_meter_measurement_key"] = key
        meta["gameplay_meter_scene_path"] = scene_path
        meta["gameplay_meter_observer_type"] = "rgb_region_coverage"
        meta["gameplay_meter_augmented_existing_observer_profile"] = bool(
            augmented_existing_observer_profile
        )
        meta["resource_graph_observer_parity"] = True
        meta["frame_probe_only"] = False

        identity = {
            "provider_id": exact_provider,
            "measurement_key": key,
            "target_rgb": list(rgb),
            "tolerance": exact_tolerance,
            "sample_region": dict(region),
            "source_blueprint_sha256": "sha256:" + sha256(source_path.read_bytes()).hexdigest(),
        }
        authored = type(project).from_dict(payload)
        # Meter augmentation writes a distinct Saved Blueprint file.  Preserve
        # the source's runtime/model metadata, but never preserve its editing
        # identity: PJF2/PJF5 must be able to index/select the derived asset
        # independently from the source Observation Blueprint.
        assign_new_project_editing_identity(
            authored,
            uid_factory=lambda: _derived_project_uid(
                {"kind": "meter_observation_profile", **identity}
            ),
        )
        out = (
            self.project_root
            / "generated_blueprints"
            / "gameplay_io"
            / "observation"
            / f"meter_{_slug(key)}_{_slug(exact_provider)}.{_hash12(identity)}.blueprint_v2.json"
        ).resolve(strict=False)
        out.parent.mkdir(parents=True, exist_ok=True)
        inherited_model_artifacts = _inherit_relative_model_artifacts(
            source_blueprint_path=source_path,
            target_blueprint_path=out,
            project=authored,
        )
        evidence = _compiled_ok(authored, self.node_registry, out)
        save_blueprint_v2(authored, out)
        inspection = self.inspect_observation_blueprint(source_blueprint_path=out)
        if inspection.get("observer_attached") is not True:
            raise GameplayIOProfileError("GAMEPLAY_METER_OBSERVER_ATTACHMENT_NOT_COMPILED")
        if str(inspection.get("observer_profile_resource_id", "") or "") != resource_id:
            raise GameplayIOProfileError("GAMEPLAY_METER_OBSERVER_PROFILE_IDENTITY_DRIFT")

        return {
            "schema": GAMEPLAY_IO_PROFILE_SCHEMA,
            "contract": GAMEPLAY_IO_PROFILE_CONTRACT,
            "ok": True,
            "kind": "meter_observation_profile",
            "provider_id": exact_provider,
            "source_blueprint_path": source_path.as_posix(),
            "blueprint_path": out.as_posix(),
            "measurement_key": key,
            "scene_path": scene_path,
            "observer_id": observer_id,
            "observer_profile_resource_id": resource_id,
            "target_rgb": list(rgb),
            "tolerance": exact_tolerance,
            "sample_region": dict(region),
            "measurement_unit": "ratio",
            "observer_type": "rgb_region_coverage",
            "observer_attached": True,
            "observation_mode": "observer_scene",
            "augmented_existing_observer_profile": bool(
                augmented_existing_observer_profile
            ),
            "preserved_observer_count": int(preserved_observer_count),
            "observer_count_after": int(preserved_observer_count + 1),
            "inherited_model_artifact_count": len(inherited_model_artifacts),
            "inherited_model_artifacts": inherited_model_artifacts,
            "resource_local_model_artifact_continuity": True,
            "resource_graph_capture_parity": True,
            "resource_graph_observer_parity": True,
            "dispatch_authority": False,
            "capture_authority": False,
            "runner_authority": False,
            "automatic_backend_selection": False,
            **evidence,
        }

    def author_patch_template_observation_profile(
        self,
        *,
        provider_id: str,
        template_key: str,
        template_rgb: list[list[list[int]]],
        minimum_similarity: float = 0.98,
        anchor_tolerance: int = 24,
        search_region: Mapping[str, Any] | None = None,
        source_blueprint_path: str | Path | None = None,
        entity_role: str = "target",
    ) -> dict[str, Any]:
        """Append one existing generic rgb_patch_template observer.

        This is the product-owned durable authoring seam used by freeze-first
        Canvas template candidates.  Pixel extraction/selection is not owned
        here; this service only validates the bounded immutable patch and writes
        a normal Saved Blueprint v2 through the same validation/compiler path as
        every other Gameplay Observation profile.
        """

        import re

        key = str(template_key or "").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", key):
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_KEY_INVALID")

        if not isinstance(template_rgb, list) or not template_rgb or len(template_rgb) > 64:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_RGB_INVALID")
        normalized_template: list[list[list[int]]] = []
        row_width = 0
        for raw_row in template_rgb:
            if not isinstance(raw_row, list) or not raw_row or len(raw_row) > 64:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_RGB_INVALID")
            if row_width == 0:
                row_width = len(raw_row)
            elif len(raw_row) != row_width:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_RGB_INVALID")
            row: list[list[int]] = []
            for raw_pixel in raw_row:
                if not isinstance(raw_pixel, list) or len(raw_pixel) != 3:
                    raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_RGB_INVALID")
                pixel: list[int] = []
                for raw_channel in raw_pixel:
                    if isinstance(raw_channel, bool):
                        raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_RGB_INVALID")
                    try:
                        channel = int(raw_channel)
                    except (TypeError, ValueError) as exc:
                        raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_RGB_INVALID") from exc
                    if channel < 0 or channel > 255:
                        raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_RGB_INVALID")
                    pixel.append(channel)
                row.append(pixel)
            normalized_template.append(row)

        try:
            similarity = float(minimum_similarity)
        except (TypeError, ValueError) as exc:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SIMILARITY_INVALID") from exc
        if similarity < 0.0 or similarity > 1.0:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SIMILARITY_INVALID")
        if isinstance(anchor_tolerance, bool):
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_ANCHOR_TOLERANCE_INVALID")
        try:
            exact_anchor_tolerance = int(anchor_tolerance)
        except (TypeError, ValueError) as exc:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_ANCHOR_TOLERANCE_INVALID") from exc
        if exact_anchor_tolerance < 0 or exact_anchor_tolerance > 255:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_ANCHOR_TOLERANCE_INVALID")

        exact_search_region: dict[str, int] | None = None
        if search_region not in (None, {}, []):
            if not isinstance(search_region, Mapping) or set(search_region) != {
                "x", "y", "width", "height"
            }:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SEARCH_REGION_INVALID")
            exact_search_region = {}
            for name in ("x", "y", "width", "height"):
                raw = search_region.get(name)
                if isinstance(raw, bool):
                    raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SEARCH_REGION_INVALID")
                try:
                    value = int(raw)
                except (TypeError, ValueError) as exc:
                    raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SEARCH_REGION_INVALID") from exc
                if value < 0 or value > 32768:
                    raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SEARCH_REGION_INVALID")
                if name in {"width", "height"} and value < 1:
                    raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SEARCH_REGION_INVALID")
                exact_search_region[name] = value

        role = str(entity_role or "").strip()
        if role not in {"player", "target", "entity"}:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_ENTITY_ROLE_INVALID")

        requested_provider = str(provider_id or "").strip()
        base_inspection: dict[str, Any] = {}
        if source_blueprint_path is not None and str(source_blueprint_path).strip():
            source_path = Path(source_blueprint_path).expanduser().resolve(strict=False)
            if not source_path.is_file():
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SOURCE_OBSERVATION_BLUEPRINT_MISSING")
            base_inspection = self.inspect_observation_blueprint(
                source_blueprint_path=source_path
            )
            actual_provider = str(base_inspection.get("provider_id", "") or "").strip()
            if not actual_provider:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SOURCE_PROVIDER_ID_MISSING")
            if requested_provider and requested_provider != actual_provider:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SOURCE_PROVIDER_MISMATCH")
            exact_provider = actual_provider
        else:
            if not requested_provider:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_PROVIDER_ID_REQUIRED")
            base = self.author_observation_profile(provider_id=requested_provider)
            source_path = Path(
                str(base.get("blueprint_path", "") or "")
            ).expanduser().resolve(strict=False)
            if not source_path.is_file():
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_BASE_OBSERVATION_BLUEPRINT_MISSING")
            base_inspection = self.inspect_observation_blueprint(
                source_blueprint_path=source_path
            )
            exact_provider = requested_provider

        project = load_blueprint_v2(source_path)
        payload = project.to_dict()
        scene_nodes = [
            item
            for item in list(payload.get("nodes", []) or [])
            if item.get("spec") == "orchestrator.scene_state_source"
            and bool(item.get("enabled", True))
        ]
        if len(scene_nodes) != 1:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_REQUIRES_EXACTLY_ONE_SCENE_STATE_SOURCE")
        scene = scene_nodes[0]
        scene_id = str(scene.get("id", "") or "")
        if not scene_id:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_SCENE_STATE_SOURCE_ID_MISSING")

        observer_id = f"template_{key}"
        template_observer = {
            "observer_id": observer_id,
            "observer_type": "rgb_patch_template",
            "enabled": True,
            "params": {
                "template_rgb": normalized_template,
                "minimum_similarity": similarity,
                "anchor_tolerance": exact_anchor_tolerance,
                "search_region": (
                    dict(exact_search_region)
                    if exact_search_region is not None
                    else None
                ),
            },
            "output": {
                "kind": "entity_position",
                "entity_role": role,
                "entity_id": key,
            },
        }

        existing_observer_profile = _scene_resource_binding(
            project,
            scene_node_id=scene_id,
            port_name="observer_profile",
            expected_resource_type="observer_profile",
            required=False,
        )
        augmented_existing_observer_profile = existing_observer_profile is not None
        preserved_observer_count = 0

        if existing_observer_profile is not None:
            resource_id = str(getattr(existing_observer_profile, "id", "") or "").strip()
            resource_payload = next(
                (
                    item
                    for item in list(payload.get("resources", []) or [])
                    if str(item.get("id", "") or "") == resource_id
                    and item.get("resource_type") == "observer_profile"
                ),
                None,
            )
            if resource_payload is None:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_EXISTING_OBSERVER_RESOURCE_MISSING")
            observer_value_raw = resource_payload.get("value")
            if not isinstance(observer_value_raw, Mapping):
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_EXISTING_OBSERVER_VALUE_INVALID")
            observer_value = deepcopy(dict(observer_value_raw))
            if str(observer_value.get("coordinate_space", "") or "") != "window_client":
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_EXISTING_OBSERVER_COORDINATE_SPACE_MISMATCH")
            existing_observers = list(observer_value.get("observers", []) or [])
            if any(not isinstance(item, Mapping) for item in existing_observers):
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_EXISTING_OBSERVER_LIST_INVALID")

            existing_ids = {
                str(item.get("observer_id", "") or "").strip()
                for item in existing_observers
            }
            if observer_id in existing_ids:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_OBSERVER_ID_CONFLICT")
            existing_entities = {
                (
                    str(dict(item.get("output", {}) or {}).get("entity_role", "") or ""),
                    str(dict(item.get("output", {}) or {}).get("entity_id", "") or ""),
                )
                for item in existing_observers
                if isinstance(item.get("output"), Mapping)
                and str(dict(item.get("output", {}) or {}).get("kind", "") or "")
                == "entity_position"
            }
            if (role, key) in existing_entities:
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_ENTITY_ID_CONFLICT")

            preserved_observer_count = len(existing_observers)
            observer_value["observation_mode"] = "observer_scene"
            observer_value.setdefault("observer_evaluation_mode", "all")
            observer_value["observers"] = [
                deepcopy(dict(item)) for item in existing_observers
            ] + [template_observer]
            resource_payload["value"] = observer_value
        else:
            resource_id = f"observer_profile_gameplay_template_{key}"
            observer_node_id = "gameplay_template_observer_profile"
            if any(
                str(item.get("id", "") or "") == observer_node_id
                for item in payload.get("nodes", [])
            ):
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_OBSERVER_NODE_CONFLICT")
            if any(
                str(item.get("id", "") or "") == resource_id
                for item in payload.get("resources", [])
            ):
                raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_OBSERVER_RESOURCE_CONFLICT")

            observer_value = {
                "schema_version": "unified_perception_profile_v0_2",
                "profile_id": resource_id,
                "source_id": f"gameplay_template_{key}",
                "coordinate_space": "window_client",
                "frame_max_age_ms": 5000,
                "event_ttl_ms": 5000,
                "state_ttl_ms": 5000,
                "target_loss_tolerance_frames": 0,
                "minimum_confidence": 0.0,
                "observation_mode": "observer_scene",
                "observer_evaluation_mode": "all",
                "observers": [template_observer],
                "diagnostics": {"telemetry": {"enabled": False}},
                "capture_backend": {},
                "scope": {},
                "model_binding": {},
            }
            payload.setdefault("resources", []).append(
                {
                    "id": resource_id,
                    "resource_type": "observer_profile",
                    "name": f"Gameplay Template · {key}",
                    "value": observer_value,
                    "enabled": True,
                    "note": (
                        "Generic rgb_patch_template observer authored through Gameplay I/O. "
                        "The Canvas owns no durable resource writer."
                    ),
                }
            )
            payload.setdefault("nodes", []).append(
                {
                    "id": observer_node_id,
                    "spec": "resource.observer_profile",
                    "title": f"Gameplay Template Observer · {key}",
                    "position": {"x": 0.0, "y": 270.0},
                    "params": {"resource_id": resource_id},
                    "enabled": True,
                    "note": "Ordinary ObserverProfile Resource NodeSpec reference.",
                    "ui": {},
                }
            )
            payload.setdefault("edges", []).append(
                {
                    "id": "r_gameplay_template_observer_profile",
                    "kind": "resource",
                    "src_node": observer_node_id,
                    "src_port": "observer_profile",
                    "dst_node": scene_id,
                    "dst_port": "observer_profile",
                    "enabled": True,
                    "label": "",
                    "note": "",
                }
            )

        scene["title"] = f"Gameplay {exact_provider} Template-Augmented Observation"
        payload["name"] = f"Koyori Gameplay Template {key} · {exact_provider}"
        meta = payload.setdefault("meta", {})
        meta["gameplay_observation_authoring_mode"] = "generic_rgb_patch_template"
        meta["gameplay_template_key"] = key
        meta["gameplay_template_observer_type"] = "rgb_patch_template"
        meta["gameplay_template_entity_role"] = role
        meta["gameplay_template_augmented_existing_observer_profile"] = bool(
            augmented_existing_observer_profile
        )
        meta["resource_graph_observer_parity"] = True
        meta["frame_probe_only"] = False

        template_sha256 = "sha256:" + sha256(
            _canonical_json(normalized_template).encode("utf-8")
        ).hexdigest()
        identity = {
            "provider_id": exact_provider,
            "template_key": key,
            "template_sha256": template_sha256,
            "minimum_similarity": similarity,
            "anchor_tolerance": exact_anchor_tolerance,
            "search_region": dict(exact_search_region or {}),
            "entity_role": role,
            "source_blueprint_sha256": "sha256:" + sha256(source_path.read_bytes()).hexdigest(),
        }
        authored = type(project).from_dict(payload)
        assign_new_project_editing_identity(
            authored,
            uid_factory=lambda: _derived_project_uid(
                {"kind": "patch_template_observation_profile", **identity}
            ),
        )
        out = (
            self.project_root
            / "generated_blueprints"
            / "gameplay_io"
            / "observation"
            / f"template_{_slug(key)}_{_slug(exact_provider)}.{_hash12(identity)}.blueprint_v2.json"
        ).resolve(strict=False)
        out.parent.mkdir(parents=True, exist_ok=True)
        inherited_model_artifacts = _inherit_relative_model_artifacts(
            source_blueprint_path=source_path,
            target_blueprint_path=out,
            project=authored,
        )
        evidence = _compiled_ok(authored, self.node_registry, out)
        save_blueprint_v2(authored, out)
        inspection = self.inspect_observation_blueprint(source_blueprint_path=out)
        if inspection.get("observer_attached") is not True:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_OBSERVER_ATTACHMENT_NOT_COMPILED")
        if str(inspection.get("observer_profile_resource_id", "") or "") != resource_id:
            raise GameplayIOProfileError("GAMEPLAY_TEMPLATE_OBSERVER_PROFILE_IDENTITY_DRIFT")

        return {
            "schema": GAMEPLAY_IO_PROFILE_SCHEMA,
            "contract": GAMEPLAY_IO_PROFILE_CONTRACT,
            "ok": True,
            "kind": "patch_template_observation_profile",
            "provider_id": exact_provider,
            "source_blueprint_path": source_path.as_posix(),
            "blueprint_path": out.as_posix(),
            "template_key": key,
            "template_sha256": template_sha256,
            "observer_id": observer_id,
            "observer_profile_resource_id": resource_id,
            "observer_type": "rgb_patch_template",
            "entity_role": role,
            "entity_id": key,
            "template_width": int(row_width),
            "template_height": int(len(normalized_template)),
            "minimum_similarity": similarity,
            "anchor_tolerance": exact_anchor_tolerance,
            "search_region": dict(exact_search_region or {}),
            "observer_attached": True,
            "observation_mode": "observer_scene",
            "augmented_existing_observer_profile": bool(
                augmented_existing_observer_profile
            ),
            "preserved_observer_count": int(preserved_observer_count),
            "observer_count_after": int(preserved_observer_count + 1),
            "inherited_model_artifact_count": len(inherited_model_artifacts),
            "inherited_model_artifacts": inherited_model_artifacts,
            "resource_local_model_artifact_continuity": True,
            "resource_graph_capture_parity": True,
            "resource_graph_observer_parity": True,
            "dispatch_authority": False,
            "capture_authority": False,
            "runner_authority": False,
            "automatic_backend_selection": False,
            **evidence,
        }

    def author_dynamic_scene_entity_target(
        self,
        *,
        source_blueprint_path: str | Path,
        entity_id: str,
        entity_role: str,
        source_observer_ids: list[str] | tuple[str, ...] = (),
        observation_layer_paths: list[str] | tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Materialize one fresh SceneState semantic entity into a dynamic ActionTarget graph.

        The durable graph stores only semantic identity and ordinary NodeSpec wiring.
        Runtime coordinates are selected from the fresh SceneState entities collection
        and converted through the existing target.from_structured_geometry bridge.
        No current Canvas bbox/point, RuntimePlan, Runner or input authority is persisted.
        """

        source_path = Path(source_blueprint_path).expanduser().resolve(strict=False)
        if not source_path.is_file():
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_SOURCE_OBSERVATION_BLUEPRINT_MISSING"
            )

        entity = str(entity_id or "").strip()
        if not entity or len(entity) > 256:
            raise GameplayIOProfileError("GAMEPLAY_DYNAMIC_TARGET_ENTITY_ID_INVALID")
        role = str(entity_role or "").strip()
        if role not in {"player", "target", "entity"}:
            raise GameplayIOProfileError("GAMEPLAY_DYNAMIC_TARGET_ENTITY_ROLE_INVALID")

        requested_observer_ids = tuple(
            dict.fromkeys(
                str(item or "").strip()
                for item in source_observer_ids
                if str(item or "").strip()
            )
        )
        if len(requested_observer_ids) > 64:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_SOURCE_OBSERVER_IDS_INVALID"
            )

        inspection = self.inspect_observation_blueprint(
            source_blueprint_path=source_path
        )
        if inspection.get("observer_attached") is not True:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_OBSERVER_PROFILE_REQUIRED"
            )
        coordinate_space = str(inspection.get("coordinate_space", "") or "").strip()
        if coordinate_space not in {"screen", "window_client", "capture", "region"}:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_COORDINATE_SPACE_UNSUPPORTED"
            )

        project = load_blueprint_v2(source_path)
        normalized_layer_paths = tuple(
            Path(item).expanduser().resolve(strict=False)
            for item in observation_layer_paths
            if str(item or "").strip()
        )
        layer_composition: dict[str, Any] = {
            "active": False,
            "layer_count": 0,
            "layers": [],
        }
        if normalized_layer_paths:
            project, layer_composition = compose_observation_authoring_layers(
                project,
                source_blueprint_path=source_path,
                layer_paths=normalized_layer_paths,
            )
        payload = project.to_dict()
        meta = dict(payload.get("meta", {}) or {})
        if meta.get("gameplay_dynamic_scene_entity_target_authored") is True:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_ALREADY_AUTHORED"
            )

        scene_nodes = [
            item
            for item in list(payload.get("nodes", []) or [])
            if item.get("spec") == "orchestrator.scene_state_source"
            and bool(item.get("enabled", True))
        ]
        if len(scene_nodes) != 1:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_REQUIRES_EXACTLY_ONE_SCENE_STATE_SOURCE"
            )
        scene = scene_nodes[0]
        scene_id = str(scene.get("id", "") or "").strip()
        if not scene_id:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_SCENE_STATE_SOURCE_ID_MISSING"
            )
        scene_params = dict(scene.get("params", {}) or {})
        if scene_params.get("required_fresh") is not True:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_FRESH_SCENE_REQUIRED"
            )

        observer_resource_id = str(
            inspection.get("observer_profile_resource_id", "") or ""
        ).strip()
        observer_resource = next(
            (
                item
                for item in list(payload.get("resources", []) or [])
                if str(item.get("id", "") or "") == observer_resource_id
                and item.get("resource_type") == "observer_profile"
                and bool(item.get("enabled", True))
            ),
            None,
        )
        if observer_resource is None:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_OBSERVER_RESOURCE_MISSING"
            )
        observer_value = observer_resource.get("value")
        if not isinstance(observer_value, Mapping):
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_OBSERVER_VALUE_INVALID"
            )
        observer_rows = [
            dict(item)
            for item in list(observer_value.get("observers", []) or [])
            if isinstance(item, Mapping) and bool(item.get("enabled", True))
        ]
        matching_observer_ids: list[str] = []
        for observer in observer_rows:
            output = observer.get("output")
            if not isinstance(output, Mapping):
                continue
            if str(output.get("kind", "") or "") != "entity_position":
                continue
            if str(output.get("entity_role", "") or "") != role:
                continue
            if str(output.get("entity_id", "") or "") != entity:
                continue
            observer_id = str(observer.get("observer_id", "") or "").strip()
            if observer_id:
                matching_observer_ids.append(observer_id)
        matching_observer_ids = list(dict.fromkeys(matching_observer_ids))
        if not matching_observer_ids:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_SEMANTIC_OBSERVER_NOT_FOUND"
            )
        if requested_observer_ids and not set(requested_observer_ids).issubset(
            set(matching_observer_ids)
        ):
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_SOURCE_OBSERVER_MISMATCH"
            )

        edges = list(payload.get("edges", []) or [])
        scene_success_edges = [
            item
            for item in edges
            if item.get("kind") == "exec"
            and bool(item.get("enabled", True))
            and item.get("src_node") == scene_id
            and item.get("src_port") == "success"
        ]
        scene_failure_edges = [
            item
            for item in edges
            if item.get("kind") == "exec"
            and bool(item.get("enabled", True))
            and item.get("src_node") == scene_id
            and item.get("src_port") == "failure"
        ]
        if len(scene_success_edges) != 1:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_REQUIRES_EXACTLY_ONE_SCENE_SUCCESS_EDGE"
            )
        if len(scene_failure_edges) != 1:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_REQUIRES_EXACTLY_ONE_SCENE_FAILURE_EDGE"
            )

        old_success = scene_success_edges[0]
        success_dst_node = str(old_success.get("dst_node", "") or "")
        success_dst_port = str(old_success.get("dst_port", "") or "")
        failure_dst_node = str(scene_failure_edges[0].get("dst_node", "") or "")
        failure_dst_port = str(scene_failure_edges[0].get("dst_port", "") or "")
        if not success_dst_node or not success_dst_port or not failure_dst_node or not failure_dst_port:
            raise GameplayIOProfileError(
                "GAMEPLAY_DYNAMIC_TARGET_SCENE_EDGE_INVALID"
            )

        source_sha256 = "sha256:" + sha256(source_path.read_bytes()).hexdigest()
        layer_identity = [
            {
                "layer_id": str(item.get("layer_id", "") or ""),
                "layer_revision": str(item.get("layer_revision", "") or ""),
                "sha256": str(item.get("sha256", "") or ""),
            }
            for item in list(layer_composition.get("layers", []) or [])
            if bool(item.get("enabled", False))
        ]
        identity = {
            "source_blueprint_sha256": source_sha256,
            "entity_id": entity,
            "entity_role": role,
            "source_observer_ids": sorted(requested_observer_ids),
            "coordinate_space": coordinate_space,
            "bridge": "target.from_structured_geometry",
            "observation_layers": layer_identity,
        }
        prefix = "gdt_" + _hash12(identity)
        node_ids = {
            "entities": f"{prefix}_entities",
            "role_filter": f"{prefix}_role_filter",
            "entity_find": f"{prefix}_entity_find",
            "target": f"{prefix}_target",
        }
        existing_node_ids = {
            str(item.get("id", "") or "") for item in list(payload.get("nodes", []) or [])
        }
        if any(node_id in existing_node_ids for node_id in node_ids.values()):
            raise GameplayIOProfileError("GAMEPLAY_DYNAMIC_TARGET_NODE_ID_CONFLICT")

        existing_edge_ids = {
            str(item.get("id", "") or "") for item in edges
        }
        new_edge_ids = {
            "scene_entities": f"e_{prefix}_scene_entities",
            "scene_entities_data": f"d_{prefix}_scene_entities",
            "entities_filter": f"e_{prefix}_entities_filter",
            "entities_filter_data": f"d_{prefix}_entities_filter",
            "filter_find": f"e_{prefix}_filter_find",
            "filter_find_data": f"d_{prefix}_filter_find",
            "find_target": f"e_{prefix}_find_target",
            "find_target_data": f"d_{prefix}_find_target",
            "target_success": f"e_{prefix}_target_success",
            "entities_failure": f"e_{prefix}_entities_failure",
            "filter_failure": f"e_{prefix}_filter_failure",
            "find_failure": f"e_{prefix}_find_failure",
            "target_failure": f"e_{prefix}_target_failure",
        }
        if any(edge_id in existing_edge_ids for edge_id in new_edge_ids.values()):
            raise GameplayIOProfileError("GAMEPLAY_DYNAMIC_TARGET_EDGE_ID_CONFLICT")

        scene_position = dict(scene.get("position", {}) or {})
        base_x = float(scene_position.get("x", 260.0) or 260.0)
        base_y = float(scene_position.get("y", 0.0) or 0.0) + 250.0

        payload.setdefault("nodes", []).extend(
            [
                {
                    "id": node_ids["entities"],
                    "spec": "data.object_get",
                    "title": "SceneState · Entities",
                    "position": {"x": base_x + 260.0, "y": base_y},
                    "params": {
                        "path": "entities",
                        "missing_policy": "failure",
                        "default_value": None,
                    },
                    "enabled": True,
                    "note": "Runtime-only fresh SceneState entity collection; no saved geometry.",
                    "ui": {},
                },
                {
                    "id": node_ids["role_filter"],
                    "spec": "data.collection_filter",
                    "title": f"Filter Semantic Role · {role}",
                    "position": {"x": base_x + 520.0, "y": base_y},
                    "params": {
                        "field_path": "role",
                        "operator": "equals",
                        "expected_value": role,
                        "max_scan": 256,
                        "max_results": 256,
                    },
                    "enabled": True,
                    "note": "Generic bounded semantic filter over already-published SceneState entities.",
                    "ui": {},
                },
                {
                    "id": node_ids["entity_find"],
                    "spec": "data.collection_find",
                    "title": f"Find Entity · {entity}",
                    "position": {"x": base_x + 780.0, "y": base_y},
                    "params": {
                        "field_path": "entity_id",
                        "operator": "equals",
                        "expected_value": entity,
                        "max_scan": 256,
                    },
                    "enabled": True,
                    "note": "Semantic identity only; the runtime entity position remains dynamic.",
                    "ui": {},
                },
                {
                    "id": node_ids["target"],
                    "spec": "target.from_structured_geometry",
                    "title": f"Dynamic ActionTarget · {entity}",
                    "position": {"x": base_x + 1040.0, "y": base_y},
                    "params": {
                        "geometry_path": "position",
                        "geometry_kind": "point",
                        "anchor": "center",
                        "coordinate_space": coordinate_space,
                        "require_evidence": False,
                        "require_evidence_match": True,
                        "offset_x": 0,
                        "offset_y": 0,
                        "max_issue_source_frame_age_ms": 0,
                        "source_label": "scene_state_semantic_entity",
                    },
                    "enabled": True,
                    "note": (
                        "Existing generic structured-geometry bridge. Coordinates come only from "
                        "fresh runtime SceneState; no Canvas bbox/point is persisted."
                    ),
                    "ui": {},
                },
            ]
        )

        payload["edges"] = [
            item for item in edges if item is not old_success
        ] + [
            {
                "id": new_edge_ids["scene_entities"],
                "kind": "exec",
                "src_node": scene_id,
                "src_port": "success",
                "dst_node": node_ids["entities"],
                "dst_port": "exec_in",
                "enabled": True,
                "label": "",
                "note": "",
            },
            {
                "id": new_edge_ids["scene_entities_data"],
                "kind": "data",
                "src_node": scene_id,
                "src_port": "scene_state",
                "dst_node": node_ids["entities"],
                "dst_port": "value",
                "enabled": True,
                "label": "",
                "note": "",
            },
            {
                "id": new_edge_ids["entities_filter"],
                "kind": "exec",
                "src_node": node_ids["entities"],
                "src_port": "success",
                "dst_node": node_ids["role_filter"],
                "dst_port": "exec_in",
                "enabled": True,
                "label": "",
                "note": "",
            },
            {
                "id": new_edge_ids["entities_filter_data"],
                "kind": "data",
                "src_node": node_ids["entities"],
                "src_port": "value",
                "dst_node": node_ids["role_filter"],
                "dst_port": "collection",
                "enabled": True,
                "label": "",
                "note": "",
            },
            {
                "id": new_edge_ids["filter_find"],
                "kind": "exec",
                "src_node": node_ids["role_filter"],
                "src_port": "success",
                "dst_node": node_ids["entity_find"],
                "dst_port": "exec_in",
                "enabled": True,
                "label": "",
                "note": "",
            },
            {
                "id": new_edge_ids["filter_find_data"],
                "kind": "data",
                "src_node": node_ids["role_filter"],
                "src_port": "items",
                "dst_node": node_ids["entity_find"],
                "dst_port": "collection",
                "enabled": True,
                "label": "",
                "note": "",
            },
            {
                "id": new_edge_ids["find_target"],
                "kind": "exec",
                "src_node": node_ids["entity_find"],
                "src_port": "success",
                "dst_node": node_ids["target"],
                "dst_port": "exec_in",
                "enabled": True,
                "label": "",
                "note": "",
            },
            {
                "id": new_edge_ids["find_target_data"],
                "kind": "data",
                "src_node": node_ids["entity_find"],
                "src_port": "item",
                "dst_node": node_ids["target"],
                "dst_port": "record",
                "enabled": True,
                "label": "",
                "note": "",
            },
            {
                "id": new_edge_ids["target_success"],
                "kind": "exec",
                "src_node": node_ids["target"],
                "src_port": "success",
                "dst_node": success_dst_node,
                "dst_port": success_dst_port,
                "enabled": True,
                "label": "",
                "note": "",
            },
            *[
                {
                    "id": new_edge_ids[key],
                    "kind": "exec",
                    "src_node": source_node,
                    "src_port": "failure",
                    "dst_node": failure_dst_node,
                    "dst_port": failure_dst_port,
                    "enabled": True,
                    "label": "",
                    "note": "",
                }
                for key, source_node in (
                    ("entities_failure", node_ids["entities"]),
                    ("filter_failure", node_ids["role_filter"]),
                    ("find_failure", node_ids["entity_find"]),
                    ("target_failure", node_ids["target"]),
                )
            ],
        ]

        payload["name"] = f"Koyori Gameplay Dynamic Target · {entity}"
        meta = payload.setdefault("meta", {})
        meta["gameplay_dynamic_scene_entity_target_authored"] = True
        meta["gameplay_dynamic_target_entity_id"] = entity
        meta["gameplay_dynamic_target_entity_role"] = role
        meta["gameplay_dynamic_target_source_observer_ids"] = list(
            requested_observer_ids or matching_observer_ids
        )
        meta["gameplay_dynamic_target_runtime_bridge"] = (
            "target.from_structured_geometry"
        )
        meta["gameplay_dynamic_target_geometry_path"] = "position"
        meta["gameplay_dynamic_target_static_coordinates_authored"] = False
        meta["gameplay_dynamic_target_source"] = "fresh_scene_state_entities"
        meta["gameplay_dynamic_target_base_observation_sha256"] = source_sha256
        meta["gameplay_dynamic_target_observation_layers"] = layer_identity
        meta["gameplay_dynamic_target_composed_observation"] = bool(layer_identity)

        authored = type(project).from_dict(payload)
        out = (
            self.project_root
            / "generated_blueprints"
            / "gameplay_io"
            / "target"
            / (
                f"scene_entity_{_slug(role)}_{_slug(entity)}."
                f"{_hash12(identity)}.blueprint_v2.json"
            )
        ).resolve(strict=False)
        out.parent.mkdir(parents=True, exist_ok=True)
        inherited_model_artifacts = _inherit_relative_model_artifacts(
            source_blueprint_path=source_path,
            target_blueprint_path=out,
            project=authored,
        )
        evidence = _compiled_ok(authored, self.node_registry, out)
        save_blueprint_v2(authored, out)

        return {
            "schema": GAMEPLAY_IO_PROFILE_SCHEMA,
            "contract": GAMEPLAY_IO_PROFILE_CONTRACT,
            "ok": True,
            "kind": "dynamic_scene_entity_target_graph",
            "provider_id": str(inspection.get("provider_id", "") or ""),
            "source_blueprint_path": source_path.as_posix(),
            "blueprint_path": out.as_posix(),
            "entity_id": entity,
            "entity_role": role,
            "source_observer_ids": list(
                requested_observer_ids or matching_observer_ids
            ),
            "matching_observer_ids": list(matching_observer_ids),
            "coordinate_space": coordinate_space,
            "runtime_bridge": "target.from_structured_geometry",
            "scene_collection_path": "entities",
            "geometry_path": "position",
            "target_node_id": node_ids["target"],
            "static_coordinates_authored": False,
            "static_bbox_authored": False,
            "static_point_authored": False,
            "input_node_added": False,
            "base_observation_sha256": source_sha256,
            "observation_layer_paths": [
                item.as_posix() for item in normalized_layer_paths
            ],
            "observation_layer_composition": {
                "active": bool(layer_identity),
                "layer_count": len(layer_identity),
                "layers": layer_identity,
            },
            "base_blueprint_mutated": False,
            "runtime_model_admission_mutated": False,
            "inherited_model_artifact_count": len(inherited_model_artifacts),
            "inherited_model_artifacts": inherited_model_artifacts,
            "resource_local_model_artifact_continuity": True,
            "dispatch_authority": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            **evidence,
        }

    def author_temporal_observation_profile(
        self, *, source_blueprint_path: str | Path,
        expected_source_blueprint_sha256: str,
        temporal_scene_profile: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Derive a saved resource graph; never mutate the selected user asset.

        This does not copy Runtime Model Admission to the new Blueprint identity,
        adopt the asset, configure a source or start observation.
        """
        from automation_studio.temporal_scene_state import TemporalSceneStateProfile

        source = Path(source_blueprint_path).expanduser().resolve(strict=False)
        expected = str(expected_source_blueprint_sha256).removeprefix("sha256:")
        if not expected or not source.is_file() or _sha256_path(source) != expected:
            raise GameplayIOProfileError("GAMEPLAY_TEMPORAL_SOURCE_CHANGED")
        raw = dict(temporal_scene_profile)
        if set(raw) - set(TemporalSceneStateProfile().to_dict()):
            raise GameplayIOProfileError("GAMEPLAY_TEMPORAL_PROFILE_UNKNOWN_FIELDS")
        profile = TemporalSceneStateProfile.from_dict(raw).to_dict()
        if not profile["enabled"]:
            raise GameplayIOProfileError("GAMEPLAY_TEMPORAL_PROFILE_DISABLED")
        inspection = self.inspect_observation_blueprint(source_blueprint_path=source)
        if _sha256_path(source) != expected:
            raise GameplayIOProfileError("GAMEPLAY_TEMPORAL_SOURCE_CHANGED")
        if not inspection["observer_attached"]:
            raise GameplayIOProfileError("GAMEPLAY_TEMPORAL_OBSERVER_REQUIRED")
        if inspection.get("temporal_scene_profile") == profile:
            return {**inspection, "reused": True, "base_blueprint_mutated": False}
        project = load_blueprint_v2(source)
        payload = project.to_dict()
        scene_id = inspection["scene_state_source_node_id"]
        suffix = _hash12({"source_sha256": expected, "profile": profile})
        resource_id = "temporal_scene_" + suffix
        node_id = "temporal_resource_" + suffix
        payload["resources"].append({"id": resource_id,
            "resource_type": "temporal_scene_profile", "value": profile})
        payload["nodes"].append({"id": node_id, "spec": "resource.temporal_scene_profile",
            "params": {"resource_id": resource_id}})
        payload["edges"] = [edge for edge in payload["edges"]
            if not (edge.get("dst_node") == scene_id and edge.get("dst_port") == "temporal_scene_profile")]
        payload["edges"].append({"id": "temporal_edge_" + suffix,
            "kind": "resource", "src_node": node_id, "src_port": "temporal_scene_profile",
            "dst_node": scene_id, "dst_port": "temporal_scene_profile"})
        for node in payload["nodes"]:
            if node["id"] == scene_id:
                node["params"].pop("temporal_scene_profile_id", None)
                node["params"].pop("temporal_scene_profile", None)
        authored = type(project).from_dict(payload)
        assign_new_project_editing_identity(authored, uid_factory=lambda: _derived_project_uid(
            {"kind": "temporal_observation", "source_sha256": expected, "profile": profile}))
        out = (self.project_root / "generated_blueprints/gameplay_io/observation"
            / f"temporal_{suffix}.blueprint_v2.json").resolve(strict=False)
        out.parent.mkdir(parents=True, exist_ok=True)
        _inherit_relative_model_artifacts(source_blueprint_path=source, target_blueprint_path=out, project=authored)
        _compiled_ok(authored, self.node_registry, out)
        if _sha256_path(source) != expected:
            raise GameplayIOProfileError("GAMEPLAY_TEMPORAL_SOURCE_CHANGED")
        if out.exists():
            if load_blueprint_v2(out).to_dict() != authored.to_dict():
                raise GameplayIOProfileError("GAMEPLAY_TEMPORAL_DERIVED_ASSET_CONFLICT")
        else:
            save_blueprint_v2(authored, out)
        result = self.inspect_observation_blueprint(source_blueprint_path=out)
        if result.get("temporal_scene_profile") != profile:
            raise GameplayIOProfileError("GAMEPLAY_TEMPORAL_COMPILED_PROFILE_MISMATCH")
        return {**result, "base_blueprint_mutated": False,
            "runtime_model_admission_mutated": False, "source_blueprint_sha256": "sha256:" + expected}

    def inspect_observation_blueprint(
        self,
        *,
        source_blueprint_path: str | Path,
    ) -> dict[str, Any]:
        """Validate one Workbench-authored observation Blueprint for Gameplay use.

        Gameplay does not re-author or flatten the graph. It adopts the exact
        Saved Blueprint after proving that SceneStateSource receives explicit
        CaptureSource + CaptureTransport resource edges and, when present, the
        same ObserverProfile resource edge used by Workbench.
        """

        path = Path(source_blueprint_path).expanduser().resolve(strict=False)
        if not path.is_file():
            raise GameplayIOProfileError("GAMEPLAY_OBSERVATION_BLUEPRINT_MISSING")
        project = load_blueprint_v2(path)
        scene_nodes = [
            node
            for node in list(getattr(project, "nodes", []) or [])
            if bool(getattr(node, "enabled", True))
            and str(getattr(node, "spec", "") or "") == "orchestrator.scene_state_source"
        ]
        if len(scene_nodes) != 1:
            raise GameplayIOProfileError(
                "GAMEPLAY_OBSERVATION_REQUIRES_EXACTLY_ONE_SCENE_STATE_SOURCE"
            )
        scene = scene_nodes[0]
        scene_id = str(getattr(scene, "id", "") or "")

        capture_source = _scene_resource_binding(
            project,
            scene_node_id=scene_id,
            port_name="capture_source",
            expected_resource_type="capture_source",
            required=True,
        )
        capture_transport = _scene_resource_binding(
            project,
            scene_node_id=scene_id,
            port_name="capture_transport",
            expected_resource_type="capture_transport",
            required=True,
        )
        observer_profile = _scene_resource_binding(
            project,
            scene_node_id=scene_id,
            port_name="observer_profile",
            expected_resource_type="observer_profile",
            required=False,
        )

        from automation_studio.scene_capture_authoring import (
            build_scene_capture_authoring_catalog,
        )

        catalog = build_scene_capture_authoring_catalog(
            project,
            provider_registry=self.capture_provider_registry,
        )
        source_id = str(getattr(capture_source, "id", "") or "")
        transport_id = str(getattr(capture_transport, "id", "") or "")
        pair = next(
            (
                item
                for item in catalog.candidates
                if item.capture_source_resource_id == source_id
                and item.capture_transport_resource_id == transport_id
            ),
            None,
        )
        if pair is None:
            raise GameplayIOProfileError(
                "GAMEPLAY_OBSERVATION_CAPTURE_SOURCE_TRANSPORT_INCOMPATIBLE"
            )

        # Compile once with the exact Gameplay registry already owned by this
        # service. OC5 must not switch registries merely to obtain read-only fact
        # declarations, because legitimate Project extension nodes must retain the
        # same validation/compile meaning they already had here.
        semantic_plan = _compile_validated_plan(project, self.node_registry, path)
        compiled_scene = next(node for node in semantic_plan.nodes if node.id == scene_id)
        evidence = _compiled_plan_evidence(semantic_plan)
        semantic_contract = semantic_observation_contract_from_plan(
            semantic_plan,
            source_blueprint_path=path,
            blueprint_sha256="sha256:" + _sha256_path(path),
        )
        observer_id = (
            str(getattr(observer_profile, "id", "") or "")
            if observer_profile is not None
            else ""
        )
        return {
            "schema": GAMEPLAY_IO_PROFILE_SCHEMA,
            "contract": GAMEPLAY_IO_PROFILE_CONTRACT,
            "ok": True,
            "kind": "observation_blueprint_adoption",
            "blueprint_path": path.as_posix(),
            "scene_state_source_node_id": scene_id,
            "capture_source_resource_id": source_id,
            "capture_transport_resource_id": transport_id,
            "observer_profile_resource_id": observer_id,
            "observer_attached": bool(observer_id),
            "temporal_scene_profile": deepcopy(compiled_scene.params.get("temporal_scene_profile") or {}),
            "semantic_observation_contract": semantic_contract.to_dict(),
            "declared_semantic_scene_paths": list(
                semantic_contract.declared_semantic_scene_paths
            ),
            "provider_id": pair.provider_id,
            "source_kind": pair.source_kind,
            "coordinate_space": pair.coordinate_space,
            "target_role": pair.target_role,
            "resource_graph_capture_parity": True,
            "resource_graph_observer_parity": bool(observer_id),
            **evidence,
            "dispatch_authority": False,
            "capture_authority": False,
            "runner_authority": False,
            "automatic_backend_selection": False,
        }

    def prepare_output_variant(self, base, *, backend_id: str):
        """Build a reviewable copy without saving it or authorizing dispatch."""
        backend_id = str(backend_id or "").strip()
        catalog = self.catalog()
        descriptor = next(
            (
                dict(item)
                for item in list(catalog["output_backends"])
                if str(item.get("backend_id", "") or "") == backend_id
            ),
            None,
        )
        if descriptor is None:
            raise GameplayIOProfileError("GAMEPLAY_OUTPUT_BACKEND_NOT_FOUND")
        if not bool(descriptor.get("body_key_test_compatible", False)):
            raise GameplayIOProfileError("GAMEPLAY_OUTPUT_BACKEND_NOT_BODY_KEY_TEST_COMPATIBLE")
        readiness_raw = descriptor.get("readiness", {})
        readiness = (
            dict(readiness_raw)
            if isinstance(readiness_raw, Mapping)
            else {}
        )
        if not bool(readiness.get("resource_ready", False)):
            diagnostics = [
                dict(item)
                for item in list(readiness.get("diagnostics", []) or [])
                if isinstance(item, Mapping)
            ]
            diagnostic_text = "|".join(
                (
                    str(item.get("code", "") or "UNKNOWN")
                    + "="
                    + str(item.get("message", "") or "")
                )
                for item in diagnostics[:8]
            )
            raise GameplayIOProfileError(
                "GAMEPLAY_OUTPUT_BACKEND_NOT_RESOURCE_READY:"
                + str(readiness.get("status", "blocked") or "blocked")
                + (":" + diagnostic_text if diagnostic_text else "")
            )

        payload = base.to_dict()
        nodes = list(payload.get("nodes", []) or [])
        body_nodes = [
            item
            for item in nodes
            if item.get("spec") == "input.key_press" and bool(item.get("enabled", True))
        ]
        if len(body_nodes) != 1:
            raise GameplayIOProfileError("GAMEPLAY_OUTPUT_TEST_REQUIRES_ONE_KEY_PRESS")
        body_node = body_nodes[0]
        body_node_id = str(body_node.get("id", "") or "")
        if not body_node_id:
            raise GameplayIOProfileError("GAMEPLAY_OUTPUT_TEST_BODY_NODE_ID_MISSING")

        resource_id = "gameplay_selected_output_transport"
        transport_id = f"output_transport:gameplay_test:{backend_id}"

        payload["nodes"] = [
            item
            for item in nodes
            if item.get("id") != "gameplay_output_transport_resource"
        ]
        payload["nodes"].append(
            {
                "id": "gameplay_output_transport_resource",
                "spec": "resource.output_transport",
                "title": f"Gameplay Output · {backend_id}",
                "position": {"x": -260.0, "y": 120.0},
                "params": {"resource_id": resource_id},
                "enabled": True,
                "note": "Explicit Gameplay Trial output transport selection; no fallback.",
                "ui": {},
            }
        )
        payload["edges"] = [
            item
            for item in list(payload.get("edges", []) or [])
            if item.get("id") != "gameplay_output_transport_edge"
            and not (
                item.get("kind") == "resource"
                and item.get("dst_node") == body_node_id
                and item.get("dst_port") == "output_transport"
            )
        ]
        payload["edges"].append(
            {
                "id": "gameplay_output_transport_edge",
                "kind": "resource",
                "src_node": "gameplay_output_transport_resource",
                "src_port": "output_transport",
                "dst_node": body_node_id,
                "dst_port": "output_transport",
                "enabled": True,
                "label": "",
                "note": "",
            }
        )
        payload["resources"] = [
            item
            for item in list(payload.get("resources", []) or [])
            if item.get("id") != resource_id
        ]
        payload["resources"].append(
            {
                "id": resource_id,
                "resource_type": "output_transport",
                "name": f"Gameplay selected {backend_id}",
                "value": {
                    "schema": "output_transport_resource_v0_1",
                    "transport_id": transport_id,
                    "backend_id": backend_id,
                    "enabled": True,
                    "fallback_policy": "none",
                    "settings": deepcopy(dict(descriptor.get("default_settings", {}) or {})),
                    "resource_revision": "rev-0001",
                },
                "enabled": True,
                "note": "Explicit per-test OutputTransport. No automatic backend selection.",
            }
        )
        payload["name"] = f"{base.name} · {backend_id}"
        payload.setdefault("meta", {})["gameplay_selected_output_backend"] = backend_id
        payload["meta"]["gameplay_io_profile_selection"] = True
        payload["meta"]["automatic_backend_selection"] = False
        payload["meta"]["fallback"] = False

        project = type(base).from_dict(payload)
        return project, transport_id

    def author_output_test_variant(
        self,
        *,
        body_blueprint_path: str | Path,
        backend_id: str,
    ) -> dict[str, Any]:
        backend_id = str(backend_id or "").strip()
        source = Path(body_blueprint_path).expanduser().resolve(strict=False)
        try:
            source.relative_to(self.project_root)
        except ValueError as exc:
            raise GameplayIOProfileError(
                "GAMEPLAY_OUTPUT_TEST_BLUEPRINT_OUTSIDE_PROJECT_ROOT"
            ) from exc
        if not source.is_file():
            raise GameplayIOProfileError("GAMEPLAY_OUTPUT_TEST_BLUEPRINT_MISSING")
        base = load_blueprint_v2(source)
        project, transport_id = self.prepare_output_variant(base, backend_id=backend_id)
        identity = {
            "source_sha256": "sha256:" + sha256(source.read_bytes()).hexdigest(),
            "backend_id": backend_id,
            "settings": project.resources[-1].value["settings"],
        }
        out = (
            self.project_root
            / "generated_blueprints"
            / "gameplay_io"
            / "output_tests"
            / f"{_slug(base.name)}.{_slug(backend_id)}.{_hash12(identity)}.blueprint_v2.json"
        ).resolve(strict=False)
        out.parent.mkdir(parents=True, exist_ok=True)
        evidence = _compiled_ok(project, self.node_registry, out)
        save_blueprint_v2(project, out)
        return {
            "schema": GAMEPLAY_IO_PROFILE_SCHEMA,
            "contract": GAMEPLAY_IO_PROFILE_CONTRACT,
            "ok": True,
            "kind": "output_test_variant",
            "source_blueprint_path": source.as_posix(),
            "backend_id": backend_id,
            "output_transport_id": transport_id,
            "blueprint_path": out.as_posix(),
            **evidence,
            "dispatch_authority": False,
            "input_authority": False,
            "automatic_backend_selection": False,
        }


__all__ = [
    "GAMEPLAY_IO_PROFILE_CONTRACT",
    "GAMEPLAY_IO_PROFILE_SCHEMA",
    "GameplayIOProfileError",
    "GameplayIOProfileService",
]
