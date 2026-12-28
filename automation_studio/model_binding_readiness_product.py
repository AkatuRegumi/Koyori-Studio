from __future__ import annotations

"""TW6 restart-safe saved-Blueprint ModelResource binding readiness diagnostics.

This is a read-only product seam over the durable facts created by TW3-TW5.
Every inspection reloads the saved Blueprint from disk, restores the exact
ModelResource / revision / artifact identity that the binding names, verifies
artifact and observer compatibility, and returns bounded typed blockers.

TW6 does not mutate the Blueprint, change approval/binding lifecycle, load or
infer a model, create a RuntimePlan, run the product Runner, or touch Capture /
Input.  It is deliberately the final pre-runtime Training & Models closure.
"""

from copy import deepcopy
import hashlib
from pathlib import Path
from typing import Any, Mapping

from automation_studio.approved_model_runtime_product import (
    APPROVED_RGB_LINEAR_ARTIFACT_KIND,
    YOLO_LOCAL_ARTIFACT_KIND,
    APPROVED_YOLO_BACKENDS,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.io_transport_resources import bound_project_resource, bound_project_resources
from automation_studio.model_resource_registry import (
    MODEL_RESOURCE_TYPE,
    MODEL_RESOURCE_NOT_APPROVED,
    ModelResourceRegistry,
    ModelResourceContractError,
    ModelResourceMetadata,
    compile_observer_profile,
    resolve_observer_profile_resource,
)
from automation_studio.scene_entity_resources import lower_scene_entity_profile
from automation_studio.unified_perception import (
    APPROVED_RGB_LINEAR_MODEL_OBSERVER,
    UnifiedPerceptionProfile,
    YOLO_DETECT_OBSERVER,
)

MODEL_BINDING_READINESS_SCHEMA = "model_resource_binding_readiness_v0_1"
MODEL_BINDING_READINESS_CONTRACT = (
    "fresh_saved_blueprint_reload_exact_modelresource_revision_artifact_identity_restoration_"
    "bounded_typed_availability_and_failure_diagnostics_no_mutation_no_approval_change_no_binding_change_"
    "no_runtime_run_no_model_load_no_model_inference_no_runtime_replace_no_capture_no_input_v0_1"
)

READY = "ready"
BLOCKED = "blocked"
UNBOUND = "unbound"

ISSUE_PROFILE_INVALID = "MODEL_BINDING_DIAG_OBSERVER_PROFILE_INVALID"
ISSUE_LEGACY_BINDING_UNSUPPORTED = "MODEL_BINDING_DIAG_LEGACY_BINDING_UNSUPPORTED"
ISSUE_BINDING_INVALID = "MODEL_BINDING_DIAG_BINDING_INVALID"
ISSUE_OBSERVER_NOT_FOUND = "MODEL_BINDING_DIAG_OBSERVER_NOT_FOUND"
ISSUE_OBSERVER_DISABLED = "MODEL_BINDING_DIAG_OBSERVER_DISABLED"
ISSUE_MODEL_RESOURCE_NOT_FOUND = "MODEL_BINDING_DIAG_MODEL_RESOURCE_NOT_FOUND"
ISSUE_MODEL_RESOURCE_DUPLICATE = "MODEL_BINDING_DIAG_MODEL_RESOURCE_DUPLICATE"
ISSUE_MODEL_RESOURCE_INVALID = "MODEL_BINDING_DIAG_MODEL_RESOURCE_INVALID"
ISSUE_MODEL_NOT_APPROVED = "MODEL_BINDING_DIAG_MODEL_NOT_APPROVED"
ISSUE_MODEL_ROLE_MISMATCH = "MODEL_BINDING_DIAG_MODEL_ROLE_MISMATCH"
ISSUE_MODEL_SCOPE_MISMATCH = "MODEL_BINDING_DIAG_MODEL_SCOPE_MISMATCH"
ISSUE_OBSERVER_TYPE_INCOMPATIBLE = "MODEL_BINDING_DIAG_OBSERVER_TYPE_INCOMPATIBLE"
ISSUE_ARTIFACT_DESCRIPTOR_INVALID = "MODEL_BINDING_DIAG_ARTIFACT_DESCRIPTOR_INVALID"
ISSUE_ARTIFACT_PATH_INVALID = "MODEL_BINDING_DIAG_ARTIFACT_PATH_INVALID"
ISSUE_ARTIFACT_MISSING = "MODEL_BINDING_DIAG_ARTIFACT_MISSING"
ISSUE_ARTIFACT_HASH_MISMATCH = "MODEL_BINDING_DIAG_ARTIFACT_HASH_MISMATCH"
ISSUE_ARTIFACT_KIND_INCOMPATIBLE = "MODEL_BINDING_DIAG_ARTIFACT_KIND_INCOMPATIBLE"
ISSUE_BACKEND_UNSUPPORTED = "MODEL_BINDING_DIAG_BACKEND_UNSUPPORTED"
ISSUE_CLASS_MAP_INVALID = "MODEL_BINDING_DIAG_CLASS_MAP_INVALID"


class ModelBindingReadinessError(ValueError):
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


def _issue(code: str, detail: str = "", *, field: str = "") -> dict[str, str]:
    payload = {"code": str(code), "detail": str(detail)}
    if field:
        payload["field"] = str(field)
    return payload


def _artifact_projection(
    *,
    blueprint_path: Path,
    metadata: ModelResourceMetadata,
    observer_type: str,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    issues: list[dict[str, str]] = []
    descriptor = metadata.artifact_descriptor
    if not isinstance(descriptor, Mapping):
        return {
            "kind": "",
            "backend_id": "",
            "relative_path": "",
            "path": "",
            "expected_sha256": "",
            "actual_sha256": "",
            "exists": False,
            "hash_matches": False,
        }, [_issue(ISSUE_ARTIFACT_DESCRIPTOR_INVALID, "artifact_descriptor must be an object")]

    descriptor = {str(key): value for key, value in descriptor.items()}
    kind = str(descriptor.get("kind", "") or "").strip()
    backend_id = str(descriptor.get("backend_id", "") or "").strip().lower()
    relative = str(descriptor.get("path", "") or "").strip()
    expected = str(descriptor.get("sha256", "") or "").strip().lower()
    if expected.startswith("sha256:"):
        expected = expected.split(":", 1)[1]

    if not relative or not expected or len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
        issues.append(_issue(
            ISSUE_ARTIFACT_DESCRIPTOR_INVALID,
            "artifact path and lowercase SHA-256 digest are required",
            field="artifact_descriptor",
        ))

    rel = Path(relative) if relative else Path()
    artifact_path = blueprint_path.parent.resolve(strict=False)
    path_valid = bool(relative) and not rel.is_absolute() and ".." not in rel.parts
    if path_valid:
        artifact_path = (blueprint_path.parent / rel).resolve(strict=False)
        try:
            artifact_path.relative_to(blueprint_path.parent.resolve(strict=False))
        except ValueError:
            path_valid = False
    if not path_valid:
        issues.append(_issue(ISSUE_ARTIFACT_PATH_INVALID, relative, field="artifact_descriptor.path"))

    exists = path_valid and artifact_path.is_file()
    actual = _sha256_file(artifact_path) if exists else ""
    if path_valid and not exists:
        issues.append(_issue(ISSUE_ARTIFACT_MISSING, str(artifact_path), field="artifact_descriptor.path"))
    hash_matches = bool(exists and expected and actual == expected)
    if exists and expected and actual != expected:
        issues.append(_issue(
            ISSUE_ARTIFACT_HASH_MISMATCH,
            f"expected={expected}; actual={actual}",
            field="artifact_descriptor.sha256",
        ))

    if observer_type == YOLO_DETECT_OBSERVER:
        if kind != YOLO_LOCAL_ARTIFACT_KIND:
            issues.append(_issue(
                ISSUE_ARTIFACT_KIND_INCOMPATIBLE,
                f"observer_type={observer_type!r}; artifact_kind={kind!r}",
            ))
        if (backend_id or "ultralytics") not in APPROVED_YOLO_BACKENDS:
            issues.append(_issue(ISSUE_BACKEND_UNSUPPORTED, backend_id or "<empty>", field="artifact_descriptor.backend_id"))
        if backend_id == "onnx_yolo" and rel.suffix.lower() != ".onnx":
            issues.append(_issue(ISSUE_ARTIFACT_KIND_INCOMPATIBLE, "ONNX_YOLO_LOCAL_ONNX_REQUIRED"))
        raw_map = descriptor.get("class_map")
        class_map_ok = isinstance(raw_map, Mapping) and bool(raw_map)
        if class_map_ok:
            try:
                class_map_ok = all(int(k) >= 0 and int(v) >= 0 for k, v in raw_map.items())
            except Exception:
                class_map_ok = False
        if not class_map_ok:
            issues.append(_issue(ISSUE_CLASS_MAP_INVALID, "class_map must be a non-empty integer-id mapping"))
    elif observer_type == APPROVED_RGB_LINEAR_MODEL_OBSERVER:
        if kind != APPROVED_RGB_LINEAR_ARTIFACT_KIND:
            issues.append(_issue(
                ISSUE_ARTIFACT_KIND_INCOMPATIBLE,
                f"observer_type={observer_type!r}; artifact_kind={kind!r}",
            ))

    return {
        "kind": kind,
        "backend_id": backend_id,
        "relative_path": relative,
        "path": str(artifact_path) if relative else "",
        "expected_sha256": expected,
        "training_job_id": str(descriptor.get("training_job_id") or ""),
        "actual_sha256": actual,
        "exists": bool(exists),
        "hash_matches": bool(hash_matches),
    }, issues


def _resource_candidates(project: Any, model_resource_id: str) -> list[Any]:
    return [
        resource
        for resource in project.resources
        if resource.resource_type == MODEL_RESOURCE_TYPE
        and str(resource.value.get("model_resource_id", "") or "") == str(model_resource_id)
    ]


def _readiness_profiles(project, blueprint_path, issues):
    for resource in project.resources:
        if resource.resource_type == "observer_profile":
            yield resource.id, resource.value, []

    # SceneEntity slots exist only after lowering their authored resource edges.
    # Use the same compiler step without loading models or starting a RuntimePlan.
    for node in project.nodes:
        if node.spec != "orchestrator.scene_state_source":
            continue
        cards = bound_project_resources(
            project, node_id=node.id, port_name="scene_entities", expected_resource_type="scene_entity",
        )
        slots = {card.value["entity_id"] for card in cards if card.value.get("source_kind") == "yolo"}
        if not slots:
            continue
        params = dict(node.params)
        bound = bound_project_resource(
            project, node_id=node.id, port_name="observer_profile", expected_resource_type="observer_profile",
        )
        profile_ref = bound.id if bound else params.get("observer_profile_id")
        profile_issues = []
        try:
            registry = ModelResourceRegistry.from_project(project)
            if profile_ref:
                profile = resolve_observer_profile_resource(project, profile_ref, registry=registry)
                params["perception_profile"] = profile.profile.to_dict()
            payload, _ = lower_scene_entity_profile(
                project, node.id, params, blueprint_path, resources=cards, model_registry=registry,
            )
            profile_id = str(payload.get("profile_id") or node.id)
            try:
                value = compile_observer_profile(payload, profile_id, registry).profile.to_dict()
            except ModelResourceContractError as exc:
                if exc.code != MODEL_RESOURCE_NOT_APPROVED:
                    raise
                # Show the blocked slots of the same lowered profile without
                # admitting a profile that the compiler still refuses.
                profile_issues = [_issue(ISSUE_PROFILE_INVALID, f"{node.id}: {exc}")]
                value = UnifiedPerceptionProfile.from_dict(payload).to_dict()
        except (ValueError, TypeError, KeyError) as exc:
            issues.append(_issue(ISSUE_PROFILE_INVALID, f"{node.id}: {exc}"))
            continue
        issues.extend(profile_issues)
        yield node.id, {
            **value,
            "profile_id": profile_id,
            "model_bindings": [row for row in value["model_bindings"] if row["observer_id"] in slots],
        }, profile_issues


def _profile_rows(project: Any, blueprint_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    rows: list[dict[str, Any]] = []
    top_issues: list[dict[str, str]] = []
    for resource_id, payload, profile_issues in _readiness_profiles(project, blueprint_path, top_issues):
        value = deepcopy(dict(payload)) if isinstance(payload, Mapping) else {}
        profile_id = str(value.get("profile_id", resource_id) or resource_id)
        profile_scope = deepcopy(dict(value.get("scope", {}))) if isinstance(value.get("scope", {}), Mapping) else {}
        raw_observers = value.get("observers", [])
        if not isinstance(raw_observers, list):
            top_issues.append(_issue(ISSUE_PROFILE_INVALID, f"{profile_id}: observers must be a list"))
            continue
        observers: dict[str, dict[str, Any]] = {}
        for raw in raw_observers:
            if not isinstance(raw, Mapping):
                continue
            observer_id = str(raw.get("observer_id", "") or "")
            if observer_id:
                observers[observer_id] = deepcopy(dict(raw))

        legacy = value.get("model_binding", {})
        if legacy not in ({}, None, ""):
            top_issues.append(_issue(
                ISSUE_LEGACY_BINDING_UNSUPPORTED,
                f"observer_profile_id={profile_id!r} uses singular model_binding",
            ))

        raw_bindings = value.get("model_bindings", [])
        if raw_bindings in (None, ""):
            raw_bindings = []
        if not isinstance(raw_bindings, list):
            top_issues.append(_issue(ISSUE_PROFILE_INVALID, f"{profile_id}: model_bindings must be a list"))
            continue

        for index, raw_binding in enumerate(raw_bindings):
            binding_issues = list(profile_issues)
            if not isinstance(raw_binding, Mapping):
                binding_issues.append(_issue(ISSUE_BINDING_INVALID, f"model_bindings[{index}] must be an object"))
                raw_binding = {}
            binding = deepcopy(dict(raw_binding))
            observer_id = str(binding.get("observer_id", "") or "").strip()
            model_id = str(binding.get("model_resource_id", "") or "").strip()
            requested_role = str(binding.get("model_role", "") or "").strip()
            requested_scope = deepcopy(dict(binding.get("scope", profile_scope))) if isinstance(binding.get("scope", profile_scope), Mapping) else {}
            observer = observers.get(observer_id)
            observer_type = str(observer.get("observer_type", "") or "") if observer else ""
            observer_enabled = bool(observer.get("enabled", True)) if observer else False
            if not observer_id or not model_id or not requested_role:
                binding_issues.append(_issue(ISSUE_BINDING_INVALID, "observer_id/model_resource_id/model_role are required"))
            if observer is None:
                binding_issues.append(_issue(ISSUE_OBSERVER_NOT_FOUND, observer_id or "<empty>"))
            elif not observer_enabled:
                binding_issues.append(_issue(ISSUE_OBSERVER_DISABLED, observer_id))

            model_projection: dict[str, Any] = {
                "model_resource_id": model_id,
                "source_resource_id": "",
                "model_role": "",
                "approval_status": "",
                "approval_source": "",
                "resource_revision": "",
                "scope": {},
                "compatible_observer_types": [],
            }
            artifact_projection: dict[str, Any] = {
                "kind": "",
                "backend_id": "",
                "relative_path": "",
                "path": "",
                "expected_sha256": "",
                "actual_sha256": "",
                "exists": False,
                "hash_matches": False,
            }
            candidates = _resource_candidates(project, model_id) if model_id else []
            if not candidates:
                binding_issues.append(_issue(ISSUE_MODEL_RESOURCE_NOT_FOUND, model_id or "<empty>"))
            elif len(candidates) > 1:
                binding_issues.append(_issue(ISSUE_MODEL_RESOURCE_DUPLICATE, f"model_resource_id={model_id!r}; count={len(candidates)}"))
            else:
                try:
                    metadata = ModelResourceMetadata.from_blueprint_resource(candidates[0])
                except ModelResourceContractError as exc:
                    binding_issues.append(_issue(ISSUE_MODEL_RESOURCE_INVALID, f"{exc.code}: {exc.detail}"))
                else:
                    model_projection = {
                        "model_resource_id": metadata.model_resource_id,
                        "source_resource_id": metadata.source_resource_id,
                        "resource_name": str(candidates[0].name or ""),
                        "model_role": metadata.model_role,
                        "approval_status": metadata.approval_status,
                        "approval_source": metadata.approval_source,
                        "resource_revision": metadata.resource_revision,
                        "scope": deepcopy(metadata.scope),
                        "compatible_observer_types": list(metadata.compatible_observer_types),
                    }
                    if metadata.approval_status != "approved":
                        binding_issues.append(_issue(ISSUE_MODEL_NOT_APPROVED, metadata.approval_status))
                    if requested_role != metadata.model_role:
                        binding_issues.append(_issue(
                            ISSUE_MODEL_ROLE_MISMATCH,
                            f"binding={requested_role!r}; resource={metadata.model_role!r}",
                        ))
                    if not _scope_compatible(metadata.scope, requested_scope):
                        binding_issues.append(_issue(
                            ISSUE_MODEL_SCOPE_MISMATCH,
                            f"binding={requested_scope!r}; resource={metadata.scope!r}",
                        ))
                    if observer_type and observer_type not in set(metadata.compatible_observer_types):
                        binding_issues.append(_issue(
                            ISSUE_OBSERVER_TYPE_INCOMPATIBLE,
                            f"observer_type={observer_type!r}; compatible={list(metadata.compatible_observer_types)!r}",
                        ))
                    artifact_projection, artifact_issues = _artifact_projection(
                        blueprint_path=blueprint_path,
                        metadata=metadata,
                        observer_type=observer_type,
                    )
                    binding_issues.extend(artifact_issues)

            rows.append({
                "observer_profile_id": profile_id,
                "observer_profile_resource_id": resource_id,
                "observer_id": observer_id,
                "observer_type": observer_type,
                "observer_enabled": bool(observer_enabled),
                "profile_scope": profile_scope,
                "binding": binding,
                "requested_model_role": requested_role,
                "requested_scope": requested_scope,
                "model_resource": model_projection,
                "artifact": artifact_projection,
                "status": READY if not binding_issues else BLOCKED,
                "issue_codes": [item["code"] for item in binding_issues],
                "issues": binding_issues,
                "restart_safe_exact_revision_restored": bool(
                    not binding_issues
                    and model_projection.get("resource_revision")
                    and artifact_projection.get("hash_matches")
                ),
            })
    rows.sort(key=lambda row: (row["observer_profile_id"], row["observer_id"], row["model_resource"].get("model_resource_id", "")))
    return rows, top_issues


def inspect_model_binding_readiness(target_blueprint_path: str | Path) -> dict[str, Any]:
    """Freshly reload one saved Blueprint and return exact readiness/blockers.

    No cached lifecycle context is accepted.  This is intentional: every call is
    restart-safe by construction and derives truth only from the current durable
    saved Blueprint and its target-local immutable artifacts.
    """

    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    if not target.is_file():
        raise ModelBindingReadinessError("MODEL_BINDING_DIAG_TARGET_BLUEPRINT_NOT_FOUND", str(target))
    try:
        project = load_blueprint_v2(target)
    except Exception as exc:
        raise ModelBindingReadinessError("MODEL_BINDING_DIAG_TARGET_BLUEPRINT_UNREADABLE", str(exc)) from exc

    target_sha = _sha256_file(target)
    binding_rows, top_issues = _profile_rows(project, target)
    ready_count = sum(row["status"] == READY for row in binding_rows)
    blocked_count = sum(row["status"] == BLOCKED for row in binding_rows)
    if top_issues or blocked_count:
        overall = BLOCKED
    elif binding_rows:
        overall = READY
    else:
        overall = UNBOUND

    issue_codes = sorted({
        item["code"]
        for item in top_issues
    } | {
        code
        for row in binding_rows
        for code in row["issue_codes"]
    })
    exact_restored = bool(
        binding_rows
        and not top_issues
        and all(row["restart_safe_exact_revision_restored"] for row in binding_rows)
    )
    return {
        "schema": MODEL_BINDING_READINESS_SCHEMA,
        "contract": MODEL_BINDING_READINESS_CONTRACT,
        "target_blueprint_path": str(target),
        "target_blueprint_sha256": target_sha,
        "fresh_saved_blueprint_reload": True,
        "durable_saved_blueprint_truth": True,
        "overall_status": overall,
        "binding_count": len(binding_rows),
        "ready_binding_count": ready_count,
        "blocked_binding_count": blocked_count,
        "issue_codes": issue_codes,
        "issues": top_issues,
        "bindings": binding_rows,
        "restart_safe_exact_revision_restored": exact_restored,
        "automatic_fallback_selected": False,
        "approval_status_mutated": False,
        "binding_mutated": False,
        "artifact_mutated": False,
        "runtime_run_started": False,
        "model_loaded": False,
        "model_inference": False,
        "runtime_model_replaced": False,
        "capture_started": False,
        "input_sent": False,
    }


def model_binding_readiness_authority_facts() -> dict[str, bool]:
    return {
        "read_only_binding_readiness_projection": True,
        "fresh_saved_blueprint_reload": True,
        "exact_revision_and_artifact_restoration_projection": True,
        "typed_failure_diagnostics": True,
        "automatic_fallback_authority": False,
        "approval_mutation_authority": False,
        "binding_mutation_authority": False,
        "artifact_mutation_authority": False,
        "runtime_plan_authority": False,
        "product_runner_authority": False,
        "runtime_model_replacement_authority": False,
        "model_loading_authority": False,
        "model_inference_authority": False,
        "capture_session_authority": False,
        "input_authority": False,
    }


__all__ = [
    "MODEL_BINDING_READINESS_SCHEMA",
    "MODEL_BINDING_READINESS_CONTRACT",
    "ModelBindingReadinessError",
    "inspect_model_binding_readiness",
    "model_binding_readiness_authority_facts",
    "READY",
    "BLOCKED",
    "UNBOUND",
]


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="TW6 read-only saved-Blueprint model binding readiness diagnostics")
    parser.add_argument("target_blueprint")
    parser.add_argument("--check-ready", action="store_true")
    parser.add_argument("--print", dest="print_report", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = inspect_model_binding_readiness(args.target_blueprint)
    except ModelBindingReadinessError as exc:
        report = {
            "schema": MODEL_BINDING_READINESS_SCHEMA,
            "contract": MODEL_BINDING_READINESS_CONTRACT,
            "overall_status": BLOCKED,
            "issue_codes": [exc.code],
            "error": str(exc),
        }
    if args.print_report:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if args.check_ready and report.get("overall_status") != READY:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
