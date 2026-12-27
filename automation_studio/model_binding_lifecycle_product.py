from __future__ import annotations

"""TW5 explicit saved-Blueprint ModelResource binding lifecycle product seam.

TW4 created one explicit approved ModelResource -> ObserverProfile binding.  TW5
adds only the lifecycle transitions around an already-bound observer slot:

* explicit human Replace: one healthy current binding -> another exact approved,
  compatible ModelResource;
* explicit human Unbind: one healthy current binding -> no binding.

The old imported ModelResource metadata and immutable artifact are deliberately
retained in the saved Blueprint directory as inactive rollback/history facts.
TW5 does not deprecate approvals, delete artifacts, load or infer models, create
RuntimePlans, run the product Runner, touch Capture/Input, or activate/replace a
runtime model.
"""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any, Mapping
import uuid

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2.models import BlueprintV2Resource
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.model_resource_observer_profile_binding_product import (
    inspect_model_observer_binding_context,
)
from automation_studio.model_resource_registry import (
    MODEL_RESOURCE_TYPE,
    ModelResourceMetadata,
    ModelResourceRegistry,
    resolve_observer_profile_resource,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.unified_perception import UnifiedPerceptionProfile

MODEL_BINDING_LIFECYCLE_SCHEMA = "model_resource_binding_lifecycle_v0_1"
MODEL_BINDING_LIFECYCLE_CONTEXT_SCHEMA = "model_resource_binding_lifecycle_context_v0_1"
MODEL_BINDING_LIFECYCLE_CONTRACT = (
    "explicit_human_existing_observer_binding_replace_or_unbind_exact_current_and_target_identity_cas_"
    "replacement_requires_exact_approved_compatible_modelresource_old_resource_and_artifact_retained_"
    "standard_validator_and_canonical_compiler_no_approval_mutation_no_artifact_delete_no_runtime_run_"
    "no_model_load_no_model_inference_no_runtime_replace_no_capture_no_input_v0_1"
)
MODEL_BINDING_LIFECYCLE_RECEIPT_DIR = "model_resource_lifecycle_receipts"


class ModelBindingLifecycleError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_json(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _safe_component(value: str) -> str:
    token = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip()).strip("._")
    return token or "resource"


def _observer_profile_resource(project: Any, observer_profile_id: str) -> BlueprintV2Resource:
    matches: list[BlueprintV2Resource] = []
    for resource in project.resources:
        if resource.resource_type != "observer_profile":
            continue
        profile_id = str(resource.value.get("profile_id", resource.id) or resource.id)
        if str(observer_profile_id) in {resource.id, profile_id}:
            matches.append(resource)
    if len(matches) != 1:
        raise ModelBindingLifecycleError(
            "MODEL_LIFECYCLE_EXACT_OBSERVER_PROFILE_REQUIRED",
            f"observer_profile_id={observer_profile_id!r}; matched={len(matches)}",
        )
    return matches[0]


def _model_resource_by_model_id(project: Any, model_resource_id: str) -> BlueprintV2Resource:
    matches = [
        resource
        for resource in project.resources
        if resource.resource_type == MODEL_RESOURCE_TYPE
        and str(resource.value.get("model_resource_id", "") or "") == str(model_resource_id)
    ]
    if len(matches) != 1:
        raise ModelBindingLifecycleError(
            "MODEL_LIFECYCLE_EXACT_MODEL_RESOURCE_REQUIRED",
            f"model_resource_id={model_resource_id!r}; matched={len(matches)}",
        )
    return matches[0]


def _profile(project: Any, observer_profile_id: str) -> tuple[BlueprintV2Resource, UnifiedPerceptionProfile]:
    resource = _observer_profile_resource(project, observer_profile_id)
    payload = deepcopy(dict(resource.value))
    payload.setdefault("profile_id", str(payload.get("profile_id", resource.id) or resource.id))
    try:
        return resource, UnifiedPerceptionProfile.from_dict(payload)
    except (TypeError, ValueError) as exc:
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_OBSERVER_PROFILE_INVALID", str(exc)) from exc



def _scope_compatible(resource_scope: Mapping[str, Any], requested_scope: Mapping[str, Any]) -> bool:
    for key, requested in requested_scope.items():
        if key not in resource_scope:
            return False
        available = resource_scope[key]
        if available == "*":
            continue
        if available != requested:
            return False
    return True

def _artifact_identity(
    *,
    blueprint: Path,
    metadata: ModelResourceMetadata,
    require_file: bool = True,
) -> dict[str, Any]:
    descriptor = dict(metadata.artifact_descriptor or {}) if isinstance(metadata.artifact_descriptor, Mapping) else {}
    relative = str(descriptor.get("path", "") or "").strip()
    expected = str(descriptor.get("sha256", "") or "").strip()
    if not relative or not expected:
        raise ModelBindingLifecycleError(
            "MODEL_LIFECYCLE_ARTIFACT_DESCRIPTOR_INVALID",
            f"model_resource_id={metadata.model_resource_id!r}",
        )
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts:
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_ARTIFACT_PATH_INVALID", relative)
    artifact = (blueprint.parent / rel).resolve(strict=False)
    try:
        artifact.relative_to(blueprint.parent.resolve(strict=False))
    except ValueError as exc:
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_ARTIFACT_PATH_ESCAPE", str(artifact)) from exc
    if require_file and not artifact.is_file():
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_ARTIFACT_MISSING", str(artifact))
    actual = _sha256_file(artifact) if artifact.is_file() else ""
    if require_file and actual != expected:
        raise ModelBindingLifecycleError(
            "MODEL_LIFECYCLE_ARTIFACT_HASH_MISMATCH",
            f"expected={expected}; actual={actual}; path={artifact}",
        )
    return {
        "path": str(artifact),
        "relative_path": rel.as_posix(),
        "sha256": expected,
        "actual_sha256": actual,
        "exists": artifact.is_file(),
    }


def _binding_slots(project: Any, target: Path) -> list[dict[str, Any]]:
    registry = ModelResourceRegistry.from_project(project)
    slots: list[dict[str, Any]] = []
    for resource in project.resources:
        if resource.resource_type != "observer_profile":
            continue
        profile_id = str(resource.value.get("profile_id", resource.id) or resource.id)
        _resource, profile = _profile(project, profile_id)
        if profile.model_binding:
            # TW5 intentionally does not rewrite the legacy singular topology.
            continue
        observers = {item.observer_id: item for item in profile.observers}
        for raw in profile.model_bindings:
            binding = deepcopy(dict(raw))
            observer_id = str(binding.get("observer_id", "") or "")
            if not observer_id or observer_id not in observers:
                raise ModelBindingLifecycleError(
                    "MODEL_LIFECYCLE_BOUND_OBSERVER_INVALID",
                    f"observer_profile_id={profile_id!r}; observer_id={observer_id!r}",
                )
            model_id = str(binding.get("model_resource_id", "") or "")
            metadata = registry.resolve(model_id)
            if metadata.approval_status != "approved":
                raise ModelBindingLifecycleError(
                    "MODEL_LIFECYCLE_CURRENT_MODEL_NOT_APPROVED",
                    f"model_resource_id={model_id!r}; approval_status={metadata.approval_status!r}",
                )
            artifact = _artifact_identity(blueprint=target, metadata=metadata)
            observer = observers[observer_id]
            slots.append(
                {
                    "observer_profile_id": profile_id,
                    "observer_profile_resource_id": resource.id,
                    "observer_id": observer_id,
                    "observer_type": observer.observer_type,
                    "observer_enabled": observer.enabled,
                    "profile_scope": deepcopy(profile.scope),
                    "current_binding": binding,
                    "current_model_resource_id": metadata.model_resource_id,
                    "current_model_role": metadata.model_role,
                    "current_resource_revision": metadata.resource_revision,
                    "current_artifact_sha256": artifact["sha256"],
                    "current_artifact_path": artifact["path"],
                    "can_unbind": True,
                }
            )
    slots.sort(key=lambda item: (item["observer_profile_id"], item["observer_id"]))
    return slots


def _model_inventory(project: Any, target: Path, slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bound_by_model: dict[str, list[str]] = {}
    for slot in slots:
        bound_by_model.setdefault(str(slot["current_model_resource_id"]), []).append(
            f"{slot['observer_profile_id']}::{slot['observer_id']}"
        )
    inventory: list[dict[str, Any]] = []
    for resource in project.resources:
        if resource.resource_type != MODEL_RESOURCE_TYPE:
            continue
        metadata = ModelResourceMetadata.from_blueprint_resource(resource)
        artifact = _artifact_identity(blueprint=target, metadata=metadata)
        bound_slots = sorted(bound_by_model.get(metadata.model_resource_id, []))
        inventory.append(
            {
                "resource_id": resource.id,
                "model_resource_id": metadata.model_resource_id,
                "resource_revision": metadata.resource_revision,
                "model_role": metadata.model_role,
                "approval_status": metadata.approval_status,
                "scope": deepcopy(metadata.scope),
                "compatible_observer_types": list(metadata.compatible_observer_types),
                "artifact_sha256": artifact["sha256"],
                "artifact_path": artifact["path"],
                "bound_slots": bound_slots,
                "binding_lifecycle_state": "bound" if bound_slots else "retained_unbound",
            }
        )
    inventory.sort(key=lambda item: (item["model_resource_id"], item["resource_revision"]))
    return inventory


def inspect_model_binding_lifecycle_context(
    target_blueprint_path: str | Path,
    *,
    replacement_model_blueprint_path: str | Path = "",
    replacement_model_resource_id: str = "",
) -> dict[str, Any]:
    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    if not target.is_file():
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_TARGET_BLUEPRINT_NOT_FOUND", str(target))
    project = load_blueprint_v2(target)
    # Resolve all referenced bindings through the existing registry contract first.
    registry = ModelResourceRegistry.from_project(project)
    for node in project.nodes:
        if node.spec != "orchestrator.scene_state_source":
            continue
        profile_id = str(node.params.get("observer_profile_id", "") or "").strip()
        if profile_id:
            resolve_observer_profile_resource(project, profile_id, registry=registry)

    slots = _binding_slots(project, target)
    inventory = _model_inventory(project, target, slots)
    replacement: dict[str, Any] = {}
    if str(replacement_model_blueprint_path or "").strip():
        try:
            replacement_context = inspect_model_observer_binding_context(
                replacement_model_blueprint_path,
                target,
                model_resource_id=str(replacement_model_resource_id or ""),
            )
        except Exception as exc:
            if isinstance(exc, ModelBindingLifecycleError):
                raise
            raise ModelBindingLifecycleError("MODEL_LIFECYCLE_REPLACEMENT_INVALID", str(exc)) from exc
        compatible_keys: set[tuple[str, str]] = set()
        for profile in list(replacement_context.get("observer_profiles", []) or []):
            profile_id = str(profile.get("observer_profile_id", "") or "")
            for observer in list(profile.get("compatible_observers", []) or []):
                compatible_keys.add((profile_id, str(observer.get("observer_id", "") or "")))
        replacement_scope = deepcopy(dict(replacement_context.get("model_scope", {}) or {}))
        for slot in slots:
            key = (str(slot["observer_profile_id"]), str(slot["observer_id"]))
            current_binding_scope = deepcopy(dict(slot.get("current_binding", {}).get("scope", slot.get("profile_scope", {})) or {}))
            slot["replacement_compatible"] = key in compatible_keys and _scope_compatible(replacement_scope, current_binding_scope)
            slot["replacement_is_current"] = (
                str(slot["current_model_resource_id"]) == str(replacement_context.get("model_resource_id", "") or "")
                and str(slot["current_resource_revision"]) == str(replacement_context.get("resource_revision", "") or "")
                and str(slot["current_artifact_sha256"]) == str(replacement_context.get("artifact_sha256", "") or "")
            )
        replacement = {
            "model_blueprint_path": str(replacement_context.get("model_blueprint_path", "") or ""),
            "model_blueprint_sha256": str(replacement_context.get("model_blueprint_sha256", "") or ""),
            "model_resource_id": str(replacement_context.get("model_resource_id", "") or ""),
            "resource_revision": str(replacement_context.get("resource_revision", "") or ""),
            "artifact_sha256": str(replacement_context.get("artifact_sha256", "") or ""),
            "artifact_path": str(replacement_context.get("artifact_path", "") or ""),
            "model_role": str(replacement_context.get("model_role", "") or ""),
            "scope": deepcopy(dict(replacement_context.get("model_scope", {}) or {})),
            "compatible_observer_types": list(replacement_context.get("compatible_observer_types", []) or []),
        }
    else:
        for slot in slots:
            slot["replacement_compatible"] = False
            slot["replacement_is_current"] = False

    return {
        "schema": MODEL_BINDING_LIFECYCLE_CONTEXT_SCHEMA,
        "contract": MODEL_BINDING_LIFECYCLE_CONTRACT,
        "target_blueprint_path": str(target),
        "target_blueprint_sha256": _sha256_file(target),
        "binding_slots": slots,
        "model_resources": inventory,
        "replacement_model": replacement,
        "runtime_run_started": False,
        "model_loaded": False,
        "model_inference": False,
        "runtime_model_replaced": False,
    }


def _find_slot(context: Mapping[str, Any], observer_profile_id: str, observer_id: str) -> dict[str, Any]:
    matches = [
        deepcopy(dict(item))
        for item in list(context.get("binding_slots", []) or [])
        if str(item.get("observer_profile_id", "") or "") == str(observer_profile_id)
        and str(item.get("observer_id", "") or "") == str(observer_id)
    ]
    if len(matches) != 1:
        raise ModelBindingLifecycleError(
            "MODEL_LIFECYCLE_EXACT_BOUND_SLOT_REQUIRED",
            f"observer_profile_id={observer_profile_id!r}; observer_id={observer_id!r}; matched={len(matches)}",
        )
    return matches[0]


def _validate_current_identity(
    *,
    context: Mapping[str, Any],
    slot: Mapping[str, Any],
    expected_target_blueprint_sha256: str,
    expected_current_model_resource_id: str,
    expected_current_resource_revision: str,
    expected_current_artifact_sha256: str,
) -> None:
    expected = {
        "target_blueprint_sha256": expected_target_blueprint_sha256,
        "current_model_resource_id": expected_current_model_resource_id,
        "current_resource_revision": expected_current_resource_revision,
        "current_artifact_sha256": expected_current_artifact_sha256,
    }
    actual = {
        "target_blueprint_sha256": str(context.get("target_blueprint_sha256", "") or ""),
        "current_model_resource_id": str(slot.get("current_model_resource_id", "") or ""),
        "current_resource_revision": str(slot.get("current_resource_revision", "") or ""),
        "current_artifact_sha256": str(slot.get("current_artifact_sha256", "") or ""),
    }
    for key, wanted in expected.items():
        if str(wanted or "") and str(wanted) != actual[key]:
            raise ModelBindingLifecycleError(
                "MODEL_LIFECYCLE_STALE_IDENTITY",
                f"{key}: expected={wanted!r}; actual={actual[key]!r}",
            )


def _copy_replacement_artifact(
    *,
    source_artifact: Path,
    expected_sha256: str,
    target_blueprint: Path,
    model_resource_id: str,
    resource_revision: str,
) -> tuple[Path, str]:
    relative = Path("model_resources") / _safe_component(model_resource_id) / _safe_component(resource_revision) / source_artifact.name
    destination = (target_blueprint.parent / relative).resolve(strict=False)
    try:
        destination.relative_to(target_blueprint.parent.resolve(strict=False))
    except ValueError as exc:
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_REPLACEMENT_ARTIFACT_ESCAPE", str(destination)) from exc
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        actual = _sha256_file(destination)
        if actual != expected_sha256:
            raise ModelBindingLifecycleError(
                "MODEL_LIFECYCLE_REPLACEMENT_ARTIFACT_CONFLICT",
                f"expected={expected_sha256}; actual={actual}; path={destination}",
            )
        return destination, relative.as_posix()
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copyfile(source_artifact, temporary)
        actual = _sha256_file(temporary)
        if actual != expected_sha256:
            raise ModelBindingLifecycleError(
                "MODEL_LIFECYCLE_REPLACEMENT_ARTIFACT_HASH_MISMATCH",
                f"expected={expected_sha256}; actual={actual}",
            )
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return destination, relative.as_posix()


def _source_resource(model_blueprint: Path, model_resource_id: str) -> tuple[BlueprintV2Resource, ModelResourceMetadata]:
    project = load_blueprint_v2(model_blueprint)
    resource = _model_resource_by_model_id(project, model_resource_id)
    metadata = ModelResourceMetadata.from_blueprint_resource(resource)
    if metadata.approval_status != "approved":
        raise ModelBindingLifecycleError(
            "MODEL_LIFECYCLE_REPLACEMENT_NOT_APPROVED",
            f"model_resource_id={metadata.model_resource_id!r}; approval_status={metadata.approval_status!r}",
        )
    return resource, metadata


def _lifecycle_id(
    *,
    target: Path,
    action: str,
    profile_id: str,
    observer_id: str,
    before_model_id: str,
    before_revision: str,
    after_model_id: str,
    after_revision: str,
) -> str:
    basis = {
        "target_blueprint": str(target),
        "action": str(action),
        "observer_profile_id": profile_id,
        "observer_id": observer_id,
        "before_model_resource_id": before_model_id,
        "before_resource_revision": before_revision,
        "after_model_resource_id": after_model_id,
        "after_resource_revision": after_revision,
    }
    return "model_lifecycle." + _sha256_json(basis)[:32]


def submit_model_binding_lifecycle(
    target_blueprint_path: str | Path,
    *,
    action: str,
    observer_profile_id: str,
    observer_id: str,
    expected_target_blueprint_sha256: str,
    expected_current_model_resource_id: str,
    expected_current_resource_revision: str,
    expected_current_artifact_sha256: str,
    replacement_model_blueprint_path: str | Path = "",
    expected_replacement_model_resource_id: str = "",
    expected_replacement_resource_revision: str = "",
    expected_replacement_artifact_sha256: str = "",
    expected_replacement_model_blueprint_sha256: str = "",
    reason: str = "",
) -> dict[str, Any]:
    action = str(action or "").strip().lower()
    if action not in {"replace", "unbind"}:
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_ACTION_INVALID", action)
    replacement_path = str(replacement_model_blueprint_path or "").strip()
    if action == "replace" and not replacement_path:
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_REPLACEMENT_REQUIRED")

    context = inspect_model_binding_lifecycle_context(
        target_blueprint_path,
        replacement_model_blueprint_path=replacement_path if action == "replace" else "",
        replacement_model_resource_id=expected_replacement_model_resource_id if action == "replace" else "",
    )
    slot = _find_slot(context, observer_profile_id, observer_id)
    _validate_current_identity(
        context=context,
        slot=slot,
        expected_target_blueprint_sha256=expected_target_blueprint_sha256,
        expected_current_model_resource_id=expected_current_model_resource_id,
        expected_current_resource_revision=expected_current_resource_revision,
        expected_current_artifact_sha256=expected_current_artifact_sha256,
    )

    replacement = deepcopy(dict(context.get("replacement_model", {}) or {}))
    if action == "replace":
        if not bool(slot.get("replacement_compatible")):
            raise ModelBindingLifecycleError(
                "MODEL_LIFECYCLE_REPLACEMENT_INCOMPATIBLE",
                f"observer_profile_id={observer_profile_id!r}; observer_id={observer_id!r}",
            )
        if bool(slot.get("replacement_is_current")):
            raise ModelBindingLifecycleError("MODEL_LIFECYCLE_REPLACEMENT_NO_CHANGE")
        expected_replacement = {
            "model_resource_id": expected_replacement_model_resource_id,
            "resource_revision": expected_replacement_resource_revision,
            "artifact_sha256": expected_replacement_artifact_sha256,
            "model_blueprint_sha256": expected_replacement_model_blueprint_sha256,
        }
        actual_replacement = {
            "model_resource_id": str(replacement.get("model_resource_id", "") or ""),
            "resource_revision": str(replacement.get("resource_revision", "") or ""),
            "artifact_sha256": str(replacement.get("artifact_sha256", "") or ""),
            "model_blueprint_sha256": str(replacement.get("model_blueprint_sha256", "") or ""),
        }
        for key, wanted in expected_replacement.items():
            if str(wanted or "") and str(wanted) != actual_replacement[key]:
                raise ModelBindingLifecycleError(
                    "MODEL_LIFECYCLE_STALE_REPLACEMENT_IDENTITY",
                    f"{key}: expected={wanted!r}; actual={actual_replacement[key]!r}",
                )

    target = Path(str(context["target_blueprint_path"])).resolve(strict=False)
    target_project = load_blueprint_v2(target)
    profile_resource, profile = _profile(target_project, observer_profile_id)
    if profile.model_binding:
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_LEGACY_PROFILE_UNSUPPORTED")
    bindings = [deepcopy(dict(item)) for item in profile.model_bindings]
    indices = [i for i, item in enumerate(bindings) if str(item.get("observer_id", "") or "") == str(observer_id)]
    if len(indices) != 1:
        raise ModelBindingLifecycleError(
            "MODEL_LIFECYCLE_EXACT_BOUND_SLOT_REQUIRED",
            f"observer_id={observer_id!r}; matched={len(indices)}",
        )
    binding_index = indices[0]
    before_binding = deepcopy(dict(bindings[binding_index]))

    after_binding: dict[str, Any] = {}
    replacement_metadata: ModelResourceMetadata | None = None
    replacement_relative_artifact = ""
    if action == "unbind":
        del bindings[binding_index]
    else:
        replacement_blueprint = Path(str(replacement["model_blueprint_path"])).resolve(strict=False)
        source_resource, replacement_metadata = _source_resource(
            replacement_blueprint,
            str(replacement["model_resource_id"]),
        )
        source_artifact = Path(str(replacement["artifact_path"])).resolve(strict=False)
        _destination, replacement_relative_artifact = _copy_replacement_artifact(
            source_artifact=source_artifact,
            expected_sha256=str(replacement["artifact_sha256"]),
            target_blueprint=target,
            model_resource_id=replacement_metadata.model_resource_id,
            resource_revision=replacement_metadata.resource_revision,
        )
        imported_value = deepcopy(dict(source_resource.value))
        descriptor = deepcopy(dict(imported_value.get("artifact_descriptor", {}) or {}))
        descriptor["path"] = replacement_relative_artifact
        descriptor["sha256"] = str(replacement["artifact_sha256"])
        imported_value["artifact_descriptor"] = descriptor
        imported_resource = BlueprintV2Resource(
            id=source_resource.id,
            resource_type=source_resource.resource_type,
            name=source_resource.name,
            value=imported_value,
            note=source_resource.note,
        )
        same_model_indices = [
            index
            for index, resource in enumerate(target_project.resources)
            if resource.resource_type == MODEL_RESOURCE_TYPE
            and str(resource.value.get("model_resource_id", "") or "") == replacement_metadata.model_resource_id
        ]
        if len(same_model_indices) > 1:
            raise ModelBindingLifecycleError(
                "MODEL_LIFECYCLE_DUPLICATE_TARGET_MODEL_RESOURCE",
                replacement_metadata.model_resource_id,
            )
        if same_model_indices:
            current = target_project.resources[same_model_indices[0]]
            current_meta = ModelResourceMetadata.from_blueprint_resource(current)
            current_artifact = _artifact_identity(blueprint=target, metadata=current_meta)
            if (
                current_meta.resource_revision != replacement_metadata.resource_revision
                or current_artifact["sha256"] != str(replacement["artifact_sha256"])
                or current_meta.approval_status != "approved"
            ):
                raise ModelBindingLifecycleError(
                    "MODEL_LIFECYCLE_TARGET_MODEL_RESOURCE_CONFLICT",
                    replacement_metadata.model_resource_id,
                )
            # Preserve the existing exact target-local resource rather than rewriting it.
        else:
            if any(resource.id == imported_resource.id for resource in target_project.resources):
                raise ModelBindingLifecycleError("MODEL_LIFECYCLE_TARGET_RESOURCE_ID_COLLISION", imported_resource.id)
            target_project.resources.append(imported_resource)

        after_binding = {
            "observer_id": str(observer_id),
            "model_resource_id": replacement_metadata.model_resource_id,
            "model_role": replacement_metadata.model_role,
            "scope": deepcopy(dict(before_binding.get("scope", profile.scope) or {})),
        }
        bindings[binding_index] = after_binding

    profile_resource.value["model_bindings"] = bindings
    profile_resource.value.pop("model_binding", None)

    validation = validate_blueprint_v2(target_project, default_registry())
    if not validation.ok:
        raise ModelBindingLifecycleError(
            "MODEL_LIFECYCLE_TARGET_BLUEPRINT_INVALID",
            " | ".join(validation.errors[:8]),
        )

    staged = target.with_name(f".{target.name}.tw5.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    compiled_binding_seen = False
    try:
        _atomic_write_json(staged, target_project.to_dict())
        compiled = compile_saved_blueprint_product(staged)
        for node in compiled.plan.nodes:
            params = dict(node.params or {})
            if str(params.get("observer_profile_id", "") or "") != str(observer_profile_id):
                continue
            compiled_bindings = [dict(item) for item in list(params.get("compiled_model_bindings", []) or [])]
            single = dict(params.get("compiled_model_binding", {}) or {})
            if single:
                compiled_bindings.append(single)
            for item in compiled_bindings:
                if str(item.get("observer_id", "") or "") != str(observer_id):
                    continue
                if action == "replace" and str(item.get("model_resource_id", "") or "") == str(replacement["model_resource_id"]):
                    compiled_binding_seen = True
                elif action == "unbind":
                    raise ModelBindingLifecycleError(
                        "MODEL_LIFECYCLE_COMPILER_STILL_SEES_UNBOUND_SLOT",
                        f"observer_id={observer_id!r}",
                    )
        if action == "replace" and not compiled_binding_seen:
            raise ModelBindingLifecycleError("MODEL_LIFECYCLE_COMPILER_MISSING_REPLACEMENT_BINDING")
        os.replace(staged, target)
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            pass

    verified = inspect_model_binding_lifecycle_context(target)
    matching_after = [
        item
        for item in list(verified.get("binding_slots", []) or [])
        if str(item.get("observer_profile_id", "") or "") == str(observer_profile_id)
        and str(item.get("observer_id", "") or "") == str(observer_id)
    ]
    if action == "unbind":
        if matching_after:
            raise ModelBindingLifecycleError("MODEL_LIFECYCLE_POST_COMMIT_UNBIND_MISMATCH")
    else:
        if len(matching_after) != 1 or str(matching_after[0].get("current_model_resource_id", "") or "") != str(replacement["model_resource_id"]):
            raise ModelBindingLifecycleError("MODEL_LIFECYCLE_POST_COMMIT_REPLACEMENT_MISMATCH")

    old_resource_rows = [
        item
        for item in list(verified.get("model_resources", []) or [])
        if str(item.get("model_resource_id", "") or "") == str(slot["current_model_resource_id"])
        and str(item.get("resource_revision", "") or "") == str(slot["current_resource_revision"])
    ]
    if len(old_resource_rows) != 1:
        raise ModelBindingLifecycleError("MODEL_LIFECYCLE_OLD_RESOURCE_NOT_RETAINED")

    after_model_id = str(replacement.get("model_resource_id", "") or "") if action == "replace" else ""
    after_revision = str(replacement.get("resource_revision", "") or "") if action == "replace" else ""
    lifecycle_id = _lifecycle_id(
        target=target,
        action=action,
        profile_id=str(observer_profile_id),
        observer_id=str(observer_id),
        before_model_id=str(slot["current_model_resource_id"]),
        before_revision=str(slot["current_resource_revision"]),
        after_model_id=after_model_id,
        after_revision=after_revision,
    )
    receipt_path = target.parent / MODEL_BINDING_LIFECYCLE_RECEIPT_DIR / f"{lifecycle_id}.json"
    receipt = {
        "schema": MODEL_BINDING_LIFECYCLE_SCHEMA,
        "contract": MODEL_BINDING_LIFECYCLE_CONTRACT,
        "lifecycle_id": lifecycle_id,
        "state": "committed",
        "action": action,
        "operator_kind": "human",
        "reason": str(reason or ""),
        "committed_at_unix": time.time(),
        "target_blueprint_path": str(target),
        "target_blueprint_sha256_before": str(context["target_blueprint_sha256"]),
        "target_blueprint_sha256_after": str(verified["target_blueprint_sha256"]),
        "observer_profile_id": str(observer_profile_id),
        "observer_id": str(observer_id),
        "observer_type": str(slot["observer_type"]),
        "before_binding": before_binding,
        "before_model_resource_id": str(slot["current_model_resource_id"]),
        "before_resource_revision": str(slot["current_resource_revision"]),
        "before_artifact_sha256": str(slot["current_artifact_sha256"]),
        "after_binding": after_binding,
        "after_model_resource_id": after_model_id,
        "after_resource_revision": after_revision,
        "after_artifact_sha256": str(replacement.get("artifact_sha256", "") or "") if action == "replace" else "",
        "replacement_model_blueprint_path": str(replacement.get("model_blueprint_path", "") or "") if action == "replace" else "",
        "replacement_model_blueprint_sha256": str(replacement.get("model_blueprint_sha256", "") or "") if action == "replace" else "",
        "replacement_target_artifact_path": replacement_relative_artifact,
        "old_model_resource_retained": True,
        "old_artifact_retained": Path(str(slot["current_artifact_path"])).is_file(),
        "old_approval_status_mutated": False,
        "artifact_deleted": False,
        "standard_validator_passed": True,
        "canonical_compiler_passed": True,
        "compiled_replacement_binding_seen": bool(compiled_binding_seen) if action == "replace" else False,
        "runtime_run_started": False,
        "model_loaded": False,
        "model_inference": False,
        "runtime_model_replaced": False,
        "capture_changed": False,
        "input_changed": False,
    }
    _atomic_write_json(receipt_path, receipt)
    receipt["receipt_path"] = str(receipt_path.resolve(strict=False))
    return receipt


def model_binding_lifecycle_authority_facts() -> dict[str, bool]:
    return {
        "explicit_human_binding_replace_authority": True,
        "explicit_human_binding_unbind_authority": True,
        "exact_current_binding_identity_required": True,
        "exact_target_blueprint_identity_required": True,
        "replacement_requires_approved_model": True,
        "old_model_resource_retained": True,
        "old_artifact_retained": True,
        "standard_blueprint_validator_required": True,
        "canonical_saved_blueprint_compiler_required": True,
        "approval_mutation_authority": False,
        "artifact_delete_authority": False,
        "runtime_plan_authority": False,
        "product_runner_authority": False,
        "runtime_model_replacement_authority": False,
        "model_loading_authority": False,
        "model_inference_authority": False,
        "capture_session_authority": False,
        "input_authority": False,
        "automatic_lifecycle_transition": False,
    }


__all__ = [
    "MODEL_BINDING_LIFECYCLE_SCHEMA",
    "MODEL_BINDING_LIFECYCLE_CONTEXT_SCHEMA",
    "MODEL_BINDING_LIFECYCLE_CONTRACT",
    "MODEL_BINDING_LIFECYCLE_RECEIPT_DIR",
    "ModelBindingLifecycleError",
    "inspect_model_binding_lifecycle_context",
    "submit_model_binding_lifecycle",
    "model_binding_lifecycle_authority_facts",
]
