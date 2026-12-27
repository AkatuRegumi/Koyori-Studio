from __future__ import annotations

"""Non-executable learned-capability identity and manifest contracts.

LC1 deliberately separates three identities that older Learned Behavior assets mixed
through Blueprint paths and behavior revision IDs:

``capability_id``
    Stable logical identity ("what capability is this?").
``revision``
    One learned capability revision under that logical identity.
``content_hash``
    Immutable semantic/executable content identity.  It excludes locator,
    presentation, provenance timestamps and admission state.

The manifest is metadata only.  It never loads a Runner, creates a RuntimePlan,
grants input authority, or replaces the canonical Saved Blueprint execution truth.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Iterable, Mapping

from automation_studio.blueprint_v2 import BlueprintV2Project, load_blueprint_v2, project_uid
from automation_studio.model_resource_registry import MODEL_RESOURCE_SCHEMA, MODEL_RESOURCE_TYPE


LEARNED_CAPABILITY_MANIFEST_SCHEMA = "learned_capability_manifest_v0_1"
LEARNED_CAPABILITY_MANIFEST_CONTRACT = (
    "non_executable_versioned_learned_capability_identity_semantic_contract_exact_blueprint_"
    "reference_content_hash_provenance_no_runtime_no_input_no_registry_execution_v0_1"
)
LEARNED_CAPABILITY_MANIFEST_SUFFIX = ".learned_capability_manifest.json"
LEARNED_CAPABILITY_ADMISSION_STATES = frozenset({"draft", "promoted", "approved", "rejected", "deprecated", "legacy"})


class LearnedCapabilityManifestError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _strict_keys(payload: Mapping[str, Any], allowed: set[str], code: str) -> None:
    extra = sorted(str(key) for key in set(payload) - allowed)
    if extra:
        raise LearnedCapabilityManifestError(f"{code}: {','.join(extra)}")


def _string_tuple(value: Any, *, code: str, allow_empty: bool = True) -> tuple[str, ...]:
    if value in (None, "") and allow_empty:
        return ()
    if not isinstance(value, (list, tuple)):
        raise LearnedCapabilityManifestError(code)
    result = tuple(_stable_text(item) for item in value)
    if any(not item for item in result):
        raise LearnedCapabilityManifestError(code)
    return result


def manifest_path_for_blueprint(blueprint_path: str | Path) -> Path:
    path = Path(blueprint_path).expanduser().resolve(strict=False)
    suffix = ".blueprint_v2.json"
    base = path.name[:-len(suffix)] if path.name.endswith(suffix) else path.stem
    return path.with_name(f"{base}{LEARNED_CAPABILITY_MANIFEST_SUFFIX}")


@dataclass(frozen=True, slots=True)
class LearnedCapabilityPortSignature:
    port_id: str
    direction: str
    edge_kind: str
    port_type: str
    required: bool = False
    multiple: bool = False

    def __post_init__(self) -> None:
        if not _stable_text(self.port_id):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_PORT_ID_EMPTY")
        if self.direction not in {"input", "output"}:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_PORT_DIRECTION_INVALID")
        if self.edge_kind not in {"exec", "data", "resource", "event"}:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_PORT_EDGE_KIND_INVALID")
        if not _stable_text(self.port_type):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_PORT_TYPE_EMPTY")

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilityPortSignature":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_PORT_OBJECT_REQUIRED")
        data = dict(payload)
        _strict_keys(data, {"port_id", "direction", "edge_kind", "port_type", "required", "multiple"}, "LEARNED_CAPABILITY_PORT_ADDITIONAL_FIELD")
        return cls(
            port_id=_stable_text(data.get("port_id")),
            direction=_stable_text(data.get("direction")),
            edge_kind=_stable_text(data.get("edge_kind")),
            port_type=_stable_text(data.get("port_type")),
            required=bool(data.get("required", False)),
            multiple=bool(data.get("multiple", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "port_id": self.port_id,
            "direction": self.direction,
            "edge_kind": self.edge_kind,
            "port_type": self.port_type,
            "required": bool(self.required),
            "multiple": bool(self.multiple),
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilityExecutableReference:
    blueprint_sha256: str
    capability_export_id: str
    capability_export_revision: str
    interface_id: str
    interface_revision: str
    relative_locator: str
    project_uid: str = ""
    definition_document_id: str = ""

    def __post_init__(self) -> None:
        required = (
            self.blueprint_sha256,
            self.capability_export_id,
            self.capability_export_revision,
            self.interface_id,
            self.interface_revision,
            self.relative_locator,
        )
        if any(not _stable_text(item) for item in required):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_EXECUTABLE_REFERENCE_INCOMPLETE")
        locator = Path(self.relative_locator)
        if locator.is_absolute() or ".." in locator.parts:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_EXECUTABLE_LOCATOR_INVALID")
        if not self.blueprint_sha256.startswith("sha256:"):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_BLUEPRINT_HASH_INVALID")

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilityExecutableReference":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_EXECUTABLE_REFERENCE_REQUIRED")
        data = dict(payload)
        _strict_keys(
            data,
            {
                "blueprint_sha256", "project_uid", "definition_document_id", "capability_export_id",
                "capability_export_revision", "interface_id", "interface_revision", "relative_locator",
            },
            "LEARNED_CAPABILITY_EXECUTABLE_REFERENCE_ADDITIONAL_FIELD",
        )
        return cls(
            blueprint_sha256=_stable_text(data.get("blueprint_sha256")),
            project_uid=_stable_text(data.get("project_uid")),
            definition_document_id=_stable_text(data.get("definition_document_id")),
            capability_export_id=_stable_text(data.get("capability_export_id")),
            capability_export_revision=_stable_text(data.get("capability_export_revision")),
            interface_id=_stable_text(data.get("interface_id")),
            interface_revision=_stable_text(data.get("interface_revision")),
            relative_locator=_stable_text(data.get("relative_locator")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "blueprint_sha256": self.blueprint_sha256,
            "project_uid": self.project_uid,
            "definition_document_id": self.definition_document_id,
            "capability_export_id": self.capability_export_id,
            "capability_export_revision": self.capability_export_revision,
            "interface_id": self.interface_id,
            "interface_revision": self.interface_revision,
            "relative_locator": self.relative_locator,
        }

    def content_dict(self) -> dict[str, Any]:
        payload = self.to_dict()
        payload.pop("relative_locator", None)
        return payload


@dataclass(frozen=True, slots=True)
class LearnedCapabilityResourceReference:
    ref_id: str
    revision_or_hash: str = ""
    required: bool = True

    def __post_init__(self) -> None:
        if not _stable_text(self.ref_id):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_RESOURCE_REF_ID_EMPTY")

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilityResourceReference":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_RESOURCE_REF_OBJECT_REQUIRED")
        data = dict(payload)
        _strict_keys(data, {"ref_id", "revision_or_hash", "required"}, "LEARNED_CAPABILITY_RESOURCE_REF_ADDITIONAL_FIELD")
        return cls(
            ref_id=_stable_text(data.get("ref_id")),
            revision_or_hash=_stable_text(data.get("revision_or_hash")),
            required=bool(data.get("required", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref_id": self.ref_id,
            "revision_or_hash": self.revision_or_hash,
            "required": bool(self.required),
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilityManifest:
    capability_id: str
    revision: str
    content_hash: str
    intent_family: str
    intent_signature: dict[str, Any]
    typed_inputs: tuple[LearnedCapabilityPortSignature, ...]
    typed_outputs: tuple[LearnedCapabilityPortSignature, ...]
    preconditions: tuple[dict[str, Any], ...]
    effect_signature: dict[str, Any]
    verification: dict[str, Any]
    applicability: dict[str, Any]
    executable_blueprint_ref: LearnedCapabilityExecutableReference
    model_resource_refs: tuple[LearnedCapabilityResourceReference, ...] = ()
    observer_profile_refs: tuple[LearnedCapabilityResourceReference, ...] = ()
    dependency_refs: tuple[LearnedCapabilityResourceReference, ...] = ()
    provenance: dict[str, Any] = field(default_factory=dict)
    admission_state: str = "promoted"
    display_name: str = ""
    description: str = ""
    semantic_tags: tuple[str, ...] = ()
    role_tags: tuple[str, ...] = ()
    side_effect_policy: str = "OBSERVE"
    schema: str = LEARNED_CAPABILITY_MANIFEST_SCHEMA
    contract: str = LEARNED_CAPABILITY_MANIFEST_CONTRACT

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_MANIFEST_SCHEMA:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_MANIFEST_SCHEMA_UNSUPPORTED")
        if self.contract != LEARNED_CAPABILITY_MANIFEST_CONTRACT:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_MANIFEST_CONTRACT_UNSUPPORTED")
        if not _stable_text(self.capability_id):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_ID_EMPTY")
        if not _stable_text(self.revision):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_REVISION_EMPTY")
        if not _stable_text(self.intent_family):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_INTENT_FAMILY_EMPTY")
        if not isinstance(self.intent_signature, dict) or not self.intent_signature:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_INTENT_SIGNATURE_INVALID")
        if not isinstance(self.effect_signature, dict) or not self.effect_signature:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_EFFECT_SIGNATURE_INVALID")
        if not isinstance(self.verification, dict) or not self.verification:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_VERIFICATION_INVALID")
        if not isinstance(self.applicability, dict) or not self.applicability:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_APPLICABILITY_INVALID")
        if self.admission_state not in LEARNED_CAPABILITY_ADMISSION_STATES:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_ADMISSION_STATE_INVALID")
        if not _stable_text(self.side_effect_policy):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_SIDE_EFFECT_POLICY_EMPTY")
        if any(item.direction != "input" for item in self.typed_inputs):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_TYPED_INPUT_DIRECTION_INVALID")
        if any(item.direction != "output" for item in self.typed_outputs):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_TYPED_OUTPUT_DIRECTION_INVALID")
        expected = compute_learned_capability_content_hash(self)
        if self.content_hash != expected:
            raise LearnedCapabilityManifestError(
                f"LEARNED_CAPABILITY_CONTENT_HASH_MISMATCH: expected={expected} actual={self.content_hash}"
            )

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilityManifest":
        return cls._parse(payload, owned=False)

    @classmethod
    def _parse(cls, payload: Any, *, owned: bool) -> "LearnedCapabilityManifest":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_MANIFEST_OBJECT_REQUIRED")
        data = dict(payload)
        allowed = {
            "schema", "contract", "capability_id", "revision", "content_hash", "intent_family",
            "intent_signature", "typed_inputs", "typed_outputs", "preconditions", "effect_signature",
            "verification", "applicability", "executable_blueprint_ref", "model_resource_refs",
            "observer_profile_refs", "dependency_refs", "provenance", "admission_state", "display_name",
            "description", "semantic_tags", "role_tags", "side_effect_policy",
        }
        _strict_keys(data, allowed, "LEARNED_CAPABILITY_MANIFEST_ADDITIONAL_FIELD")
        if _stable_text(data.get("schema")) != LEARNED_CAPABILITY_MANIFEST_SCHEMA:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_MANIFEST_SCHEMA_UNSUPPORTED")
        if _stable_text(data.get("contract")) != LEARNED_CAPABILITY_MANIFEST_CONTRACT:
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_MANIFEST_CONTRACT_UNSUPPORTED")
        preconditions = data.get("preconditions", [])
        if not isinstance(preconditions, list) or any(not isinstance(item, dict) for item in preconditions):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_PRECONDITIONS_INVALID")
        provenance = data.get("provenance", {})
        if not isinstance(provenance, dict):
            raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_PROVENANCE_INVALID")
        return cls(
            capability_id=_stable_text(data.get("capability_id")),
            revision=_stable_text(data.get("revision")),
            content_hash=_stable_text(data.get("content_hash")),
            intent_family=_stable_text(data.get("intent_family")),
            intent_signature=deepcopy(dict(data.get("intent_signature", {}) or {})),
            typed_inputs=tuple(LearnedCapabilityPortSignature.from_dict(item) for item in list(data.get("typed_inputs", []) or [])),
            typed_outputs=tuple(LearnedCapabilityPortSignature.from_dict(item) for item in list(data.get("typed_outputs", []) or [])),
            preconditions=tuple(deepcopy(item) for item in preconditions),
            effect_signature=deepcopy(dict(data.get("effect_signature", {}) or {})),
            verification=deepcopy(dict(data.get("verification", {}) or {})),
            applicability=deepcopy(dict(data.get("applicability", {}) or {})),
            executable_blueprint_ref=LearnedCapabilityExecutableReference.from_dict(data.get("executable_blueprint_ref")),
            model_resource_refs=tuple(LearnedCapabilityResourceReference.from_dict(item) for item in list(data.get("model_resource_refs", []) or [])),
            observer_profile_refs=tuple(LearnedCapabilityResourceReference.from_dict(item) for item in list(data.get("observer_profile_refs", []) or [])),
            dependency_refs=tuple(LearnedCapabilityResourceReference.from_dict(item) for item in list(data.get("dependency_refs", []) or [])),
            provenance=provenance if owned else deepcopy(provenance),
            admission_state=_stable_text(data.get("admission_state")) or "promoted",
            display_name=_stable_text(data.get("display_name")),
            description=_stable_text(data.get("description")),
            semantic_tags=_string_tuple(data.get("semantic_tags", []), code="LEARNED_CAPABILITY_SEMANTIC_TAGS_INVALID"),
            role_tags=_string_tuple(data.get("role_tags", []), code="LEARNED_CAPABILITY_ROLE_TAGS_INVALID"),
            side_effect_policy=_stable_text(data.get("side_effect_policy")) or "OBSERVE",
            schema=_stable_text(data.get("schema")),
            contract=_stable_text(data.get("contract")),
        )

    def _content_fields(self) -> dict[str, Any]:
        return {
            "intent_family": self.intent_family,
            "intent_signature": deepcopy(self.intent_signature),
            "typed_inputs": [item.to_dict() for item in self.typed_inputs],
            "typed_outputs": [item.to_dict() for item in self.typed_outputs],
            "preconditions": [deepcopy(item) for item in self.preconditions],
            "effect_signature": deepcopy(self.effect_signature),
            "verification": deepcopy(self.verification),
            "applicability": deepcopy(self.applicability),
            "executable_blueprint_ref": self.executable_blueprint_ref.to_dict(),
            "model_resource_refs": [item.to_dict() for item in self.model_resource_refs],
            "observer_profile_refs": [item.to_dict() for item in self.observer_profile_refs],
            "dependency_refs": [item.to_dict() for item in self.dependency_refs],
            "semantic_tags": list(self.semantic_tags),
            "role_tags": list(self.role_tags),
            "side_effect_policy": self.side_effect_policy,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "capability_id": self.capability_id,
            "revision": self.revision,
            "content_hash": self.content_hash,
            **self._content_fields(),
            "provenance": deepcopy(self.provenance),
            "admission_state": self.admission_state,
            "display_name": self.display_name,
            "description": self.description,
        }


def learned_capability_content_payload(manifest: LearnedCapabilityManifest | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(manifest, LearnedCapabilityManifest):
        data = manifest._content_fields()
    elif isinstance(manifest, Mapping):
        data = manifest
    else:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_MANIFEST_OBJECT_REQUIRED")
    executable = deepcopy(dict(data.get("executable_blueprint_ref", {}) or {}))
    executable.pop("relative_locator", None)
    return {
        "intent_family": _stable_text(data.get("intent_family")),
        "intent_signature": deepcopy(data.get("intent_signature", {})),
        "typed_inputs": deepcopy(data.get("typed_inputs", [])),
        "typed_outputs": deepcopy(data.get("typed_outputs", [])),
        "preconditions": deepcopy(data.get("preconditions", [])),
        "effect_signature": deepcopy(data.get("effect_signature", {})),
        "verification": deepcopy(data.get("verification", {})),
        "applicability": deepcopy(data.get("applicability", {})),
        "executable_blueprint_ref": executable,
        "model_resource_refs": deepcopy(data.get("model_resource_refs", [])),
        "observer_profile_refs": deepcopy(data.get("observer_profile_refs", [])),
        "dependency_refs": deepcopy(data.get("dependency_refs", [])),
        "semantic_tags": deepcopy(data.get("semantic_tags", [])),
        "role_tags": deepcopy(data.get("role_tags", [])),
        "side_effect_policy": _stable_text(data.get("side_effect_policy")),
    }


def compute_learned_capability_content_hash(manifest: LearnedCapabilityManifest | Mapping[str, Any]) -> str:
    return _sha256_payload(learned_capability_content_payload(manifest))


def learned_capability_revision_id(*, capability_id: str, behavior_revision_id: str, content_hash: str) -> str:
    capability = _stable_text(capability_id)
    behavior_revision = _stable_text(behavior_revision_id)
    content = _stable_text(content_hash)
    if not capability or not behavior_revision or not content:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_REVISION_INPUT_INCOMPLETE")
    digest = sha256(_canonical_json({"capability_id": capability, "behavior_revision_id": behavior_revision, "content_hash": content}).encode("utf-8")).hexdigest()[:24]
    return f"learned.capability.revision.{digest}"


def learned_capability_port_signatures(project: BlueprintV2Project) -> tuple[tuple[LearnedCapabilityPortSignature, ...], tuple[LearnedCapabilityPortSignature, ...]]:
    interface = project.blueprint_interface
    if interface is None:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_BLUEPRINT_INTERFACE_MISSING")
    ports = tuple(
        LearnedCapabilityPortSignature(
            port_id=_stable_text(port.interface_port_id),
            direction=_stable_text(port.direction),
            edge_kind=_stable_text(port.edge_kind),
            port_type=_stable_text(port.port_type),
            required=bool(port.required),
            multiple=bool(port.multiple),
        )
        for port in interface.ports
    )
    return tuple(item for item in ports if item.direction == "input"), tuple(item for item in ports if item.direction == "output")


def _project_resource_refs(project: BlueprintV2Project) -> tuple[tuple[LearnedCapabilityResourceReference, ...], tuple[LearnedCapabilityResourceReference, ...]]:
    models: list[LearnedCapabilityResourceReference] = []
    observers: list[LearnedCapabilityResourceReference] = []
    for resource in project.resources:
        value = dict(resource.value or {}) if isinstance(resource.value, dict) else {}
        if resource.resource_type == MODEL_RESOURCE_TYPE and _stable_text(value.get("schema")) == MODEL_RESOURCE_SCHEMA:
            ref_id = _stable_text(value.get("model_resource_id"))
            if ref_id:
                models.append(LearnedCapabilityResourceReference(ref_id, _stable_text(value.get("resource_revision"))))
        elif resource.resource_type == "observer_profile":
            ref_id = _stable_text(value.get("profile_id")) or _stable_text(resource.id)
            if ref_id:
                revision = _stable_text(value.get("resource_revision")) or _stable_text(value.get("revision_or_hash"))
                observers.append(LearnedCapabilityResourceReference(ref_id, revision))
    models.sort(key=lambda item: (item.ref_id, item.revision_or_hash))
    observers.sort(key=lambda item: (item.ref_id, item.revision_or_hash))
    return tuple(models), tuple(observers)


def _dependency_refs(project: BlueprintV2Project) -> tuple[LearnedCapabilityResourceReference, ...]:
    refs: list[LearnedCapabilityResourceReference] = []
    for item in project.project_capability_imports:
        if not bool(item.enabled):
            continue
        ref_id = _stable_text(item.capability_id)
        if ref_id:
            refs.append(LearnedCapabilityResourceReference(ref_id, _stable_text(item.pinned_capability_revision_or_hash)))
    refs.sort(key=lambda item: (item.ref_id, item.revision_or_hash))
    return tuple(refs)


def build_promoted_learned_capability_manifest(
    *,
    project: BlueprintV2Project,
    blueprint_path: str | Path,
    capability_id: str,
    behavior_revision_id: str,
    learning_scope_id: str,
    goal_id: str,
    environment_contract: Mapping[str, Any],
    source_blueprint_sha256: str,
    source_behavior_definition_digest: str,
    source_catalog_revision: str,
    promotion_policy_id: str,
    evidence_ids: Iterable[str],
    created_at_ms: int,
) -> LearnedCapabilityManifest:
    path = Path(blueprint_path).expanduser().resolve(strict=False)
    if not path.is_file():
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_BLUEPRINT_MISSING")
    export_matches = [
        item for item in project.project_capability_exports
        if bool(item.enabled) and _stable_text(item.capability_id) == _stable_text(capability_id)
    ]
    if len(export_matches) != 1:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_EXPORT_REQUIRED_OR_AMBIGUOUS")
    export = export_matches[0]
    interface = project.blueprint_interface
    if interface is None:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_BLUEPRINT_INTERFACE_MISSING")
    env = deepcopy(dict(environment_contract or {}))
    allowed_intents = _string_tuple(env.get("allowed_goal_intents", []), code="LEARNED_CAPABILITY_ALLOWED_INTENTS_INVALID", allow_empty=False)
    allowed_effects = _string_tuple(env.get("allowed_side_effect_policies", []), code="LEARNED_CAPABILITY_ALLOWED_SIDE_EFFECTS_INVALID", allow_empty=False)
    verification = deepcopy(dict(env.get("verification", {}) or {}))
    if not verification:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_VERIFICATION_INVALID")
    action_affordance = deepcopy(dict(env.get("action_affordance", {}) or {}))
    semantic_tags = tuple(sorted({_stable_text(item) for item in list((export.metadata or {}).get("capability_tags", []) or []) if _stable_text(item)}))
    role_tags = tuple(sorted({_stable_text(item) for item in list((export.metadata or {}).get("role_tags", []) or []) if _stable_text(item)}))
    side_effect_policy = _stable_text((export.metadata or {}).get("side_effect_policy")) or (allowed_effects[0] if len(allowed_effects) == 1 else "OBSERVE")
    typed_inputs, typed_outputs = learned_capability_port_signatures(project)
    model_refs, observer_refs = _project_resource_refs(project)
    executable = LearnedCapabilityExecutableReference(
        blueprint_sha256=_file_sha256(path),
        project_uid=project_uid(project),
        definition_document_id=_stable_text(interface.definition_document_id),
        capability_export_id=_stable_text(export.capability_id),
        capability_export_revision=_stable_text(export.capability_revision_or_hash),
        interface_id=_stable_text(interface.interface_id),
        interface_revision=_stable_text(interface.revision_or_hash),
        relative_locator=path.name,
    )
    base: dict[str, Any] = {
        "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "capability_id": _stable_text(capability_id),
        "revision": "pending",
        "content_hash": "pending",
        "intent_family": allowed_intents[0] if len(allowed_intents) == 1 else (_stable_text(env.get("composition_family")) or "environment_goal"),
        "intent_signature": {
            "goal_id": _stable_text(goal_id),
            "allowed_goal_intents": list(allowed_intents),
            "environment_contract_id": _stable_text(env.get("contract_id")),
        },
        "typed_inputs": [item.to_dict() for item in typed_inputs],
        "typed_outputs": [item.to_dict() for item in typed_outputs],
        "preconditions": [
            {"kind": "environment_contract", "contract_id": _stable_text(env.get("contract_id"))},
            {"kind": "side_effect_policy", "one_of": list(allowed_effects)},
        ],
        "effect_signature": {
            "kind": "verified_scene_state_transition",
            "scene_path": _stable_text(verification.get("scene_path")),
            "operator": _stable_text(verification.get("operator")),
            "expected": deepcopy(verification.get("expected")),
        },
        "verification": verification,
        "applicability": {
            "learning_scope_id": _stable_text(learning_scope_id),
            "environment_contract_id": _stable_text(env.get("contract_id")),
            "composition_family": _stable_text(env.get("composition_family")),
            "allowed_goal_intents": list(allowed_intents),
            "allowed_side_effect_policies": list(allowed_effects),
            "action_affordance": action_affordance,
        },
        "executable_blueprint_ref": executable.to_dict(),
        "model_resource_refs": [item.to_dict() for item in model_refs],
        "observer_profile_refs": [item.to_dict() for item in observer_refs],
        "dependency_refs": [item.to_dict() for item in _dependency_refs(project)],
        "provenance": {
            "learning_scope_id": _stable_text(learning_scope_id),
            "behavior_revision_id": _stable_text(behavior_revision_id),
            "evidence_ids": sorted({_stable_text(item) for item in evidence_ids if _stable_text(item)}),
            "source_blueprint_sha256": _stable_text(source_blueprint_sha256),
            "source_behavior_definition_digest": _stable_text(source_behavior_definition_digest),
            "source_catalog_revision": _stable_text(source_catalog_revision),
            "promotion_policy_id": _stable_text(promotion_policy_id),
            "created_at_ms": int(created_at_ms),
        },
        "admission_state": "promoted",
        "display_name": _stable_text(export.display_name),
        "description": _stable_text(export.description),
        "semantic_tags": list(semantic_tags),
        "role_tags": list(role_tags),
        "side_effect_policy": side_effect_policy,
    }
    content_hash = compute_learned_capability_content_hash(base)
    base["content_hash"] = content_hash
    base["revision"] = learned_capability_revision_id(
        capability_id=_stable_text(capability_id),
        behavior_revision_id=_stable_text(behavior_revision_id),
        content_hash=content_hash,
    )
    return LearnedCapabilityManifest.from_dict(base)


def save_learned_capability_manifest(
    manifest: LearnedCapabilityManifest, path: str | Path, *, overwrite: bool = False
) -> Path:
    target = Path(path).expanduser().resolve(strict=False)
    if not overwrite and target.exists():
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_MANIFEST_DESTINATION_ALREADY_EXISTS")
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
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


def decode_learned_capability_manifest(raw: bytes) -> LearnedCapabilityManifest:
    """Parse the same bytes the dependency owner hashed, including private evidence."""
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise LearnedCapabilityManifestError(f"LEARNED_CAPABILITY_MANIFEST_READ_FAILED: {exc}") from exc
    return LearnedCapabilityManifest._parse(payload, owned=True)


def load_learned_capability_manifest(path: str | Path) -> LearnedCapabilityManifest:
    source = Path(path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_MANIFEST_MISSING")
    try:
        raw = source.read_bytes()
    except OSError as exc:
        raise LearnedCapabilityManifestError(f"LEARNED_CAPABILITY_MANIFEST_READ_FAILED: {exc}") from exc
    return decode_learned_capability_manifest(raw)


def load_manifest_for_blueprint(blueprint_path: str | Path) -> LearnedCapabilityManifest | None:
    path = manifest_path_for_blueprint(blueprint_path)
    if not path.is_file():
        return None
    return load_learned_capability_manifest(path)


def validate_manifest_blueprint_integrity(
    manifest: LearnedCapabilityManifest,
    blueprint_path: str | Path,
    *,
    load_project: bool = True,
) -> BlueprintV2Project | None:
    path = Path(blueprint_path).expanduser().resolve(strict=False)
    if not path.is_file():
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_BLUEPRINT_MISSING")
    actual_sha = _file_sha256(path)
    ref = manifest.executable_blueprint_ref
    if actual_sha != ref.blueprint_sha256:
        raise LearnedCapabilityManifestError(
            f"LEARNED_CAPABILITY_BLUEPRINT_HASH_MISMATCH: expected={ref.blueprint_sha256} actual={actual_sha}"
        )
    if not load_project:
        return None
    project = load_blueprint_v2(path)
    exports = [
        item for item in project.project_capability_exports
        if bool(item.enabled) and _stable_text(item.capability_id) == ref.capability_export_id
    ]
    if len(exports) != 1:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_EXPORT_REQUIRED_OR_AMBIGUOUS")
    export = exports[0]
    if _stable_text(export.capability_revision_or_hash) != ref.capability_export_revision:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_EXPORT_REVISION_MISMATCH")
    interface = project.blueprint_interface
    if interface is None:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_BLUEPRINT_INTERFACE_MISSING")
    if _stable_text(interface.interface_id) != ref.interface_id or _stable_text(interface.revision_or_hash) != ref.interface_revision:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_INTERFACE_REVISION_MISMATCH")
    if ref.definition_document_id and _stable_text(interface.definition_document_id) != ref.definition_document_id:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_DEFINITION_DOCUMENT_MISMATCH")
    if ref.project_uid and project_uid(project) != ref.project_uid:
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_PROJECT_UID_MISMATCH")
    inputs, outputs = learned_capability_port_signatures(project)
    if tuple(item.to_dict() for item in inputs) != tuple(item.to_dict() for item in manifest.typed_inputs):
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_TYPED_INPUTS_MISMATCH")
    if tuple(item.to_dict() for item in outputs) != tuple(item.to_dict() for item in manifest.typed_outputs):
        raise LearnedCapabilityManifestError("LEARNED_CAPABILITY_TYPED_OUTPUTS_MISMATCH")
    return project


__all__ = [
    "LEARNED_CAPABILITY_MANIFEST_SCHEMA",
    "LEARNED_CAPABILITY_MANIFEST_CONTRACT",
    "LEARNED_CAPABILITY_MANIFEST_SUFFIX",
    "LearnedCapabilityManifestError",
    "LearnedCapabilityPortSignature",
    "LearnedCapabilityExecutableReference",
    "LearnedCapabilityResourceReference",
    "LearnedCapabilityManifest",
    "manifest_path_for_blueprint",
    "learned_capability_content_payload",
    "compute_learned_capability_content_hash",
    "learned_capability_revision_id",
    "learned_capability_port_signatures",
    "build_promoted_learned_capability_manifest",
    "save_learned_capability_manifest",
    "load_learned_capability_manifest",
    "load_manifest_for_blueprint",
    "validate_manifest_blueprint_integrity",
]
