from __future__ import annotations

"""TW4 explicit approved ModelResource -> ObserverProfile binding product seam.

This seam performs one explicit *saved Blueprint authoring* transition only:

approved ModelResource (standalone training result)
+ existing saved Blueprint v2 ObserverProfile
-> target Blueprint imports one sanitized approved ModelResource resource,
   copies the exact immutable artifact into the target Blueprint directory,
   and adds one explicit per-observer ``model_bindings`` entry.

Before commit the staged Blueprint is passed through the existing Blueprint v2
validator and the canonical saved-Blueprint compiler.  The service never runs
the plan, never creates a RuntimePlan by hand, never loads/inferes the model,
never touches Capture/Input, and never replaces a running model.
"""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any, Mapping, Sequence
import uuid

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2.models import BlueprintV2Resource
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.model_resource_review_product import inspect_model_resource_review_context
from automation_studio.model_resource_registry import (
    MODEL_RESOURCE_TYPE,
    ModelResourceMetadata,
    ModelResourceRegistry,
    resolve_observer_profile_resource,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.unified_perception import (
    APPROVED_RGB_LINEAR_MODEL_OBSERVER,
    UnifiedPerceptionProfile,
    YOLO_DETECT_OBSERVER,
    OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE,
    OBSERVER_CONTEXT_ACTIVATION_SCHEMA,
)

MODEL_OBSERVER_BINDING_SCHEMA = "model_resource_observer_profile_binding_v0_1"
MODEL_OBSERVER_BINDING_CONTEXT_SCHEMA = "model_resource_observer_profile_binding_context_v0_1"
MODEL_OBSERVER_BINDING_CONTRACT = (
    "explicit_human_approved_modelresource_to_existing_observerprofile_saved_blueprint_binding_"
    "exact_source_and_target_identity_cas_artifact_copy_standard_validator_and_canonical_compiler_"
    "plus_explicit_per_observer_activation_scope_and_binding_scope_context_activation_authoring_"
    "no_runtime_run_no_model_load_no_model_inference_no_runtime_replace_no_capture_no_input_v0_1"
)
MODEL_OBSERVER_BINDING_RECEIPT_DIR = "model_resource_binding_receipts"
_MODEL_BACKED_OBSERVER_TYPES = {APPROVED_RGB_LINEAR_MODEL_OBSERVER, YOLO_DETECT_OBSERVER}


class ModelObserverBindingError(ValueError):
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


def _model_resource(project: Any, model_resource_id: str) -> tuple[BlueprintV2Resource, ModelResourceMetadata]:
    matches: list[BlueprintV2Resource] = []
    for resource in project.resources:
        if resource.resource_type != MODEL_RESOURCE_TYPE:
            continue
        if str(resource.value.get("model_resource_id", "") or "") == str(model_resource_id):
            matches.append(resource)
    if len(matches) != 1:
        raise ModelObserverBindingError(
            "MODEL_BIND_SOURCE_EXACT_RESOURCE_REQUIRED",
            f"model_resource_id={model_resource_id!r}; matched={len(matches)}",
        )
    metadata = ModelResourceMetadata.from_blueprint_resource(matches[0])
    return matches[0], metadata


def _observer_profile_resource(project: Any, observer_profile_id: str) -> BlueprintV2Resource:
    matches: list[BlueprintV2Resource] = []
    for resource in project.resources:
        if resource.resource_type != "observer_profile":
            continue
        profile_id = str(resource.value.get("profile_id", resource.id) or resource.id)
        if observer_profile_id in {resource.id, profile_id}:
            matches.append(resource)
    if len(matches) != 1:
        raise ModelObserverBindingError(
            "MODEL_BIND_EXACT_OBSERVER_PROFILE_REQUIRED",
            f"observer_profile_id={observer_profile_id!r}; matched={len(matches)}",
        )
    return matches[0]


def _scope_compatible(resource_scope: Mapping[str, Any], requested_scope: Mapping[str, Any]) -> bool:
    """Mirror the ModelResourceRegistry scope rule for product preflight only.

    The canonical validator/registry remains authoritative at commit time.  This
    helper exists so the normal product surface does not offer an ObserverProfile
    that the registry is guaranteed to reject for scope mismatch.
    """

    for key, requested in requested_scope.items():
        if key not in resource_scope:
            return False
        available = resource_scope[key]
        if available == "*":
            continue
        if available != requested:
            return False
    return True


def _profile_projection(resource: BlueprintV2Resource, metadata: ModelResourceMetadata) -> dict[str, Any]:
    payload = deepcopy(dict(resource.value))
    payload.setdefault("profile_id", str(payload.get("profile_id", resource.id) or resource.id))
    try:
        profile = UnifiedPerceptionProfile.from_dict(payload)
    except (TypeError, ValueError) as exc:
        raise ModelObserverBindingError("MODEL_BIND_OBSERVER_PROFILE_INVALID", str(exc)) from exc
    scope_compatible = _scope_compatible(metadata.scope, profile.scope)
    compatible: list[dict[str, Any]] = []
    if scope_compatible:
        for observer in profile.observers:
            if observer.observer_type not in _MODEL_BACKED_OBSERVER_TYPES:
                continue
            if observer.observer_type not in set(metadata.compatible_observer_types):
                continue
            compatible.append(
                {
                    "observer_id": observer.observer_id,
                    "observer_type": observer.observer_type,
                    "enabled": observer.enabled,
                }
            )
    return {
        "resource_id": resource.id,
        "observer_profile_id": profile.profile_id or resource.id,
        "scope": deepcopy(profile.scope),
        "context_activation": deepcopy(profile.context_activation),
        "scope_compatible": scope_compatible,
        "model_binding": deepcopy(profile.model_binding),
        "model_bindings": [deepcopy(dict(item)) for item in profile.model_bindings],
        "compatible_observers": compatible,
    }


def _target_profiles(project: Any, metadata: ModelResourceMetadata) -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    for resource in project.resources:
        if resource.resource_type != "observer_profile":
            continue
        profiles.append(_profile_projection(resource, metadata))
    profiles.sort(key=lambda item: (str(item["observer_profile_id"]), str(item["resource_id"])))
    return profiles


def inspect_model_observer_binding_context(
    model_blueprint_path: str | Path,
    target_blueprint_path: str | Path,
    *,
    model_resource_id: str = "",
) -> dict[str, Any]:
    source = Path(model_blueprint_path).expanduser().resolve(strict=False)
    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise ModelObserverBindingError("MODEL_BIND_SOURCE_BLUEPRINT_NOT_FOUND", str(source))
    if not target.is_file():
        raise ModelObserverBindingError("MODEL_BIND_TARGET_BLUEPRINT_NOT_FOUND", str(target))

    source_project = load_blueprint_v2(source)
    if not model_resource_id:
        model_candidates = [item for item in source_project.resources if item.resource_type == MODEL_RESOURCE_TYPE]
        if len(model_candidates) != 1:
            raise ModelObserverBindingError("MODEL_BIND_SOURCE_EXACT_RESOURCE_REQUIRED", f"matched={len(model_candidates)}")
        model_resource_id = str(model_candidates[0].value.get("model_resource_id", "") or "")
    source_resource, metadata = _model_resource(source_project, model_resource_id)
    if metadata.approval_status != "approved":
        raise ModelObserverBindingError(
            "MODEL_BIND_MODEL_NOT_APPROVED",
            f"model_resource_id={metadata.model_resource_id!r}; approval_status={metadata.approval_status!r}",
        )
    # Reuse TW3's exact artifact verification.  Binding never trusts a stale descriptor.
    review_context = inspect_model_resource_review_context(source, model_resource_id=metadata.model_resource_id)

    target_project = load_blueprint_v2(target)
    profiles = _target_profiles(target_project, metadata)
    return {
        "schema": MODEL_OBSERVER_BINDING_CONTEXT_SCHEMA,
        "contract": MODEL_OBSERVER_BINDING_CONTRACT,
        "model_blueprint_path": str(source),
        "model_blueprint_sha256": _sha256_file(source),
        "model_resource_id": metadata.model_resource_id,
        "model_resource_source_resource_id": source_resource.id,
        "model_role": metadata.model_role,
        "model_scope": deepcopy(metadata.scope),
        "resource_revision": metadata.resource_revision,
        "compatible_observer_types": list(metadata.compatible_observer_types),
        "artifact_path": str(review_context["artifact_path"]),
        "artifact_sha256": str(review_context["artifact_sha256"]),
        "target_blueprint_path": str(target),
        "target_blueprint_sha256": _sha256_file(target),
        "observer_profiles": profiles,
    }



def _normalized_binding_scope(
    *,
    metadata: ModelResourceMetadata,
    profile_scope: Mapping[str, Any],
    requested_scope: Mapping[str, Any] | None,
) -> dict[str, Any]:
    scope = deepcopy(dict(profile_scope if requested_scope is None else requested_scope))
    # A binding may narrow the containing ObserverProfile, but it may not escape
    # or contradict the profile's own scope. Wildcard profile values can be
    # narrowed by the binding.
    for key, profile_value in dict(profile_scope).items():
        if key not in scope:
            raise ModelObserverBindingError(
                "MODEL_BIND_ACTIVATION_SCOPE_OUTSIDE_PROFILE",
                f"binding scope must carry profile key {key!r}",
            )
        binding_value = scope.get(key)
        if profile_value != "*" and binding_value != profile_value:
            raise ModelObserverBindingError(
                "MODEL_BIND_ACTIVATION_SCOPE_OUTSIDE_PROFILE",
                f"{key}: profile={profile_value!r}; binding={binding_value!r}",
            )
    if not _scope_compatible(metadata.scope, scope):
        raise ModelObserverBindingError(
            "MODEL_BIND_ACTIVATION_SCOPE_MODEL_INCOMPATIBLE",
            f"binding={scope!r}; model_resource={metadata.scope!r}",
        )
    return scope


def _merged_context_activation(
    current: Mapping[str, Any] | None,
    *,
    requested_scope_keys: Sequence[str] | None,
    require_fresh_context: bool,
) -> dict[str, Any]:
    existing = deepcopy(dict(current or {}))
    requested = tuple(dict.fromkeys(str(item).strip() for item in (requested_scope_keys or ()) if str(item).strip()))
    if not requested:
        return existing
    existing_mode = str(existing.get("mode", "") or "")
    if existing and existing_mode not in ("", OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE):
        raise ModelObserverBindingError(
            "MODEL_BIND_CONTEXT_ACTIVATION_MODE_CONFLICT",
            f"existing mode={existing_mode!r}",
        )
    existing_keys = [str(item).strip() for item in list(existing.get("scope_keys", []) or []) if str(item).strip()]
    merged_keys = list(dict.fromkeys([*existing_keys, *requested]))
    if existing and "require_fresh_context" in existing and bool(existing.get("require_fresh_context")) != bool(require_fresh_context):
        raise ModelObserverBindingError(
            "MODEL_BIND_CONTEXT_ACTIVATION_FRESHNESS_CONFLICT",
            f"existing={bool(existing.get('require_fresh_context'))}; requested={bool(require_fresh_context)}",
        )
    return {
        "schema_version": OBSERVER_CONTEXT_ACTIVATION_SCHEMA,
        "mode": OBSERVER_CONTEXT_ACTIVATION_BINDING_SCOPE,
        "scope_keys": merged_keys,
        "require_fresh_context": bool(require_fresh_context),
    }

def _validate_expected(context: Mapping[str, Any], expected: Mapping[str, str]) -> None:
    current = {
        "model_resource_id": str(context.get("model_resource_id", "") or ""),
        "resource_revision": str(context.get("resource_revision", "") or ""),
        "artifact_sha256": str(context.get("artifact_sha256", "") or ""),
        "model_blueprint_sha256": str(context.get("model_blueprint_sha256", "") or ""),
        "target_blueprint_sha256": str(context.get("target_blueprint_sha256", "") or ""),
    }
    for key, actual in current.items():
        wanted = str(expected.get(key, "") or "")
        if wanted and wanted != actual:
            raise ModelObserverBindingError("MODEL_BIND_STALE_IDENTITY", f"{key}: expected={wanted!r}; actual={actual!r}")


def _copy_artifact_into_target(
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
        raise ModelObserverBindingError("MODEL_BIND_ARTIFACT_TARGET_ESCAPE", str(destination)) from exc
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        actual = _sha256_file(destination)
        if actual != expected_sha256:
            raise ModelObserverBindingError(
                "MODEL_BIND_ARTIFACT_TARGET_CONFLICT",
                f"expected={expected_sha256}; actual={actual}; path={destination}",
            )
        return destination, relative.as_posix()
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copyfile(source_artifact, temporary)
        actual = _sha256_file(temporary)
        if actual != expected_sha256:
            raise ModelObserverBindingError(
                "MODEL_BIND_ARTIFACT_COPY_HASH_MISMATCH",
                f"expected={expected_sha256}; actual={actual}",
            )
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return destination, relative.as_posix()


def _load_json_mapping(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(payload) if isinstance(payload, Mapping) else {}


def _binding_id(*, target_blueprint: Path, profile_id: str, observer_id: str, model_id: str, revision: str) -> str:
    basis = {
        "target_blueprint": str(target_blueprint),
        "observer_profile_id": profile_id,
        "observer_id": observer_id,
        "model_resource_id": model_id,
        "resource_revision": revision,
    }
    return "model_binding." + _sha256_json(basis)[:32]


def submit_model_observer_binding(
    model_blueprint_path: str | Path,
    target_blueprint_path: str | Path,
    *,
    observer_profile_id: str,
    observer_id: str,
    expected_model_resource_id: str,
    expected_resource_revision: str,
    expected_artifact_sha256: str,
    expected_model_blueprint_sha256: str,
    expected_target_blueprint_sha256: str,
    requested_binding_scope: Mapping[str, Any] | None = None,
    context_activation_scope_keys: Sequence[str] | None = None,
    require_fresh_context: bool = True,
    reason: str = "",
) -> dict[str, Any]:
    context = inspect_model_observer_binding_context(
        model_blueprint_path,
        target_blueprint_path,
        model_resource_id=expected_model_resource_id,
    )
    _validate_expected(
        context,
        expected={
            "model_resource_id": expected_model_resource_id,
            "resource_revision": expected_resource_revision,
            "artifact_sha256": expected_artifact_sha256,
            "model_blueprint_sha256": expected_model_blueprint_sha256,
            "target_blueprint_sha256": expected_target_blueprint_sha256,
        },
    )

    source = Path(str(context["model_blueprint_path"])).resolve(strict=False)
    target = Path(str(context["target_blueprint_path"])).resolve(strict=False)
    source_project = load_blueprint_v2(source)
    source_resource, metadata = _model_resource(source_project, str(context["model_resource_id"]))
    target_project = load_blueprint_v2(target)
    profile_resource = _observer_profile_resource(target_project, str(observer_profile_id))
    projection = _profile_projection(profile_resource, metadata)
    compatible_by_id = {str(item["observer_id"]): item for item in projection["compatible_observers"]}
    if observer_id not in compatible_by_id:
        raise ModelObserverBindingError(
            "MODEL_BIND_OBSERVER_INCOMPATIBLE",
            f"observer_id={observer_id!r}; compatible={sorted(compatible_by_id)}",
        )
    if projection["model_binding"]:
        raise ModelObserverBindingError(
            "MODEL_BIND_LEGACY_PROFILE_SLOT_OCCUPIED",
            "profile already uses legacy model_binding; TW4 does not rewrite existing binding topology",
        )

    requested_scope = _normalized_binding_scope(
        metadata=metadata,
        profile_scope=projection["scope"],
        requested_scope=requested_binding_scope,
    )
    requested_context_activation = _merged_context_activation(
        projection.get("context_activation", {}),
        requested_scope_keys=context_activation_scope_keys,
        require_fresh_context=require_fresh_context,
    )
    binding = {
        "observer_id": str(observer_id),
        "model_resource_id": metadata.model_resource_id,
        "model_role": metadata.model_role,
        "scope": requested_scope,
    }
    existing_bindings = [deepcopy(dict(item)) for item in projection["model_bindings"]]
    existing_for_observer = [item for item in existing_bindings if str(item.get("observer_id", "") or "") == observer_id]
    binding_id = _binding_id(
        target_blueprint=target,
        profile_id=str(projection["observer_profile_id"]),
        observer_id=observer_id,
        model_id=metadata.model_resource_id,
        revision=metadata.resource_revision,
    )
    receipt_path = target.parent / MODEL_OBSERVER_BINDING_RECEIPT_DIR / f"{binding_id}.json"

    if existing_for_observer:
        if existing_for_observer[0] != binding:
            raise ModelObserverBindingError(
                "MODEL_BIND_OBSERVER_SLOT_OCCUPIED",
                f"observer_id={observer_id!r}; existing={existing_for_observer[0]!r}",
            )
        # Exact repeats are true idempotent reads when the already-imported
        # approved metadata, immutable copied artifact and durable receipt all
        # still match.  Do not rewrite the target Blueprint or receipt timestamp.
        matching_existing = [
            resource
            for resource in target_project.resources
            if resource.resource_type == MODEL_RESOURCE_TYPE
            and str(resource.value.get("model_resource_id", "") or "") == metadata.model_resource_id
        ]
        if len(matching_existing) == 1:
            current_meta = ModelResourceMetadata.from_blueprint_resource(matching_existing[0])
            current_descriptor = (
                dict(current_meta.artifact_descriptor or {})
                if isinstance(current_meta.artifact_descriptor, Mapping)
                else {}
            )
            relative_path = str(current_descriptor.get("path", "") or "")
            existing_artifact = (target.parent / relative_path).resolve(strict=False) if relative_path else Path()
            try:
                artifact_within_target = bool(relative_path) and not Path(relative_path).is_absolute()
                if artifact_within_target:
                    existing_artifact.relative_to(target.parent.resolve(strict=False))
            except ValueError:
                artifact_within_target = False
            durable = _load_json_mapping(receipt_path)
            if (
                current_meta.resource_revision == metadata.resource_revision
                and current_meta.approval_status == "approved"
                and str(current_descriptor.get("sha256", "") or "") == str(context["artifact_sha256"])
                and artifact_within_target
                and existing_artifact.is_file()
                and _sha256_file(existing_artifact) == str(context["artifact_sha256"])
                and durable.get("state") == "committed"
                and durable.get("binding_id") == binding_id
                and durable.get("model_resource_id") == metadata.model_resource_id
                and durable.get("resource_revision") == metadata.resource_revision
                and durable.get("artifact_sha256") == str(context["artifact_sha256"])
                and durable.get("observer_profile_id") == str(projection["observer_profile_id"])
                and durable.get("observer_id") == observer_id
                and dict(durable.get("scope", {}) or {}) == requested_scope
                and dict(durable.get("context_activation", {}) or {}) == requested_context_activation
            ):
                result = dict(durable)
                result["receipt_path"] = str(receipt_path.resolve(strict=False))
                result["idempotent_replay"] = True
                return result
        # If any durable component is missing, rebuild through the same validator
        # and canonical compiler path rather than trusting a partial binding.
    else:
        existing_bindings.append(binding)

    # Import/canonicalize the approved ModelResource resource. Artifact path is
    # rewritten to a target-Blueprint-relative immutable copy. Domain model ID,
    # revision, approval and hash stay unchanged. Outer IDs are document-local:
    # separate TrainingJobs may legitimately use the same declaration ID.
    source_artifact = Path(str(context["artifact_path"])).resolve(strict=False)
    _destination, target_relative_artifact = _copy_artifact_into_target(
        source_artifact=source_artifact,
        expected_sha256=str(context["artifact_sha256"]),
        target_blueprint=target,
        model_resource_id=metadata.model_resource_id,
        resource_revision=metadata.resource_revision,
    )
    imported_value = deepcopy(dict(source_resource.value))
    descriptor = deepcopy(dict(imported_value.get("artifact_descriptor", {}) or {}))
    descriptor["path"] = target_relative_artifact
    descriptor["sha256"] = str(context["artifact_sha256"])
    imported_value["artifact_descriptor"] = descriptor
    imported_resource = BlueprintV2Resource(
        id=source_resource.id,
        resource_type=source_resource.resource_type,
        name=source_resource.name,
        value=imported_value,
        note=source_resource.note,
    )

    matching_model_indices: list[int] = []
    for index, resource in enumerate(target_project.resources):
        if resource.resource_type != MODEL_RESOURCE_TYPE:
            continue
        if str(resource.value.get("model_resource_id", "") or "") == metadata.model_resource_id:
            matching_model_indices.append(index)
    if len(matching_model_indices) > 1:
        raise ModelObserverBindingError("MODEL_BIND_DUPLICATE_TARGET_MODEL_RESOURCE", metadata.model_resource_id)
    if matching_model_indices:
        current = target_project.resources[matching_model_indices[0]]
        current_meta = ModelResourceMetadata.from_blueprint_resource(current)
        current_descriptor = dict(current_meta.artifact_descriptor or {}) if isinstance(current_meta.artifact_descriptor, Mapping) else {}
        if (
            current_meta.resource_revision != metadata.resource_revision
            or str(current_descriptor.get("sha256", "") or "") != str(context["artifact_sha256"])
            or current_meta.approval_status != "approved"
        ):
            raise ModelObserverBindingError(
                "MODEL_BIND_TARGET_MODEL_RESOURCE_CONFLICT",
                f"model_resource_id={metadata.model_resource_id!r}",
            )
        imported_resource.id = current.id
        target_project.resources[matching_model_indices[0]] = imported_resource
    else:
        if any(resource.id == imported_resource.id for resource in target_project.resources):
            imported_resource.id = "imported_model_" + hashlib.sha256(metadata.model_resource_id.encode("utf-8")).hexdigest()[:24]
            if any(resource.id == imported_resource.id for resource in target_project.resources):
                raise ModelObserverBindingError("MODEL_BIND_TARGET_RESOURCE_ID_COLLISION", imported_resource.id)
        target_project.resources.append(imported_resource)

    profile_resource.value["model_bindings"] = existing_bindings
    profile_resource.value.pop("model_binding", None)
    if requested_context_activation:
        profile_resource.value["context_activation"] = requested_context_activation

    validation = validate_blueprint_v2(target_project, default_registry())
    if not validation.ok:
        raise ModelObserverBindingError("MODEL_BIND_TARGET_BLUEPRINT_INVALID", " | ".join(validation.errors[:8]))

    staged = target.with_name(f".{target.name}.tw4.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        _atomic_write_json(staged, target_project.to_dict())
        compiled = compile_saved_blueprint_product(staged)
        compiled_node_bindings: list[dict[str, Any]] = []
        for node in compiled.plan.nodes:
            params = dict(node.params or {})
            if str(params.get("observer_profile_id", "") or "") != str(projection["observer_profile_id"]):
                continue
            compiled_node_bindings.extend([dict(item) for item in list(params.get("compiled_model_bindings", []) or [])])
            single = dict(params.get("compiled_model_binding", {}) or {})
            if single:
                compiled_node_bindings.append(single)
        os.replace(staged, target)
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            pass

    verified_project = load_blueprint_v2(target)
    verified_registry = ModelResourceRegistry.from_project(verified_project)
    verified_metadata = verified_registry.resolve(metadata.model_resource_id)
    resolved_profile = resolve_observer_profile_resource(
        verified_project,
        str(projection["observer_profile_id"]),
        registry=verified_registry,
    )
    verified_bindings = [dict(item) for item in resolved_profile.compiled_model_bindings]
    if binding not in [
        {
            "observer_id": str(item.get("observer_id", "") or ""),
            "model_resource_id": str(item.get("model_resource_id", "") or ""),
            "model_role": str(item.get("model_role", "") or ""),
            "scope": deepcopy(dict(item.get("scope", {}) or {})),
        }
        for item in verified_bindings
    ]:
        raise ModelObserverBindingError("MODEL_BIND_POST_COMMIT_BINDING_MISMATCH")

    receipt = {
        "schema": MODEL_OBSERVER_BINDING_SCHEMA,
        "contract": MODEL_OBSERVER_BINDING_CONTRACT,
        "binding_id": binding_id,
        "state": "committed",
        "operator_kind": "human",
        "reason": str(reason or ""),
        "committed_at_unix": time.time(),
        "model_blueprint_path": str(source),
        "model_resource_id": metadata.model_resource_id,
        "resource_revision": metadata.resource_revision,
        "artifact_sha256": str(context["artifact_sha256"]),
        "target_blueprint_path": str(target),
        "target_blueprint_sha256_before": str(context["target_blueprint_sha256"]),
        "target_blueprint_sha256_after": _sha256_file(target),
        "observer_profile_id": str(projection["observer_profile_id"]),
        "observer_id": str(observer_id),
        "observer_type": str(compatible_by_id[observer_id]["observer_type"]),
        "model_role": metadata.model_role,
        "scope": requested_scope,
        "context_activation": requested_context_activation,
        "target_artifact_path": target_relative_artifact,
        "standard_validator_passed": True,
        "canonical_compiler_passed": True,
        "runtime_run_started": False,
        "model_loaded": False,
        "model_inference": False,
        "runtime_model_replaced": False,
        "capture_changed": False,
        "input_changed": False,
        "verified_approval_status": verified_metadata.approval_status,
        "compiled_binding_seen": any(
            str(item.get("observer_id", "") or "") == observer_id
            and str(item.get("model_resource_id", "") or "") == metadata.model_resource_id
            for item in compiled_node_bindings
        ),
    }
    _atomic_write_json(receipt_path, receipt)
    receipt["receipt_path"] = str(receipt_path.resolve(strict=False))
    return receipt


def model_observer_binding_authority_facts() -> dict[str, bool]:
    return {
        "explicit_human_saved_blueprint_binding_authority": True,
        "explicit_per_observer_activation_scope_authority": True,
        "explicit_binding_scope_context_activation_policy_authority": True,
        "approved_model_required": True,
        "artifact_integrity_verification": True,
        "artifact_copy_into_target_blueprint_scope": True,
        "standard_blueprint_validator_required": True,
        "canonical_saved_blueprint_compiler_required": True,
        "durable_binding_receipt": True,
        "runtime_plan_authority": False,
        "product_runner_authority": False,
        "runtime_model_replacement_authority": False,
        "model_loading_authority": False,
        "model_inference_authority": False,
        "capture_session_authority": False,
        "input_authority": False,
        "automatic_binding": False,
        "automatic_model_promotion": False,
    }


__all__ = [
    "MODEL_OBSERVER_BINDING_SCHEMA",
    "MODEL_OBSERVER_BINDING_CONTEXT_SCHEMA",
    "MODEL_OBSERVER_BINDING_CONTRACT",
    "MODEL_OBSERVER_BINDING_RECEIPT_DIR",
    "ModelObserverBindingError",
    "inspect_model_observer_binding_context",
    "submit_model_observer_binding",
    "model_observer_binding_authority_facts",
]
