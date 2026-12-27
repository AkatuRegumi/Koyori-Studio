from __future__ import annotations

"""Portable exact-file closure for learned-capability Saved Blueprint assets.

A Learned Capability may be an exact Saved Blueprint while still depending on
files addressed relative to that Blueprint (currently canonical sub-Blueprint
files and approved/local ModelResource artifacts).  Moving only the root
Blueprint into LearnedBehaviorLibrary therefore is not a portability proof.

This module owns no execution or planning authority.  It only:

* discovers the bounded local file closure declared by an exact Saved Blueprint;
* records exact SHA-256 identities for that closure;
* copies the exact bytes into an isolated capability bundle without rewriting
  the verified root Blueprint; and
* re-verifies the bundle after restart/materialization.

Dependencies that escape the root Blueprint directory fail closed.  A caller
that needs an external/shared dependency must package/admit it explicitly rather
than silently reaching back to the original authoring location.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.model_resource_registry import (
    MODEL_RESOURCE_TYPE,
    ModelResourceContractError,
    ModelResourceMetadata,
)


LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_SCHEMA = "learned_capability_dependency_closure_v0_1"
LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_CONTRACT = (
    "exact_saved_blueprint_local_relative_dependency_closure_subblueprint_and_model_artifact_"
    "content_hash_pinned_isolated_bundle_no_blueprint_rewrite_no_runtime_no_input_v0_1"
)
LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_SUFFIX = ".dependencies.json"


class LearnedCapabilityDependencyClosureError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_declared_sha256(value: Any) -> str:
    text = _stable_text(value).lower()
    if text.startswith("sha256:"):
        text = text.split(":", 1)[1]
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_MODEL_SHA256_INVALID", _stable_text(value)
        )
    return "sha256:" + text


def _relative_to_root(path: Path, root_dir: Path, *, code: str) -> str:
    try:
        return path.resolve(strict=False).relative_to(root_dir.resolve(strict=False)).as_posix()
    except ValueError as exc:
        raise LearnedCapabilityDependencyClosureError(code, str(path)) from exc


def _resolve_declared_file(
    owner_blueprint: Path,
    locator: str,
    root_dir: Path,
    *,
    invalid_code: str,
    escape_code: str,
) -> Path:
    text = _stable_text(locator)
    if not text:
        raise LearnedCapabilityDependencyClosureError(invalid_code, "empty locator")
    rel = Path(text)
    if rel.anchor:
        raise LearnedCapabilityDependencyClosureError(invalid_code, text)
    target = (owner_blueprint.parent / rel).resolve(strict=False)
    _relative_to_root(target, root_dir, code=escape_code)
    return target


def dependency_closure_path_for_blueprint(blueprint_path: str | Path) -> Path:
    path = Path(blueprint_path).expanduser().resolve(strict=False)
    return path.with_name(path.name + LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_SUFFIX)


def dependency_closure_sha256(closure: Mapping[str, Any]) -> str:
    encoded = json.dumps(closure, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + sha256(encoded.encode("utf-8")).hexdigest()


def build_learned_capability_dependency_closure(
    root_blueprint_path: str | Path,
) -> dict[str, Any]:
    root = Path(root_blueprint_path).expanduser().resolve(strict=False)
    if not root.is_file():
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_ROOT_BLUEPRINT_MISSING", str(root)
        )
    root_dir = root.parent.resolve(strict=False)
    root_sha = _file_sha256(root)
    pending = [root]
    visited: set[Path] = set()
    dependencies: dict[str, dict[str, Any]] = {}

    while pending:
        owner = pending.pop()
        owner = owner.resolve(strict=False)
        if owner in visited:
            continue
        visited.add(owner)
        try:
            project = load_blueprint_v2(owner)
        except Exception as exc:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_BLUEPRINT_INVALID",
                f"{owner}:{type(exc).__name__}:{exc}",
            ) from exc
        owner_rel = _relative_to_root(
            owner, root_dir, code="LEARNED_CAPABILITY_DEPENDENCY_BLUEPRINT_ESCAPES_ROOT"
        )

        for ref in list(project.subblueprints or []):
            child = _resolve_declared_file(
                owner,
                str(ref.path or ""),
                root_dir,
                invalid_code="LEARNED_CAPABILITY_DEPENDENCY_SUBBLUEPRINT_LOCATOR_INVALID",
                escape_code="LEARNED_CAPABILITY_DEPENDENCY_SUBBLUEPRINT_ESCAPES_ROOT",
            )
            if not child.is_file():
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_SUBBLUEPRINT_MISSING", str(child)
                )
            rel = _relative_to_root(
                child, root_dir, code="LEARNED_CAPABILITY_DEPENDENCY_SUBBLUEPRINT_ESCAPES_ROOT"
            )
            record = {
                "kind": "subblueprint_document",
                "relative_locator": rel,
                "sha256": _file_sha256(child),
                "owner_blueprint_relative_path": owner_rel,
                "declared_locator": str(ref.path or ""),
                "reference_id": str(ref.id or ""),
                "required": True,
            }
            existing = dependencies.get(rel)
            if existing is not None and existing["sha256"] != record["sha256"]:
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_LOCATOR_IDENTITY_CONFLICT", rel
                )
            dependencies[rel] = record
            pending.append(child)

        templates = [
            resource.value.get("path") for resource in project.resources
            if resource.resource_type == "template_image"
        ]
        templates.extend(
            node.params.get("path") for node in project.nodes
            if node.spec == "resource.template_image" and not node.params.get("resource_id")
        )
        for locator in templates:
            template = _resolve_declared_file(
                owner, locator, root_dir,
                invalid_code="LEARNED_CAPABILITY_DEPENDENCY_TEMPLATE_LOCATOR_INVALID",
                escape_code="LEARNED_CAPABILITY_DEPENDENCY_TEMPLATE_ESCAPES_ROOT",
            )
            if not template.is_file():
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_TEMPLATE_MISSING", str(template)
                )
            declared = Path(os.path.abspath(owner.parent / _stable_text(locator)))
            if not declared.is_relative_to(root_dir):
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_TEMPLATE_ESCAPES_ROOT", str(declared)
                )
            rel = declared.relative_to(root_dir).as_posix()
            record = {
                "kind": "template_image", "relative_locator": rel, "sha256": _file_sha256(template),
                "owner_blueprint_relative_path": owner_rel, "declared_locator": locator, "required": True,
            }
            existing = dependencies.get(rel)
            if existing is not None and existing["sha256"] != record["sha256"]:
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_LOCATOR_IDENTITY_CONFLICT", rel
                )
            dependencies.setdefault(rel, record)

        for resource in list(project.resources or []):
            if str(resource.resource_type or "") != MODEL_RESOURCE_TYPE:
                continue
            try:
                metadata = ModelResourceMetadata.from_blueprint_resource(resource)
            except ModelResourceContractError as exc:
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_MODEL_RESOURCE_INVALID",
                    f"{resource.id}:{exc.code}",
                ) from exc
            descriptor = metadata.artifact_descriptor
            if not isinstance(descriptor, Mapping):
                continue
            locator = _stable_text(descriptor.get("path"))
            if not locator:
                continue
            artifact = _resolve_declared_file(
                owner,
                locator,
                root_dir,
                invalid_code="LEARNED_CAPABILITY_DEPENDENCY_MODEL_LOCATOR_INVALID",
                escape_code="LEARNED_CAPABILITY_DEPENDENCY_MODEL_ARTIFACT_ESCAPES_ROOT",
            )
            if not artifact.is_file():
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_MODEL_ARTIFACT_MISSING", str(artifact)
                )
            expected = _normalize_declared_sha256(descriptor.get("sha256"))
            actual = _file_sha256(artifact)
            if actual != expected:
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_MODEL_ARTIFACT_HASH_MISMATCH",
                    f"expected={expected};actual={actual};path={artifact}",
                )
            rel = _relative_to_root(
                artifact, root_dir, code="LEARNED_CAPABILITY_DEPENDENCY_MODEL_ARTIFACT_ESCAPES_ROOT"
            )
            record = {
                "kind": "model_artifact",
                "relative_locator": rel,
                "sha256": actual,
                "owner_blueprint_relative_path": owner_rel,
                "declared_locator": locator,
                "model_resource_id": metadata.model_resource_id,
                "model_resource_revision": metadata.resource_revision,
                "required": True,
            }
            existing = dependencies.get(rel)
            if existing is not None and existing["sha256"] != record["sha256"]:
                raise LearnedCapabilityDependencyClosureError(
                    "LEARNED_CAPABILITY_DEPENDENCY_LOCATOR_IDENTITY_CONFLICT", rel
                )
            dependencies[rel] = record

    # The exact root Blueprint has its own existing executable identity.  The
    # closure therefore stores only files referenced by it/nested documents.
    dependencies.pop(root.name, None)
    return {
        "schema": LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_SCHEMA,
        "contract": LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_CONTRACT,
        "root_blueprint_name": root.name,
        "root_blueprint_sha256": root_sha,
        "dependencies": [deepcopy(dependencies[key]) for key in sorted(dependencies)],
        "dependency_count": len(dependencies),
        "root_directory_external_dependency_allowed": False,
        "blueprint_rewrite_performed": False,
        "runtime_authority": False,
        "input_authority": False,
    }


def validate_dependency_closure_payload(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_OBJECT_REQUIRED"
        )
    payload = deepcopy(dict(value))
    if payload.get("schema") != LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_SCHEMA:
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_SCHEMA_UNSUPPORTED"
        )
    if payload.get("contract") != LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_CONTRACT:
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_CONTRACT_UNSUPPORTED"
        )
    _normalize_declared_sha256(payload.get("root_blueprint_sha256"))
    rows = payload.get("dependencies")
    if not isinstance(rows, list) or any(not isinstance(item, Mapping) for item in rows):
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_ROWS_INVALID"
        )
    seen: set[str] = set()
    for raw in rows:
        row = dict(raw)
        rel = _stable_text(row.get("relative_locator"))
        if not rel or Path(rel).is_absolute() or rel in seen:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_LOCATOR_INVALID", rel
            )
        if ".." in Path(rel).parts:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_LOCATOR_INVALID", rel
            )
        seen.add(rel)
        _normalize_declared_sha256(row.get("sha256"))
        if row.get("kind") not in {"subblueprint_document", "model_artifact", "template_image"}:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_KIND_INVALID", str(row.get("kind"))
            )
        if row.get("required") is not True:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_REQUIRED_FLAG_INVALID", rel
            )
    if int(payload.get("dependency_count", -1)) != len(rows):
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_COUNT_MISMATCH"
        )
    return payload


def write_dependency_closure_manifest(value: Any, path: str | Path) -> Path:
    payload = validate_dependency_closure_payload(value)
    target = Path(path).expanduser().resolve(strict=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except Exception as exc:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_EXISTING_INVALID", str(target)
            ) from exc
        if validate_dependency_closure_payload(existing) != payload:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_EXISTING_CONFLICT", str(target)
            )
        return target
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return target


def load_dependency_closure_manifest(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_MANIFEST_MISSING", str(source)
        )
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except Exception as exc:
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_MANIFEST_READ_FAILED", str(source)
        ) from exc
    return validate_dependency_closure_payload(payload)


def _atomic_copy_exact(source: Path, destination: Path, expected_sha256: str) -> bool:
    actual = _file_sha256(source)
    if actual != expected_sha256:
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_SOURCE_HASH_DRIFT",
            f"expected={expected_sha256};actual={actual};source={source}",
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if _file_sha256(destination) != expected_sha256:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_DESTINATION_CONFLICT", str(destination)
            )
        return False
    payload = source.read_bytes()
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=destination.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, destination)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return True


def materialize_dependency_closure(
    source_root_blueprint: str | Path,
    destination_root_blueprint: str | Path,
    closure: Any,
) -> dict[str, Any]:
    payload = validate_dependency_closure_payload(closure)
    source_root = Path(source_root_blueprint).expanduser().resolve(strict=False)
    destination_root = Path(destination_root_blueprint).expanduser().resolve(strict=False)
    if _file_sha256(source_root) != payload["root_blueprint_sha256"]:
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_ROOT_BLUEPRINT_HASH_DRIFT", str(source_root)
        )
    source_dir = source_root.parent.resolve(strict=False)
    destination_dir = destination_root.parent.resolve(strict=False)

    prepared: list[tuple[Path, Path, str]] = []
    for row in payload["dependencies"]:
        rel = Path(str(row["relative_locator"]))
        source = (source_dir / rel).resolve(strict=False)
        _relative_to_root(source, source_dir, code="LEARNED_CAPABILITY_DEPENDENCY_SOURCE_ESCAPES_ROOT")
        destination = (destination_dir / rel).resolve(strict=False)
        _relative_to_root(
            destination,
            destination_dir,
            code="LEARNED_CAPABILITY_DEPENDENCY_DESTINATION_ESCAPES_BUNDLE",
        )
        expected = str(row["sha256"])
        if not source.is_file():
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_SOURCE_MISSING", str(source)
            )
        if _file_sha256(source) != expected:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_SOURCE_HASH_DRIFT", str(source)
            )
        if destination.exists() and _file_sha256(destination) != expected:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_DESTINATION_CONFLICT", str(destination)
            )
        prepared.append((source, destination, expected))

    created = 0
    reused = 0
    for source, destination, expected in prepared:
        if _atomic_copy_exact(source, destination, expected):
            created += 1
        else:
            reused += 1
    return {
        "dependency_count": len(prepared),
        "dependency_files_created": created,
        "dependency_files_reused": reused,
        "blueprint_rewrite_performed": False,
    }


def verify_materialized_dependency_closure(
    destination_root_blueprint: str | Path,
    closure: Any,
) -> dict[str, Any]:
    payload = validate_dependency_closure_payload(closure)
    root = Path(destination_root_blueprint).expanduser().resolve(strict=False)
    if not root.is_file():
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_ROOT_BLUEPRINT_MISSING", str(root)
        )
    if _file_sha256(root) != payload["root_blueprint_sha256"]:
        raise LearnedCapabilityDependencyClosureError(
            "LEARNED_CAPABILITY_DEPENDENCY_ROOT_BLUEPRINT_HASH_MISMATCH", str(root)
        )
    root_dir = root.parent.resolve(strict=False)
    for row in payload["dependencies"]:
        dep = (root_dir / Path(str(row["relative_locator"]))).resolve(strict=False)
        _relative_to_root(
            dep, root_dir, code="LEARNED_CAPABILITY_DEPENDENCY_DESTINATION_ESCAPES_BUNDLE"
        )
        if not dep.is_file():
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_MATERIALIZED_FILE_MISSING", str(dep)
            )
        actual = _file_sha256(dep)
        if actual != str(row["sha256"]):
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_MATERIALIZED_FILE_HASH_MISMATCH",
                f"expected={row['sha256']};actual={actual};path={dep}",
            )
    return {
        "ok": True,
        "dependency_count": len(payload["dependencies"]),
        "root_blueprint_sha256": payload["root_blueprint_sha256"],
    }


def read_materialized_template_pngs(blueprint_path: str | Path, closure: Mapping[str, Any]):
    """Read only the pinned template bytes for the installed capability preview."""
    blueprint = Path(blueprint_path).resolve()
    for row in closure["dependencies"]:
        if row["kind"] != "template_image":
            continue
        relative = row["relative_locator"]
        path = _resolve_declared_file(
            blueprint, relative, blueprint.parent,
            invalid_code="LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_LOCATOR_INVALID",
            escape_code="LEARNED_CAPABILITY_DEPENDENCY_DESTINATION_ESCAPES_BUNDLE",
        )
        data = path.read_bytes()
        if "sha256:" + sha256(data).hexdigest() != row["sha256"]:
            raise LearnedCapabilityDependencyClosureError(
                "LEARNED_CAPABILITY_DEPENDENCY_MATERIALIZED_FILE_HASH_MISMATCH", relative
            )
        yield relative, data


__all__ = [
    "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_SCHEMA",
    "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_CONTRACT",
    "LEARNED_CAPABILITY_DEPENDENCY_CLOSURE_SUFFIX",
    "LearnedCapabilityDependencyClosureError",
    "dependency_closure_path_for_blueprint",
    "build_learned_capability_dependency_closure",
    "validate_dependency_closure_payload",
    "write_dependency_closure_manifest",
    "load_dependency_closure_manifest",
    "materialize_dependency_closure",
    "verify_materialized_dependency_closure",
    "read_materialized_template_pngs",
]
