from __future__ import annotations

"""RTU1R product-owned capability invocation mediation primitives.

This module contains only detached identity/grounding metadata.  It does not invoke
capabilities, own a Runner, create RuntimePlans, schedule work, perform retries, or
hold execution authority.  A provider sees one opaque ``capability_handle``; Koyori
keeps the authoritative capability/binding relationship behind that handle.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Mapping


BRAIN_CAPABILITY_INVOCATION_MEDIATION_CONTRACT = (
    "rtu1r_product_issued_opaque_capability_handle_session_and_catalog_bound_exact_"
    "authoritative_capability_binding_resolution_host_owned_grounding_no_provider_"
    "binding_owner_provenance_or_execution_authority_v0_1"
)
BRAIN_CAPABILITY_HANDLE_RECORD_SCHEMA = "brain_capability_handle_record_v0_1"
BRAIN_CAPABILITY_CARD_SCHEMA = "brain_capability_card_v0_1"

GROUNDING_READ_ONLY_BOOTSTRAP = "PRODUCT_AUTHORIZED_READ_ONLY_BOOTSTRAP"
GROUNDING_CURRENT_FRESH_REQUIRED = "CURRENT_FRESH_EVIDENCE_REQUIRED"


class BrainCapabilityInvocationMediationError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BrainCapabilityInvocationMediationError("RTU1R_HANDLE_JSON_INVALID") from exc


def stable_digest(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, *, code: str, limit: int = 512) -> str:
    text = str(value or "").strip()
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise BrainCapabilityInvocationMediationError(code)
    return text


@dataclass(frozen=True, slots=True)
class BrainCapabilityHandleRecord:
    """Product-owned resolution record for one opaque Brain-facing handle.

    The record is admission metadata only.  ``capability_ref`` and ``binding_id``
    remain internal identity used by the already-existing BE3/BE4/EC2 path after
    resolution; the provider must not author either value.
    """

    capability_handle: str
    session_id: str
    capability_ref: str
    binding_id: str
    catalog_digest: str
    argument_schema_digest: str
    effect_class: str
    availability_state: str
    grounding_mode: str
    schema: str = BRAIN_CAPABILITY_HANDLE_RECORD_SCHEMA
    product_owned: bool = True
    provider_declared: bool = False
    execution_authority: bool = False

    def __post_init__(self) -> None:
        handle = _text(self.capability_handle, code="RTU1R_CAPABILITY_HANDLE_INVALID")
        if not handle.startswith("body.cap."):
            raise BrainCapabilityInvocationMediationError("RTU1R_CAPABILITY_HANDLE_PREFIX_INVALID")
        _text(self.session_id, code="RTU1R_HANDLE_SESSION_ID_INVALID")
        _text(self.capability_ref, code="RTU1R_HANDLE_CAPABILITY_REF_INVALID")
        _text(self.binding_id, code="RTU1R_HANDLE_BINDING_ID_INVALID")
        if not _text(self.catalog_digest, code="RTU1R_HANDLE_CATALOG_DIGEST_INVALID").startswith("sha256:"):
            raise BrainCapabilityInvocationMediationError("RTU1R_HANDLE_CATALOG_DIGEST_INVALID")
        if not _text(self.argument_schema_digest, code="RTU1R_HANDLE_ARGUMENT_SCHEMA_DIGEST_INVALID").startswith("sha256:"):
            raise BrainCapabilityInvocationMediationError("RTU1R_HANDLE_ARGUMENT_SCHEMA_DIGEST_INVALID")
        effect = _text(self.effect_class, code="RTU1R_HANDLE_EFFECT_CLASS_INVALID", limit=64).upper()
        availability = _text(self.availability_state, code="RTU1R_HANDLE_AVAILABILITY_INVALID", limit=32).upper()
        grounding = _text(self.grounding_mode, code="RTU1R_HANDLE_GROUNDING_MODE_INVALID", limit=96).upper()
        if effect == "READ_ONLY":
            if grounding != GROUNDING_READ_ONLY_BOOTSTRAP:
                raise BrainCapabilityInvocationMediationError("RTU1R_HANDLE_READONLY_GROUNDING_INVALID")
        elif grounding != GROUNDING_CURRENT_FRESH_REQUIRED:
            raise BrainCapabilityInvocationMediationError("RTU1R_HANDLE_EFFECTFUL_GROUNDING_INVALID")
        if availability not in {"AVAILABLE", "BLOCKED", "DEGRADED", "UNKNOWN"}:
            raise BrainCapabilityInvocationMediationError("RTU1R_HANDLE_AVAILABILITY_INVALID")

    @property
    def authoritative_pair(self) -> tuple[str, str]:
        return (self.capability_ref, self.binding_id)

    @property
    def read_only_bootstrap(self) -> bool:
        return self.effect_class == "READ_ONLY"

    def internal_dict(self) -> dict[str, Any]:
        """Internal diagnostics only; never a Brain-facing capability card."""
        return {
            "schema": self.schema,
            "contract": BRAIN_CAPABILITY_INVOCATION_MEDIATION_CONTRACT,
            "capability_handle": self.capability_handle,
            "session_id": self.session_id,
            "capability_ref": self.capability_ref,
            "binding_id": self.binding_id,
            "catalog_digest": self.catalog_digest,
            "argument_schema_digest": self.argument_schema_digest,
            "effect_class": self.effect_class,
            "availability_state": self.availability_state,
            "grounding_mode": self.grounding_mode,
            "product_owned": True,
            "provider_declared": False,
            "execution_authority": False,
        }


def derive_capability_handle(
    *,
    session_id: str,
    catalog_digest: str,
    capability_ref: str,
    binding_id: str,
    argument_schema_digest: str,
    effect_class: str,
) -> str:
    """Derive a stable opaque handle scoped to one Brain session and catalog.

    Reuse across turns in the same session is intentional.  A handle from another
    session or another catalog/schema generation resolves to nothing and therefore
    fails closed at BE3 admission.
    """
    body = {
        "contract": BRAIN_CAPABILITY_INVOCATION_MEDIATION_CONTRACT,
        "session_id": _text(session_id, code="RTU1R_HANDLE_SESSION_ID_INVALID"),
        "catalog_digest": _text(catalog_digest, code="RTU1R_HANDLE_CATALOG_DIGEST_INVALID"),
        "capability_ref": _text(capability_ref, code="RTU1R_HANDLE_CAPABILITY_REF_INVALID"),
        "binding_id": _text(binding_id, code="RTU1R_HANDLE_BINDING_ID_INVALID"),
        "argument_schema_digest": _text(
            argument_schema_digest,
            code="RTU1R_HANDLE_ARGUMENT_SCHEMA_DIGEST_INVALID",
        ),
        "effect_class": _text(effect_class, code="RTU1R_HANDLE_EFFECT_CLASS_INVALID", limit=64).upper(),
    }
    return "body.cap." + sha256(_canonical_json(body).encode("utf-8")).hexdigest()[:40]


def brain_capability_card(
    *,
    record: BrainCapabilityHandleRecord,
    purpose: str,
    capability_family: str,
    semantic_tags: tuple[str, ...],
    argument_schema: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the bounded provider-facing card; internal wiring is absent by design."""
    if not isinstance(argument_schema, Mapping):
        raise BrainCapabilityInvocationMediationError("RTU1R_CARD_ARGUMENT_SCHEMA_INVALID")
    return {
        "schema": BRAIN_CAPABILITY_CARD_SCHEMA,
        "contract": BRAIN_CAPABILITY_INVOCATION_MEDIATION_CONTRACT,
        "capability_handle": record.capability_handle,
        "purpose": str(purpose or "").strip(),
        "capability_family": str(capability_family or "").strip(),
        "semantic_tags": list(semantic_tags),
        "argument_schema": json.loads(_canonical_json(dict(argument_schema))),
        "argument_schema_digest": record.argument_schema_digest,
        "effect_class": record.effect_class,
        "availability": record.availability_state,
        "grounding_mode": record.grounding_mode,
        "request_contract": {
            "action": "CALL_BODY_CAPABILITY",
            "capability_handle_field": "intent.capability_handle",
            "typed_arguments_field": "intent.arguments",
            "provider_supplies_capability_binding_identity": False,
            "provider_supplies_grounding_provenance": False,
            "host_owns_grounding_provenance": True,
        },
        "product_owned": True,
        "execution_authority": False,
    }


__all__ = [
    "BRAIN_CAPABILITY_INVOCATION_MEDIATION_CONTRACT",
    "BRAIN_CAPABILITY_HANDLE_RECORD_SCHEMA",
    "BRAIN_CAPABILITY_CARD_SCHEMA",
    "GROUNDING_READ_ONLY_BOOTSTRAP",
    "GROUNDING_CURRENT_FRESH_REQUIRED",
    "BrainCapabilityInvocationMediationError",
    "BrainCapabilityHandleRecord",
    "derive_capability_handle",
    "brain_capability_card",
    "stable_digest",
]
